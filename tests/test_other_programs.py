"""snapshot.py, ifcs.py, check_model.py, example_house.py, prove_ids.py and anonymise.py."""

import json
import pathlib
import shutil
import struct
import subprocess
import sys
import zlib

import models
import numpy as np
import pytest
from common import SCHEMAS, SKILLS, TEMP, build, house_file, named, program, quiet, save

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.api.classification
import ifcopenshell.api.geometry
import ifcopenshell.api.owner
import ifcopenshell.api.pset
import ifcopenshell.validate

api = ifcopenshell.api


def command(*arguments, folder=None):
    done = subprocess.run(
        [sys.executable, *map(str, arguments)], capture_output=True, text=True, encoding="utf-8", cwd=folder
    )
    assert done.returncode in (0, 1) and "Traceback" not in done.stderr, done.stderr
    return done


# ---- ifc/scripts/snapshot.py ---------------------------------------------------------------------


def pixels(path):
    """Read a PNG with 8-bit RGB pixels, using nothing but the standard library."""
    data = pathlib.Path(path).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    at, packed = 8, b""
    while at < len(data):
        length, kind = struct.unpack(">I4s", data[at : at + 8])
        body = data[at + 8 : at + 8 + length]
        if kind == b"IHDR":
            width, height, depth, colour = struct.unpack(">IIBB", body[:10])
            assert (depth, colour) == (8, 2)
        packed += body if kind == b"IDAT" else b""
        at += 12 + length
    raw = np.frombuffer(zlib.decompress(packed), np.uint8).reshape(height, 1 + 3 * width)
    assert not raw[:, 0].any(), "rows are stored without filters"
    return raw[:, 1:].reshape(height, width, 3)


def picture(*options, model=None):
    out = TEMP / "picture.png"
    done = command(SKILLS / "ifc/scripts/snapshot.py", model or house_file()[0], out, "--size", "600x450", *options)
    assert done.returncode == 0, done.stderr
    return pixels(out), json.loads(done.stdout)


def share(image):
    """How much of the picture is not background."""
    return float((np.abs(image.astype(int) - image[0, 0].astype(int)).sum(2) > 30).mean())


def test_snapshot_draws_every_view():
    seen = set()
    for view in ("iso", "iso-back", "top", "south", "north", "east", "west", "30,20"):
        image, _ = picture("--view", view)
        assert image.shape == (450, 600, 3) and 0.15 < share(image) < 0.95, view
        seen.add(image.tobytes())
    assert len(seen) == 8


def test_snapshot_marks_and_filters():
    _, facts = house_file()
    plain, _ = picture("--view", "south")
    marked, _ = picture("--view", "south", "--mark", facts["guids"]["front_door"])
    changed = (plain != marked).any(2)
    rows, columns = np.where(changed)
    assert 0.002 < changed.mean() < 0.9
    only, _ = picture("--view", "top", "--only", "IfcColumn")
    everything, _ = picture("--view", "top")
    assert only.tobytes() != everything.tobytes()


def test_snapshot_cuts_a_floor_plan():
    whole, _ = picture("--view", "top")
    plan, _ = picture("--view", "top", "--storey", "Ground Floor", "--cut", "1.2")
    dark = lambda image: float((image.max(2) < 90).mean())
    assert dark(plan) > dark(whole) + 0.02, "cut walls are drawn dark"


# ---- ifc/scripts/ifcs.py (fast mode) -------------------------------------------------------------


def test_fast_mode(tmp_path):
    shutil.copy(house_file()[0], tmp_path / "model.ifc")
    scratch = tmp_path / ".ifc-skills"
    scratch.mkdir()
    shutil.copy(SKILLS / "ifc/scripts/ifcs.py", scratch)
    (scratch / "count.py").write_text("print(len(model.by_type('IfcWall')))", encoding="utf-8")
    run = lambda *a: command(".ifc-skills/ifcs.py", *a, folder=tmp_path)
    try:
        assert json.loads(run("open", "model.ifc").stdout)["ok"]
        assert run("exec", ".ifc-skills/count.py").stdout.strip() == "9"
        model = ifcopenshell.open(str(tmp_path / "model.ifc"))
        api.root.remove_product(model, product=named(model, "Wall G Inner"))
        model.write(str(tmp_path / "model.ifc"))
        again = run("exec", ".ifc-skills/count.py")
        assert again.stdout.strip() == "8" and '"reloaded": true' in again.stderr
    finally:
        assert json.loads(run("close").stdout)["stopped"]


# ---- ifc-create ----------------------------------------------------------------------------------


def builder(model):
    """Go on building in an existing model with the helpers from models.py."""
    b = models.Builder.__new__(models.Builder)
    b.m, b.schema, b.unit, b.k = model, model.schema, "mm", 1000.0
    b.body = next(c for c in model.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
    return b


def tiny_door(b, ground, first, guids):
    door = b.make("IfcDoor", "Tiny", ground, models.matrix(5, 4, 0))
    b.shape(door, api.geometry.add_door_representation(b.m, context=b.body, overall_width=0.9, overall_height=2.1))


def chair(b, storey, at, shape=True):
    element = b.make("IfcFurniture", "Chair", storey, at)
    return b.box(element, 0.5, 0.5, 0.9) if shape else element


M = models.matrix
MISTAKES = {
    "nothing": (None, set()),
    "a door in metres": (tiny_door, {"wrong size", "not in a wall", "schema"}),
    "a chair on no storey": (lambda b, g, f, i: chair(b, None, M(3, 3, 0)), {"no container"}),
    "a chair without a shape": (lambda b, g, f, i: chair(b, g, M(3, 3, 0), False), {"no shape"}),
    "a chair of the wrong storey": (lambda b, g, f, i: chair(b, f, M(3, 3, -6)), {"wrong height"}),
    "a storey without its elevation": (lambda b, g, f, i: setattr(f, "Elevation", 0.0), {"storey mismatch"}),
    "a window in no wall": (
        lambda b, g, f, i: b.box(b.make("IfcWindow", "W", g, M(3, 3, 1)), 1, 0.05, 1),
        {"not in a wall"},
    ),
    "an opening beside the wall": (
        lambda b, g, f, i: b.opening(b.m.by_guid(i["south"]), M(5, 3, 0), 1, 0.5, 1),
        {"hollow opening"},
    ),
    "a wall inside another": (lambda b, g, f, i: b.wall("Extra", g, M(2.6, 0, 0, 90), 4, 0.1), {"overlap"}),
    "two columns in one place": (
        lambda b, g, f, i: [b.box(b.make("IfcColumn", "C", g, M(3, 3, 0)), 0.3, 0.3, 2.7) for _ in "ab"],
        {"twice"},
    ),
    "a floating column": (
        lambda b, g, f, i: b.box(b.make("IfcColumn", "C", g, M(3, 3, 0.5)), 0.3, 0.3, 2.0),
        {"floating"},
    ),
    "a site outside the project": (lambda b, g, f, i: b.m.remove(b.m.by_type("IfcSite")[0].Decomposes[0]), {"schema"}),
}


@pytest.mark.parametrize("name", MISTAKES)
def test_check_model_finds_exactly_the_mistake(name):
    plant, expected = MISTAKES[name]
    model, facts = build(bare=True)
    if plant:
        storeys = {s.Name: s for s in model.by_type("IfcBuildingStorey")}
        plant(builder(model), storeys["Ground Floor"], storeys["First Floor"], facts["guids"])
    problems = quiet(program("ifc-create", "check_model").check, save(model, "mistake.ifc"))["problems"]
    assert set(problems) == expected, problems


@pytest.fixture(scope="module")
def example():
    path = TEMP / "example.ifc"
    command(SKILLS / "ifc-create/scripts/example_house.py", path)
    return str(path)


def test_example_house_is_sound(example):
    done = command(SKILLS / "ifc-create/scripts/check_model.py", example)
    report = json.loads(done.stdout)
    assert done.returncode == 0 and report["problems"] == {}
    assert report["schema_check"] == "attributes and all schema rules"
    rows, takeoff = program("ifc", "takeoff").takeoff(example, "IfcWall")
    assert (len(rows), takeoff["totals"]["measured Volume"]["total"]) == (9, pytest.approx(54.14, abs=0.02))


def polygon_area(points):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1]))) / 2


@pytest.mark.parametrize(
    "outline",
    [
        [(0, 0), (12, 0), (12, 5), (5, 5), (5, 9), (0, 9)],
        [(0, 0), (8, 0), (3, 6)],
        [(0, 0), (6, 0), (9, 4), (6, 8), (0, 8)],
    ],
    ids=["L-shape", "triangle", "five corners"],
)
def test_walls_around_any_outline_have_no_gap_and_no_overlap(outline, tmp_path):
    """The volume of mitred walls equals the area between the two outlines times the height."""
    import importlib.util

    from common import volumes

    spec = importlib.util.spec_from_file_location("example_house_copy", SKILLS / "ifc-create/scripts/example_house.py")
    house = importlib.util.module_from_spec(spec)
    quiet(spec.loader.exec_module, house)
    points = [(50.0 + x, float(y)) for x, y in outline]
    walls = house.outline_walls(
        points, 0.3, 2.5, 0.0, house.ground, house.external, [f"W{i}" for i in range(len(points))], None
    )
    total = sum(v[0] for v in volumes(house.model, walls).values())
    assert total == pytest.approx((polygon_area(points) - polygon_area(house.inset(points, 0.3))) * 2.5, rel=1e-6)


# ---- ifc-ids -------------------------------------------------------------------------------------


def rule_set():
    """(name, applies to, must have, usage, the verdict prove_ids must give)"""
    from ifctester.ids import Attribute, Classification, Entity, Material, PartOf, Property, Restriction

    wall = [Entity("IFCWALL")]
    outside = lambda pset: [
        *wall,
        Property(propertySet=pset, baseName="IsExternal", value="TRUE", dataType="IFCBOOLEAN"),
    ]
    fire = lambda name="FireRating", **k: Property(
        propertySet="Pset_WallCommon", baseName=name, dataType="IFCLABEL", **k
    )
    length = lambda name="Length", **k: Property(
        propertySet="Qto_WallBaseQuantities",
        baseName=name,
        dataType="IFCLENGTHMEASURE",
        value=Restriction(options=k, base="double"),
    )
    return [
        ("walls have a fire rating", wall, [fire()], "required", "proven"),
        ("misspelt filter", outside("Pset_WallComon"), [fire()], "optional", "untested"),
        ("misspelt requirement", wall, [fire("FireRatng")], "required", "only fails"),
        ("millimetres instead of metres", wall, [length(minInclusive="7000")], "required", "only fails"),
        ("length in metres", wall, [length(minInclusive="7")], "required", "proven"),
        ("width at most half a metre", wall, [length("Width", maxInclusive="0.5")], "required", "proven"),
        (
            "fire class from a list",
            wall,
            [fire(value=Restriction(options={"enumeration": ["F30", "F90"]}))],
            "required",
            "proven",
        ),
        (
            "pattern that accepts anything",
            wall,
            [fire(value=Restriction(options={"pattern": ".*"}))],
            "required",
            "toothless",
        ),
        ("doors have a name", [Entity("IFCDOOR")], [Attribute(name="Name")], "required", "proven"),
        ("walls have a material", wall, [Material()], "required", "proven"),
        (
            "columns are classified",
            [Entity("IFCCOLUMN")],
            [Classification(system="Uniclass 2015")],
            "required",
            "proven",
        ),
        (
            "walls stand on a storey",
            wall,
            [PartOf(name="IFCBUILDINGSTOREY", relation="IFCRELCONTAINEDINSPATIALSTRUCTURE")],
            "required",
            "proven",
        ),
        (
            "ducts are in a system",
            [Entity("IFCDUCTSEGMENT")],
            [PartOf(name="IFCDISTRIBUTIONSYSTEM", relation="IFCRELASSIGNSTOGROUP")],
            "required",
            "proven",
        ),
        ("no proxies", [Entity("IFCBUILDINGELEMENTPROXY")], [], "prohibited", "proven"),
        ("optional value", wall, [fire(value="F90", cardinality="optional")], "required", "proven"),
    ]


def test_prove_ids_verdicts():
    from ifctester import ids

    model, _ = build()
    system = api.classification.add_classification(model, classification="Uniclass 2015")
    api.classification.add_reference(
        model, products=[named(model, "Column C1")], identification="Ss_20_30", name="Columns", classification=system
    )
    file, expected = ids.Ids(title="Rules"), {}
    for name, applicability, requirements, usage, verdict in rule_set():
        spec = ids.Specification(name=name, ifcVersion=["IFC4"])
        spec.set_usage(usage)
        spec.applicability, spec.requirements = applicability, requirements
        file.specifications.append(spec)
        expected[name] = verdict
    rules, path = str(TEMP / "rules.ids"), save(model, "rules.ifc")
    file.to_xml(rules)
    before = pathlib.Path(path).read_bytes()
    report = quiet(program("ifc-ids", "prove_ids").prove, rules, path)
    assert {s["specification"]: s["verdict"] for s in report["specifications"]} == expected
    assert pathlib.Path(path).read_bytes() == before, "the model on disk is untouched"
    json.dumps(report)


def test_prove_ids_reports_a_broken_file():
    path = TEMP / "broken.ids"
    path.write_text("<ids>not an ids file</ids>")
    done = command(SKILLS / "ifc-ids/scripts/prove_ids.py", path, house_file()[0])
    assert done.returncode == 1 and json.loads(done.stdout)["valid_file"] is False


# ---- ifc-anonymise -------------------------------------------------------------------------------

SECRETS = (
    "Mustermann",
    "Erika",
    "erika@muster-architekten.de",
    "Architekturbüro Muster GmbH",
    "Hafenstraße 12",
    "18055",
    "Haus Müller",
    "+49 381 1234567",
    "Lindner",
    "server01",
    r"C:\Users",
)


def secret_house(schema):
    """The Test House with a person, an office, an address, a login, a phone number and a client in it."""
    model, facts = build(schema)
    header = model.header.file_name
    header.author, header.organization = ("Erika Mustermann",), ("Architekturbüro Muster GmbH",)
    header.name = r"C:\Users\erika\Projekte\Haus Müller.ifc"
    wall = model.by_guid(facts["guids"]["south"])
    api.pset.edit_pset(
        model,
        pset=api.pset.add_pset(model, product=wall, name="Company_Info"),
        properties={
            "Bearbeiter": "E. Mustermann",
            "Kontakt": "erika@muster-architekten.de",
            "Bauherr": "Familie Lindner",
            "Quelle": r"\\server01\projekte\2026\Haus.rvt",
            "Material": "Kalksandstein",
            "Bemerkung": "Rückfragen an Mustermann, Tel. +49 381 1234567",
        },
    )
    site = model.by_type("IfcSite")[0]
    site.RefLatitude, site.RefLongitude = (54, 5, 32, 640000), (12, 5, 56, 760000)
    site.SiteAddress = model.create_entity(
        "IfcPostalAddress", AddressLines=("Hafenstraße 12",), Town="Rostock", PostalCode="18055"
    )
    model.by_type("IfcPerson")[0].Addresses = (
        model.create_entity("IfcTelecomAddress", ElectronicMailAddresses=("erika@muster-architekten.de",)),
    )
    return save(model, f"secret-{schema}.ifc")


def schema_issues(path):
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(ifcopenshell.open(path), logger)
    return len(logger.statements)


@pytest.mark.parametrize("schema", SCHEMAS)
def test_anonymise_removes_everything_personal_and_nothing_else(schema):
    source, target = secret_house(schema), str(TEMP / f"shared-{schema}.ifc")
    original = pathlib.Path(source).read_bytes()
    report = program("ifc-anonymise", "anonymise").clean(
        source, target, terms=["Büro Müller=Office 1", "Lindner"], properties=["Bauherr"]
    )
    assert report["still_present"] == {} and report["before"] == report["after"]
    assert pathlib.Path(source).read_bytes() == original

    # An independent look, without the program's own search: every string of every entity, decoded.
    clean = ifcopenshell.open(target)
    header = clean.header.file_name
    texts = [str(e) for e in clean] + [
        str(header.name),
        str(header.author),
        str(header.organization),
        str(header.authorization),
    ]
    raw = pathlib.Path(target).read_text(encoding="utf-8")
    for secret in SECRETS:
        assert not [t for t in texts if secret.lower() in t.lower()] and secret not in raw, secret
    assert "Kalksandstein" in "".join(texts), "ordinary data stays"
    assert not (clean.by_type("IfcMapConversion") if schema != "IFC2X3" else ())

    changes = program("ifc", "compare").compare(source, target)
    assert (changes["added"], changes["deleted"]) == (0, 0)
    assert set(changes["changes_by_kind"]) <= {"attribute", "property", "part of"}, "shapes, types and materials stay"
    assert schema_issues(target) == schema_issues(source) == 0


def test_anonymise_can_keep_groups_and_change_ids():
    source = secret_house("IFC4")
    run = program("ifc-anonymise", "anonymise").clean
    report = run(source, str(TEMP / "kept.ifc"), keep=("location", "project"))
    kept = ifcopenshell.open(report["written"])
    assert kept.by_type("IfcMapConversion") and kept.by_type("IfcBuilding")[0].Name == "Haus Müller"
    assert not [e for e in kept.by_type("IfcPerson") if e.FamilyName == "Mustermann"]
    report = run(source, str(TEMP / "new-ids.ifc"), new_ids=True)
    ids = lambda path: {r.GlobalId for r in ifcopenshell.open(path).by_type("IfcRoot")}
    assert not ids(source) & ids(report["written"])
    assert set(json.loads(pathlib.Path(report["ids_file"]).read_text())) == ids(source)


def test_anonymise_on_the_command_line():
    source = secret_house("IFC4")
    tool = SKILLS / "ifc-anonymise/scripts/anonymise.py"
    found = json.loads(command(tool, "scan", source).stdout)
    assert {"people", "organisations", "addresses", "location", "project", "texts"} <= set(found["clean_removes"])
    assert found["you_decide"]["room names"]["different_values"] == 4
    done = command(tool, "clean", source, TEMP / "cli.ifc")
    assert done.returncode == 0 and json.loads(done.stdout)["still_present"] == {}
    refused = subprocess.run([sys.executable, str(tool), "clean", source, source], capture_output=True, text=True)
    assert refused.returncode != 0 and "original must stay" in refused.stderr
