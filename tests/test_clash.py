"""clash.py, on small scenes with known answers. Everything is in metres."""

import csv
import json
import math

import numpy as np
import pytest
from common import SKILLS, bench, box, command, drawn, faces, house_file, named, program, quiet, rectangle, save
from models import matrix

import ifcopenshell
import ifcopenshell.api.geometry
import ifcopenshell.geom

api = ifcopenshell.api
PLACES = {
    "at the origin": matrix(), "turned, 2 km away": matrix(1000, 2000, 300, 30),
    "in map coordinates": matrix(3_500_000, 5_700_000, 0, 30),
}
DUCTS = {  # name: position, size, what it does to a wall of 4 x 0.2 x 2.7 m, shared volume, depth or distance
    "through the wall": (matrix(1, -1, 1), (0.3, 2, 0.2), "clash", 0.012, 0.2),
    "all of it inside the wall": (matrix(2, 0.05, 1), (0.1, 0.1, 0.5), "clash", 0.005, 0.1),
    "faces in one plane": (matrix(3, -1, 0), (0.3, 1.2, 2.7), "clash", 0.162, 0.2),
    "only touches": (matrix(1, 0.2, 2), (0.3, 1, 0.2), "too close", None, 0),
    "5 mm deep": (matrix(2, 0.195, 2), (0.3, 1, 0.2), "too close", None, 0),
    "3 cm away": (matrix(0, 0.23, 0), (0.5, 0.2, 0.2), "too close", None, 0.03),
    "6 cm away": (matrix(0, 0.26, 1), (0.5, 0.2, 0.2), None, None, None),
}


def clash(*arguments, **options):
    """What the program says about each pair: {(name of a, name of b): row}, and its summary."""
    rows, report = quiet(program("ifc", "clash").clash, *arguments, **options)
    return {(row["a_name"], row["b_name"]): row for row in rows}, report


@pytest.mark.parametrize("place", PLACES)
def test_clash_and_clearance(place):
    """The wall is in a file in millimetres, the ducts are in one in metres."""
    first, second = bench(unit="mm"), bench(unit="m")
    first.box(first.make("IfcWall", "Wall", first.storey, PLACES[place]), 4, 0.2, 2.7)
    for name, (at, size, *_) in DUCTS.items():
        second.box(second.make("IfcDuctSegment", name, second.storey, PLACES[place] @ at), *size)
    second.done()
    first.done()
    paths = save(first.m, "wall.ifc"), "IfcWall", save(second.m, "ducts.ifc"), "IfcDuctSegment"
    found, report = clash(*paths, clearance=0.05)
    assert {name: row["result"] for (_, name), row in found.items()} == {k: v[2] for k, v in DUCTS.items() if v[2]}
    assert report["results"] == {"clash": 3, "too close": 3} and report["notes"] == []
    assert report["elements_that_clash"] == {"a": 1, "b": 3}
    for (_, name), row in found.items():
        at, size, result, volume, metres = DUCTS[name]
        if result == "clash":
            assert (row["shared_m3"], row["depth_m"]) == pytest.approx((volume, metres), rel=0.03)
            for inverse, sides in ((PLACES[place], (4, 0.2, 2.7)), (PLACES[place] @ at, size)):
                point = np.linalg.solve(inverse, (row["x"], row["y"], row["z"], 1))[:3]
                assert (point > 0).all() and (point < sides).all(), "the point lies in both"
        else:
            assert row["distance_m"] == pytest.approx(metres, abs=0.001) and row["shared_m3"] is None
    assert list(clash(*paths)[1]["results"].items()) == [("clash", 3)]
    assert clash(*paths, tolerance=0.004)[1]["results"] == {"clash": 4}


@pytest.mark.parametrize("degrees", [0, 20])
def test_clash_measures_a_round_pipe(degrees):
    """It lies 2 cm deep in a slab. Its edges are thinner than the tolerance, but belong to the clash."""
    b = bench()
    b.box(b.make("IfcSlab", "Slab", b.storey, matrix(-2, -2, -0.2)), 8, 8, 0.2)
    circle = [(0.05 * math.cos(a), 0.05 * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 64, endpoint=False)]
    lying = np.eye(4)
    lying[:3, :3] = [[0, 0, 1], [0, 1, 0], [-1, 0, 0]]  # the axis of the pipe along x
    drawn(b, "IfcPipeSegment", "Pipe", circle, height=2.0, at=matrix(1, 1, 0.03, degrees) @ lying)
    b.done()
    path = save(b.m, "pipe.ifc")
    row = clash(path, "IfcSlab", path, "IfcPipeSegment")[0]["Slab", "Pipe"]
    segment = 0.05**2 * math.acos(0.03 / 0.05) - 0.03 * 0.04
    assert (row["shared_m3"], row["depth_m"]) == pytest.approx((2 * segment, 0.02), rel=0.03)


def test_clash_and_thin_things():
    """What is thinner than the tolerance can still go through a wall. A slab that lies 5 mm deep in the wall cannot,
    not even when it has a corner that reaches around the end of the wall."""
    b = bench()
    b.box(b.make("IfcWall", "Wall", b.storey, matrix()), 4, 0.2, 2.7)
    b.box(b.make("IfcPipeSegment", "Pipe of 6 mm", b.storey, matrix(1, -1, 1)), 0.006, 2, 0.006)
    b.box(b.make("IfcPipeSegment", "Pipe beside it", b.storey, matrix(1, 0.196, 0.5)), 2, 0.006, 0.006)
    tilted = matrix(2, -0.4, 1)
    tilted[1:3, 1:3] = [[math.cos(0.5), -math.sin(0.5)], [math.sin(0.5), math.cos(0.5)]]
    b.box(b.make("IfcPlate", "Sheet of 5 mm", b.storey, tilted), 1, 1, 0.005)
    sheets = [rectangle(0, y, 1, y + 0.0008) for y in (0, 0.5992)]
    sheets += [rectangle(x, 0, x + 0.0008, 0.6) for x in (0, 0.9992)]
    drawn(b, "IfcDuctSegment", "Duct of 0.8 mm sheet", *sheets, height=9, at=matrix(20, 20, -4))
    b.box(b.make("IfcCovering", "Ceiling", b.storey, matrix(18, 18)), 5, 5, 0.2)
    around = [(-1, -1), (5, -1), (5, 1), (4, 1), (4, 0.005), (-1, 0.005)]
    drawn(b, "IfcSlab", "Slab around the end", around, height=0.2)
    b.done()
    path = save(b.m, "thin.ifc")
    found, _ = clash(path, "IfcWall", path, "IfcPipeSegment, IfcPlate, IfcSlab")
    assert {b: (row["result"], row["depth_m"]) for (_, b), row in found.items()} == {
        "Pipe of 6 mm": ("clash", 0.006), "Sheet of 5 mm": ("clash", pytest.approx(0.115, abs=0.006))}
    assert found["Wall", "Sheet of 5 mm"]["shared_m3"] == 0.0011, "0.005 m by 0.2 m / cos(0.5)"
    assert ("Wall", "Slab around the end") in clash(path, "IfcWall", path, "IfcSlab", tolerance=0.004)[0]
    (duct,) = clash(path, "IfcCovering", path, "IfcDuctSegment")[0].values()
    assert duct["shared_m3"] == pytest.approx(3.2 * 0.0008 * 0.2, rel=0.1), "few of the lines hit so thin a duct"


def test_clash_and_openings():
    b = bench()
    wall = b.box(b.make("IfcWall", "Wall", b.storey, matrix()), 4, 0.2, 2.7)
    b.opening(wall, matrix(1, -0.1, 1), 0.5, 0.4, 0.5)
    for name, x in (("Through the opening", 1.1), ("Half beside it", 1.35)):
        b.box(b.make("IfcDuctSegment", name, b.storey, matrix(x, -1, 1.1)), 0.3, 2, 0.3)
    b.box(b.make("IfcDuctSegment", "2 mm larger than it", b.storey, matrix(0.998, -1, 0.998)), 0.504, 2, 0.504)
    b.done()
    path = save(b.m, "opening.ifc")
    found, _ = clash(path, "IfcWall", path, "IfcDuctSegment")
    assert {pair: row["shared_m3"] for pair, row in found.items()} == {("Wall", "Half beside it"): 0.009}
    assert clash(path, "IfcWall", path, "IfcProduct")[1]["b"]["with_shape"] == 4, "openings are no elements"
    assert len(clash(path, "IfcOpeningElement", path, "IfcDuctSegment")[0]) == 3, "unless you ask for them"


def test_clash_says_when_it_cannot_tell():
    """A box without a lid is no solid, so nobody can say how much of the duct is in it."""
    b = bench()
    lidless = b.make("IfcBuildingElementProxy", "Tank", b.storey, matrix())
    bottom, _, *around = box(1, 1, 1)
    shell = b.m.create_entity("IfcOpenShell", faces(b, [bottom, *around]))
    surface = b.m.create_entity("IfcShellBasedSurfaceModel", [shell])
    b.shape(lidless, b.m.create_entity("IfcShapeRepresentation", b.body, "Body", "SurfaceModel", [surface]))
    for name, x in (("In it", 0.5), ("Beside it", 2)):
        b.box(b.make("IfcDuctSegment", name, b.storey, matrix(x, -1, 0.5)), 0.2, 3, 0.2)
    b.done()
    path = save(b.m, "tank.ifc")
    found, _ = clash(path, "IfcBuildingElementProxy", path, "IfcDuctSegment")
    assert {pair: row["result"] for pair, row in found.items()} == {("Tank", "In it"): "unclear"}


def test_clash_checks_a_model_against_itself():
    b = bench()
    for name, x in (("A", 0), ("B", 0.9), ("C", 1.8), ("D", 2.8)):
        drawn(b, "IfcWall" if name in "AB" else "IfcColumn", name, rectangle(x, 0, x + 1, 1))
    b.done()
    path = save(b.m, "row.ifc")
    found, report = clash(path, "IfcElement", path, "IfcElement", clearance=0.5)
    assert {"".join(sorted(pair)): row["result"] for pair, row in found.items()} == {
        "AB": "clash", "BC": "clash", "CD": "too close"}
    assert sum(report["results"].values()) == 3, "every pair once, and nothing with itself"
    found, report = clash(path, "IfcWall", path, "IfcElement")
    assert {"".join(sorted(pair)) for pair in found} == {"AB", "BC"} and report["results"] == {"clash": 2}


def test_the_distance_between_two_elements():
    path, _ = house_file()
    model = ifcopenshell.open(path)
    column, wall = named(model, "Column C1").GlobalId, named(model, "Wall G Inner").GlobalId
    (row,) = clash(path, column, path, wall, clearance=20)[0].values()
    assert row["distance_m"] == pytest.approx(2.3, abs=0.001)


def test_the_distance_to_round_pipes():
    """IfcOpenShell 0.8 draws them with so few sides that some seem to be 3 mm farther away."""
    b = bench()
    b.box(b.make("IfcWall", "Wall", b.storey, matrix()), 9, 0.2, 3)
    circle = b.m.create_entity("IfcCircleProfileDef", ProfileType="AREA", Radius=0.5 * b.k)
    for n, degrees in enumerate((0, 11, 18)):
        pipe = b.make("IfcPipeSegment", f"Pipe {n}", b.storey, matrix(1 + 2 * n, 0.2 + 0.045 + 0.5, 0, degrees))
        b.shape(pipe, api.geometry.add_profile_representation(b.m, context=b.body, profile=circle, depth=3))
    b.done()
    path = save(b.m, "round.ifc")
    found, _ = clash(path, "IfcWall", path, "IfcPipeSegment", clearance=0.0465)
    assert [row["distance_m"] for row in found.values()] == pytest.approx([0.045] * 3, abs=0.001)


def test_the_functions_of_the_library_miss_clashes():
    """20 ducts go through three walls each, 1 km from the origin, and one lies inside a wall."""
    b, place, tool = bench(), matrix(1000, 2000, 300), program("ifc", "clash")
    walls = [b.box(b.make("IfcWall", f"Wall {i}", b.storey, place @ matrix(0, 3 * i)), 12, 0.2, 2.7) for i in range(3)]
    ducts = [
        b.box(b.make("IfcDuctSegment", f"Duct {i}", b.storey, place @ matrix(0.3 + 0.55 * i, -0.5, 0.2 + 0.1 * i)),
              0.3, 7.2, 0.2) for i in range(20)
    ]
    ducts.append(b.box(b.make("IfcDuctSegment", "Inside", b.storey, place @ matrix(1, 0.05, 2.5)), 2, 0.1, 0.1))
    b.done()
    path = save(b.m, "ducts.ifc")
    assert len(clash(path, "IfcWall", path, "IfcDuctSegment")[0]) == 61
    try:
        tree = ifcopenshell.geom.tree(backend="opencascade.trianglebvh")
    except TypeError:  # before 0.9
        tree = ifcopenshell.geom.tree()
    for shape in tool.shapes(b.m, [*walls, *ducts], ifcopenshell.geom.settings()):
        tree.add_element(shape)
    assert len(tree.clash_intersection_many(walls, ducts, tolerance=0.01, check_all=True)) < 30
    assert len(tree.clash_collision_many(walls, ducts, allow_touching=False)) == 60


def test_clash_program(tmp_path):
    (first, facts), (second, others) = house_file("IFC4", "mm"), house_file("IFC4", "m")
    tool = SKILLS / "ifc/scripts/clash.py"
    done = command(tool, first, "IfcWall", second, "IfcDuctSegment", "--out", "clashes.csv", folder=tmp_path)
    report = json.loads(done.stdout)
    assert (report["results"], report["pairs_not_shown"]) == ({"clash": facts["clash_count_duct_wall"]}, 0)
    assert report["clashes_by_class"] == {"IfcWall / IfcDuctSegment": 1}
    with open(tmp_path / "clashes.csv", encoding="utf-8-sig") as f:
        (row,) = csv.DictReader(f)
    assert (row["a"], row["b"]) == (facts["guids"]["inner"], others["guids"]["duct2"])
    assert (row["a_name"], row["b_name"], row["a_storey"]) == ("Wall G Inner", "Duct 2", "Ground Floor")
    assert float(row["shared_m3"]) == report["pairs"][0]["shared_m3"] and row["distance_m"] == ""

    b = bench()
    b.box(b.make("IfcDuctSegment", "Elsewhere", b.storey, matrix(500)), 1, 1, 1)
    b.done()
    report = json.loads(command(tool, first, "IfcWall", save(b.m, "elsewhere.ifc"), "IfcDuctSegment").stdout)
    assert report["results"] == {} and "490.0 m apart: do both files use the same origin?" in report["notes"][0]
    done = command(tool, first, "IfcWal", second, "IfcDuctSegment")
    assert done.returncode == 1 and "has no element with a shape that fits 'IfcWal'" in done.stderr
