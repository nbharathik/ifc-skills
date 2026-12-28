"""compare.py and takeoff.py give the known answers, for every schema and unit, and report nothing else."""

import csv
import json
import subprocess
import sys

import numpy as np
import pytest
from common import SCHEMAS, SKILLS, TEMP, build, house_file, named, program, quiet, save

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
        facts["guids"]["south"]: "NetSideArea is larger than GrossSideArea",
        facts["guids"]["north"]: "stored NetVolume disagrees with the shape",
        facts["guids"]["inner"]: "stored GrossVolume is over 3 times the shape",
    }


def test_takeoff_does_not_count_parts_twice():
    import models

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
