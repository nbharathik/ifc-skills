"""What the guides say about IfcOpenShell is true for the installed version.

The guides warn about traps in the library. When one of these tests fails after an upgrade,
the library has changed: correct the sentence in the guide named in the test, then the test.
"""

import collections
import contextlib
import logging
import os
import subprocess
import sys

import models
import numpy as np
import pytest
from common import (
    LEFTOVER, TEMP, VERSION, bench, box, build, cut_cabinets, drawn, faces, house_file, make_odd, named, quiet,
    rectangle, save, volumes,
)

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.api.aggregate
import ifcopenshell.api.attribute
import ifcopenshell.api.classification
import ifcopenshell.api.owner
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.unit
import ifcopenshell.geom
import ifcopenshell.util.element as element_util
import ifcopenshell.util.geolocation as geolocation
import ifcopenshell.util.placement as placement_util
import ifcopenshell.util.shape as shape_util
import ifcopenshell.util.unit as unit_util
import ifcopenshell.validate

api = ifcopenshell.api
OLD = VERSION < (0, 9, 0)
FASTER, MIXED = "cgal-simple", "hybrid-cgal-simple-opencascade"  # geometry engines


def empty(schema="IFC4"):
    model = ifcopenshell.file(schema=schema)
    api.root.create_entity(model, ifc_class="IfcProject", name="Empty")
    return model


def python(code):
    """Run code in its own process, for things that may end Python."""
    return subprocess.run(
        [sys.executable, "-W", "ignore", "-c", code], capture_output=True, text=True, encoding="utf-8"
    )


def iterate(model, element, engine, threads=2, world=True, measure=shape_util.get_volume):
    """What the iterator gives for one element: one number for each shape, 0.0 if it is empty."""
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", world)
    iterator = ifcopenshell.geom.iterator(settings, model, threads, include=[element], geometry_library=engine)
    found, more = [], iterator.initialize()
    while more:
        shape = iterator.get()
        found.append(round(float(measure(shape.geometry)), 3) if shape.geometry.faces else 0.0)
        more = iterator.next()
    return sorted(found)


def recipe(model, name, *arguments):
    import ifcpatch

    logging.disable(logging.CRITICAL)
    try:
        return quiet(ifcpatch.execute, {"file": model, "recipe": name, "arguments": list(arguments)})
    finally:
        logging.disable(logging.NOTSET)


def change(old, new, **options):
    from common import program

    old, new = (m if isinstance(m, str) else save(m, f"{n}.ifc") for n, m in (("change-old", old), ("change-new", new)))
    return program("compare").compare(old, new, **options)


# ---- SKILL.md and measure/geometry.md ------------------------------------------------------------


def test_unit_scale_is_for_lengths_only():
    model = empty()
    kinds = {"LENGTHUNIT": "MILLI", "AREAUNIT": "MILLI", "VOLUMEUNIT": "MILLI", "MASSUNIT": "KILO"}
    api.unit.assign_unit(model, units=[api.unit.add_si_unit(model, unit_type=k, prefix=p) for k, p in kinds.items()])
    scale = {k: unit_util.calculate_unit_scale(model, k) for k in kinds}
    assert scale["LENGTHUNIT"] == pytest.approx(1e-3)
    assert scale["MASSUNIT"] == 1000, "counts grams, on every version"
    wrong_before_09 = (1e-3, 1e-3) if OLD else (1e-6, 1e-9)
    assert (scale["AREAUNIT"], scale["VOLUMEUNIT"]) == pytest.approx(wrong_before_09)


def test_property_unit_falls_back_to_the_project():
    model, _ = build(bare=True)
    quantity = next(q for q in model.by_type("IfcQuantityLength"))
    assert quantity.Unit is None and unit_util.get_property_unit(quantity, model) == unit_util.get_project_unit(
        model, "LENGTHUNIT"
    )


def test_shape_must_stay_in_a_variable():
    path, _ = house_file()
    done = python(f"""
import ifcopenshell, ifcopenshell.geom, ifcopenshell.util.shape as shape_util
model = ifcopenshell.open({path!r}); wall = model.by_type("IfcWall")[0]; settings = ifcopenshell.geom.settings()
shape = ifcopenshell.geom.create_shape(settings, wall)
print(round(shape_util.get_volume(shape.geometry), 3), flush=True)
geometry = ifcopenshell.geom.create_shape(settings, wall).geometry
print(round(shape_util.get_volume(geometry), 3))""")
    values = done.stdout.split()
    assert values[0] == "7.47"
    assert (done.returncode != 0 or values[1:] != ["7.47"]) if OLD else values == ["7.47", "7.47"]


def test_shapes_of_the_iterator_are_gone_after_the_next():
    """Before 0.9, reading one later crashes Python."""
    path, _ = house_file()
    done = python(f"""
import ifcopenshell, ifcopenshell.geom, ifcopenshell.util.shape as shape_util
model = ifcopenshell.open({path!r}); settings = ifcopenshell.geom.settings()
elements = [e for e in model.by_type("IfcElement") if e.Representation]
volume = lambda shape: round(float(shape_util.get_volume(shape.geometry)), 2)
def iterate(use):
    iterator, found = ifcopenshell.geom.iterator(settings, model, 2, include=elements), {{}}
    more = iterator.initialize()
    while more:
        shape = iterator.get(); found[shape.id] = use(shape); more = iterator.next()
    return found
right = iterate(volume); print(len(right) == len(elements), flush=True)
late = iterate(lambda shape: shape); print(right == {{key: volume(shape) for key, shape in late.items()}})""")
    first, *later = done.stdout.split()
    assert first == "True" and (later == ["True"]) != OLD, done.stderr


@pytest.mark.parametrize("unit, factor", [("m", 1), ("mm", 1000)])
def test_heights_of_get_element_functions_mix_units(unit, factor):
    """They add the placement in project units to a shape that is in metres."""
    model, _ = build(unit=unit)
    wall, height = named(model, "Wall 1 South"), models.HEIGHT
    world, local = ifcopenshell.geom.settings(), ifcopenshell.geom.settings()
    world.set("use-world-coords", True)
    shape, own = ifcopenshell.geom.create_shape(world, wall), ifcopenshell.geom.create_shape(local, wall)
    top, bottom = shape_util.get_top_elevation(shape.geometry), shape_util.get_bottom_elevation(shape.geometry)
    assert (bottom, top) == (pytest.approx(models.STOREY), pytest.approx(models.STOREY + height))
    mixed = models.STOREY * factor
    assert shape_util.get_element_top_elevation(wall, own.geometry) == pytest.approx(mixed + height)
    assert shape_util.get_element_bottom_elevation(wall, own.geometry) == pytest.approx(mixed)
    assert shape_util.get_element_vertices(wall, own.geometry)[:, 2].max() == pytest.approx(mixed + height)
    assert shape_util.get_element_bbox_centroid(wall, own.geometry)[2] == pytest.approx(mixed + height / 2)


def test_elements_need_their_model():
    """From 0.9 on, an element whose model is no longer in a variable cannot read what belongs to it."""
    path, _ = house_file()
    done = python(f"""
import gc, ifcopenshell, ifcopenshell.util.element as element_util
wall = ifcopenshell.open({path!r}).by_type("IfcWall")[0]; gc.collect()
print(sorted(element_util.get_psets(wall)))""")
    works = done.stdout.strip() == "['Pset_WallCommon', 'Qto_WallBaseQuantities']"
    assert works == OLD, done.stdout + done.stderr


def test_fast_engine_gives_the_same_shapes():
    model, _ = build()
    elements = [e for e in model.by_type("IfcElement") if e.Representation and not getattr(e, "HasOpenings", ())]
    normal = volumes(model, elements)
    fast = volumes(model, elements, {"circle-segments": 64}, geometry_library=FASTER)
    assert len(normal) == len(elements) and normal.keys() == fast.keys()
    for guid in normal:
        assert fast[guid][0] == pytest.approx(normal[guid][0], rel=0.01) and np.allclose(
            fast[guid][1], normal[guid][1], atol=2e-3
        )


@pytest.mark.parametrize("radius, missing", [(0.01, 0.0255 if OLD else 0.0385), (0.1, 0.0255 if OLD else 0.0124)])
def test_fast_engine_makes_round_shapes_too_small(radius, missing):
    """From 0.9 on, the number of corners depends on the radius."""
    b = bench()
    rod = drawn(b, "IfcMember", "Rod", rectangle(0, 0, 1, 1), height=1.0)
    middle = b.m.create_entity("IfcAxis2Placement2D", b.m.create_entity("IfcCartesianPoint", (0.0, 0.0)))
    circle = b.m.create_entity("IfcCircleProfileDef", "AREA", None, middle, radius * b.k)
    rod.Representation.Representations[0].Items[0].SweptArea = circle
    b.done()
    default, finer = (
        volumes(b.m, [rod], options, geometry_library=FASTER)[rod.GlobalId][0] / (np.pi * radius**2)
        for options in ({}, {"circle-segments": 64})
    )
    assert default == pytest.approx(1 - missing, abs=2e-4) and finer == pytest.approx(1, abs=2e-3)


@pytest.mark.parametrize("kind", ["revolved", "swept along a line", "curved", "cut by a plane"])
def test_faster_engines_lose_or_repeat_solids(kind):
    """The faster engine leaves out a solid that it cannot draw. So does the mixed one next to a plain solid, here a
    cube of 6 m2, or with one thread it draws the plain one twice. This is why the programs have shapes()."""
    b, other = bench(), rectangle(5, 0, 6, 1)
    alone, beside = (
        drawn(b, "IfcBuildingElementProxy", kind, *cubes, rectangle(0, 0, 1, 1), height=1.0) for cubes in ([], [other])
    )
    make_odd(b, alone, kind)
    make_odd(b, beside, kind)
    b.done()
    areas = lambda element, engine: [
        iterate(b.m, element, engine, threads, measure=shape_util.get_area) for threads in (1, 2, 4)
    ]
    (odd,), *_ = areas(alone, "opencascade")
    about = lambda *each: [[pytest.approx(area, abs=0.002)] for area in each]
    assert areas(alone, MIXED) == about(odd, odd, odd) and areas(alone, FASTER) == [[], [], []]
    assert areas(beside, "opencascade") == about(6 + odd, 6 + odd, 6 + odd)
    assert areas(beside, FASTER) == about(6, 6, 6) and areas(beside, MIXED) == about(12 + odd, 6, 6)


@pytest.mark.parametrize("whole", [False, True], ids=["own opening", "opening of the whole"])
@pytest.mark.parametrize("world, others, engine, given", [
    (False, 0, FASTER, [0.0]),
    (False, 0, MIXED, [0.0]),
    (False, 0, "opencascade", [0.5]),
    (False, 1, FASTER, [0.0, 0.0]),
    (False, 1, MIXED, [0.0, 0.5]),
    (False, 1, "opencascade", [0.5, 0.5]),
    (True, 1, FASTER, [0.0]),
    (True, 1, MIXED, [0.5]),
    (True, 1, "opencascade", [0.5]),
])
def test_iterator_loses_or_repeats_elements_with_an_opening(whole, world, others, engine, given):
    """The faster engine always gives an empty shape. The others are wrong only without use-world-coords, and only if
    the shape comes from a type. This is why the guide asks for world coordinates, and why shapes() gives elements
    with openings to the default engine."""
    b = bench()
    cabinets = cut_cabinets(b, 1 + others, whole)
    b.done()
    assert iterate(b.m, cabinets[0], engine, world=world) == given


@pytest.mark.parametrize("engine, world, area", [
    (FASTER, False, 6), (FASTER, True, 0), (MIXED, True, 0), ("opencascade", True, 6),
])
def test_faster_engines_drop_a_body_that_has_a_face_without_area(engine, world, area):
    """Exporters leave such faces behind: all corners lie on one line, but for a rounding error."""
    b = bench()
    cube = drawn(b, "IfcBuildingElementProxy", "Cube", rectangle(0, 0, 1, 1), at=models.matrix(25.2, 16.5))
    shell = b.m.create_entity("IfcClosedShell", faces(b, [*box(1, 1, 1), LEFTOVER]))
    cube.Representation.Representations[0].Items = [b.m.create_entity("IfcFacetedBrep", shell)]
    b.done()
    assert iterate(b.m, cube, engine, world=world, measure=shape_util.get_area) == [area]


def test_default_engine_is_wrong_on_surface_models_with_faces_turned_round():
    b = bench()
    bottom, top, *around = box(1, 1, 1)
    shell = b.m.create_entity("IfcConnectedFaceSet", faces(b, [bottom, top[::-1], *around]))
    surface = b.m.create_entity("IfcFaceBasedSurfaceModel", [shell])
    cube = b.make("IfcBuildingElementProxy", "Cube", b.storey, np.eye(4))
    b.shape(cube, b.m.create_entity("IfcShapeRepresentation", b.body, "Body", "SurfaceModel", [surface]))
    b.done()
    default, fast = (volumes(b.m, [cube], **k)[cube.GlobalId][0] for k in ({}, {"geometry_library": FASTER}))
    assert (default, fast) == (pytest.approx(1 / 3), pytest.approx(1.0))


@pytest.mark.parametrize("engine, larger, left", [
    ("opencascade", 0.0, 0.0), ("opencascade", 0.1, 1.62), ("cgal", 0.0, 0.0), ("cgal", 0.1, 0.0),
])
def test_default_engine_shows_a_wall_whole_that_its_opening_removes(engine, larger, left):
    b = bench()
    wall = b.wall("Wall", b.storey, models.matrix(), 3.0, 0.2)
    b.opening(wall, models.matrix(-larger, -larger, -larger), *(x + 2 * larger for x in (3.0, 0.2, models.HEIGHT)))
    b.done()
    assert iterate(b.m, wall, engine) == [left]


@pytest.mark.parametrize("engine", [FASTER, MIXED, "opencascade"])
def test_no_engine_knows_the_thickness_of_a_centre_line(engine):
    """A sheet of 1 m by 1 m, bent along the middle: the thickness changes nothing."""
    given = set()
    for thickness in (0.01, 0.1):
        b = bench()
        sheet = drawn(b, "IfcMember", "Angle", rectangle(0, 0, 1, 1), height=1.0)
        line = b.m.create_entity("IfcPolyline", [
            b.m.create_entity("IfcCartesianPoint", (x * b.k, y * b.k)) for x, y in ((0.0, 0.5), (0.0, 0.0), (0.5, 0.0))
        ])
        profile = b.m.create_entity("IfcCenterLineProfileDef", "AREA", None, line, thickness * b.k)
        sheet.Representation.Representations[0].Items[0].SweptArea = profile
        b.done()
        given.add(iterate(b.m, sheet, engine)[0])
    assert len(given) == 1


def test_by_type_returns_a_list_or_a_tuple():
    assert isinstance(build(bare=True)[0].by_type("IfcWall"), list if OLD else tuple)


def test_verbose_psets_fail_on_nested_quantities():
    model, _ = build(bare=True)
    wall = model.by_type("IfcWall")[0]
    inner = model.create_entity("IfcQuantityLength", Name="Width", LengthValue=200.0)
    nested = model.create_entity(
        "IfcPhysicalComplexQuantity", Name="Concrete", HasQuantities=[inner], Discrimination="layer"
    )
    quantities = next(
        r.RelatingPropertyDefinition
        for r in wall.IsDefinedBy
        if r.RelatingPropertyDefinition.is_a("IfcElementQuantity")
    )
    quantities.Quantities = [*quantities.Quantities, nested]
    assert element_util.get_psets(wall)["Qto_WallBaseQuantities"]["Concrete"]["properties"]["Width"] == 200
    with pytest.raises(KeyError):
        element_util.get_psets(wall, verbose=True)


@pytest.mark.parametrize("schema", ["IFC4X3_RC2", "IFC4X1", "IFC4X2", "IFC4X3", "IFC4X3_ADD2"])
def test_schemas_that_cannot_be_opened(schema):
    path = TEMP / f"{schema}.ifc"
    path.write_text(
        "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION((''),'2;1');\nFILE_NAME('','',(''),(''),'','','');\n"
        f"FILE_SCHEMA(('{schema}'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
    )
    if schema == "IFC4X3_ADD2" or OLD and schema != "IFC4X3_RC2":
        assert ifcopenshell.open(str(path)).schema_identifier == schema
    else:
        with pytest.raises(ifcopenshell.SchemaError):
            ifcopenshell.open(str(path))


def test_schema_rules_need_pytest():
    path, _ = house_file()
    done = python(f"""
import sys; sys.modules["_pytest"] = None
import ifcopenshell, ifcopenshell.validate as v
v.validate(ifcopenshell.open({path!r}), v.json_logger()); print("plain check runs", flush=True)
v.validate(ifcopenshell.open({path!r}), v.json_logger(), express_rules=True)""")
    assert "plain check runs" in done.stdout and "_pytest" in done.stderr


def test_validation_reports_in_statements():
    model, _ = build(bare=True)
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(model, logger, express_rules=True)
    assert logger.statements == []
    model.by_type("IfcWall")[0].GlobalId = "too short"
    ifcopenshell.validate.validate(model, logger)
    assert logger.statements


def test_deleted_entities():
    done = python("""
import ifcopenshell, ifcopenshell.api.root
model = ifcopenshell.file(schema="IFC4")
ifcopenshell.api.root.create_entity(model, ifc_class="IfcProject", name="P")
wall = ifcopenshell.api.root.create_entity(model, ifc_class="IfcWall", name="W")
ifcopenshell.api.root.remove_product(model, product=wall)
print("before", flush=True)
print(wall.Name)""")
    assert done.stdout.startswith("before")
    if OLD:
        assert done.returncode not in (0, 1) and not done.stderr.strip(), "Python ends without a message"
    else:
        assert done.stdout.split() == ["before", "W"], "a stale value"


def test_writing_ifczip_deletes_the_ifc_next_to_it():
    folder = TEMP / "danger"
    folder.mkdir()
    (folder / "model.ifc").write_text("someone's only copy")
    model, _ = build(bare=True)
    if os.name == "nt":  # Windows does not overwrite a file by renaming another one
        with pytest.raises(FileExistsError):
            model.write(str(folder / "model.ifczip"))
    else:
        model.write(str(folder / "model.ifczip"))
        assert [p.name for p in folder.iterdir()] == ["model.ifczip"]


def test_lookups():
    import ifcopenshell.util.doc as doc
    import ifcopenshell.util.pset

    for schema in ("IFC2X3", "IFC4", "IFC4X3"):
        assert doc.get_entity_doc(schema, "IfcWall")["spec_url"].startswith("http")
        assert doc.get_property_set_doc(schema, "Pset_WallCommon")
        assert doc.get_property_doc(schema, "Pset_WallCommon", "FireRating")
        template = ifcopenshell.util.pset.get_template(schema)
        assert "Pset_WallCommon" in template.get_applicable_names("IfcWall")
        sets = {s.Name: s for file in template.templates for s in file.by_type("IfcPropertySetTemplate")}
        assert "ThermalTransmittance" in {p.Name for p in sets["Pset_WallCommon"].HasPropertyTemplates}
        with pytest.raises(Exception):
            doc.get_entity_doc(schema, "IfcWallThing")
        assert doc.get_property_set_doc(schema, "Pset_WallThing") is None
        assert (doc.get_property_set_doc(schema, "Qto_WallBaseQuantities") is None) == (schema == "IFC2X3")
        identifier = ifcopenshell.file(schema=schema).schema_identifier
        wall = ifcopenshell.ifcopenshell_wrapper.schema_by_name(identifier).declaration_by_name("IfcWall")
        if schema == "IFC4":
            assert wall.supertype().name() == "IfcBuildingElement"
            assert {s.name() for s in wall.subtypes()} == {"IfcWallStandardCase", "IfcWallElementedCase"}


def test_which_storey():
    """Why the skill asks every element for its storey, and does not ask the storey for its elements."""
    b = bench()
    room, upper = b.make("IfcSpace", "Kitchen"), b.make("IfcBuildingStorey", "First", at=models.matrix(z=3))
    api.aggregate.assign_object(b.m, products=[room], relating_object=b.storey)
    chair = drawn(b, "IfcFurniture", "Chair", rectangle(0, 0, 1, 1))
    api.spatial.assign_container(b.m, products=[chair], relating_structure=room)
    storey_of = lambda element: element_util.get_container(element, ifc_class="IfcBuildingStorey")
    assert element_util.get_container(chair) == room and storey_of(chair) == b.storey
    assert storey_of(room) is None and element_util.get_aggregate(room) == b.storey
    wall = drawn(b, "IfcWall", "Wall", rectangle(0, 0, 4, 0.2), height=6.0)
    opening = b.opening(wall, models.matrix(1, 0, 3), 1, 1, 2)
    door = b.make("IfcDoor", "Door", upper)
    b.m.create_entity("IfcRelFillsElement", ifcopenshell.guid.new(), None, None, None, opening, door)
    b.done()
    assert storey_of(door) == upper
    assert all(door in element_util.get_decomposition(storey) for storey in (b.storey, upper)), "counted twice"


def rules(applicability, requirements, usage="required", version=("IFC4",)):
    from ifctester import ids

    spec = ids.Specification(name="rule", ifcVersion=list(version))
    spec.set_usage(usage)
    spec.applicability, spec.requirements = applicability, requirements
    file = ids.Ids(title="t")
    file.specifications.append(spec)
    return file, spec


def fire_rating(name="FireRating", pset="Pset_WallCommon", **more):
    from ifctester import ids

    return ids.Property(propertySet=pset, baseName=name, dataType="IFCLABEL", **more)


def test_ids_report():
    from ifctester import ids, reporter

    file, _ = rules([ids.Entity("IFCWALL")], [fire_rating()])
    model, _ = build(bare=True)  # keep it: on 0.9 the report still reads from it
    file.validate(model)
    (spec,) = reporter.Json(file).report()["specifications"]
    assert (spec["name"], spec["status"], spec["total_applicable"], spec["total_applicable_pass"]) == (
        "rule",
        False,
        9,
        7,
    )
    failed = spec["requirements"][0]["failed_entities"]
    assert len(failed) == 2 and all(f["global_id"] and f["reason"] for f in failed)


# ---- change/editing.md ------------------------------------------------------------------------------


@pytest.mark.parametrize("schema", ["IFC2X3", "IFC4"])
def test_shared_property_sets(schema):
    model, _ = build(schema, bare=True)
    walls = model.by_type("IfcWall")[:3]
    value = lambda: [element_util.get_pset(w, "Shared", "Code") for w in walls]
    pset = api.pset.add_pset(model, product=walls[0], name="Shared")
    api.pset.edit_pset(model, pset=pset, properties={"Code": "old"})
    assert element_util.get_elements_by_pset(pset) == {walls[0]}
    with pytest.raises(Exception, match="only element"):
        api.pset.unshare_pset(model, products=[walls[0]], pset=pset)
    next(
        r for r in model.by_type("IfcRelDefinesByProperties") if r.RelatingPropertyDefinition == pset
    ).RelatedObjects = walls
    assert element_util.get_elements_by_pset(pset) == set(walls)
    again = api.pset.add_pset(model, product=walls[0], name="Shared")
    assert again == pset, "add_pset returns the shared set"
    api.pset.edit_pset(model, pset=again, properties={"Code": "new"})
    assert value() == ["new"] * 3, "all of them changed"
    api.pset.unshare_pset(model, products=[walls[0]], pset=pset)
    own = model.by_id(element_util.get_pset(walls[0], "Shared")["id"])
    api.pset.edit_pset(model, pset=own, properties={"Code": "mine"})
    assert value() == ["mine", "new", "new"]


def test_adding_a_material_or_classification_twice_makes_two():
    model, _ = build(bare=True)
    add_material = lambda: api.material.add_material(model, name="Oak")
    add_classification = lambda: api.classification.add_classification(model, classification="Uniclass")
    assert add_material() != add_material() and add_classification() != add_classification()


def test_changes_are_signed_with_the_first_person_in_the_file(monkeypatch):
    model, _ = build(bare=True)
    wall, author = named(model, "Wall G South"), model.by_type("IfcPersonAndOrganization")[0]
    signed = lambda: (wall.OwnerHistory.LastModifyingUser, wall.OwnerHistory.ChangeAction)
    rename = lambda name: api.attribute.edit_attributes(model, product=wall, attributes={"Name": name})
    rename("New")
    assert signed() == (author, "MODIFIED")
    person, firm = api.owner.add_person(model, family_name="B"), api.owner.add_organisation(model, name="C")
    user = api.owner.add_person_and_organisation(model, person=person, organisation=firm)
    monkeypatch.setattr(api.owner.settings, "get_user", lambda model: user)
    rename("Newer")
    assert signed() == (user, "MODIFIED") and user != author


@pytest.mark.parametrize("edit", [
    lambda model, wall, other: api.attribute.edit_attributes(model, product=wall, attributes={"Name": "New"}),
    lambda model, wall, other: api.type.assign_type(model, related_objects=[wall], relating_type=other),
], ids=["attribute.edit_attributes", "type.assign_type"])
def test_these_edits_also_change_the_predefined_type(edit):
    model, _ = build(bare=True)
    wall = named(model, "Wall G South")
    wall.PredefinedType, wall.ObjectType, wall.Name = "SOLIDWALL", "Text of the exporter", "New"
    assert (wall.PredefinedType, wall.ObjectType) == ("SOLIDWALL", "Text of the exporter")
    edit(model, wall, named(model, "INT-100", "IfcWallType"))
    assert (wall.PredefinedType, wall.ObjectType) == (None, None)


def test_another_type_does_not_change_the_values_of_the_element():
    model, _ = build(bare=True)
    wall, other = named(model, "Wall G South"), named(model, "INT-100", "IfcWallType")
    for element, value in ((wall, 5.0), (other, 0.69)):
        pset = api.pset.add_pset(model, product=element, name="Pset_WallCommon")
        api.pset.edit_pset(model, pset=pset, properties={"ThermalTransmittance": value})
    before = volumes(model, [wall])[wall.GlobalId][0]
    wall.ObjectType, other.PredefinedType = "EXT-300", "NOTDEFINED"
    api.type.assign_type(model, related_objects=[wall], relating_type=other)
    assert element_util.get_type(wall) == other and wall.ObjectType == "EXT-300"
    assert element_util.get_pset(wall, "Pset_WallCommon", "ThermalTransmittance") == 5.0
    assert volumes(model, [wall])[wall.GlobalId][0] == pytest.approx(before), "as thick as before"


def test_another_type_changes_the_shape_of_a_window_but_not_its_size():
    b, types = bench(), []
    for width in (0.8, 1.6):
        types.append(api.root.create_entity(b.m, ifc_class="IfcWindowType", name=f"Window {width}"))
        pane = api.geometry.add_wall_representation(b.m, context=b.body, length=width, height=1.0, thickness=0.1)
        api.geometry.assign_representation(b.m, product=types[-1], representation=pane)
    window = b.make("IfcWindow", "Window", at=models.matrix())
    window.OverallWidth = 800.0
    for width, kind in zip((0.8, 1.6), types):
        api.type.assign_type(b.m, related_objects=[window], relating_type=kind)
        _, low, high = volumes(b.m, [window])[window.GlobalId]
        assert high[0] - low[0] == pytest.approx(width) and window.OverallWidth == 800.0
    b.done()


@pytest.mark.parametrize("along", [False, True])
def test_moving_a_wall_leaves_its_doors_and_windows(along):
    path, _ = house_file()
    model = ifcopenshell.open(path)
    wall = named(model, "Wall 1 South")
    openings = [r.RelatedOpeningElement for r in wall.HasOpenings]
    fillings = [r.RelatedBuildingElement for o in openings for r in o.HasFillings]
    where = lambda items: [placement_util.get_local_placement(i.ObjectPlacement)[:3, 3].tolist() for i in items]

    def move(item, **options):
        matrix = np.array(placement_util.get_local_placement(item.ObjectPlacement))
        matrix[1, 3] -= 1000
        api.geometry.edit_object_placement(model, product=item, matrix=matrix, is_si=False, **options)

    before = where(openings), where(fillings)
    move(wall, should_transform_children=along)
    assert where(openings) != before[0] and where(fillings) == before[1]
    assert "not where they were in their opening" in change(path, model)["warnings"][0]
    for item in fillings:
        move(item)
    report = change(path, model)
    assert not report["warnings"] and report["changed"] == 1 + len(fillings) == 3


def test_moving_a_wall_of_a_real_export_takes_its_windows_along_but_not_every_hole():
    """Revit and ArchiCAD place a window in its opening, and some holes on the storey."""
    path, _ = house_file()
    model = ifcopenshell.open(path)
    wall = named(model, "Wall 1 South")
    first, second = (r.RelatedOpeningElement for r in wall.HasOpenings)
    window = first.HasFillings[0].RelatedBuildingElement
    where = lambda item: placement_util.get_local_placement(item.ObjectPlacement)[:3, 3]
    api.root.remove_product(model, product=second.HasFillings[0].RelatedBuildingElement)
    for item, parent in ((window, first), (second, model.by_type("IfcBuildingStorey")[1])):
        frame = np.linalg.inv(placement_util.get_local_placement(parent.ObjectPlacement))
        local = frame @ placement_util.get_local_placement(item.ObjectPlacement)
        item.ObjectPlacement = model.create_entity(
            "IfcLocalPlacement", parent.ObjectPlacement,
            model.createIfcAxis2Placement3D(model.createIfcCartesianPoint(local[:3, 3].tolist())),
        )
    source = save(model, "exported.ifc")
    before = [where(i) for i in (wall, window, first, second)]
    matrix = np.array(placement_util.get_local_placement(wall.ObjectPlacement))
    matrix[1, 3] -= 1000
    api.geometry.edit_object_placement(
        model, product=wall, matrix=matrix, is_si=False, should_transform_children=True
    )
    assert [round(float(b[1] - where(i)[1])) for b, i in zip(before, (wall, window, first, second))] == [1000] * 3 + [0]
    assert change(source, model)["warnings"] == [], "nobody is told about the hole"


def test_deleting_a_door_leaves_its_hole_and_deleting_a_wall_its_doors():
    model, _ = build()
    wall = named(model, "Wall 1 South")
    volume = lambda: volumes(model, [wall])[wall.GlobalId][0]
    first, second = (r.RelatedOpeningElement for r in wall.HasOpenings)
    before = volume()
    api.root.remove_product(model, product=first.HasFillings[0].RelatedBuildingElement)
    assert volume() == pytest.approx(before)
    api.feature.remove_feature(model, feature=first)
    assert volume() > before + 0.1
    other = second.HasFillings[0].RelatedBuildingElement
    api.root.remove_product(model, product=wall)
    assert other.is_a() in ("IfcDoor", "IfcWindow") and not other.FillsVoids


@pytest.mark.parametrize("schema, found", [("IFC2X3", 4), ("IFC4", 0), ("IFC4X3", 0)])
def test_a_new_classification_makes_an_ifc2x3_file_invalid(schema, found):
    def issues():
        log = ifcopenshell.validate.json_logger()
        ifcopenshell.validate.validate(model, log)
        return len(log.statements)

    model, _ = build(schema)
    door = model.by_type("IfcDoor")[0]
    system = api.classification.add_classification(model, classification="DIN 276")
    api.classification.add_reference(model, products=[door], identification="334", name="Doors", classification=system)
    assert issues() == found
    if found:
        system.Source, system.Edition = "DIN", "2018"
        for relation in model.by_type("IfcRelAssociatesClassification"):
            if relation.RelatingClassification == system:
                model.remove(relation)
        assert issues() == 0
    (reference,) = ifcopenshell.util.classification.get_references(door)
    assert ifcopenshell.util.classification.get_classification(reference) == system


# ---- check/comparing.md ----------------------------------------------------------------------------


def test_ifcdiff_with_its_defaults_misses_changes():
    import ifcdiff

    def differences(edit, **options):
        old, new = (ifcopenshell.open(house_file(bare=True)[0]) for _ in range(2))
        edit(new)
        diff = ifcdiff.IfcDiff(old, new, **options)
        quiet(diff.diff)
        return len(diff.change_register) + len(diff.added_elements) + len(diff.deleted_elements)

    wall = lambda m: named(m, "Wall G South")
    rename = lambda m: setattr(wall(m), "Name", "Renamed")
    prop = lambda m: api.pset.edit_pset(
        m,
        pset=m.by_id(element_util.get_pset(wall(m), "Pset_WallCommon", should_inherit=False)["id"]),
        properties={"IsExternal": False},
    )

    def taller_opening(m):
        solid = next(
            i
            for i in m.traverse(wall(m).HasOpenings[0].RelatedOpeningElement.Representation)
            if i.is_a("IfcExtrudedAreaSolid")
        )
        solid.Depth += 300

    assert differences(prop) == 0 and differences(taller_opening) == 0
    assert differences(rename) == (0 if OLD else 1)
    if OLD:
        assert differences(lambda m: None, relationships=["container"]) > 10, "identical files, everything changed"


# ---- measure/takeoff.md ------------------------------------------------------------------------------


def test_quantify_multiplies_layered_walls_and_skips_elements():
    import ifc5d.qto

    model, _ = build(bare=True)
    walls, column = model.by_type("IfcWall"), named(model, "Heat pump")
    wall = named(model, "Wall 1 North")
    b = quiet(__import__("models").Builder.__new__, __import__("models").Builder)
    b.m, b.k = model, 1000.0
    b.body = next(c for c in model.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
    layers = [
        api.geometry.add_wall_representation(model, context=b.body, length=10.0, height=2.7, thickness=0.15, offset=o)
        for o in (0.0, 0.15)
    ]
    body = layers[0]
    body.Items = [layers[0].Items[0], layers[1].Items[0]]
    before = wall.Representation.Representations[0]
    api.geometry.unassign_representation(model, product=wall, representation=before)
    api.geometry.assign_representation(model, product=wall, representation=body)
    results = quiet(ifc5d.qto.quantify, model, {*walls, column}, ifc5d.qto.rules["IFC4QtoBaseQuantities"])
    area = results[wall]["Qto_WallBaseQuantities"]["NetSideArea"]
    assert area == pytest.approx(2 * 27.0, abs=0.01), "one wall of 27 m2, counted once per layer"
    assert column not in results, "no rule for proxies"
    from common import program

    rows, _ = program("takeoff").takeoff(save(model, "layers.ifc"), "IfcWall")
    assert next(r for r in rows if r["name"] == "Wall 1 North")["measured Area"] == pytest.approx(27.0, abs=0.01)


# ---- change/cleaning.md -----------------------------------------------------------------------------


def test_merge_duplicate_types():
    types = lambda m: sorted(t.Name for t in m.by_type("IfcWallType"))
    assert types(recipe(build(bare=True)[0], "MergeDuplicateTypes", "Name", False)) == ["EXT-300", "INT-100"]
    assert len(types(recipe(build(bare=True)[0], "MergeDuplicateTypes"))) == 1, "types without a Tag are all merged"
    model, _ = build(bare=True)
    copy = api.root.copy_class(model, product=named(model, "INT-100", "IfcWallType"))
    copy.Name = "INT-100"
    assert types(recipe(model, "MergeDuplicateTypes", "Name", False)) == ["EXT-300", "INT-100"]


def test_merging_by_name_ignores_what_else_the_types_say():
    model, _ = build(bare=True)
    rating = lambda m: {w.Name: element_util.get_pset(w, "Pset_WallCommon", "FireRating") for w in m.by_type("IfcWall")}
    other = api.root.copy_class(model, product=named(model, "EXT-300", "IfcWallType"))
    other.Name = "EXT-300"
    pset = model.by_id(element_util.get_pset(other, "Pset_WallCommon")["id"])
    api.pset.edit_pset(model, pset=pset, properties={"FireRating": "F30"})
    api.type.assign_type(model, related_objects=[named(model, "Wall G North")], relating_type=other)
    assert [rating(model)[f"Wall G {side}"] for side in ("South", "North")] == ["F90", "F30"]
    after = rating(recipe(model, "MergeDuplicateTypes", "Name", False))
    assert after["Wall G South"] == after["Wall G North"]


def test_regenerate_global_ids():
    ids = lambda m: [r.GlobalId for r in m.by_type("IfcRoot")]
    model, _ = build(bare=True)
    walls = model.by_type("IfcWall")
    walls[1].GlobalId = walls[0].GlobalId
    before = ids(model)
    after = ids(recipe(model, "RegenerateGlobalIds", True))
    assert len(set(after)) == len(after) and sum(a != b for a, b in zip(before, after)) == 1
    model, _ = build(bare=True)
    before = ids(model)
    assert not set(before) & set(ids(recipe(model, "RegenerateGlobalIds"))), "every id changes"


def test_split_by_storey_loses_walls_with_openings():
    folder = TEMP / "split"
    folder.mkdir()
    model, _ = build(bare=True)
    quiet(recipe, model, "SplitByBuildingStorey", str(folder))
    parts = [ifcopenshell.open(str(p)) for p in folder.glob("*.ifc")]
    walls = [w for p in parts for w in p.by_type("IfcWall")]
    settings, lost = ifcopenshell.geom.settings(), []
    for wall in walls:
        try:
            shape = ifcopenshell.geom.create_shape(settings, wall)
        except RuntimeError:
            shape = None
        if shape is None or not len(shape.geometry.faces):
            lost.append(wall.Name)
    whole = {w.Name for w in model.by_type("IfcWall") if not w.HasOpenings}
    assert len(parts) == 2 and len(walls) - len(lost) <= len(whole), f"kept more than expected, lost {lost}"
    model, _ = build(bare=True)
    named(model, "Ground Floor", "IfcBuildingStorey").Name = "T/FDN"
    with pytest.raises(Exception):
        quiet(recipe, model, "SplitByBuildingStorey", str(folder))


def test_extract_elements_on_08_changes_shapes_and_moves_the_model():
    model, _ = build()
    first = named(model, "Column C1")  # its profile is called 300x300
    b = models.Builder.__new__(models.Builder)
    b.m = model
    b.body = next(c for c in model.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
    profile = model.create_entity(
        "IfcRectangleProfileDef", ProfileType="AREA", ProfileName="300x300", XDim=500.0, YDim=500.0
    )
    second = b.make("IfcColumn", "Column C2", at=models.matrix(6, 2, 0))
    b.shape(second, api.geometry.add_profile_representation(model, context=b.body, profile=profile, depth=2.7))
    size = lambda m: sorted(round(v[0], 3) for v in volumes(m, m.by_type("IfcColumn")).values())
    position = lambda m: placement_util.get_local_placement(m.by_guid(first.GlobalId).ObjectPlacement)[0, 3]
    result = recipe(model, "ExtractElements", "IfcColumn")
    if OLD:
        assert len(set(size(result))) == 1, "both columns got the same profile"
        assert position(result) > 300000 and not result.by_type("IfcMapConversion")
    else:
        assert size(result) == size(model) == [0.243, 0.675]
        assert position(result) == pytest.approx(position(model)) and result.by_type("IfcMapConversion")


def test_extract_elements_takes_doors_out_of_their_openings():
    model, _ = build()
    kind = api.root.create_entity(model, ifc_class="IfcDoorType", name="Door", predefined_type="DOOR")
    api.type.assign_type(model, related_objects=model.by_type("IfcDoor"), relating_type=kind)
    for door in model.by_type("IfcDoor"):
        door.PredefinedType, door.ObjectType = "DOOR", "Single"
    doors = lambda m: {(bool(d.FillsVoids), d.PredefinedType, d.ObjectType) for d in m.by_type("IfcDoor")}
    assert doors(model) == {(True, "DOOR", "Single")}
    assert doors(recipe(model, "ExtractElements", "IfcWall, IfcDoor")) == {(False, None, None)}


def test_extract_by_deleting_keeps_everything_else():
    path, _ = house_file()
    model = ifcopenshell.open(path)
    storey = named(model, "Ground Floor", "IfcBuildingStorey")
    keep = {e.GlobalId for e in element_util.get_decomposition(storey) if e.is_a("IfcElement")}
    unwanted = [
        e.GlobalId for e in model.by_type("IfcElement") if not e.is_a("IfcFeatureElement") and e.GlobalId not in keep
    ]
    for guid in unwanted:
        api.root.remove_product(model, product=model.by_guid(guid))
    report = change(path, model)
    assert report["deleted"] == len(unwanted) > 5 and report["added"] == 0
    assert report["changed"] == 0 and not report["warnings"] and report["old"]["map"] == report["new"]["map"]


@pytest.mark.parametrize("schema, left", [("IFC2X3", ["IfcLocalPlacement"]), ("IFC4", []), ("IFC4X3", [])])
def test_deleting_leaves_placements_that_nothing_uses(schema, left):
    model, _ = build(schema, bare=True)
    keep = element_util.get_decomposition(named(model, "Ground Floor", "IfcBuildingStorey"))
    for guid in [w.GlobalId for w in model.by_type("IfcWall") if w not in keep]:
        api.root.remove_product(model, product=model.by_guid(guid))
    log = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(model, log)
    assert [s["instance"].is_a() for s in log.statements] == left
    assert not any(s["instance"].PlacesObject for s in log.statements)


@pytest.mark.skipif(VERSION < (0, 8, 5), reason="can end Python on 0.8.4, as the guide says")
def test_merge_projects_needs_a_file_without_a_currency():
    for unit, works in (("mm", True), ("m", not OLD)):  # it stumbles over the currency when it converts units
        try:
            merged = recipe(build(bare=True)[0], "MergeProjects", [house_file(unit=unit)[0]])
        except AttributeError as error:
            assert not works and "IfcMonetaryUnit" in str(error)
        else:
            assert works and len(merged.by_type("IfcWall")) == 18


@pytest.mark.skipif(VERSION < (0, 8, 5), reason="can end Python on 0.8.4, as the guide says")
@pytest.mark.parametrize("first, second", [("mm", "mm"), ("mm", "m")])
def test_merge_projects(first, second):
    model = recipe(build(unit=first, bare=True)[0], "MergeProjects", [house_file(unit=second, bare=True)[0]])
    assert [
        len(model.by_type(c)) for c in ("IfcProject", "IfcSite", "IfcBuilding", "IfcBuildingStorey", "IfcWall")
    ] == [1, 2, 2, 4, 18]
    path = save(model, "merged.ifc")
    model = ifcopenshell.open(path)
    sizes = collections.Counter(round(v[0], 3) for v in volumes(model, model.by_type("IfcWall")).values())
    assert all(count % 2 == 0 for count in sizes.values()), "every wall twice, at its real size"


@pytest.mark.skipif(VERSION < (0, 8, 5), reason="can end Python on 0.8.4, as the guide says")
def test_merge_projects_keeps_what_is_in_both_files_twice():
    """Also the types, when one of each pair of elements is deleted. New ids for these do not touch the elements."""
    path, facts = house_file(bare=True)
    model = recipe(ifcopenshell.open(path), "MergeProjects", [path])
    assert [w.GlobalId for w in model.by_type("IfcWall")].count(facts["guids"]["south"]) == 2
    openings = lambda: [len(w.HasOpenings) for w in model.by_type("IfcWall") if w.GlobalId == facts["guids"]["south"]]
    assert sorted(openings()) == ([1, 2] if OLD else [1, 1])  # in memory, before 0.9
    model = ifcopenshell.open(save(model, "merged with itself.ifc"))
    assert openings() == [1, 1]

    def second_ones(cls):
        seen = set()
        return [e.id() for e in model.by_type(cls) if e.GlobalId in seen or seen.add(e.GlobalId)]

    for number in second_ones("IfcElement"):
        with contextlib.suppress(RuntimeError):  # some openings go with their wall
            api.root.remove_product(model, product=model.by_id(number))
    assert not second_ones("IfcElement") and len(second_ones("IfcWallType")) == 2
    elements = {e.GlobalId for e in model.by_type("IfcElement")}
    model = recipe(model, "RegenerateGlobalIds", True)
    assert not second_ones("IfcRoot") and elements == {e.GlobalId for e in model.by_type("IfcElement")}


def test_merge_projects_refuses_another_schema():
    with pytest.raises(Exception):
        recipe(build("IFC4", bare=True)[0], "MergeProjects", [house_file("IFC2X3", bare=True)[0]])


def test_migrate_keeps_elements_ids_and_shapes():
    path, _ = house_file("IFC2X3", bare=True)
    report = change(path, recipe(ifcopenshell.open(path), "Migrate", "IFC4"))
    assert (report["new"]["schema"], report["added"], report["deleted"]) == ("IFC4", 0, 0)
    assert not {"shape", "position"} & set(report["changes_by_kind"])


def test_migrate_loses_the_number_of_risers():
    model, _ = build("IFC2X3", bare=True)
    flight = api.root.create_entity(model, ifc_class="IfcStairFlight", name="Flight")
    flight.NumberOfRiser, flight.NumberOfTreads = 16, 15
    flight = named(recipe(model, "Migrate", "IFC4"), "Flight")
    assert (flight.NumberOfRisers, flight.NumberOfTreads) == (None, 15)


def test_convert_length_unit():
    def corner(model):
        k = 1 / unit_util.calculate_unit_scale(model)
        return geolocation.auto_xyz2enh(model, 10 * k, 0, 0)

    model, facts = build()  # has a currency
    if OLD:
        with pytest.raises(Exception):
            recipe(model, "ConvertLengthUnit", "METER")
        model, facts = build()
        units = model.by_type("IfcUnitAssignment")[0]
        units.Units = [u for u in units.Units if not u.is_a("IfcMonetaryUnit")]
    result = recipe(model, "ConvertLengthUnit", "METER")
    assert unit_util.calculate_unit_scale(result) == 1
    (context,) = result.by_type("IfcGeometricRepresentationContext", include_subtypes=False)
    assert context.Precision == pytest.approx(1e-5 if OLD else 1e-8), "in millimetres before, in metres now"
    with pytest.raises((TypeError, RuntimeError)):
        result.by_type("IfcGeometricRepresentationSubContext")[0].Precision = 1e-8
    assert corner(result) == pytest.approx(facts["map_corner"], abs=1e-3)
    report = change(house_file()[0], result)
    assert not {"shape", "position", "quantity", "property"} & set(report["changes_by_kind"])

    model, facts = build()
    units = model.by_type("IfcUnitAssignment")[0]
    units.Units = [u for u in units.Units if not u.is_a("IfcMonetaryUnit")]
    model.by_type("IfcProjectedCRS")[0].MapUnit = None
    assert np.abs(np.subtract(corner(recipe(model, "ConvertLengthUnit", "METER")), facts["map_corner"])).max() > 100


@pytest.mark.parametrize("unit", ["mm", "m"])
def test_offset_moves_the_building_on_the_map(unit):
    import ifcopenshell.api.georeference

    model, _ = build(unit=unit)
    k = 1000 if unit == "mm" else 1
    shift = [12.0 * k, -7.0 * k, 3.0 * k]
    where = lambda m: np.array(
        [
            geolocation.auto_xyz2enh(m, *placement_util.get_local_placement(w.ObjectPlacement)[:3, 3])
            for w in sorted(m.by_type("IfcWall"), key=lambda w: w.GlobalId)
        ]
    )
    before, new = where(model), geolocation.auto_xyz2enh(model, *[-s for s in shift])
    result = recipe(model, "OffsetObjectPlacements", *shift)
    assert np.abs(where(result) - before).max() > 10
    ifcopenshell.api.georeference.edit_georeferencing(
        result, coordinate_operation=dict(zip(("Eastings", "Northings", "OrthogonalHeight"), new))
    )
    assert np.abs(where(result) - before).max() < 1e-6


@pytest.mark.parametrize("unit", ["mm", "m"])
def test_coordinates_inside_the_shapes(unit):
    model, _ = build(unit=unit)
    k = 1000 if unit == "mm" else 1
    place = np.array([312_700.0 * k, 5_997_300.0 * k, 0.0])
    solids = lambda m: [s for s in m.by_type("IfcExtrudedAreaSolid") if s.Position]
    where = lambda m: np.array([s.Position.Location.Coordinates for s in solids(m)])
    before = where(model)
    for solid, at in zip(solids(model), before):
        point = model.create_entity("IfcCartesianPoint", (at + place).tolist())
        axes = solid.Position.Axis, solid.Position.RefDirection
        solid.Position = model.create_entity("IfcAxis2Placement3D", point, *axes)
    recipe(model, "OffsetObjectPlacements", *-place)
    assert np.abs(where(model) - before - place).max() < 1e-6, "it moves the placements, not what is in the shapes"
    result = recipe(model, "ResetAbsoluteCoordinates", "Geometry", False, 10_000 * k, *-place)
    assert np.abs(where(result) - before).max() < 1e-6


def test_purge_data_is_not_anonymising():
    model, _ = build()
    model.header.file_name.author = ("Erika Mustermann",)
    result = recipe(model, "PurgeData")
    assert not result.by_type("IfcPropertySet") and not result.by_type("IfcWallType")
    assert result.header.file_name.author == ("Erika Mustermann",) and result.by_type("IfcMapConversion")


def test_reassign_class_takes_the_whole_type_along():

    model, facts = build(bare=True)
    south = facts["guids"]["south"]
    api.root.reassign_class(model, product=model.by_guid(south), ifc_class="IfcCovering")
    assert len(model.by_type("IfcCovering")) == 7 and len(model.by_type("IfcWall")) == 2
    model, facts = build(bare=True)
    south = facts["guids"]["south"]
    api.type.unassign_type(model, related_objects=[model.by_guid(south)])
    api.root.reassign_class(model, product=model.by_guid(south), ifc_class="IfcCovering")
    assert len(model.by_type("IfcCovering")) == 1 and len(model.by_type("IfcWall")) == 8
    assert "FireRating" not in element_util.get_pset(model.by_guid(south), "Pset_WallCommon"), "no longer inherited"


def test_reassign_class_keeps_the_element():
    model, facts = build(bare=True)
    pump = model.by_guid(facts["guids"]["proxy"])
    api.pset.edit_pset(model, pset=api.pset.add_pset(model, product=pump, name="Vendor"), properties={"Model": "X1"})
    path = save(model, "proxy.ifc")
    api.root.reassign_class(model, product=pump, ifc_class="IfcFan")
    fan = model.by_guid(facts["guids"]["proxy"])
    assert fan.is_a("IfcFan") and element_util.get_pset(fan, "Vendor", "Model") == "X1"
    assert element_util.get_container(fan).Name == "Ground Floor"
    assert not {"shape", "position"} & set(change(path, model)["changes_by_kind"])
