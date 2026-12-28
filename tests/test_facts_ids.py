"""What ifc-ids/SKILL.md says about IfcTester is true. See test_facts_core.py."""

import json
import subprocess
import sys

import pytest
from common import SKILLS, VERSION, build, house_file
from ifctester import ids
from ifctester.ids import Attribute, Entity, Property, Restriction

import ifcopenshell
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.type
import ifcopenshell.api.unit
import ifcopenshell.util.element as element_util

api = ifcopenshell.api


def check(applicability, requirements, usage="required", model=None, version="IFC4", **options):
    """(status, number of elements it applied to, names of the elements that failed)"""
    spec = ids.Specification(name="rule", ifcVersion=[version])
    spec.set_usage(usage)
    spec.applicability, spec.requirements = applicability, requirements
    file = ids.Ids(title="t")
    file.specifications.append(spec)
    file.validate(model or ifcopenshell.open(house_file()[0]), **options)
    failed = {f["element"].Name for r in spec.requirements for f in r.failures}
    return spec.status, len(spec.applicable_entities), sorted(failed)


def rating(**more):
    return Property(propertySet="Pset_WallCommon", baseName="FireRating", dataType="IFCLABEL", **more)


def typo():
    return [
        Entity("IFCWALL"),
        Property(propertySet="Pset_WallComon", baseName="IsExternal", dataType="IFCBOOLEAN", value="true"),
    ]


def test_a_typo_in_the_filter_passes_unless_required():
    assert check(typo(), [rating()], "optional") == (True, 0, [])
    assert check(typo(), [rating()], "required") == (False, 0, [])


def test_prohibited_fails_when_something_applies():
    assert check([Entity("IFCBUILDINGELEMENTPROXY")], [], "prohibited")[:2] == (False, 1)
    assert check([Entity("IFCPILE")], [], "prohibited")[:2] == (True, 0)


def test_values_on_the_type_count():
    status, applied, failed = check([Entity("IFCWALL")], [rating()])
    assert (status, applied, failed) == (False, 9, ["Wall 1 West", "Wall G Inner"])


def test_class_names_have_no_subclasses():
    model, facts = build("IFC2X3", bare=True)
    api.type.unassign_type(model, related_objects=[model.by_guid(facts["guids"]["south"])])
    api.root.reassign_class(model, product=model.by_guid(facts["guids"]["south"]), ifc_class="IfcWallStandardCase")
    assert check([Entity("IFCWALL")], [], model=model, version="IFC2X3")[1] == 8
    both = Entity(Restriction(options={"enumeration": ["IFCWALL", "IFCWALLSTANDARDCASE"]}))
    assert check([both], [], model=model, version="IFC2X3")[1] == 9


def test_ifc2x3_elements_match_by_the_class_of_their_type():
    model, facts = build("IFC2X3")
    ducts = lambda: check([Entity("IFCDUCTSEGMENT")], [], "optional", model=model, version="IFC2X3")[1]
    assert check([Entity("IFCFLOWSEGMENT")], [], model=model, version="IFC2X3")[1] == 2 and ducts() == 0
    kind = api.root.create_entity(
        model, ifc_class="IfcDuctSegmentType", name="Round 200", predefined_type="RIGIDSEGMENT"
    )
    api.type.assign_type(model, related_objects=[model.by_guid(facts["guids"]["duct1"])], relating_type=kind)
    assert ducts() == 1
    api.root.reassign_class(model, product=model.by_guid(facts["guids"]["south"]), ifc_class="IfcWallStandardCase")
    walls = check([Entity("IFCWALL")], [], model=model, version="IFC2X3")[1]
    assert walls == (2 if VERSION < (0, 9, 0) else 9), "0.9 applies this to every class"


def width(**limits):
    return Property(
        propertySet="Qto_WallBaseQuantities",
        baseName="Width",
        dataType="IFCLENGTHMEASURE",
        value=Restriction(options=limits, base="double"),
    )


def test_quantities_are_compared_in_metres_but_attributes_in_file_units():
    walls = [
        Entity("IFCWALL"),
        Property(propertySet="Qto_WallBaseQuantities", baseName="Width", dataType="IFCLENGTHMEASURE"),
    ]
    assert check(walls, [width(minInclusive="0.05", maxInclusive="0.5")])[0] is True  # 300 mm is 0.3 m
    door = lambda low, high: check(
        [Entity("IFCDOOR")],
        [Attribute("OverallWidth", Restriction(options={"minInclusive": low, "maxInclusive": high}, base="double"))],
    )[0]
    assert door("800", "1100") is True and door("0.8", "1.1") is False
    assert door("1.1", "99999") is True, "a lower limit in metres accepts every door"


def test_the_xml_check_needs_no_network(tmp_path):
    walls, rules = ids.Specification(name="Walls", ifcVersion=["IFC4"]), ids.Ids(title="Walls")
    walls.applicability, walls.requirements, rules.specifications = [Entity("IFCWALL")], [rating()], [walls]
    rules.to_xml(str(tmp_path / "good.ids"))
    broken = (tmp_path / "good.ids").read_text(encoding="utf-8").replace("name>", "title>")
    (tmp_path / "bad.ids").write_text(broken, encoding="utf-8")
    code = """if True:
        import runpy, sys, urllib.parse
        def blocked(event, args):
            if event == "urllib.Request" and not args[0].startswith("file:"):
                print("asked", urllib.parse.urlsplit(args[0]).hostname, file=sys.stderr)
            if event in ("socket.getaddrinfo", "socket.connect"):
                raise OSError("no network")
        sys.addaudithook(blocked)
        sys.argv = sys.argv[1:]
        runpy.run_path(sys.argv[0], run_name="__main__")"""
    for name, valid in (("good", True), ("bad", False)):
        program = [str(SKILLS / "ifc-ids/scripts/prove_ids.py"), str(tmp_path / f"{name}.ids"), str(house_file()[0])]
        done = subprocess.run([sys.executable, "-c", code, *program], capture_output=True, encoding="utf-8")
        assert json.loads(done.stdout)["valid_file"] is valid, done.stderr[-500:]
        assert {line for line in done.stderr.splitlines() if line.startswith("asked")} <= {"asked www.w3.org"}


def test_patterns_match_the_whole_value():
    rated = [Entity("IFCWALL"), rating()]
    fits = lambda pattern: check(rated, [rating(value=Restriction(options={"pattern": pattern}))])[0]
    assert fits("F9") is False and fits("F[0-9]+") is True and fits("F90|F60") is True


def test_ifc_version_is_ignored_unless_asked():
    assert check([Entity("IFCWALL")], [], version="IFC2X3")[1] == 9
    assert check([Entity("IFCWALL")], [], version="IFC2X3", should_filter_version=True)[1] == 0


@pytest.mark.parametrize(
    "millimetres, limit, fails_at_the_top", [(700, "0.7", True), (2010, "2.01", True), (900, "0.9", False)]
)
def test_upper_limits_can_reject_the_value_on_the_limit(millimetres, limit, fails_at_the_top):
    model = ifcopenshell.file(schema="IFC4")
    api.root.create_entity(model, ifc_class="IfcProject", name="P")
    api.unit.assign_unit(model, units=[api.unit.add_si_unit(model, unit_type="LENGTHUNIT", prefix="MILLI")])
    wall = api.root.create_entity(model, ifc_class="IfcWall", name="W")
    quantities = api.pset.add_qto(model, product=wall, name="Qto_WallBaseQuantities")
    api.pset.edit_qto(model, qto=quantities, properties={"Width": float(millimetres)})
    passes = lambda **limits: check([Entity("IFCWALL")], [width(**limits)], model=model)[0]
    assert passes(maxInclusive=limit) is not fails_at_the_top
    assert passes(maxInclusive=limit + "001") and passes(minInclusive=limit)


def test_inherited_property_escapes_the_data_type_check():
    wrong_type = Property(propertySet="Pset_WallCommon", baseName="FireRating", dataType="IFCINTEGER")
    model, _ = build(bare=True)
    named = {w.Name: w for w in model.by_type("IfcWall")}
    assert "Wall G South" not in check([Entity("IFCWALL")], [wrong_type], model=model)[2], "set exists on wall and type"
    wall = named["Wall G South"]
    own = model.by_id(element_util.get_pset(wall, "Pset_WallCommon", should_inherit=False)["id"])
    api.pset.edit_pset(model, pset=own, properties={"FireRating": "F90"})
    assert "Wall G South" in check([Entity("IFCWALL")], [wrong_type], model=model)[2], "the wall's own value is checked"
