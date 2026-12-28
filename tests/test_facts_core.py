"""What the guides say about IfcOpenShell is true for the installed version.

The guides warn about traps in the library. When one of these tests fails after an upgrade,
the library has changed: correct the sentence in the guide named in the test, then the test.
"""

import collections
import logging
import os
import subprocess
import sys

import numpy as np
import pytest
from common import (
    TEMP, VERSION, add_ring, bench, build, cut_cabinets, drawn, house_file, named, quiet, rectangle, save, volumes,
)

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.api.pset
import ifcopenshell.api.root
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
FASTER = "hybrid-cgal-simple-opencascade"


def empty(schema="IFC4"):
    model = ifcopenshell.file(schema=schema)
    api.root.create_entity(model, ifc_class="IfcProject", name="Empty")
    return model


def python(code):
    """Run code in its own process, for things that may end Python."""
    return subprocess.run(
        [sys.executable, "-W", "ignore", "-c", code], capture_output=True, text=True, encoding="utf-8"
    )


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
    return program("ifc", "compare").compare(old, new, **options)


# ---- ifc/SKILL.md --------------------------------------------------------------------------------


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
    model, facts = build()
    elements = [e for e in model.by_type("IfcElement") if e.Representation]
    normal = volumes(model, elements)
    fast = volumes(model, elements, {"circle-segments": 64}, geometry_library="hybrid-cgal-simple-opencascade")
    assert len(normal) == len(elements) and normal.keys() == fast.keys()
    for guid in normal:
        assert fast[guid][0] == pytest.approx(normal[guid][0], rel=0.01) and np.allclose(
            fast[guid][1], normal[guid][1], atol=2e-3
        )
    duct, true = facts["guids"]["duct1"], np.pi * 0.1**2 * 2.0
    coarse = volumes(
        model, [model.by_guid(duct)], {"circle-segments": 16}, geometry_library="hybrid-cgal-simple-opencascade"
    )
    assert coarse[duct][0] == pytest.approx(true * 0.9745, rel=1e-3) and fast[duct][0] == pytest.approx(true, rel=2e-3)


@pytest.mark.parametrize("threads, wrong", [(1, 2.3), (2, 1.0), (4, 1.0)])
def test_fast_engine_doubles_or_loses_solids_next_to_one_it_cannot_draw(threads, wrong):
    """A cube of 1 m3 and a revolved part of 0.3 m3: with one thread the cube is there twice, with more the revolved
    part is missing. This is why the programs have shapes()."""
    b = bench()
    element = drawn(b, "IfcBuildingElementProxy", "Mixed", rectangle(0, 0, 1, 1), height=1.0)
    add_ring(b, element)
    b.done()
    assert volumes(b.m, [element])[element.GlobalId][0] == pytest.approx(1.3, abs=0.005)
    assert volumes(b.m, [element], geometry_library=FASTER)[element.GlobalId][0] == pytest.approx(2.3, abs=0.005)
    settings = ifcopenshell.geom.settings()
    iterator = ifcopenshell.geom.iterator(settings, b.m, threads, include=[element], geometry_library=FASTER)
    assert iterator.initialize()
    shape = iterator.get()
    assert shape_util.get_volume(shape.geometry) == pytest.approx(wrong, abs=0.005)


@pytest.mark.parametrize("whole", [False, True], ids=["own opening", "opening of the whole"])
@pytest.mark.parametrize("world, others, engine, given", [
    (False, 0, FASTER, [0.0]),
    (False, 1, FASTER, [0.0, 0.5]),
    (False, 1, "opencascade", [0.5, 0.5]),
    (False, 0, "opencascade", [0.5]),
    (True, 0, FASTER, [0.5]),
    (True, 1, FASTER, [0.5]),
    (True, 1, "opencascade", [0.5]),
])
def test_iterator_loses_or_repeats_elements_with_an_opening(whole, world, others, engine, given):
    """Only without use-world-coords, and only if the shape comes from a type. This is why the guide asks for world
    coordinates, and why shapes() gives elements with openings to the default engine."""
    b = bench()
    cabinets = cut_cabinets(b, 1 + others, whole)
    b.done()
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", world)
    iterator = ifcopenshell.geom.iterator(settings, b.m, 2, include=cabinets[:1], geometry_library=engine)
    found, more = [], iterator.initialize()
    while more:
        shape = iterator.get()
        found.append(round(shape_util.get_volume(shape.geometry), 3) if shape.geometry.faces else 0.0)
        more = iterator.next()
    assert sorted(found) == given


def test_default_engine_is_wrong_on_surface_models_with_faces_turned_round():
    b = bench()
    corners = [
        b.m.create_entity("IfcCartesianPoint", [float(v * b.k) for v in (x, y, z)])
        for z in (0, 1) for x, y in rectangle(0, 0, 1, 1)
    ]
    sides = [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    sides[1] = sides[1][::-1]  # the top
    faces = [
        b.m.create_entity("IfcFace", [b.m.create_entity(
            "IfcFaceOuterBound", b.m.create_entity("IfcPolyLoop", [corners[i] for i in side]), True
        )])
        for side in sides
    ]
    surface = b.m.create_entity("IfcFaceBasedSurfaceModel", [b.m.create_entity("IfcConnectedFaceSet", faces)])
    cube = b.make("IfcBuildingElementProxy", "Cube", b.storey, np.eye(4))
    b.shape(cube, b.m.create_entity("IfcShapeRepresentation", b.body, "Body", "SurfaceModel", [surface]))
    b.done()
    default, fast = (volumes(b.m, [cube], **k)[cube.GlobalId][0] for k in ({}, {"geometry_library": FASTER}))
    assert (default, fast) == (pytest.approx(1 / 3), pytest.approx(1.0))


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


def test_release_candidates_cannot_be_opened():
    path = TEMP / "rc.ifc"
    path.write_text(
        "ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION((''),'2;1');\nFILE_NAME('','',(''),(''),'','','');\n"
        "FILE_SCHEMA(('IFC4X3_RC2'));\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
    )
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
        assert "Pset_WallCommon" in ifcopenshell.util.pset.get_template(schema).get_applicable_names("IfcWall")
        with pytest.raises(Exception):
            doc.get_entity_doc(schema, "IfcWallThing")
    wall = ifcopenshell.ifcopenshell_wrapper.schema_by_name("IFC4").declaration_by_name("IfcWall")
    assert wall.supertype().name() == "IfcBuildingElement"
    assert {s.name() for s in wall.subtypes()} == {"IfcWallStandardCase", "IfcWallElementedCase"}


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


# ---- ifc/editing.md ------------------------------------------------------------------------------


@pytest.mark.parametrize("schema", ["IFC2X3", "IFC4"])
def test_shared_property_sets(schema):
    model, _ = build(schema, bare=True)
    walls = model.by_type("IfcWall")[:3]
    value = lambda: [element_util.get_pset(w, "Shared", "Code") for w in walls]
    pset = api.pset.add_pset(model, product=walls[0], name="Shared")
    api.pset.edit_pset(model, pset=pset, properties={"Code": "old"})
    next(
        r for r in model.by_type("IfcRelDefinesByProperties") if r.RelatingPropertyDefinition == pset
    ).RelatedObjects = walls
    again = api.pset.add_pset(model, product=walls[0], name="Shared")
    assert again == pset, "add_pset returns the shared set"
    api.pset.edit_pset(model, pset=again, properties={"Code": "new"})
    assert value() == ["new"] * 3, "all of them changed"
    api.pset.unshare_pset(model, products=[walls[0]], pset=pset)
    own = model.by_id(element_util.get_pset(walls[0], "Shared")["id"])
    api.pset.edit_pset(model, pset=own, properties={"Code": "mine"})
    assert value() == ["mine", "new", "new"]


# ---- ifc/comparing.md ----------------------------------------------------------------------------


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


# ---- ifc/takeoff.md ------------------------------------------------------------------------------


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

    rows, _ = program("ifc", "takeoff").takeoff(save(model, "layers.ifc"), "IfcWall")
    assert next(r for r in rows if r["name"] == "Wall 1 North")["measured Area"] == pytest.approx(27.0, abs=0.01)


# ---- ifc/cleaning.md -----------------------------------------------------------------------------


def test_merge_duplicate_types():
    types = lambda m: sorted(t.Name for t in m.by_type("IfcWallType"))
    assert types(recipe(build(bare=True)[0], "MergeDuplicateTypes", "Name", False)) == ["EXT-300", "INT-100"]
    assert len(types(recipe(build(bare=True)[0], "MergeDuplicateTypes"))) == 1, "types without a Tag are all merged"
    model, _ = build(bare=True)
    copy = api.root.copy_class(model, product=named(model, "INT-100", "IfcWallType"))
    copy.Name = "INT-100"
    assert types(recipe(model, "MergeDuplicateTypes", "Name", False)) == ["EXT-300", "INT-100"]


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
    import models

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
    assert (
        report["changed"] == 0 and not report["warnings"] and report["old"]["map_origin"] == report["new"]["map_origin"]
    )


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


def test_merge_projects_refuses_another_schema():
    with pytest.raises(Exception):
        recipe(build("IFC4", bare=True)[0], "MergeProjects", [house_file("IFC2X3", bare=True)[0]])


def test_migrate_keeps_elements_ids_and_shapes():
    path, _ = house_file("IFC2X3", bare=True)
    report = change(path, recipe(ifcopenshell.open(path), "Migrate", "IFC4"))
    assert (report["new"]["schema"], report["added"], report["deleted"]) == ("IFC4", 0, 0)
    assert not {"shape", "position"} & set(report["changes_by_kind"])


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
