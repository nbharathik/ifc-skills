"""What essentials.md says about IFC itself holds in the three schemas and in IfcOpenShell."""

import collections
import re
import zipfile

import pytest
from common import SKILL, TEMP, build

import ifcopenshell
import ifcopenshell.api.root
import ifcopenshell.api.type
import ifcopenshell.util.doc
import ifcopenshell.util.element as element_util
import ifcopenshell.util.unit as unit_util

TEXT = (SKILL / "essentials.md").read_text(encoding="utf-8")
OLD = ifcopenshell.version.startswith("0.8")
SCHEMAS = {s: ifcopenshell.ifcopenshell_wrapper.schema_by_name(s) for s in ("IFC2X3", "IFC4", "IFC4X3_ADD2")}


def tables(title):
    """The tables of a section: for each a list of rows, and for each row the text of its cells."""
    section = re.search(rf"^## {title}\n(.*?)(?=^## |\Z)", TEXT, re.M | re.S).group(1)
    blocks = re.findall(r"(?:^\|.*\n)+", section, re.M)
    return [[[c.strip() for c in line.strip("|").split("|")] for line in b.splitlines()[2:]] for b in blocks]


def entity(schema, name):
    try:
        return SCHEMAS[schema].declaration_by_name(name).as_entity()
    except RuntimeError:
        return None


def above(schema, name):
    """A class and all classes above it."""
    found, e = [], entity(schema, name)
    while e:
        found.append(e.name())
        e = e.supertype()
    return found


def attributes(schema, name):
    return {a.name() for a in entity(schema, name).all_attributes()}


def test_schemas_and_their_documentation():
    for version, text in tables("Schemas")[0]:
        version, link = version.strip("`"), re.search(r"\((https:[^)]+)\)", text).group(1)
        assert ifcopenshell.util.doc.get_entity_doc(version, "IfcWall")["spec_url"].startswith(link)
        assert ifcopenshell.file(schema=version).schema == version


def test_names_that_differ_between_schemas():
    for what, old, new in tables("Schemas")[1]:
        for name in re.findall(r"`(Ifc\w+)`", old):
            assert entity("IFC2X3", name) and not entity("IFC4X3_ADD2", name) or name.startswith("IfcFlow"), what
        for name in re.findall(r"`(Ifc\w+)`", new):
            assert not entity("IFC2X3", name) and entity("IFC4X3_ADD2", name), what
            assert bool(entity("IFC4", name)) == (name != "IfcBuiltElement")
    assert entity("IFC4", "IfcBuildingElement")
    for name in ("IfcWall", "IfcDoor", "IfcSpace"):
        assert [s for s in SCHEMAS if "PredefinedType" in attributes(s, name)] == ["IFC4", "IFC4X3_ADD2"]
    assert [s for s in SCHEMAS if "InteriorOrExteriorSpace" in attributes(s, "IfcSpace")] == ["IFC2X3"]


@pytest.mark.parametrize("schema", SCHEMAS)
def test_where_each_link_is_read(schema):
    """Every attribute in the table holds one of the links in its row, and every link is held by one of them."""
    holds = collections.defaultdict(set)
    for d in SCHEMAS[schema].declarations():
        for a in d.as_entity().all_inverse_attributes() if d.as_entity() else ():
            holds[a.name()].add(a.entity_reference().name())
    (table,) = tables("Objects and links")
    assert len(table) == 9
    for what, links, read in table:
        links = {link: set(above(schema, link)) for link in re.findall(r"`(\w+)`", links)}
        names = set(re.findall(r"`(\w+)`", read))
        if "IsTypedBy" in names:  # the type: one attribute in IFC2X3, another one from IFC4 on
            names.remove("IsTypedBy" if schema == "IFC2X3" else "IsDefinedBy")
        assert all(any(holds[n] & classes for n in names) for classes in links.values()), what
        assert all(any(holds[n] & classes for classes in links.values()) for n in names), what


@pytest.mark.parametrize("schema", SCHEMAS)
def test_what_has_a_global_id(schema):
    for name in ("IfcElement", "IfcSpace", "IfcBuildingStorey", "IfcWallType", "IfcPropertySet", "IfcRelAggregates"):
        assert "IfcRoot" in above(schema, name)
    for name in ("IfcMaterial", "IfcPropertySingleValue", "IfcCartesianPoint"):
        assert entity(schema, name) and "IfcRoot" not in above(schema, name)


def test_a_global_id_stays_when_the_file_is_saved_again():
    model, _ = build()
    before = {e.GlobalId for e in model.by_type("IfcRoot")}
    path = str(TEMP / "again.ifc")
    model.write(path)
    assert {e.GlobalId for e in ifcopenshell.open(path).by_type("IfcRoot")} == before
    assert {len(i) for i in before} == {22}


def test_bridges_roads_and_ports_take_the_place_of_the_building():
    for name in ("IfcBuilding", "IfcBridge", "IfcRoad", "IfcRailway", "IfcMarineFacility"):
        assert "IfcFacility" in above("IFC4X3_ADD2", name)
    assert "IfcFacilityPart" in above("IFC4X3_ADD2", "IfcBridgePart")
    assert "IfcSpatialStructureElement" in above("IFC4X3_ADD2", "IfcBridgePart")


def test_user_defined_kinds_are_free_text():
    model = ifcopenshell.file(schema="IFC4")
    wall = ifcopenshell.api.root.create_entity(model, ifc_class="IfcWall", predefined_type="Glass wall")
    assert (wall.PredefinedType, wall.ObjectType) == ("USERDEFINED", "Glass wall")
    assert element_util.get_predefined_type(wall) == "Glass wall"
    kind = ifcopenshell.api.root.create_entity(model, ifc_class="IfcWallType", predefined_type="Green wall")
    assert (kind.PredefinedType, kind.ElementType) == ("USERDEFINED", "Green wall")
    other = ifcopenshell.api.root.create_entity(model, ifc_class="IfcWall")
    ifcopenshell.api.type.assign_type(model, related_objects=[other], relating_type=kind)
    assert element_util.get_predefined_type(other) == "Green wall"
    for name in ("CEILING", "FLOORING", "CLADDING"):
        for schema in SCHEMAS.values():
            assert name in schema.declaration_by_name("IfcCoveringTypeEnum").as_enumeration_type().enumeration_items()
    assert all("HasPropertySets" in attributes(s, "IfcWallType") for s in SCHEMAS)


def test_how_each_kind_of_property_comes_back():
    model = ifcopenshell.file(schema="IFC4")
    wall = ifcopenshell.api.root.create_entity(model, ifc_class="IfcWall")
    a, b = (model.create_entity("IfcLabel", x) for x in "ab")
    one, two = (model.create_entity("IfcReal", x) for x in (1.0, 2.0))
    single = model.create_entity("IfcPropertySingleValue", Name="Inner", NominalValue=a)
    person = model.create_entity("IfcPerson", FamilyName="N")
    kinds = {
        "Single": ("IfcPropertySingleValue", {"NominalValue": a}),
        "Enumeration": ("IfcPropertyEnumeratedValue", {"EnumerationValues": [a, b]}),
        "List": ("IfcPropertyListValue", {"ListValues": [a, b]}),
        "Range": ("IfcPropertyBoundedValue", {"UpperBoundValue": two, "LowerBoundValue": one}),
        "Table": ("IfcPropertyTableValue", {"DefiningValues": [one], "DefinedValues": [two]}),
        "Complex": ("IfcComplexProperty", {"UsageName": "u", "HasProperties": [single]}),
        "Reference": ("IfcPropertyReferenceValue", {"PropertyReference": person}),
    }
    made = [model.create_entity(cls, Name=name, **values) for name, (cls, values) in kinds.items()]
    pset = model.create_entity("IfcPropertySet", ifcopenshell.guid.new(), Name="Ours", HasProperties=made)
    model.create_entity("IfcRelDefinesByProperties", ifcopenshell.guid.new(), None, None, None, [wall], pset)
    found = element_util.get_psets(wall)["Ours"]
    assert found["Single"] == "a" and found["Enumeration"] == found["List"] == ["a", "b"]
    assert all(isinstance(found[name], dict) for name in ("Range", "Table", "Complex"))
    assert "Reference" not in found


def test_units_and_materials():
    unit = unit_util.get_project_unit(build(unit="mm")[0], "LENGTHUNIT")
    assert (unit.Name, unit.Prefix) == ("METRE", "MILLI")
    for name in ("IfcMaterialProfileSet", "IfcMaterialConstituentSet"):
        assert [s for s in SCHEMAS if entity(s, name)] == ["IFC4", "IFC4X3_ADD2"]
    for name in ("Length", "Area", "Volume", "Weight", "Count", "Time"):
        assert all(entity(s, f"IfcQuantity{name}") for s in SCHEMAS)
    assert [s for s in SCHEMAS if entity(s, "IfcQuantityNumber")] == ["IFC4X3_ADD2"]


@pytest.mark.parametrize("schema", SCHEMAS)
def test_holes_are_elements_and_grids_are_not(schema):
    assert "IfcElement" in above(schema, "IfcOpeningElement")
    for name in ("IfcGrid", "IfcAnnotation", "IfcStructuralMember", "IfcDistributionPort", "IfcSpace"):
        assert entity(schema, name) and "IfcElement" not in above(schema, name)


def test_which_forms_of_a_file_open():
    path = TEMP / "forms.ifc"
    build()[0].write(str(path))
    with zipfile.ZipFile(TEMP / "forms.ifczip", "w") as archive:
        archive.write(path, "forms.ifc")
    assert ifcopenshell.open(str(TEMP / "forms.ifczip")).by_type("IfcWall")
    xml = TEMP / "forms.ifcxml"
    xml.write_text('<?xml version="1.0"?><ifcXML xmlns="http://www.buildingsmart-tech.org/ifcXML/IFC4/Add2"/>')
    with pytest.raises((RuntimeError, NotImplementedError)):
        ifcopenshell.open(str(xml))


def test_basic_calls():
    path = str(TEMP / "calls.ifc")
    build()[0].write(path)
    model = ifcopenshell.open(path)
    walls, doors = model.by_type("IfcWall"), model.by_type("IfcDoor")
    assert type(walls) is type(doors) is (list if OLD else tuple)
    assert len([*walls, *doors]) == len(walls) + len(doors) > 2
    wall = model.by_guid(walls[0].GlobalId)
    assert wall == walls[0] and wall.is_a().startswith("IfcWall") and wall.is_a("IfcElement")
    assert wall.get_info()["GlobalId"] == wall.GlobalId
    assert any(link.is_a("IfcRelContainedInSpatialStructure") for link in model.get_inverse(wall))
    storey = model.by_type("IfcBuildingStorey")[0]
    with pytest.raises(AttributeError):
        storey.HasOpenings
    assert getattr(storey, "HasOpenings", ()) == ()
    header = model.header
    assert header.file_name.originating_system is not None and header.file_name.time_stamp
    assert len(header.file_name.author) and len(header.file_description.description)
