"""compare.py and takeoff.py give the known answers, for every schema and unit, and report nothing else."""

import csv
import json
import pathlib
import re
import subprocess
import sys
import types

import models
import numpy as np
import pytest
from common import (
    LEFTOVER, SCHEMAS, SKILLS, TEMP, add_ring, bench, box, build, cut_cabinets, drawn, faces, house_file, make_odd,
    named, program, quiet, rectangle, save,
)

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.api.aggregate
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.type
import ifcopenshell.api.unit
import ifcopenshell.guid
import ifcopenshell.util.element as element_util
import ifcopenshell.util.placement as placement_util

api = ifcopenshell.api
compare, takeoff = program("ifc", "compare").compare, program("ifc", "takeoff").takeoff


# ---- compare.py: one planted change at a time ----------------------------------------------------


def set_property(model, element, pset, properties):
    own = element_util.get_psets(element, should_inherit=False).get(pset)
    entity = model.by_id(own["id"]) if own else api.pset.add_pset(model, product=element, name=pset)
    api.pset.edit_pset(model, pset=entity, properties=properties)


def move(model, element, millimetres):
    matrix = placement_util.get_local_placement(element.ObjectPlacement).copy()
    matrix[0, 3] += millimetres
    api.geometry.edit_object_placement(model, product=element, matrix=matrix, is_si=False)


def taller_door_opening(model, guids):
    opening = model.by_guid(guids["south"]).HasOpenings[0].RelatedOpeningElement
    next(i for i in model.traverse(opening.Representation) if i.is_a("IfcExtrudedAreaSolid")).Depth += 300


def timber_roof(model, guids):
    api.material.assign_material(
        model, products=[model.by_guid(guids["roof"])], material=api.material.add_material(model, name="Timber")
    )


CHANGES = {  # name: (edit, added, deleted, changed elements, changed types, {what: count})
    "nothing": (lambda m, g: None, 0, 0, 0, 0, {}),
    "a new name": (lambda m, g: setattr(m.by_guid(g["south"]), "Name", "X"), 0, 0, 1, 0, {"attribute.Name": 1}),
    "a property": (
        lambda m, g: set_property(m, m.by_guid(g["south"]), "Pset_WallCommon", {"IsExternal": False}),
        0,
        0,
        1,
        0,
        {"property.Pset_WallCommon.IsExternal": 1},
    ),
    "a property of a type": (
        lambda m, g: set_property(m, named(m, "EXT-300", "IfcWallType"), "Pset_WallCommon", {"FireRating": "F60"}),
        0,
        0,
        0,
        1,
        {"property.Pset_WallCommon.FireRating": 1},
    ),
    "moved half a metre": (lambda m, g: move(m, m.by_guid(g["column"]), 500), 0, 0, 1, 0, {"position": 1}),
    "moved 5 mm": (lambda m, g: move(m, m.by_guid(g["column"]), 5), 0, 0, 1, 0, {"position": 1}),
    "a taller opening": (taller_door_opening, 0, 0, 1, 0, {"shape": 1}),
    "another material": (timber_roof, 0, 0, 1, 0, {"material": 1}),
    "another storey": (
        lambda m, g: api.spatial.assign_container(
            m, products=[m.by_guid(g["column"])], relating_structure=named(m, "First Floor", "IfcBuildingStorey")
        ),
        0,
        0,
        1,
        0,
        {"storey": 1},
    ),
    "a deleted element": (lambda m, g: api.root.remove_product(m, product=m.by_guid(g["proxy"])), 0, 1, 0, 0, {}),
    "a new element": (lambda m, g: api.root.create_entity(m, ifc_class="IfcFurniture", name="Chair"), 1, 0, 0, 0, {}),
}


@pytest.mark.parametrize("name", CHANGES)
def test_compare_finds_exactly_the_change(name):
    edit, added, deleted, changed, types, what = CHANGES[name]
    path, facts = house_file()
    model = ifcopenshell.open(path)
    edit(model, facts["guids"])
    report = compare(path, save(model, "edited.ifc"))
    assert (report["added"], report["deleted"], report["changed"], report["types"]["changed"]) == (
        added,
        deleted,
        changed,
        types,
    )
    assert report["most_changed"] == what and not report["warnings"]
    json.dumps(report)  # nothing in it that JSON cannot hold


def test_a_change_on_a_type_says_how_many_elements_it_affects():
    path, facts = house_file()
    model = ifcopenshell.open(path)
    CHANGES["a property of a type"][0](model, facts["guids"])
    (entry,) = compare(path, save(model, "edited.ifc"))["changed_types"]
    assert entry["elements_affected"] == 7
    assert entry["changes"] == [{"what": "property.Pset_WallCommon.FireRating", "old": "F90", "new": "F60"}]


@pytest.mark.parametrize("schema", SCHEMAS)
def test_same_house_in_other_units_is_the_same_house(schema):
    """The GlobalIds differ too, so this also tests matching by place."""
    report = compare(house_file(schema, "mm", True)[0], house_file(schema, "m", True)[0])
    assert (report["added"], report["deleted"], report["changed"]) == (0, 0, 0)
    assert report["matched_by"].get("GlobalId", 0) == 0 and len(report["warnings"]) == 2


def test_new_global_ids_do_not_look_like_a_new_building():
    path, _ = house_file()
    model = ifcopenshell.open(path)
    for n, element in enumerate(model.by_type("IfcElement")):
        element.Tag = str(n)
    old = save(model, "tagged.ifc")
    for root in model.by_type("IfcRoot"):
        root.GlobalId = ifcopenshell.guid.new()
    move(model, named(model, "Column C1"), 500)
    report = compare(old, save(model, "new-ids.ifc"))
    assert (report["added"], report["deleted"], report["changed"]) == (0, 0, 1)
    assert report["matched_by"]["Tag"] >= 20 and "did not keep GlobalIds" in report["warnings"][0]


def test_unrelated_files_are_not_reported_as_changes(tmp_path):
    model, _ = build(bare=True)
    for n, root in enumerate(model.by_type("IfcRoot")):
        root.GlobalId = ifcopenshell.guid.new()
        if root.is_a("IfcObjectDefinition"):
            root.Name = f"Thing {n}"
    report = compare(house_file(bare=True)[0], save(model, "unrelated.ifc"))
    assert "cannot be compared element by element" in report["warnings"][0]


def test_a_shifted_model_is_one_warning():
    path, _ = house_file(bare=True)
    model = ifcopenshell.open(path)
    site = model.by_type("IfcSite")[0]
    api.geometry.edit_object_placement(
        model,
        product=site,
        matrix=np.array([[1, 0, 0, 25.0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]),
        should_transform_children=True,
    )
    assert any("shifted by (25.0, 0.0, 0.0) m" in w for w in compare(path, save(model, "shifted.ifc"))["warnings"])


def test_compare_on_the_command_line():
    path, _ = house_file()
    out = TEMP / "changes.json"
    done = subprocess.run(
        [sys.executable, str(SKILLS / "ifc/scripts/compare.py"), path, path, "--out", str(out), "--no-geometry"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["changed"] == 0 and json.loads(out.read_text(encoding="utf-8"))["unchanged"] > 20


def test_compare_trusts_the_definition_more_than_the_mesh(monkeypatch):
    """IfcOpenShell can mesh the same curved member differently in every run. That is no change to the model."""
    path, _ = house_file()
    model_class, runs = program("ifc", "compare").Model, iter((1.0, 1.1))
    measure = model_class.measure

    def restless(self):
        factor = next(runs)
        return {key: shape._replace(area=shape.area * factor) for key, shape in measure(self).items()}

    monkeypatch.setattr(model_class, "measure", restless)
    report = compare(path, path)
    assert (report["changed"], report["changes_by_kind"]) == (0, {})


def test_compare_sees_an_opening_that_belongs_to_the_whole():
    """The wall has no shape of its own, only its parts do. Its opening cuts them."""
    b = bench()
    whole = b.make("IfcWall", "Whole", b.storey, models.matrix())
    parts = [drawn(b, "IfcBuildingElementPart", f"Layer {i}", rectangle(0, i / 10, 5, i / 10 + 0.1)) for i in range(2)]
    api.aggregate.assign_object(b.m, products=parts, relating_object=whole)
    opening = b.opening(whole, models.matrix(1, -1, 0), 1.0, 3.0, 2.0)
    b.done()
    old = save(b.m, "whole.ifc")
    next(i for i in b.m.traverse(opening.Representation) if i.is_a("IfcExtrudedAreaSolid")).Depth += 500
    report = compare(old, save(b.m, "whole-taller.ifc"))
    assert [(i["name"], i["changes"][0]["what"]) for i in report["changed_items"]] == [
        ("Layer 0", "shape"), ("Layer 1", "shape"),
    ]


def test_compare_sees_a_longer_wall_that_is_drawn_in_map_coordinates():
    """Half a metre is less than a millionth of the coordinate, so a relative tolerance would hide it."""
    def wall(end, guid=ifcopenshell.guid.new()):
        b = bench()
        drawn(b, "IfcWall", "Far", rectangle(5_997_300, 0, end, 0.2)).GlobalId = guid
        b.done()
        return save(b.m, f"far-{end}.ifc")

    report = compare(wall(5_997_305), wall(5_997_305.5))
    changes, = [i["changes"] for i in report["changed_items"]]
    assert [c["what"] for c in changes] == ["shape"]
    assert changes[0]["new"]["volume_m3"] - changes[0]["old"]["volume_m3"] == pytest.approx(0.3, abs=0.001)


def test_compare_sees_a_corrected_angle_unit():
    """Every number stays the same. Only the unit of the angles changes, and with it the shape of a curved wall."""
    b = bench()
    wall = drawn(b, "IfcWall", "Curved", rectangle(0, 0, 1, 1))
    wall.Representation.Representations[0].Items = [add_ring(b, wall)]
    b.done()
    paths = []
    for unit in (api.unit.add_conversion_based_unit(b.m, name="degree"),
                 api.unit.add_si_unit(b.m, unit_type="PLANEANGLEUNIT")):
        api.unit.assign_unit(b.m, units=[unit])
        paths.append(save(b.m, f"angle-{unit.Name}.ifc"))
    report = compare(*paths)
    assert [[c["what"] for c in i["changes"]] for i in report["changed_items"]] == [["shape"]]
    assert compare(paths[0], paths[0])["changed"] == 0


def test_compare_sees_a_change_in_the_curved_part_of_a_shape():
    """The faster geometry engine leaves such a part out if it stands next to a plain one."""
    b = bench()
    ring = add_ring(b, drawn(b, "IfcRailing", "Rail", rectangle(0, 0, 1, 1), height=1.0))
    b.done()
    old = save(b.m, "ring.ifc")
    ring.Angle = 1.0
    changes, = [i["changes"] for i in compare(old, save(b.m, "ring-shorter.ifc"))["changed_items"]]
    assert [(c["what"], c["old"]["volume_m3"], c["new"]["volume_m3"]) for c in changes] == [
        ("shape", pytest.approx(1.3, abs=0.002), pytest.approx(1.2, abs=0.002))
    ]


def test_compare_finds_bodies_that_the_faster_engine_drops():
    """In world coordinates that engine drops a whole body for a face without area. Nothing else has changed here."""
    b = bench()
    basin = drawn(b, "IfcFurniture", "Basin", rectangle(5, 0, 6, 1), at=models.matrix(25.2, 16.5))
    shell = b.m.create_entity("IfcClosedShell", faces(b, [*box(1, 1, 1), LEFTOVER]))
    body = basin.Representation.Representations[0]
    body.Items = [*body.Items, b.m.create_entity("IfcFacetedBrep", shell)]
    b.done()
    old = save(b.m, "leftover.ifc")
    shell.CfsFaces = shell.CfsFaces[:-1]
    assert compare(old, save(b.m, "clean.ifc"))["changed"] == 0


def test_compare_says_when_a_shape_is_only_drawn_in_another_way():
    """An exporter that writes faces instead of solids changes every shape, but not the design."""
    b = bench()
    slabs = [drawn(b, "IfcSlab", name, rectangle(0, 0, 4, 3), height=0.2) for name in ("Kept", "Cut")]
    b.done()
    old = save(b.m, "solids.ifc")
    bottom, _, *around = box(4, 3, 0.2)  # without the top the surface is another one too
    shell = b.m.create_entity("IfcOpenShell", faces(b, [bottom, *around]))
    slabs[0].Representation.Representations[0].Items = [b.m.create_entity("IfcShellBasedSurfaceModel", [shell])]
    slabs[1].Representation.Representations[0].Items[0].Depth *= 0.5
    report = compare(old, save(b.m, "faces.ifc"))
    kept, cut = sorted((i["changes"][0] for i in report["changed_items"]), key=lambda c: "drawn_as" not in c["new"])
    assert [kept[when]["drawn_as"] for when in ("old", "new")] == ["IfcExtrudedAreaSolid", "IfcShellBasedSurfaceModel"]
    assert kept["old"]["size_m"] == kept["new"]["size_m"] == [4.0, 3.0, 0.2] and "volume_m3" not in kept["new"]
    assert cut["new"]["size_m"] == [4.0, 3.0, 0.1] and "drawn_as" not in cut["new"]
    expected = "1 of 2 changed shapes still fill the same box but are drawn in another way"
    assert report["warnings"][0].startswith(expected)


def test_compare_does_not_lose_elements_that_share_a_globalid():
    model, facts = build(bare=True)
    twin = model.by_guid(facts["guids"]["north"])
    twin.GlobalId = facts["guids"]["south"]
    old = save(model, "twins.ifc")
    report = compare(old, old)
    assert (report["added"], report["deleted"], report["changed"]) == (0, 0, 0)
    assert report["matched_by"]["place"] == 2 and "2 items share their GlobalId" in report["warnings"][0]
    twin.Name = "Renamed"
    report = compare(old, save(model, "twins-renamed.ifc"))
    assert (report["added"], report["deleted"]) == (1, 1), "not found again, so it is not hidden"
    api.root.remove_product(model, product=twin)
    report = compare(old, save(model, "one-left.ifc"))
    assert [i["name"] for i in report["deleted_items"]][:1] == ["Wall G North"] and report["changed"] == 0


# ---- takeoff.py ----------------------------------------------------------------------------------


@pytest.mark.parametrize("schema", SCHEMAS)
@pytest.mark.parametrize("unit", ["mm", "m"])
def test_takeoff_totals(schema, unit):
    path, facts = house_file(schema, unit)
    rows, report = takeoff(path, "IfcWall")
    totals = report["totals"]
    assert report["elements"] == len(rows) == facts["walls"] and not report["flags"]
    assert totals["stored NetSideArea"] == {"total": pytest.approx(facts["stored_net_side_area"], abs=1e-3), "from": 5}
    assert totals["stored NetVolume"]["total"] == pytest.approx(facts["stored_net_volume"], abs=2e-3)
    assert totals["measured Area"] == {"total": pytest.approx(facts["true_net_side_area"], abs=1e-2), "from": 9}
    assert report["ranges"]["stored Width"] == {"min": 0.1, "max": 0.3, "from": 5}, "in metres"
    assert "stored Width" not in totals, "widths do not add up"


def test_takeoff_of_columns_slabs_and_round_ducts():
    path, facts = house_file()
    total = lambda cls: takeoff(path, cls)[1]["totals"]["measured Volume"]["total"]
    assert total("IfcColumn") == pytest.approx(facts["column_volume"], abs=1e-3)
    assert total("IfcSlab") == pytest.approx(3 * facts["slab_volume_each"], abs=1e-3)
    assert total("IfcDuctSegment") == pytest.approx(np.pi * 0.1**2 * 6.0, abs=1e-3), "round shapes are not too small"


def test_takeoff_groups():
    path, _ = house_file()
    count = lambda by: {g[by]: g["count"] for g in takeoff(path, "IfcWall", by)[1]["groups"]}
    assert count("type") == {"EXT-300": 7, "INT-100": 1, "no type": 1}
    assert count("storey") == {"Ground Floor": 5, "First Floor": 4}
    assert count("material") == {"Plaster + Concrete C30/37 + Mineral wool": 7, "Gypsum block": 1, "no material": 1}


def test_takeoff_puts_furniture_on_the_storey_of_its_room():
    """Furniture stands in a room, and the room is part of a storey. Counting by room would hide it."""
    b = bench()
    room = b.make("IfcSpace", "Kitchen")
    api.aggregate.assign_object(b.m, products=[room], relating_object=b.storey)
    chair = drawn(b, "IfcFurniture", "Chair", rectangle(0, 0, 1, 1))
    api.spatial.assign_container(b.m, products=[chair], relating_structure=room)
    assert element_util.get_container(chair).is_a("IfcSpace"), "why the skill passes ifc_class"
    _, report = takeoff(save(b.m, "chair.ifc"), "IfcFurniture", "storey")
    assert [g["storey"] for g in report["groups"]] == ["Ground"]


@pytest.mark.parametrize("prefix", ["MILLI", "CENTI", None])
def test_takeoff_with_other_area_and_volume_units(prefix):
    """Files in mm2 and mm3 are where unit_util.calculate_unit_scale goes wrong."""
    model, facts = build(bare=True)
    units = model.by_type("IfcUnitAssignment")[0]
    scale = {"MILLI": 1e3, "CENTI": 1e2, None: 1.0}[prefix]
    for unit in units.Units:
        if unit.UnitType in ("AREAUNIT", "VOLUMEUNIT"):
            unit.Prefix = prefix
    for quantity in model.by_type("IfcQuantityArea"):
        quantity.AreaValue *= scale**2
    for quantity in model.by_type("IfcQuantityVolume"):
        quantity.VolumeValue *= scale**3
    _, report = takeoff(save(model, "units.ifc"), "IfcWall")
    assert report["totals"]["stored NetSideArea"]["total"] == pytest.approx(facts["stored_net_side_area"], abs=1e-3)
    assert report["totals"]["stored NetVolume"]["total"] == pytest.approx(facts["stored_net_volume"], abs=2e-3)
    assert not report["flags"]


@pytest.mark.parametrize("unit, stored", [("kg", 250.0), ("g", 250000.0), ("t", 0.25)])
def test_weights_are_in_kilograms(unit, stored):
    model, _ = build(bare=True)
    gram = api.unit.add_si_unit(model, unit_type="MASSUNIT", prefix=None if unit == "g" else "KILO")
    if unit == "t":
        value = model.create_entity("IfcMeasureWithUnit", model.create_entity("IfcMassMeasure", 1000.0), gram)
        gram = model.create_entity(
            "IfcConversionBasedUnit",
            model.create_entity("IfcDimensionalExponents", 0, 1, 0, 0, 0, 0, 0),
            "MASSUNIT",
            "tonne",
            value,
        )
    api.unit.assign_unit(model, units=[gram])
    column = named(model, "Column C1")
    api.pset.edit_qto(
        model,
        qto=api.pset.add_qto(model, product=column, name="Qto_ColumnBaseQuantities"),
        properties={"NetWeight": stored},
    )
    totals = takeoff(save(model, "weights.ifc"), "IfcColumn")[1]["totals"]
    assert totals["stored NetWeight"] == {"total": pytest.approx(250.0), "from": 1}


def test_takeoff_flags_impossible_numbers():
    model, facts = build(bare=True)
    wrong = {"south": {"NetSideArea": 99.0}, "north": {"NetVolume": 0.5}, "inner": {"GrossVolume": 500.0}}
    for name, values in wrong.items():
        wall = model.by_guid(facts["guids"][name])
        api.pset.edit_qto(
            model, qto=model.by_id(element_util.get_pset(wall, "Qto_WallBaseQuantities")["id"]), properties=values
        )
    rows, report = takeoff(save(model, "wrong.ifc"), "IfcWall")
    flagged = {r["GlobalId"]: r["flags"] for r in rows if r["flags"]}
    assert flagged == {
        facts["guids"]["south"]: "NetSideArea is larger than GrossSideArea; "
        "stored NetSideArea disagrees with the shape",
        facts["guids"]["north"]: "stored NetVolume disagrees with the shape",
        facts["guids"]["inner"]: "stored GrossVolume is over 3 times the shape",
    }


def test_takeoff_does_not_count_parts_twice():
    b = quiet(models.Builder, "IFC4", "mm")
    storey = b.make("IfcBuildingStorey", "Ground", at=models.matrix())
    whole = b.wall("Whole", storey, models.matrix(), 5.0, 0.2)
    part = b.wall("Part of it", None, models.matrix(), 5.0, 0.1)
    api.aggregate.assign_object(b.m, products=[part], relating_object=whole)
    empty = b.make("IfcWall", "Only parts", storey, models.matrix(0, 5, 0))
    api.aggregate.assign_object(
        b.m, products=[b.wall("Real part", None, models.matrix(0, 5, 0), 4.0, 0.1)], relating_object=empty
    )
    b.done()
    rows, report = takeoff(save(b.m, "parts.ifc"), "IfcWall")
    assert sorted(r["name"] for r in rows) == ["Real part", "Whole"] and len(report["notes"]) == 3


ANGLES = np.radians(np.linspace(0, 90, 61))
ARC = [(r * np.cos(a), r * np.sin(a)) for r, turn in ((5.1, 1), (4.9, -1)) for a in ANGLES[::turn]]
RECESS = [(0, 0), (5, 0), (5, 0.3), (3, 0.3), (3, 0.2), (2, 0.2), (2, 0.3), (0, 0.3)]
CORNER = [(0, 0), (4, 0), (4, 3), (3.8, 3), (3.8, 0.2), (0, 0.2)]
GABLE = [(-4, 0), (0, 3), (4, 0), (4, -0.25), (0, 2.75), (-4, -0.25)]  # slopes of 5 m, 0.2 m thick
ODD_SHAPES = {  # name: (plans of its solids, height, thickness of the material layers, area)
    "plain": ([rectangle(0, 0, 5, 0.2)], 3.0, 0.2, 15.0),
    "one solid per layer": ([rectangle(0, y, 5, y + 0.1) for y in (0, 0.1, 0.2)], 3.0, 0.3, 15.0),
    "layers with a cavity": ([rectangle(0, y, 5, y + 0.1) for y in (0, 0.2)], 3.0, 0.3, 15.0),
    "layers that end apart": ([rectangle(0, 0, 5, 0.1), rectangle(0.5, 0.1, 5, 0.2)], 3.0, 0.2, 14.25),
    "a recess": ([RECESS], 3.0, 0.3, 15.0),
    "lower than it is thick": ([rectangle(0, 0, 5, 0.8)], 0.5, 0.8, 2.5),
    "thicker than it is long": ([rectangle(0, 0, 0.1, 0.3)], 3.0, 0.3, 0.3),
    "curved": ([ARC], 3.0, 0.2, 5 * np.pi / 2 * 3),
    "curved, no layers": ([ARC], 3.0, None, None),
    "curved, wrong layers": ([ARC], 3.0, 0.5, None),
    "round a corner": ([CORNER], 3.0, 0.2, 20.4),
    "round a corner, no layers": ([CORNER], 3.0, None, None),
}


@pytest.mark.parametrize("schema, unit", [("IFC2X3", "m"), ("IFC4", "mm"), ("IFC4X3", "mm")])
def test_takeoff_areas_of_odd_walls(schema, unit):
    b = bench(schema, unit)
    for name, (solids, height, layers, _) in ODD_SHAPES.items():
        drawn(b, "IfcWall", name, *solids, height=height, layers=layers)
    b.done()
    rows, report = takeoff(save(b.m, "odd.ifc"), "IfcWall")
    found = {r["name"]: r.get("measured Area") for r in rows}
    assert found == {
        name: area if area is None else pytest.approx(area, rel=1e-3) for name, (_, _, _, area) in ODD_SHAPES.items()
    }
    assert not report["flags"] and len(report["notes"]) == 2
    assert report["measured_area_method"] == {
        "main face of the shape": 7, "volume / material layers, because the shape is not flat": 2,
    }


def test_takeoff_area_of_a_gable_roof():
    """Its larger slope alone is 50 m2, and seen from above it is 80 m2."""
    b = bench()
    upright = np.array([[1.0, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]])  # y of the plan points up
    for name, layers in (("with layers", 0.2), ("without", None)):
        drawn(b, "IfcRoof", name, GABLE, height=10.0, layers=layers, at=upright)
    b.done()
    rows, report = takeoff(save(b.m, "gable.ifc"), "IfcRoof")
    assert [r.get("measured Area") for r in rows] == [pytest.approx(100.0, abs=0.01), None]
    assert report["notes"][-1].startswith("no area for 1 elements")


def test_takeoff_compares_stored_areas_with_the_shape():
    """Revit writes the whole surface of a slab as its NetArea."""
    b = bench()
    for name, area in (("right", 20.0), ("whole surface", 43.6), ("half", 10.0), ("zero", 0.0)):
        slab = drawn(b, "IfcSlab", name, rectangle(0, 0, 4, 5), height=0.2)
        b.qto(slab, "Qto_SlabBaseQuantities", {"NetArea": area, "Depth": 4 * b.k})
        b.qto(slab, "VendorQuantities", {"Holes Area": 0.0})
    wide = drawn(b, "IfcSlab", "the width of the plan", rectangle(0, 0, 4, 5), height=0.2)
    b.qto(wide, "Qto_SlabBaseQuantities", {"Width": 4 * b.k})
    b.done()
    rows, report = takeoff(save(b.m, "slabs.ifc"), "IfcSlab")
    assert {r["name"]: r["flags"] for r in rows} == {
        "right": "",
        "whole surface": "stored NetArea is the whole surface: front, back and edges",
        "half": "stored NetArea disagrees with the shape",
        "zero": "stored NetArea is zero or negative",
        "the width of the plan": "stored Width: not the thickness of the shape",
    }
    assert report["totals"]["stored NetArea"] == {"total": 73.6, "from": 4, "flagged": 3}
    assert report["totals"]["measured Area"] == {"total": 100.0, "from": 5}


def test_takeoff_accepts_both_ways_to_measure_slanted_ends():
    """The ends of this wall are mitred: 15 m2 outside, 14.4 m2 in the middle. Programs store either."""
    b = bench()
    for area in (15.0, 14.4, 12.0):
        wall = drawn(b, "IfcWall", str(area), [(0, 0), (5, 0), (4.8, 0.2), (0.2, 0.2)], layers=0.2)
        b.qto(wall, "Qto_WallBaseQuantities", {"NetSideArea": area})
    b.done()
    rows, _ = takeoff(save(b.m, "mitred.ifc"), "IfcWall")
    assert [r["flags"] for r in rows] == ["", "", "stored NetSideArea disagrees with the shape"]


def test_takeoff_measures_reinforcing_bars():
    """IfcOpenShell 0.8 turns one end of them inwards, so that adding up the triangles gives the wrong volume."""
    b = bench()
    ways = {"straight": [(0, 7, 1), (4, 7, 1)], "bent": [(2, 0, 0), (2, 3, 0), (2, 3, 1)]}
    for name, way in ways.items():
        line = b.m.create_entity("IfcPolyline", [
            b.m.create_entity("IfcCartesianPoint", [float(v * b.k) for v in point]) for point in way
        ])
        bar = b.m.create_entity("IfcSweptDiskSolid", line, 0.01 * b.k)
        b.shape(
            b.make("IfcReinforcingBar", name, b.storey, np.eye(4)),
            b.m.create_entity("IfcShapeRepresentation", b.body, "Body", "AdvancedSweptSolid", [bar]),
        )
    b.done()
    rows, report = takeoff(save(b.m, "bars.ifc"), "IfcReinforcingBar")
    assert [r["measured Volume"] for r in rows] == [pytest.approx(np.pi * 0.01**2 * 4, rel=0.01)] * 2
    assert report["notes"] == ["no stored quantities: every number here was measured from the shapes"]


@pytest.mark.parametrize("processors", [1, 4])
@pytest.mark.parametrize("kind, volume", [
    ("revolved", 0.3), ("swept along a line", np.pi / 4), ("curved", np.pi / 4), ("ellipse", np.pi / 8),
    ("cut by a plane", 0.5), ("two solids joined", 1.5), ("where two solids meet", 0.5),
])
def test_takeoff_measures_solids_that_the_faster_engine_cannot_draw(kind, volume, processors, monkeypatch):
    """On their own and next to a plain cube of 1 m3. The number must not depend on the computer either."""
    monkeypatch.setattr("multiprocessing.cpu_count", lambda: processors)
    b = bench()
    for cubes in ([], [rectangle(5, 0, 6, 1)]):
        make_odd(b, drawn(b, "IfcRailing", kind, *cubes, rectangle(0, 0, 1, 1), height=1.0), kind)
    b.done()
    rows, _ = takeoff(save(b.m, "odd.ifc"), "IfcRailing")
    assert [r["measured Volume"] for r in rows] == [pytest.approx(v, rel=0.005) for v in (volume, volume + 1)]


@pytest.mark.parametrize("whole", [False, True], ids=["own opening", "opening of the whole"])
@pytest.mark.parametrize("count", [1, 3])
def test_takeoff_measures_elements_with_an_opening_and_a_shape_from_their_type(whole, count):
    """The faster geometry engine gives nothing for such an element if it is the only one of its type."""
    b = bench()
    cut_cabinets(b, count, whole)
    b.done()
    _, report = takeoff(save(b.m, "cabinets.ifc"), "IfcFurniture")
    assert report["totals"]["measured Volume"] == {"total": pytest.approx(count - 0.5), "from": count}


def test_takeoff_counts_no_volume_for_open_shapes():
    """A tube without ends encloses nothing, and neither does terrain. A sum over triangles gives a number for both."""
    b = bench()
    drawn(b, "IfcBuildingElementProxy", "solid", rectangle(0, 0, 1, 1), height=1.0)
    terrain = [[(0, 0, 5), (9, 0, 6), (9, 9, 7)], [(0, 0, 5), (9, 9, 7), (0, 9, 8)]]
    for name, polygons in (("tube", box(1, 1, 1)[2:]), ("terrain", terrain)):
        shell = b.m.create_entity("IfcOpenShell", faces(b, polygons))
        surface = b.m.create_entity("IfcShellBasedSurfaceModel", [shell])
        b.shape(
            b.make("IfcBuildingElementProxy", name, b.storey, np.eye(4)),
            b.m.create_entity("IfcShapeRepresentation", b.body, "Body", "SurfaceModel", [surface]),
        )
    b.done()
    rows, report = takeoff(save(b.m, "open.ifc"), "IfcBuildingElementProxy")
    assert {r["name"]: r.get("measured Volume") for r in rows} == {"solid": 1.0, "tube": None, "terrain": None}
    assert report["notes"][-1] == "2 shapes are not closed or not complete, so no volume is counted for them"


def test_takeoff_counts_no_volume_when_the_engine_loses_a_part(monkeypatch):
    """IfcOpenShell 0.9.0 does this to 12 washbasins in a public file: while it cuts two small openings out of one
    part, it drops others that are nowhere near them. Here the last part is taken out of the shape by hand."""
    b = bench()
    drawn(b, "IfcFurniture", "whole", rectangle(0, 0, 1, 1), rectangle(2, 0, 3, 1), height=1.0)
    path, helper = save(b.m, "parts.ifc"), program("ifc", "takeoff")
    assert takeoff(path, "IfcFurniture")[0][0]["measured Volume"] == 2.0
    draw = helper.shapes

    def lose_the_last_part(*arguments):
        for shape in draw(*arguments):
            ids = np.array(shape.geometry.item_ids)
            faces = np.array(shape.geometry.faces).reshape(-1, 3)[ids != ids.max()]
            geometry = types.SimpleNamespace(verts=shape.geometry.verts, faces=faces.ravel(), item_ids=ids[ids != ids.max()])
            yield types.SimpleNamespace(id=shape.id, geometry=geometry)

    monkeypatch.setattr(helper, "shapes", lose_the_last_part)
    rows, report = takeoff(path, "IfcFurniture")
    assert "measured Volume" not in rows[0] and "1 shapes are not closed or not complete" in report["notes"][-1]


def test_takeoff_counts_elements_that_share_a_globalid():
    model, facts = build(bare=True)
    south, north = (model.by_guid(facts["guids"][name]) for name in ("south", "north"))
    before = takeoff(save(model, "ids.ifc"), "IfcWall")[1]
    north.GlobalId = south.GlobalId
    rows, report = takeoff(save(model, "twice.ifc"), "IfcWall")
    assert len(rows) == facts["walls"] and report["totals"] == before["totals"]
    assert report["notes"] == ["2 elements share their GlobalId with another one, which IFC forbids; all are counted"]


def test_takeoff_reads_sets_without_a_name_and_quantities_without_a_value():
    model, _ = build("IFC4")
    path = pathlib.Path(save(model, "odd-sets.ifc"))
    text = re.sub(r"(=IFCELEMENTQUANTITY\('[^']*',[^,]*,)'[^']*'", r"\1$", path.read_text(encoding="utf-8"))
    text = re.sub(r"(=IFCQUANTITYAREA\('NetSideArea',[^,]*,[^,]*,)[^,]*", r"\1$", text, count=1)
    path.write_text(text, encoding="utf-8")
    report = takeoff(str(path), "IfcWall")[1]
    assert report["totals"]["stored GrossSideArea"]["from"] == 5 and report["totals"]["stored NetSideArea"]["from"] == 4
    assert report["stored_in"] == {"a set without a name": 5}


def test_takeoff_says_that_it_leaves_out_openings():
    assert takeoff(house_file()[0], "IfcWall")[1]["notes"] == []
    for cls, counts in (("IfcOpeningElement", False), ("IfcElement", True)):
        report = takeoff(house_file()[0], cls)[1]
        assert bool(report["elements"]) is counts and "openings and other features are left out" in report["notes"][0]


def test_takeoff_writes_one_row_per_element():
    path, _ = house_file()
    out = TEMP / "rows.csv"
    done = subprocess.run(
        [sys.executable, str(SKILLS / "ifc/scripts/takeoff.py"), path, "IfcWall", "--by", "storey", "--out", str(out)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["elements"] == 9
    assert out.read_bytes().startswith(b"\xef\xbb\xbf"), "so that Excel reads umlauts"
    with open(out, encoding="utf-8-sig", newline="") as f:
        assert len(list(csv.DictReader(f))) == 9
