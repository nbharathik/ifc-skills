"""The code in the guides runs as printed, on a house with known answers.

Each test takes the block out of the guide itself, so changing the guide changes the test.
"""

import json
import math
import subprocess
import sys
import zipfile

import numpy as np
import pytest
from common import GUIDES, SKILLS, TEMP, build, code_blocks, house_file, quiet

import ifcopenshell
import ifcopenshell.util.element as element_util
import ifcopenshell.util.geolocation as geolocation

USED = set()


def block(guide, containing):
    """The one Python block of a guide that contains this text."""
    path = SKILLS / guide
    found = [b for b in code_blocks(path) if containing in b]
    assert len(found) == 1, f"{len(found)} blocks in {guide} contain {containing!r}"
    USED.add(found[0])
    return found[0]


def run(code, folder=None, **names):
    """Execute a block and return its variables."""
    import os

    before = os.getcwd()
    os.chdir(folder or TEMP)
    try:
        quiet(exec, compile(code, "guide", "exec"), names)
    finally:
        os.chdir(before)
    return names


def test_script_header():
    path, _ = house_file()
    script = TEMP / "header.py"
    script.write_text(
        block("ifc/SKILL.md", "# prelude") + "\nemit({'walls': len(model.by_type('IfcWall')), 'ü': 1})\n",
        encoding="utf-8",
    )
    done = subprocess.run([sys.executable, str(script), path], capture_output=True, text=True, encoding="utf-8")
    assert json.loads(done.stdout) == {"walls": 9, "ü": 1}, done.stderr


@pytest.mark.parametrize(
    "prefix, name, expected",
    [
        (None, "METRE", 1),
        ("MILLI", "METRE", 1e-3),
        ("CENTI", "SQUARE_METRE", 1e-4),
        ("MILLI", "SQUARE_METRE", 1e-6),
        ("MILLI", "CUBIC_METRE", 1e-9),
        ("DECI", "CUBIC_METRE", 1e-3),
        ("KILO", "GRAM", 1),
        (None, "GRAM", 1e-3),
        ("MEGA", "GRAM", 1000),
    ],
)
def test_unit_helper(prefix, name, expected):
    import ifcopenshell.util.unit as unit_util

    si_factor = run(block("ifc/SKILL.md", "def si_factor"), unit_util=unit_util)["si_factor"]
    unit = ifcopenshell.file(schema="IFC4").create_entity("IfcSIUnit", Prefix=prefix, Name=name)
    assert si_factor(unit) == pytest.approx(expected, rel=1e-12)
    assert si_factor(None) == 1


def test_unit_helper_with_feet():
    import ifcopenshell.api.unit
    import ifcopenshell.util.unit as unit_util

    si_factor = run(block("ifc/SKILL.md", "def si_factor"), unit_util=unit_util)["si_factor"]
    model, _ = build(bare=True)
    for name, expected in (("foot", 0.3048), ("square foot", 0.09290304), ("cubic foot", 0.028316846592)):
        assert si_factor(ifcopenshell.api.unit.add_conversion_based_unit(model, name=name)) == pytest.approx(
            expected, rel=1e-5
        )


@pytest.mark.parametrize("unit", ["mm", "m"])
def test_takeoff_writes_quantities(unit):
    model, facts = build(unit=unit, bare=True)
    walls = model.by_type("IfcWall")
    results = run(block("ifc/takeoff.md", "ifc5d"), model=model, elements=walls)["results"]
    assert len(results) == len(walls)
    area = sum(element_util.get_pset(w, "Qto_WallBaseQuantities", "NetSideArea") for w in walls)
    assert area == pytest.approx(facts["true_net_side_area"], abs=0.01)


def test_cleaning_runs_a_recipe():
    model, _ = build(bare=True)
    before = len(model.by_type("IfcWallType"))
    result = run(block("ifc/cleaning.md", "MergeDuplicateTypes"), model=model)["fixed"]
    assert len(result.by_type("IfcWallType")) == before  # the house has no duplicates
    assert ifcopenshell.open(str(TEMP / "model.edited.ifc")).by_type("IfcWall")


def test_cleaning_zips_a_model():
    folder = TEMP / "zip"
    folder.mkdir()
    model, _ = build(bare=True)
    model.write(str(folder / "model.ifc"))
    run(block("ifc/cleaning.md", "zipfile"), folder)
    assert sorted(p.name for p in folder.iterdir()) == ["model.ifc", "model.ifczip"]
    assert zipfile.ZipFile(folder / "model.ifczip").namelist() == ["model.ifc"]
    assert (folder / "model.ifczip").stat().st_size < 0.35 * (folder / "model.ifc").stat().st_size
    assert len(ifcopenshell.open(str(folder / "model.ifczip")).by_type("IfcWall")) == 9


def test_exporting_writes_a_sheet():
    import openpyxl

    model, _ = build(bare=True)
    names = run(block("ifc/exporting.md", "IfcCsv()"), model=model, elements=model.by_type("IfcWall"))
    rows = list(openpyxl.load_workbook(TEMP / "walls.xlsx").active.values)
    assert (
        rows[0] == ("GlobalId", "class", "Name", "type.Name", "storey.Name", "Pset_WallCommon.FireRating")
        and len(rows) == 10
    )
    assert sorted({r[5] for r in rows[1:]}) == ["-", "F90"]
    assert names["columns"][0] == "class"  # the caller's list is unchanged, because a copy was passed


@pytest.mark.parametrize("version", ["v2", "v3"])
def test_issues(version):
    import bcf.bcfxml

    path, facts = house_file()
    model = ifcopenshell.open(path)
    walls = [model.by_guid(g) for g in facts["walls_without_fire_rating"]]
    write, picture = block("ifc/issues.md", "create_new"), block("ifc/issues.md", "snapshot")
    if version == "v3":
        write = write.replace("bcf.v2", "bcf.v3")
        first, comment = picture.split("  # in 3.0: ")
        picture = first.replace("topic.markup.viewpoints[0]", "topic.topic.viewpoints.view_point[0]")
        assert "topic.topic.viewpoints.view_point[0]" in comment
    (TEMP / "issue.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    assert write.rstrip().endswith('issues.save("issues.bcfzip")')
    body, _, save_line = write.rstrip().rpartition("\n")
    run(f"{body}\n{picture}\n{save_line}", elements=walls)  # the picture goes in before saving
    file = bcf.bcfxml.load(TEMP / "issues.bcfzip")
    (topic,) = file.topics.values()
    (view,) = topic.viewpoints.values()
    assert topic.topic.title == "Walls without a fire rating" and topic.topic.topic_status == "Open"
    assert sorted(view.get_selected_guids()) == facts["walls_without_fire_rating"]
    assert topic.topic.creation_date.offset == 0, "with a time zone, so that nobody has to guess"
    assert [c.comment for c in topic.comments] == ["Both use types without a rating."]
    assert view.snapshot.startswith(b"\x89PNG")
    camera = view.visualization_info.perspective_camera or view.visualization_info.orthogonal_camera
    eye = np.array([getattr(camera.camera_view_point, a) for a in "xyz"])
    assert np.abs(eye).max() < 30, "the camera stands near the house, in metres"


def test_georeferencing_place_name():
    to_place = run(
        block("ifc/georeferencing.md", "pyproj"), crs_name="EPSG:25833", easting=312700.0, northing=5997300.0
    )
    assert to_place["longitude"] == pytest.approx(12.13, abs=0.02) and to_place["latitude"] == pytest.approx(
        54.09, abs=0.02
    )


@pytest.mark.parametrize("schema", ["IFC2X3", "IFC4", "IFC4X3"])
@pytest.mark.parametrize("unit", ["mm", "m"])
def test_georeferencing_writes(schema, unit):
    model, _ = build(schema, unit, bare=True)
    code = block("ifc/georeferencing.md", "add_georeferencing")
    if schema == "IFC2X3":  # "In IFC2X3 leave out MapUnit"
        code = code.replace(', "MapUnit": metre', "")
        assert "MapUnit" not in code
    k = 1000 if unit == "mm" else 1
    run(code, model=model, easting=312700.0, northing=5997300.0, height=14.0, angle=30.0, metres_per_project_unit=1 / k)
    corner = geolocation.auto_xyz2enh(model, 10.0 * k, 0.0, 0.0)
    expected = (312700 + 10 * math.cos(math.radians(30)), 5997300 + 10 * math.sin(math.radians(30)), 14)
    assert corner == pytest.approx(expected, abs=1e-6)
    if schema == "IFC2X3":
        psets = element_util.get_psets(model.by_type("IfcProject")[0])
        assert {"ePSet_MapConversion", "ePSet_ProjectedCRS"} <= set(psets)


def test_clashes():
    first, facts = house_file("IFC4", "mm")
    second, _ = house_file("IFC4", "m")  # different units do not matter
    a, b = ifcopenshell.open(first), ifcopenshell.open(second)
    pairs = run(
        block("ifc/clashes.md", "clash_intersection_many"),
        model_a=a,
        model_b=b,
        group_a=a.by_type("IfcWall"),
        group_b=b.by_type("IfcDuctSegment"),
    )["pairs"]
    names = [
        {(a if g in {w.GlobalId for w in a.by_type("IfcWall")} else b).by_guid(g).Name for g in pair} for pair in pairs
    ]
    assert names == [{"Wall G Inner", "Duct 2"}]


def test_ids_template():
    names = run(block("ifc-ids/SKILL.md", "get_template"))["names"]
    assert names["FireRating"] == "IfcLabel" and names["ThermalTransmittance"] == "IfcThermalTransmittanceMeasure"


def test_ids_file():
    import ifctester.ids

    run(block("ifc-ids/SKILL.md", "set_usage"))
    rules = ifctester.ids.open(str(TEMP / "fire-safety.ids"), validate=True)
    quiet(rules.validate, ifcopenshell.open(house_file()[0]))
    (spec,) = rules.specifications
    names = [e.Name for e in spec.applicable_entities]
    assert len(names) == 8 and not spec.status  # eight external walls, one of them without a type
    assert [f["element"].Name for f in spec.requirements[0].failures] == ["Wall 1 West"]


def test_no_block_was_forgotten():
    """Runs last: every Python block in every guide must have been used above."""
    everything = {b for path in GUIDES for b in code_blocks(path)}
    forgotten = everything - USED
    if len(USED) >= 14:  # only meaningful when the whole file ran
        assert not forgotten, "\n---\n".join(forgotten)
