"""compare.py and takeoff.py give the known answers, for every schema and unit, and report nothing else."""

import argparse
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
    LEFTOVER, SCHEMAS, SKILLS, TEMP, add_ring, bench, box, build, command, cut_cabinets, drawn, faces, house_file,
    make_odd, named, old_services, prism, program, quiet, rectangle, save,
)

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.api.aggregate
import ifcopenshell.api.feature
import ifcopenshell.api.geometry
import ifcopenshell.api.georeference
import ifcopenshell.api.material
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.system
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


def door_opening(model, guids):
    return model.by_guid(guids["south"]).HasOpenings[0].RelatedOpeningElement


def taller_door_opening(model, guids):
    opening = door_opening(model, guids)
    next(i for i in model.traverse(opening.Representation) if i.is_a("IfcExtrudedAreaSolid")).Depth += 300


def rename(model, name, ifc_class):
    named(model, name, ifc_class).Name += " (new)"


def thicker_layer(model, guids):
    model.by_type("IfcMaterialLayerSet")[0].MaterialLayers[0].LayerThickness += 5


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
    "a taller opening": (taller_door_opening, 0, 0, 1, 0, {"shape": 1, "opening": 1}),
    "an opening elsewhere": (lambda m, g: move(m, door_opening(m, g), 300), 0, 0, 1, 0, {"opening": 1}),
    "a storey without its elements": (
        lambda m, g: move(m, named(m, "First Floor", "IfcBuildingStorey"), 300), 0, 0, 1, 0, {"position": 1}
    ),
    "a new name for a type": (lambda m, g: rename(m, "EXT-300", "IfcWallType"), 0, 0, 0, 1, {"attribute.Name": 1}),
    "a new name for a storey": (
        lambda m, g: rename(m, "Ground Floor", "IfcBuildingStorey"), 0, 0, 1, 0, {"attribute.Name": 1}
    ),
    "a layer of a type": (thicker_layer, 0, 0, 0, 1, {"material": 1}),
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
    "a deleted door": (lambda m, g: api.root.remove_product(m, product=m.by_guid(g["front_door"])), 0, 1, 0, 0, {}),
    "a deleted wall": (
        lambda m, g: api.root.remove_product(m, product=m.by_guid(g["south"])), 0, 1, 1, 0, {"in opening of": 1}
    ),
    "a new element": (lambda m, g: api.root.create_entity(m, ifc_class="IfcFurniture", name="Chair"), 1, 0, 0, 0, {}),
}
WARNINGS = {
    "an opening elsewhere": "1 doors or windows are not where they were in their opening",
    "a deleted door": "1 deleted doors or windows have left their opening in the wall",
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
    assert report["most_changed"] == what
    assert [WARNINGS.get(name, "none") in w for w in report["warnings"]] == [True] * (name in WARNINGS)
    json.dumps(report)  # nothing in it that JSON cannot hold


def test_compare_says_that_only_the_wall_was_moved():
    path, facts = house_file()
    model = ifcopenshell.open(path)
    wall = model.by_guid(facts["guids"]["south"])
    move(model, wall, 200)
    alone = compare(path, save(model, "wall-alone.ifc"))
    assert [(i["name"], i["changes"][0]["what"]) for i in alone["changed_items"]] == [("Wall G South", "position")]
    assert ["1 doors or windows are not where they were" in w for w in alone["warnings"]] == [True]
    move(model, model.by_guid(facts["guids"]["front_door"]), 200)
    both = compare(path, save(model, "wall-and-door.ifc"))
    assert both["changed"] == 2 and not both["warnings"]
    assert both["changed_by_class"] == {"IfcDoor": {"position": 1}, "IfcWall": {"position": 1}}


def test_compare_sees_small_numbers_and_what_is_stored_twice():
    """A cable of 2.5 instead of 1.5 mm2 is a change of 0.000001 m2, and public Revit files have walls with the same
    quantity twice."""
    b = bench()
    cable, chair = (drawn(b, "IfcFurniture", name, rectangle(0, 0, 1, 1)) for name in ("Cable", "Chair"))
    b.pset(cable, "Cable", {"CrossSection": b.m.create_entity("IfcAreaMeasure", 1.5e-6)})
    for rating in ("F30", "F90"):
        b.pset(chair, f"Fire {rating}", {"FireRating": rating})
    first, second = (pset for pset in b.m.by_type("IfcPropertySet") if pset.Name.startswith("Fire"))
    first.Name = second.Name = "Fire"
    b.done()
    old = save(b.m, "small.ifc")
    first.HasProperties[0].NominalValue.wrappedValue = "F60"
    named(b.m, "CrossSection", "IfcProperty").NominalValue.wrappedValue = 2.5e-6
    assert [i["changes"] for i in compare(old, save(b.m, "small-new.ifc"))["changed_items"]] == [
        [{"what": "property.Cable.CrossSection", "old": 1.5e-6, "new": 2.5e-6}],
        [{"what": "property.Fire.FireRating", "old": ["F30", "F90"], "new": ["F60", "F90"]}],
    ]


def test_compare_sees_a_move_to_another_storey_of_the_same_name():
    """As in a file with two buildings."""
    b = bench()
    other = b.make("IfcBuildingStorey", "Ground", at=models.matrix(50))
    chair = drawn(b, "IfcFurniture", "Chair", rectangle(0, 0, 1, 1))
    b.done()
    old = save(b.m, "two-grounds.ifc")
    api.spatial.assign_container(b.m, products=[chair], relating_structure=other)
    (item,) = compare(old, save(b.m, "other-ground.ifc"))["changed_items"]
    assert item["changes"] == [
        {"what": "storey", "old": f"Ground ({b.storey.GlobalId})", "new": f"Ground ({other.GlobalId})"}]


def test_compare_without_shapes_sees_what_was_turned():
    path, facts = house_file()
    model = ifcopenshell.open(path)
    turned = placement_util.get_local_placement(model.by_guid(facts["guids"]["column"]).ObjectPlacement)
    turned = turned @ models.matrix(degrees=90)
    api.geometry.edit_object_placement(model, model.by_guid(facts["guids"]["column"]), matrix=turned, is_si=False)
    report = compare(path, save(model, "turned.ifc"), geometry=False)
    assert (report["changed"], report["changes_by_kind"]) == (1, {"orientation": 1})


@pytest.mark.parametrize("schema, unit", [("IFC2X3", "m"), ("IFC4", "mm"), ("IFC4X3", "mm")])
def test_compare_tells_a_turn_from_a_move_and_from_another_shape(schema, unit):
    """A square column that is turned weighs the same in every direction, and only the space it takes up differs. The
    openings of a wall turn with it. A groove is drawn as part of its wall, so nothing else says that it moved."""
    b = bench(schema, unit)
    sizes = {"turned": (0.15, 0.15), "turned and moved": (0.15, 0.15), "slim": (0.02, 0.03)}
    column, both, batten = (drawn(b, "IfcColumn", name, rectangle(-x, -y, x, y), at=models.matrix(at))
                            for at, (name, (x, y)) in enumerate(sizes.items()))
    beam = drawn(b, "IfcBeam", "2 mm longer", rectangle(0, 0, 0.1, 0.2), height=20.0, at=models.matrix(3))
    groove = lambda x: [(0, 0), (5, 0), (5, 0.3), (x + 1, 0.3), (x + 1, 0.2), (x, 0.2), (x, 0.3), (0, 0.3)]
    grooved = drawn(b, "IfcWall", "groove elsewhere", groove(1), at=models.matrix(0, 5))
    walls = [drawn(b, "IfcWall", name, rectangle(0, 0, 5, 0.3), at=models.matrix(0, y))
             for name, y in (("wall with a door", 10), ("windows apart", 15))]
    door, *windows = (b.opening(wall, models.matrix(x, y, 0.5), 0.8, 0.5, 2.0)
                      for wall, x, y in zip(walls[:1] + walls[1:] * 2, (1, 1, 3.2), (9.9, 14.9, 14.9)))
    b.done()
    old = save(b.m, "straight.ifc")
    for element, at in ((column, models.matrix(0, 0, 0, 45)), (both, models.matrix(1, 1, 0, 45)),
                        (batten, models.matrix(2, 0, 0, 90)), (walls[0], models.matrix(0, 10, 0, 20)),
                        (door, models.matrix(0, 10, 0, 20) @ models.matrix(1, -0.1, 0.5)),
                        (windows[0], models.matrix(0.5, 14.9, 0.5)), (windows[1], models.matrix(3.7, 14.9, 0.5))):
        api.geometry.edit_object_placement(b.m, product=element, matrix=at)
    b.m.by_id(beam.id()).Representation.Representations[0].Items[0].Depth += 0.002 * b.k
    points = grooved.Representation.Representations[0].Items[0].SweptArea.OuterCurve.Points
    for point, corner in zip(points, groove(2)):
        point.Coordinates = [float(v * b.k) for v in corner]
    report = compare(old, save(b.m, "turned.ifc"))
    assert {i["name"]: [c["what"] for c in i["changes"]] for i in report["changed_items"]} == {
        "turned": ["orientation"], "turned and moved": ["position", "orientation"], "slim": ["orientation"],
        "2 mm longer": ["shape"], "groove elsewhere": ["shape"], "wall with a door": ["position", "orientation"],
        "windows apart": ["opening"]}


def test_compare_matches_elements_that_are_there_twice():
    """In the same place, with the same name and with new GlobalIds."""
    b = bench()
    for _ in range(2):
        drawn(b, "IfcFurniture", "Chair", rectangle(0, 0, 1, 1))
    b.done()
    old = save(b.m, "chairs.ifc")
    for chair in b.m.by_type("IfcFurniture"):
        chair.GlobalId = ifcopenshell.guid.new()
    report = compare(old, save(b.m, "chairs-new.ifc"))
    assert report["matched_by"]["place"] == 2 and not report["added"] + report["deleted"] + report["changed"]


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


@pytest.mark.parametrize("shift", [25.0, 12.345, 0.005])  # rounded to 1 cm, the last two would be up or down
def test_a_shifted_model_is_one_warning(shift):
    path, _ = house_file(bare=True)
    model = ifcopenshell.open(path)
    site = model.by_type("IfcSite")[0]
    api.geometry.edit_object_placement(
        model,
        product=site,
        matrix=np.array([[1, 0, 0, shift], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]),
        should_transform_children=True,
    )
    shifted = f"The whole model was shifted by [{shift}, 0.0, 0.0] m; this is one change, not many."
    assert compare(path, save(model, "shifted.ifc"))["warnings"] == [shifted]
    move(model, named(model, "Column C1"), 2000)  # an element that moved on its own must not drown in this
    assert compare(path, save(model, "shifted-and-more.ifc"))["warnings"] == [
        shifted, f"1 elements did not move with the whole model: {named(model, 'Column C1').GlobalId}"]


def test_moved_rooms_are_no_shifted_model():
    b = bench()
    b.wall("Wall", b.storey, models.matrix(), 4, 0.3)
    rooms = [b.box(b.make("IfcSpace", f"Room {i}", at=models.matrix(5 * i, 1, 0)), 4, 4, 2.5) for i in range(3)]
    api.aggregate.assign_object(b.m, products=rooms, relating_object=b.storey)
    path = save(b.m, "rooms.ifc")
    for i, room in enumerate(rooms):
        api.geometry.edit_object_placement(b.m, product=room, matrix=models.matrix(5 * i, 3, 0))
    b.done()
    report = compare(path, save(b.m, "moved-rooms.ifc"))
    assert report["changed_by_class"] == {"IfcSpace": {"position": 3}} and not report["warnings"]


def test_compare_on_the_command_line():
    """What it prints is short. The file has everything."""
    path, facts = house_file()
    model, out = ifcopenshell.open(path), TEMP / "changes.json"
    set_property(model, model.by_guid(facts["guids"]["column"]), "Notes", {f"Note {n}": "new" for n in range(9)})
    for wall in model.by_type("IfcWall"):
        move(model, wall, 5)
    done = command(SKILLS / "ifc/scripts/compare.py", path, save(model, "many.ifc"), "--out", out, "--limit", 20)
    printed, written = json.loads(done.stdout), json.loads(out.read_text(encoding="utf-8"))
    assert [i["class"] for i in printed["changed_items"]] == ["IfcWall"] * 9 + ["IfcColumn"], "what moved comes first"
    assert len(printed["changed_items"][-1].pop("changes")) == 5 and len(written["changed_items"][-1]["changes"]) == 9
    assert printed["changed_items"][-1]["changes_not_shown"] == 4 and written["unchanged"] > 20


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
    assert "different units for ['PLANEANGLEUNIT']" in report["warnings"][0]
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


@pytest.mark.parametrize("change, expected", [
    ("moved 10 cm", ["opening"]), ("deeper than the slab", None), ("drawn as a hole", None),
    ("closed", ["shape", "opening"]),
])
def test_compare_looks_at_every_opening_of_a_large_slab(change, expected):
    """A shaft of 1 m2 is 1/5000 of this slab: its move shifts the centre of the whole by a hundredth of a millimetre.
    Some exporters write other openings, or none, for the same hole. That is no change."""
    b = bench()
    slab = drawn(b, "IfcSlab", "Slab", rectangle(0, 0, 100, 50), height=0.3)
    opening = b.opening(slab, models.matrix(10, 10, -0.1), 1, 1, 0.5)
    b.done()
    old = save(b.m, "shaft.ifc")
    if change == "moved 10 cm":
        move(b.m, opening, 100)
    elif change == "deeper than the slab":
        next(i for i in b.m.traverse(opening.Representation) if i.is_a("IfcExtrudedAreaSolid")).Depth += 200
    else:
        api.feature.remove_feature(b.m, feature=opening)
        if change == "drawn as a hole":
            profile = slab.Representation.Representations[0].Items[0].SweptArea
            corners = [b.m.create_entity("IfcCartesianPoint", (x * b.k, y * b.k)) for x, y in rectangle(10, 10, 11, 11)]
            hole = b.m.create_entity("IfcPolyline", [*corners, corners[0]])
            slab.Representation.Representations[0].Items[0].SweptArea = b.m.create_entity(
                "IfcArbitraryProfileDefWithVoids", "AREA", None, profile.OuterCurve, [hole])
    items = compare(old, save(b.m, "shaft-new.ifc"))["changed_items"]
    assert [[c["what"] for c in i["changes"]] for i in items] == ([expected] if expected else [])
    if expected:
        gone, fresh = items[0]["changes"][-1]["old"], items[0]["changes"][-1]["new"]
        assert [o["centre_m"][0] for o in (*gone, *fresh)] == ([10.5, 10.6] if change == "moved 10 cm" else [10.5])


def test_compare_says_what_is_different_if_another_type_has_the_same_name():
    """Exporters give the left and the right door of a family one name, and so do types that differ in fire rating."""
    model, _ = build("IFC4")
    second = api.root.create_entity(model, ifc_class="IfcWallType", name="EXT-300", predefined_type="SOLIDWALL")
    set_property(model, second, "Pset_WallCommon", {"FireRating": "F30"})
    old = save(model, "same-name.ifc")
    wall = named(model, "Wall G West")
    api.type.assign_type(model, related_objects=[wall], relating_type=second, should_map_representations=False)
    changed = {c["what"]: (c["old"], c["new"]) for i in compare(old, save(model, "same-name-new.ifc"))["changed_items"]
               for c in i["changes"]}
    assert "type" not in changed and changed["type.property.Pset_WallCommon.FireRating"] == ("F90", "F30")


@pytest.mark.parametrize("schema", SCHEMAS)
def test_compare_warns_when_the_building_stands_elsewhere_on_the_map(schema):
    b = bench(schema)
    b.done()

    def write(key, value, part="coordinate_operation"):
        api.georeference.edit_georeferencing(b.m, **{part: {key: value}})

    api.georeference.add_georeferencing(b.m)
    for key, value in (("Eastings", 312700.0), ("Northings", 5997300.0), ("XAxisAbscissa", 0.8), ("Scale", 0.001)):
        write(key, value)
    paths = [save(b.m, "map-0.ifc")]
    for change in (("OrthogonalHeight", 15.0), ("XAxisOrdinate", 0.6), ("Name", "EPSG:25832", "projected_crs")):
        write(*change)
        paths.append(save(b.m, f"map-{len(paths)}.ifc"))
    for old, new in zip(paths, paths[1:]):
        report = compare(old, new)
        assert "georeferencing of the two files differs" in report["warnings"][0]
    assert report["new"]["map"] == {
        "system": "EPSG:25832", "origin": [312700.0, 5997300.0, 15.0], "x_axis_degrees": 36.869898,
        "map_units_per_metre": 1.0,
    }
    assert not compare(paths[0], paths[0])["warnings"]


def test_georeferencing_in_millimetre_and_metre_files_is_the_same():
    assert not any("georeferencing" in w for w in compare(house_file()[0], house_file(unit="m")[0])["warnings"])


def test_compare_says_when_other_units_differ():
    """2000 W and 2000 kW are the same number. Only four kinds of values are converted."""
    b = bench()
    boiler = drawn(b, "IfcBoiler", "Boiler", rectangle(0, 0, 1, 1))
    watt, kilowatt = (api.unit.add_si_unit(b.m, unit_type="POWERUNIT", prefix=p) for p in (None, "KILO"))
    load = b.m.create_entity("IfcPropertySingleValue", "Load", None, b.m.create_entity("IfcPowerMeasure", 2000.0), watt)
    api.pset.add_pset(b.m, product=boiler, name="Own").HasProperties = [load]
    b.done()
    paths = []
    for project, own in ((watt, None), (watt, watt), (kilowatt, None), (watt, kilowatt)):
        api.unit.assign_unit(b.m, units=[project])
        load.Unit = own
        paths.append(save(b.m, f"power-{len(paths)}.ifc"))
    same, other, own = (compare(paths[0], path) for path in paths[1:])
    assert (same["changed"], same["warnings"], other["changed"]) == (0, [], 0)
    assert "different units for ['POWERUNIT']" in other["warnings"][0]
    assert own["changed_items"][0]["changes"] == [
        {"what": "property.Own.Load", "old": 2000.0, "new": [2000.0, "KILO WATT POWERUNIT"]}
    ]


def test_a_saved_file_has_no_other_units():
    """IfcOpenShell 0.8.4 writes 15 digits of every number, and Revit files have 16 for a degree."""
    b = bench()
    api.unit.assign_unit(b.m, units=[api.unit.add_conversion_based_unit(b.m, name="degree")])
    b.done()
    paths = []
    for degree in (0.01745329251994328, 0.0174532925199433, 0.02):
        b.m.by_type("IfcMeasureWithUnit")[-1].ValueComponent.wrappedValue = degree
        paths.append(save(b.m, f"degree-{len(paths)}.ifc"))
    again, other = (compare(paths[0], path)["warnings"] for path in paths[1:])
    assert not again and "different units for ['PLANEANGLEUNIT']" in other[0]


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
    assert [i["name"] for i in report["deleted_items"]][:1] == ["Wall G North"]
    assert report["changes_by_kind"] == {"in opening of": 2}, "its two windows"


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
    total = lambda cls, what="Volume": takeoff(path, cls)[1]["totals"][f"measured {what}"]["total"]
    assert total("IfcColumn") == pytest.approx(facts["column_volume"], abs=1e-3)
    assert total("IfcSlab") == pytest.approx(3 * facts["slab_volume_each"], abs=1e-3)
    assert total("IfcDuctSegment") == pytest.approx(np.pi * 0.1**2 * 6.0, abs=1e-3), "round shapes are not too small"
    assert (total("IfcColumn", "Length"), total("IfcDuctSegment", "Length")) == (models.HEIGHT, 6.0)


@pytest.mark.parametrize("schema, unit", [("IFC2X3", "mm"), ("IFC4", "m"), ("IFC4X3", "mm")])
def test_takeoff_measures_the_length_of_straight_pieces(schema, unit):
    """A duct that is wider than long is drawn as a box like any other. Its two connections tell the length. So does a
    profile with a name, unless the piece is long and slender: a public file has beams that are drawn on their side."""
    b = bench(schema, unit)
    steel = [(0, 0), (0.2, 0), (0.2, 0.02), (0.11, 0.02), (0.11, 0.28), (0.2, 0.28),
             (0.2, 0.3), (0, 0.3), (0, 0.28), (0.09, 0.28), (0.09, 0.02), (0, 0.02)]
    askew = models.matrix(3, 4, 5, 30) @ np.array([[1.0, 0, 0, 0], [0, 0.6, -0.8, 0], [0, 0.8, 0.6, 0], [0, 0, 0, 1]])
    drawn(b, "IfcBeam", "steel 6.0", steel, height=6.0, at=askew)
    drawn(b, "IfcMember", "square 0.5", rectangle(0, 0, 0.1, 0.1), height=0.5)
    drawn(b, "IfcMember", "bent", CORNER, height=0.2)
    for name, x, y, depth in (("plate 3.0", 0.8, 0.2, 3.0), ("short piece of it", 0.8, 0.2, 0.3),
                              ("on its side 5.35", 0.5, 5.35, 0.25)):
        column = drawn(b, "IfcColumn", name, rectangle(0, 0, x, y), height=depth)
        solid = column.Representation.Representations[0].Items[0]
        middle = b.m.create_entity("IfcAxis2Placement2D", b.m.create_entity("IfcCartesianPoint", (0.0, 0.0)))
        solid.SweptArea = b.m.create_entity("IfcRectangleProfileDef", "AREA", None, middle, x * b.k, y * b.k)
    pipe = "IfcFlowSegment" if schema == "IFC2X3" else "IfcDuctSegment"
    for name, connections in (("wide 0.4", ((0, 0.25, 0.2), (0.4, 0.25, 0.2))), ("wide, too short to tell", ())):
        duct = drawn(b, pipe, name, rectangle(0, 0, 0.4, 0.5), height=0.3)
        for place in connections:
            port = api.system.add_port(b.m, element=duct)
            api.geometry.edit_object_placement(b.m, product=port, matrix=models.matrix(*place))
    b.done()
    path = save(b.m, "long.ifc")
    for cls, notes in (("IfcBeam", 0), ("IfcMember", 1), ("IfcColumn", 1), ("IfcFlowSegment", 1)):
        rows, report = takeoff(path, cls)
        assert {r["name"]: r.get("measured Length") for r in rows} == {
            r["name"]: float(r["name"].split()[-1]) if r["name"][-1].isdigit() else None for r in rows}
        assert sum(note.startswith("no length for 1 elements") for note in report["notes"]) == notes


def test_takeoff_finds_pipes_in_ifc2x3_by_the_class_of_their_type():
    path = old_services()
    rows, report = takeoff(path, "IfcPipeSegment")
    assert [(r["name"], r["measured Length"]) for r in rows] == [("pipe segment", 2.0)]
    assert "IFC2X3 has no class IfcPipeSegment, so these are the elements with an IfcPipeSegmentType" in report["notes"]
    rows, report = takeoff(path, "IfcFlowSegment")
    assert len(rows) == 4 and not [note for note in report["notes"] if "has no class" in note]
    with pytest.raises(SystemExit, match="IFC2X3 has no class IfcDuctSilencer, and no element has an IfcDuctSil"):
        takeoff(path, "IfcDuctSilencer")


@pytest.mark.parametrize("schema, unit", [("IFC2X3", "m"), ("IFC4", "mm"), ("IFC4X3", "mm")])
def test_takeoff_measures_the_opening_of_doors_and_windows(schema, unit):
    """The frame can cover the wall around it. In public Revit files the stored Area can be twice the opening."""
    b = bench(schema, unit)
    wall = drawn(b, "IfcWall", "Wall", rectangle(0, 0, 9, 0.3), at=models.matrix(2, 2, 0, 40))
    roof = drawn(b, "IfcSlab", "Roof", rectangle(0, 0, 9, 9), height=0.3, at=models.matrix(0, 0, 6))
    at = lambda *place: models.matrix(2, 2, 0, 40) @ models.matrix(*place)
    door = b.box(b.make("IfcDoor", "door", b.storey, at(0.9, 0.3)), 1.2, 0.05, 2.2)
    b.opening(wall, at(1, -0.1), 1.0, 0.5, 2.1, door)
    light = b.box(b.make("IfcWindow", "skylight", b.storey, models.matrix(3, 3, 6.3)), 1.0, 1.5, 0.1)
    b.opening(roof, models.matrix(3, 3, 5.9), 1.0, 1.5, 0.5, light)
    shared = b.box(b.make("IfcWindow", "one of two in an opening", b.storey, at(4, 0.1, 1)), 1.0, 0.05, 1.2)
    b.opening(wall, at(4, -0.1, 1), 2.0, 0.5, 1.2, shared)
    b.box(b.make("IfcWindow", "without an opening", b.storey, at(4, 3)), 1.0, 0.05, 1.4)
    for name, sizes in (("as deep as wide", (0.5, 0.4)), ("as deep as wide, no sizes", (None, None))):
        deep = b.box(b.make("IfcWindow", name, b.storey, at(6, 3)), 0.5, 0.6, 0.4)
        deep.OverallWidth, deep.OverallHeight = (size and size * b.k for size in sizes)
    for element, area in ((door, 3.3), (light, 1.5)):
        width, height = (1.0, 2.1) if element == door else (1.0, 1.5)
        b.qto(element, "Qto_DoorBaseQuantities", {"Width": width * b.k, "Height": height * b.k, "Area": area})
    b.done()
    path = save(b.m, "doors.ifc")
    (row,), report = takeoff(path, "IfcDoor")
    assert row["measured Area"] == 2.1 and row["flags"] == "stored Area is larger than Width times Height"
    rows, report = takeoff(path, "IfcWindow")
    assert {r["name"]: r.get("measured Area") for r in rows} == {
        "skylight": 1.5, "one of two in an opening": 1.2, "without an opening": 1.4, "as deep as wide": 0.2,
        "as deep as wide, no sizes": None}
    assert report["measured_area_method"] == {
        "opening of the door or window": 1, "width times height of the shape, frame included": 2,
        "OverallWidth times OverallHeight, because the shape is about as deep as wide": 1}
    assert not report["flags"] and report["notes"][-1].startswith("no area for 1 elements")


def test_takeoff_groups():
    path, _ = house_file()
    count = lambda by, cls="IfcWall": {g[by]: g["count"] for g in takeoff(path, cls, by)[1]["groups"]}
    assert count("type") == {"EXT-300": 7, "INT-100": 1, "no type": 1}
    assert count("storey") == {"Ground Floor": 5, "First Floor": 4}
    assert count("material") == {"Plaster + Concrete C30/37 + Mineral wool": 7, "Gypsum block": 1, "no material": 1}
    assert count("Pset_WallCommon.FireRating") == {"F90": 7, "no value": 2}
    assert count("name", "IfcSpace") == {"G.01 Büro Müller": 1, "G.02 Living": 1}
    with pytest.raises(argparse.ArgumentTypeError, match="Pset_WallCommon.FireRating"):
        program("ifc", "takeoff").grouping("colour")


def test_takeoff_shows_the_largest_groups_first():
    """With 20 groups shown, many small elements would otherwise hide one that holds most of the concrete."""
    b = bench()
    for name in ("small", "small", "large"):
        drawn(b, "IfcFooting", name, rectangle(0, 0, 9 if name == "large" else 1, 1))
    b.done()
    groups = takeoff(save(b.m, "footings.ifc"), "IfcFooting", "name")[1]["groups"]
    assert [(g["name"], g["count"]) for g in groups] == [("large", 1), ("small", 2)]


@pytest.mark.parametrize("schema, unit", [("IFC2X3", "mm"), ("IFC4", "mm"), ("IFC4", "m"), ("IFC4X3", "mm")])
def test_takeoff_measures_the_floor_of_rooms(schema, unit):
    """One room lies askew, one has a sloping ceiling, and the faces of one point inwards, as in public Revit files:
    for that one, IfcOpenShell's own function for the footprint gives 0. A stored area in mm2 is flagged."""
    b = bench(schema, unit)
    attic, inwards = prism([(0, 0), (4, 0), (4, 1), (0, 3)], 5), [side[::-1] for side in box(4, 5, 3)]
    for name, degrees, polygons in (("Askew", 30, box(4, 5, 3)), ("Attic", 0, attic), ("Inwards", 0, inwards)):
        room = b.make("IfcSpace", name, at=models.matrix(7, 7, 0, degrees))
        api.aggregate.assign_object(b.m, products=[room], relating_object=b.storey)
        body = b.m.create_entity("IfcFacetedBrep", b.m.create_entity("IfcClosedShell", faces(b, polygons)))
        b.shape(room, b.m.create_entity("IfcShapeRepresentation", b.body, "Body", "Brep", [body]))
        b.qto(room, "Qto_SpaceBaseQuantities", {"NetFloorArea": 20e6 if name == "Attic" else 19.0})
    b.done()
    rows, report = takeoff(save(b.m, "rooms.ifc"), "IfcSpace")
    assert [(r["measured Area"], r["measured Volume"]) for r in rows] == [
        (pytest.approx(20), pytest.approx(volume)) for volume in (60, 40, 60)]
    assert report["flags"] == {
        "stored NetFloorArea disagrees with the shape": {"count": 1, "sample": [rows[1]["GlobalId"]]}}


def test_takeoff_measures_a_roof_by_its_parts():
    """Many programs give the roof itself no shape. Its slabs hold it, and they are not of the class IfcRoof."""
    b = bench()
    roof, frame = (b.make(cls, cls, b.storey, models.matrix()) for cls in ("IfcRoof", "IfcElementAssembly"))
    slabs = [drawn(b, "IfcSlab", "Slope", rectangle(0, 0, 4, 5), height=0.2) for _ in range(2)]
    post = drawn(b, "IfcMember", "Post", rectangle(0, 0, 0.1, 0.1))
    for whole, parts in ((roof, [*slabs, frame]), (frame, [post])):
        api.aggregate.assign_object(b.m, products=parts, relating_object=whole)
    b.done()
    path = save(b.m, "roof.ifc")
    rows, report = takeoff(path, "IfcRoof")
    assert report["totals"]["measured Area"] == {"total": 40.0, "from": 2}
    assert sorted(r["class"] for r in rows) == ["IfcMember", "IfcSlab", "IfcSlab"]
    assert report["notes"][0] == (
        "2 assemblies without a shape are left out because their parts are counted: 2 IfcSlab, 1 IfcMember")
    assert takeoff(path, "IfcElement")[1]["totals"] == report["totals"], "nothing is counted twice"


def test_takeoff_takes_from_the_whole_what_its_parts_do_not_say():
    """The type and the fire rating stand at the wall. It has an axis, and its layers have the shapes."""
    b = bench()
    whole = b.make("IfcWall", "Wall", b.storey, models.matrix())
    axis = b.m.create_entity("IfcPolyline", [b.m.create_entity("IfcCartesianPoint", (x, 0.0)) for x in (0.0, 5000.0)])
    b.shape(whole, b.m.create_entity("IfcShapeRepresentation", b.body, "Axis", "Curve2D", [axis]))
    api.type.assign_type(b.m, related_objects=[whole], relating_type=b.make("IfcWallType", "W1"))
    layers = [drawn(b, "IfcBuildingElementPart", f"Layer {n}", rectangle(0, n / 10, 5, n / 10 + 0.1)) for n in (0, 1)]
    api.aggregate.assign_object(b.m, products=layers, relating_object=whole)
    for element, name in ((whole, "FireRating"), (layers[0], "Finish"), (b.storey, "Finish")):
        b.pset(element, "Data", {name: element.Name})
    b.done()
    path = save(b.m, "layers.ifc")
    groups = lambda by: {g[by]: g["count"] for g in takeoff(path, "IfcWall", by)[1]["groups"]}
    assert groups("type") == {"W1": 2} and groups("Data.FireRating") == {"Wall": 2}
    assert groups("Data.Finish") == {"Layer 0": 1, "no value": 1}, "nobody asked for the storey"
    report = takeoff(path, "IfcWall")[1]
    assert report["totals"]["measured Volume"] == {"total": 3.0, "from": 2}
    assert report["notes"][-1].startswith("no area for 2 elements"), "a layer has no main face"


def test_takeoff_puts_rooms_and_their_furniture_on_a_storey():
    """Furniture stands in a room, and the room is part of a storey. Counting by room would hide it."""
    b = bench()
    room = b.box(b.make("IfcSpace", "Kitchen", at=models.matrix()), 4, 3, 2.7)
    api.aggregate.assign_object(b.m, products=[room], relating_object=b.storey)
    chair = drawn(b, "IfcFurniture", "Chair", rectangle(0, 0, 1, 1))
    api.spatial.assign_container(b.m, products=[chair], relating_structure=room)
    b.done()
    assert element_util.get_container(chair).is_a("IfcSpace"), "why the skill passes ifc_class"
    path = save(b.m, "chair.ifc")
    for cls in ("IfcFurniture", "IfcSpace"):
        assert [(g["storey"], g["count"]) for g in takeoff(path, cls, "storey")[1]["groups"]] == [("Ground", 1)]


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
    wrong = {
        "Wall G South": {"NetSideArea": 99.0}, "Wall G North": {"NetVolume": 0.5},
        "Wall G Inner": {"GrossVolume": 500.0},
        "Wall G West": {"GrossVolume": 0.5}, "Wall G East": {"GrossSurfaceArea": 9266.644},
        "Wall 1 South": {"GrossSideArea": 270.0},
    }
    for name, values in wrong.items():
        sizes = element_util.get_pset(named(model, name), "Qto_WallBaseQuantities")
        sizes = model.by_id(sizes["id"]) if sizes else api.pset.add_qto(model, named(model, name), "Sizes")
        api.pset.edit_qto(model, qto=sizes, properties=values)
    rows, report = takeoff(save(model, "wrong.ifc"), "IfcWall")
    assert {r["name"]: r["flags"] for r in rows if r["flags"]} == {
        "Wall G South": "NetSideArea is larger than GrossSideArea; stored NetSideArea disagrees with the shape",
        "Wall G North": "stored NetVolume disagrees with the shape",
        "Wall G Inner": "stored GrossVolume is over 3 times the shape",
        "Wall G West": "NetVolume is larger than GrossVolume; stored GrossVolume is smaller than the shape",
        "Wall G East": "stored GrossSurfaceArea is larger than the surface of the shape",
        "Wall 1 South": "stored GrossSideArea is over 3 times the shape",
    }
    assert report["totals"]["stored GrossSurfaceArea"]["flagged"] == 1


def test_takeoff_accepts_the_gross_numbers_of_a_wall_with_a_gate():
    """The gate takes four fifths of the wall. Ten times the gross numbers are still too much."""
    b = bench()
    for times in (1, 10):
        wall = drawn(b, "IfcWall", f"times {times}", rectangle(0, 0, 5, 0.2), at=models.matrix(0, times))
        b.opening(wall, models.matrix(0.25, times - 0.1, 0), 4.5, 0.5, 2.6)
        b.qto(wall, "Qto_WallBaseQuantities", {"GrossSideArea": 15.0 * times, "GrossVolume": 3.0 * times})
    b.done()
    rows, _ = takeoff(save(b.m, "gate.ifc"), "IfcWall")
    assert [r["measured Area"] for r in rows] == [pytest.approx(3.3)] * 2
    assert [r["flags"] for r in rows] == [
        "", "stored GrossVolume is over 3 times the shape; stored GrossSideArea is over 3 times the shape"]


def test_takeoff_is_exact_enough_for_bolts():
    """Three of them hold 0.0006 m3. Rounded to litres, the steel would be two thirds too heavy."""
    b = bench()
    for n in range(3):
        bolt = drawn(b, "IfcMechanicalFastener", f"Bolt {n}", rectangle(0, 0, 0.02, 0.1), height=0.1)
        api.pset.edit_qto(b.m, qto=api.pset.add_qto(b.m, product=bolt, name="Sizes"), properties={"NetVolume": 0.0008})
    b.done()
    totals = takeoff(save(b.m, "bolts.ifc"), "IfcMechanicalFastener")[1]["totals"]
    assert totals["measured Volume"]["total"] == 0.0006 and totals["stored NetVolume"]["flagged"] == 3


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
    between = b.make("IfcWall", "No shape either")  # a part of the whole, with a part that has a shape
    api.aggregate.assign_object(b.m, products=[between], relating_object=whole)
    layer = b.wall("Part of a part", None, models.matrix(), 5.0, 0.1)
    api.aggregate.assign_object(b.m, products=[layer], relating_object=between)
    numbers = b.make("IfcWall", "Only numbers", storey, models.matrix(0, 9, 0))  # it counts, with its part's volume
    b.qto(numbers, "Qto_WallBaseQuantities", {"NetVolume": 1.08})
    shape = b.wall("Its shape", None, models.matrix(0, 9, 0), 4.0, 0.1)
    api.aggregate.assign_object(b.m, products=[shape], relating_object=numbers)
    b.done()
    rows, report = takeoff(save(b.m, "parts.ifc"), "IfcWall")
    assert {r["name"]: r["measured Volume"] for r in rows} == {"Real part": 1.08, "Whole": 2.7, "Only numbers": 1.08}
    assert not report["flags"] and len(report["notes"]) == 3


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
    "insulation on half of it": ([rectangle(0, 0, 5, 0.2), rectangle(0, 0.2, 2.5, 0.3)], 3.0, 0.3, 15.0),
    "and as thick as the wall": ([rectangle(0, 0, 5, 0.1), rectangle(0, 0.1, 2.5, 0.2)], 3.0, 0.2, 15.0),
    "one solid written twice": ([rectangle(0, 0, 5, 0.2)] * 2, 3.0, 0.2, 15.0),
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
        "main face of the shape": 10, "volume / material layers, because the shape is not flat": 2,
    }


def test_takeoff_counts_a_body_once_that_is_written_three_times():
    """Revit does this with duct fittings: a public model came out with 119 m3 of them instead of 40. The two braces
    of a cross have the same extent, the same middle and the same surface, but they are two."""
    b = bench()
    drawn(b, "IfcMember", "one", *[rectangle(0, 0, 4, 0.1)] * 3, height=0.1)
    brace = [(0, 0), (0.1, 0), (4, 3.9), (4, 4), (3.9, 4), (0, 0.1)]
    drawn(b, "IfcMember", "a cross", brace, [(4 - x, y) for x, y in brace[::-1]], height=0.1)
    b.done()
    rows, _ = takeoff(save(b.m, "copies.ifc"), "IfcMember")
    assert [r["measured Volume"] for r in rows] == [0.04, 0.158]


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


def test_takeoff_adds_bodies_that_are_drawn_inside_out():
    """Exporters write such bodies, for example every second post of a railing. A hollow space stays a hollow space."""
    b = bench()
    entity, cube = b.m.create_entity, box(1, 1, 1)
    at = lambda polygons, x, size=1.0: [[(x + size * p, 0.5 - size / 2 + size * q, 0.5 - size / 2 + size * r)
                                        for p, q, r in polygon] for polygon in polygons]
    inside_out = lambda polygons: [polygon[::-1] for polygon in polygons]
    hollow, second = [*cube, *inside_out(at(cube, 0.25, 0.5))], inside_out(at(cube, 3))
    for name, bodies in {
        "right 2": [cube, at(cube, 3)], "one inside out 2": [cube, second], "all inside out 1": [inside_out(cube)],
        "hollow 0.875": [hollow], "hollow, inside out 0.875": [inside_out(hollow)], "both 1.875": [hollow, second],
    }.items():
        items = [entity("IfcFacetedBrep", entity("IfcClosedShell", faces(b, body))) for body in bodies]
        b.shape(b.make("IfcRailing", name, b.storey, np.eye(4)),
                entity("IfcShapeRepresentation", b.body, "Body", "Brep", items))
    b.done()
    rows, _ = takeoff(save(b.m, "inside-out.ifc"), "IfcRailing")
    assert {r["name"]: r.get("measured Volume") for r in rows} == {
        r["name"]: pytest.approx(float(r["name"].split()[-1])) for r in rows
    }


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
    assert report["notes"][-1] == "no volume for 2 elements: the shape is not closed or not complete"


def test_takeoff_counts_no_volume_when_the_engine_loses_a_part(monkeypatch):
    """IfcOpenShell 0.9.0 does this to 12 washbasins in a public file: while it cuts two small openings out of one
    part, it drops others that are nowhere near them. Here the last part is taken out of the shape by hand."""
    b = bench()
    drawn(b, "IfcFurniture", "whole", rectangle(0, 0, 1, 1), rectangle(2, 0, 3, 1), height=1.0)
    b.done()
    path, helper = save(b.m, "parts.ifc"), program("ifc", "takeoff")
    assert takeoff(path, "IfcFurniture")[0][0]["measured Volume"] == 2.0
    draw = helper.shapes

    def lose_the_last_part(*arguments):
        for shape in draw(*arguments):
            ids = np.array(shape.geometry.item_ids)
            keep = ids != ids.max()
            faces = np.array(shape.geometry.faces).reshape(-1, 3)[keep].ravel()
            geometry = types.SimpleNamespace(verts=shape.geometry.verts, faces=faces, item_ids=ids[keep])
            matrix = shape.transformation_buffer
            yield types.SimpleNamespace(id=shape.id, geometry=geometry, transformation_buffer=matrix)

    monkeypatch.setattr(helper, "shapes", lose_the_last_part)
    rows, report = takeoff(path, "IfcFurniture")
    assert "measured Volume" not in rows[0] and report["notes"][-1].startswith("no volume for 1 elements")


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


def test_takeoff_says_what_the_numbers_leave_out_or_take_for_granted():
    b = bench()
    wall = drawn(b, "IfcWall", "Wall", rectangle(0, 0, 5, 0.2))
    projection = b.m.create_entity("IfcProjectionElement", ifcopenshell.guid.new(), Name="Pillar")
    b.m.create_entity("IfcRelProjectsElement", ifcopenshell.guid.new(), None, None, None, wall, projection)
    units = b.m.by_type("IfcUnitAssignment")[0]
    units.Units = [unit for unit in units.Units if unit.UnitType != "LENGTHUNIT"]
    b.done()
    assert takeoff(save(b.m, "notes.ifc"), "IfcWall")[1]["notes"][:2] == [
        "the file names no unit of length, so its numbers were taken as metres",
        "1 elements have projections, which are not in the measured numbers",
    ]


def test_answers_are_json_even_when_the_engine_talks():
    """IfcOpenShell 0.9.0 prints every face and edge of a tapered solid."""
    b = bench()
    column = drawn(b, "IfcColumn", "Tapered", rectangle(0, 0, 1, 1))
    solid = column.Representation.Representations[0].Items[0]
    middle = b.m.create_entity("IfcAxis2Placement2D", b.m.create_entity("IfcCartesianPoint", (0.0, 0.0)))
    ends = [
        b.m.create_entity("IfcRectangleProfileDef", "AREA", None, middle, size * b.k, size * b.k) for size in (1, 0.5)]
    column.Representation.Representations[0].Items = [b.m.create_entity(
        "IfcExtrudedAreaSolidTapered", ends[0], solid.Position, solid.ExtrudedDirection, solid.Depth, ends[1])]
    b.done()
    path = save(b.m, "tapered.ifc")
    for name, *arguments in (("takeoff", path, "IfcColumn"), ("compare", path, path)):
        done = subprocess.run([sys.executable, str(SKILLS / f"ifc/scripts/{name}.py"), *arguments], capture_output=True)
        assert done.returncode == 0 and json.loads(done.stdout), done.stderr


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
