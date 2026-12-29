"""What the guides for single jobs say about IfcOpenShell is true: spreadsheets, issues,
georeferencing, systems, schedules, costs and clashes. See the note in test_facts_core.py.
"""

import csv
import zipfile

import numpy as np
import pytest
from common import SKILLS, TEMP, VERSION, build, house_file, named, quiet

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.api.control
import ifcopenshell.api.cost
import ifcopenshell.api.georeference
import ifcopenshell.api.pset
import ifcopenshell.api.unit
import ifcopenshell.geom
import ifcopenshell.util.cost
import ifcopenshell.util.element as element_util
import ifcopenshell.util.geolocation as geolocation
import ifcopenshell.util.system as system_util

quiet(__import__, "ifcopenshell.api.sequence")
import ifcopenshell.util.date
import ifcopenshell.util.sequence as sequence_util

api = ifcopenshell.api
OLD = VERSION < (0, 9, 0)

# ---- ifc/exporting.md ----------------------------------------------------------------------------

COLUMNS = ["Name", "type.Name", "storey.Name", "Pset_WallCommon.FireRating", "Pset_WallCommon.ThermalTransmittance"]


def sheet(edit=lambda rows: None, columns=COLUMNS, delimiter=","):
    """Export the walls, change some cells, import the sheet, return the model and what was printed."""
    import contextlib, io, ifccsv

    model, _ = build(bare=True)
    path = TEMP / "sheet.csv"
    quiet(ifccsv.IfcCsv().export, model, model.by_type("IfcWall"), list(columns), output=str(path), format="csv")
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    edit(rows)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, rows[0], delimiter=delimiter)
        writer.writeheader()
        writer.writerows(rows)
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            ifccsv.IfcCsv().Import(model, str(path))
    except Exception as error:
        return model, rows, error
    return model, rows, out.getvalue()


def row_of(rows, name):
    return next(r for r in rows if r["Name"] == name)


def test_export_changes_the_list_it_is_given():
    import ifccsv

    model, _ = build(bare=True)
    columns = ["Name"]
    quiet(ifccsv.IfcCsv().export, model, model.by_type("IfcWall"), columns, output=str(TEMP / "x.csv"), format="csv")
    assert columns == ["GlobalId", "Name"]


def test_column_keys():
    import ifcopenshell.util.selector as selector

    model, facts = build()
    wall = model.by_guid(facts["guids"]["south"])
    values = {
        k: str(selector.get_element_value(wall, k))
        for k in (
            "predefined_type",
            "building.Name",
            "parent.Name",
            "material.Name",
            "Qto_WallBaseQuantities.NetSideArea",
            "x",
            "y",
            "z",
            "easting",
            "northing",
            "elevation",
        )
    }
    assert values["predefined_type"] == "STANDARD" and values["building.Name"] == "Haus Müller"
    assert values["parent.Name"] == "Ground Floor" and values["material.Name"] == "EXT-300"
    assert float(values["Qto_WallBaseQuantities.NetSideArea"]) == pytest.approx(24.9)
    assert [float(values[k]) for k in ("easting", "northing", "elevation")] == pytest.approx([312700, 5997300, 14])


def test_materials_and_storeys_that_look_empty():
    import ifcopenshell.util.selector as selector

    model, _ = build(bare=True)
    value = selector.get_element_value
    pump, storey = named(model, "Heat pump"), named(model, "Ground Floor", "IfcBuildingStorey")
    both = model.create_entity("IfcMaterialList", [api.material.add_material(model, name=n) for n in ("Steel", "Glass")])
    model.create_entity(
        "IfcRelAssociatesMaterial", ifcopenshell.guid.new(), RelatedObjects=[pump], RelatingMaterial=both
    )
    assert not value(pump, "material.Name") and value(pump, "materials.Name") == ["Steel", "Glass"]
    room = api.root.create_entity(model, ifc_class="IfcSpace", name="Room")
    api.aggregate.assign_object(model, products=[room], relating_object=storey)
    assert value(room, "parent.Name") == "Ground Floor"
    assert value(room, "storey.Name") == (None if VERSION < (0, 8, 5) else "Ground Floor")


def test_csv_of_ifccsv():
    import ifccsv

    def lines(headers):
        columns = ["Name", "Pset_WallCommon.IsExternal"]
        quiet(ifccsv.IfcCsv().export, model, walls, columns, headers=headers, output=str(path), format="csv")
        return path.read_text(encoding="utf-8").splitlines()

    model, _ = build(bare=True)
    walls, path = model.by_type("IfcWall"), TEMP / "plain.csv"
    assert lines(["Wall", "External"])[0] == "GlobalId,Wall,External", "and no mark for Excel in front"
    assert {line.split(",")[2] for line in lines(["Wall", "External"])[1:]} == {"YES", "NO"}
    assert lines(["GlobalId", "Wall", "External"])[0] == "GlobalId,GlobalId,Wall", "the headings have moved"


def test_separator_of_a_returned_sheet():
    for first_line, expected in (
        ("GlobalId;Name;Volume, net", ";"), ("GlobalId;Volume, net", ";"), ("GlobalId,Name", ","), ("GlobalId\tName", "\t")
    ):
        assert max(";,\t", key=first_line.count) == expected
    assert 'max(";,\\t", key=first_line.count)' in (SKILLS / "ifc/exporting.md").read_text(encoding="utf-8")


def test_the_text_no_is_written_as_true():
    model, _ = build(bare=True)
    wall = named(model, "Wall G South")
    pset = api.pset.add_pset(model, product=wall, name="Pset_WallCommon")
    api.pset.edit_pset(model, pset=pset, properties={"IsExternal": "NO", "LoadBearing": "FALSE"})
    values = element_util.get_pset(wall, "Pset_WallCommon")
    assert values["IsExternal"] is True and values["LoadBearing"] is True


def test_unedited_sheet_copies_type_values_onto_elements():
    model, _, _ = sheet()
    own = element_util.get_psets(named(model, "Wall G South"), should_inherit=False)["Pset_WallCommon"]
    assert own["ThermalTransmittance"] == pytest.approx(0.24)


def test_emptied_cell_hides_the_inherited_value():
    model, _, _ = sheet(lambda rows: row_of(rows, "Wall G South").update({"Pset_WallCommon.FireRating": ""}))
    assert not element_util.get_pset(named(model, "Wall G South"), "Pset_WallCommon", "FireRating")
    assert element_util.get_pset(named(model, "Wall G North"), "Pset_WallCommon", "FireRating") == "F90"


@pytest.mark.parametrize(
    "column, ifc_class, old",
    [("storey.Name", "IfcBuildingStorey", "Ground Floor"), ("type.Name", "IfcWallType", "EXT-300")],
)
def test_editing_a_storey_or_type_cell_renames_it_for_everyone(column, ifc_class, old):
    def edit(rows):
        [r for r in rows if r[column] == old][-1][column] = "Edited"  # the last row wins

    model, _, _ = sheet(edit)
    names = [e.Name for e in model.by_type(ifc_class)]
    assert "Edited" in names and old not in names


def test_decimal_comma_stops_halfway():
    def edit(rows):
        for row in rows:
            row["Name"] += " x"
        rows[4]["Pset_WallCommon.ThermalTransmittance"] = "0,31"

    model, rows, result = sheet(edit)
    assert isinstance(result, Exception)
    renamed = [r["GlobalId"] for r in rows if model.by_guid(r["GlobalId"]).Name.endswith(" x")]
    assert 4 <= len(renamed) < 9, "the rows before the error are already changed"


def test_columns_with_count_or_material_are_skipped():
    """Country contains the word count, so its column is ignored."""
    import ifccsv

    model, _ = build(bare=True)
    walls = model.by_type("IfcWall")
    for wall in walls:
        pset = api.pset.add_pset(model, product=wall, name="Vendor")
        api.pset.edit_pset(model, pset=pset, properties={"Country": "DE", "Colour": "white"})
    path = TEMP / "vendor.csv"
    quiet(ifccsv.IfcCsv().export, model, walls, ["Vendor.Country", "Vendor.Colour"], output=str(path), format="csv")
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, rows[0])
        writer.writeheader()
        writer.writerows({**row, "Vendor.Country": "FR", "Vendor.Colour": "red"} for row in rows)
    quiet(ifccsv.IfcCsv().Import, model, str(path))
    values = [element_util.get_pset(w, "Vendor") for w in model.by_type("IfcWall")]
    assert {(v["Country"], v["Colour"]) for v in values} == {("DE", "red")}


def test_semicolon_sheet_changes_nothing():
    model, _, printed = sheet(lambda rows: [r.update(Name="X") for r in rows], delimiter=";")
    assert isinstance(printed, str) and "not found" in printed
    assert not [w for w in model.by_type("IfcWall") if w.Name == "X"]


# ---- ifc/issues.md -------------------------------------------------------------------------------


def test_add_comment_does_nothing():
    import bcf.v2.bcfxml, bcf.v2.model

    file = bcf.v2.bcfxml.BcfXml.create_new("P")
    topic = file.add_topic("t", "d", "a@example.com")
    before = len(topic.comments)
    comment = bcf.v2.model.Comment(guid="1", author="a", comment="hello", date=None)
    try:
        file.add_comment(topic, comment)
    except TypeError:
        file.add_comment(comment, topic)
    assert len(topic.comments) == before


def test_add_viewpoint_aims_at_the_placement():
    import bcf.v2.bcfxml

    model, _ = build(bare=True)
    wall = named(model, "Wall G North")  # its placement is one end, 5 m from the middle
    topic = bcf.v2.bcfxml.BcfXml.create_new("P").add_topic("t", "d", "a@example.com")
    for view in (
        topic.add_viewpoint(wall),
        topic.add_viewpoint_from_point_and_guids(np.array([0.0, 7.7, 0.0]), wall.GlobalId),
    ):
        info = view.visualization_info
        eye = (info.perspective_camera or info.orthogonal_camera).camera_view_point
        assert (eye.x, eye.y, eye.z) == pytest.approx((5.0, 12.7, 5.0)), "both work in metres from the placement"


def test_files_without_a_version_entry():
    import bcf.bcfxml, bcf.v2.bcfxml

    file = bcf.v2.bcfxml.BcfXml.create_new("P")
    file.add_topic("Old issue", "d", "a@example.com")
    file.save(TEMP / "new.bcfzip")
    with zipfile.ZipFile(TEMP / "new.bcfzip") as source, zipfile.ZipFile(TEMP / "old.bcfzip", "w") as target:
        for name in source.namelist():
            if name != "bcf.version":
                target.writestr(name, source.read(name))
    with pytest.raises(KeyError):
        bcf.bcfxml.load(TEMP / "old.bcfzip")
    archive = zipfile.ZipFile(TEMP / "old.bcfzip")
    markup = [n for n in archive.namelist() if n.endswith("markup.bcf")]
    assert len(markup) == 1 and b"Old issue" in archive.read(markup[0])


def test_ifctester_writes_one_issue_per_element():
    import bcf.bcfxml
    from ifctester import ids, reporter

    model, _ = build(bare=True)
    spec = ids.Specification(name="rule", ifcVersion=["IFC4"])
    spec.set_usage("required")
    spec.applicability = [ids.Entity("IFCWALL")]
    spec.requirements = [ids.Property(propertySet="Pset_WallCommon", baseName="FireRating", dataType="IFCLABEL")]
    file = ids.Ids(title="t")
    file.specifications.append(spec)
    file.validate(model)
    report = reporter.Bcf(file)
    report.report()
    report.to_file(str(TEMP / "tester.bcfzip"))
    assert len(bcf.bcfxml.load(TEMP / "tester.bcfzip").topics) == 2


# ---- ifc/georeferencing.md -----------------------------------------------------------------------


def test_without_georeferencing_numbers_come_back_unchanged():
    model, _ = build(bare=True)
    assert tuple(geolocation.auto_xyz2enh(model, 1.0, 2.0, 3.0)) == (1.0, 2.0, 3.0)
    assert geolocation.get_helmert_transformation_parameters(model) is None


@pytest.mark.parametrize("unit", ["mm", "m"])
def test_known_point(unit):
    model, facts = build(unit=unit)
    k = 1000 if unit == "mm" else 1
    assert geolocation.auto_xyz2enh(model, 10.0 * k, 0, 0) == pytest.approx(facts["map_corner"], abs=1e-4)
    assert geolocation.get_grid_north(model) == pytest.approx(-30), "the angle in the guide is 30"
    assert geolocation.get_true_north(model) == pytest.approx(0)
    known = geolocation.get_helmert_transformation_parameters(model)
    assert (known.e, known.n, known.h, known.scale) == pytest.approx((312700, 5997300, 14, 1 / k))


def test_north_is_anticlockwise_from_the_y_axis():
    """True north 45 degrees to the left of the model's y axis."""
    model, _ = build(bare=True)
    (context,) = model.by_type("IfcGeometricRepresentationContext", include_subtypes=False)
    context.TrueNorth = model.create_entity("IfcDirection", (-1.0, 1.0))
    assert geolocation.get_true_north(model) == pytest.approx(45)


def test_coordinate_system_in_feet():
    import pyproj

    assert "foot" in pyproj.CRS("EPSG:2263").axis_info[0].unit_name  # New York
    model, _ = build(unit="m", bare=True)
    foot = api.unit.add_conversion_based_unit(model, name="foot")
    api.georeference.add_georeferencing(model)
    api.georeference.edit_georeferencing(
        model, projected_crs={"Name": "EPSG:2263", "MapUnit": foot},
        coordinate_operation={"Eastings": 980000.0, "Northings": 190000.0, "OrthogonalHeight": 0.0, "Scale": 1 / 0.3048},
    )
    assert geolocation.auto_xyz2enh(model, 304.8, 0, 0) == pytest.approx((981000, 190000, 0)), "1,000 feet further east"


def test_negative_angles():
    assert geolocation.dms2dd(-87, -38, -21, -839999) == pytest.approx(-87.6394, abs=1e-4)


# ---- ifc/systems.md ------------------------------------------------------------------------------


@pytest.mark.parametrize("schema", ["IFC2X3", "IFC4", "IFC4X3"])
def test_systems_and_ports(schema):
    model, facts = build(schema)
    system = named(model, facts["system"], "IfcSystem")
    members = system_util.get_system_elements(system)
    elements = [e for e in members if e.is_a("IfcElement")]
    assert len(elements) == facts["system_members"]
    ports = [p for e in elements for p in system_util.get_ports(e)]
    assert len(ports) == facts["ports"]
    assert sum(system_util.get_connected_port(p) is not None for p in ports) == facts["connected_ports"]
    unit, duct = (model.by_guid(facts["guids"][n]) for n in ("unit", "duct1"))
    assert [e.Name for e in system_util.get_connected_to(unit)] == ["Duct 1"]  # follows the flow
    assert [e.Name for e in system_util.get_connected_from(duct)] == ["AHU 1"]
    seen, todo = set(), [unit]
    while todo:  # "walk from element to element in both directions"
        element = todo.pop()
        if element.id() not in seen:
            seen.add(element.id())
            joined = (system_util.get_connected_port(p) for p in system_util.get_ports(element))
            todo += [system_util.get_port_element(p) for p in joined if p]
    assert len(seen) == 5


def test_ports_count_as_members_when_an_exporter_adds_them():
    model, facts = build()
    system = named(model, facts["system"], "IfcSystem")
    port = system_util.get_ports(model.by_guid(facts["guids"]["unit"]))[0]
    with pytest.raises(TypeError):  # the API refuses, but Revit does it
        api.system.assign_system(model, products=[port], system=system)
    group = system.IsGroupedBy[0]
    group.RelatedObjects = [*group.RelatedObjects, port]
    assert len(system_util.get_system_elements(system)) == facts["system_members"] + 1


@pytest.mark.parametrize("schema, found", [("IFC2X3", []), ("IFC4", ["IfcZone"]), ("IFC4X3", ["IfcZone"])])
def test_zones_are_systems(schema, found):
    model = ifcopenshell.file(schema=schema)
    model.create_entity("IfcZone")
    assert [e.is_a() for e in model.by_type("IfcSystem")] == found


# ---- ifc/time-and-cost.md ------------------------------------------------------------------------


def dates(task):
    return tuple(
        ifcopenshell.util.date.ifc2datetime(v).date().isoformat()
        for v in (task.TaskTime.ScheduleStart, task.TaskTime.ScheduleFinish)
    )


def test_linking_tasks_moves_the_second_one_to_a_weekend():
    model, facts = build()
    schedule = model.by_type("IfcWorkSchedule")[0]
    first, second = sequence_util.get_root_tasks(schedule)
    assert dates(first) == ("2027-03-01", "2027-03-05")
    assert dates(second)[0] == "2027-03-06", "a Saturday, although it was set to Monday 8 March"
    assert first.TaskTime.ScheduleStart.endswith("09:00:00") and first.TaskTime.ScheduleFinish.endswith("17:00:00")
    assert [e.Name for e in sequence_util.get_task_outputs(first)] == ["Base Slab"]
    assert second in [t for group in sequence_util.get_tasks_for_product(named(model, "Wall G South")) for t in group]


def test_five_day_week():
    model, _ = build()
    first, second = sequence_util.get_root_tasks(model.by_type("IfcWorkSchedule")[0])
    s = api.sequence
    own = s.add_task(model, work_schedule=model.by_type("IfcWorkSchedule")[0], name="Fence")  # nothing comes before it
    thursday = {"ScheduleStart": "2027-03-04", "ScheduleDuration": "P5D"}
    s.edit_task_time(model, task_time=s.add_task_time(model, task=own), attributes=thursday)
    calendar = s.add_work_calendar(model, name="Mon-Fri")
    hours = s.add_work_time(model, work_calendar=calendar, time_type="WorkingTimes")
    pattern = s.assign_recurrence_pattern(model, parent=hours, recurrence_type="WEEKLY")
    s.edit_recurrence_pattern(model, recurrence_pattern=pattern, attributes={"WeekdayComponent": [1, 2, 3, 4, 5]})
    for task in (first, second, own):
        api.control.assign_control(model, relating_control=calendar, related_objects=[task])
        s.edit_task_time(model, task_time=task.TaskTime, attributes={"DurationType": "WORKTIME"})
    s.edit_task_time(
        model, task_time=first.TaskTime, attributes={"ScheduleStart": "2027-03-01", "ScheduleDuration": "P5D"}
    )
    s.edit_task_time(model, task_time=second.TaskTime, attributes={"ScheduleDuration": "P10D"})
    s.cascade_schedule(model, task=first)
    assert dates(first) == ("2027-03-01", "2027-03-05") and dates(second) == ("2027-03-08", "2027-03-19")
    assert dates(own) == ("2027-03-04", "2027-03-08"), "five days with a weekend among them"
    s.edit_task_time(model, task_time=own.TaskTime, attributes=thursday)
    s.cascade_schedule(model, task=own)
    assert dates(own) == ("2027-03-04", "2027-03-10")


def test_ifc2x3_tasks_have_no_task_time():
    schema = ifcopenshell.ifcopenshell_wrapper.schema_by_name("IFC2X3")
    assert "TaskTime" not in [a.name() for a in schema.declaration_by_name("IfcTask").all_attributes()]
    assert "TimeForTask" in [a.name() for a in schema.declaration_by_name("IfcRelAssignsTasks").all_attributes()]
    assert {"ScheduleStart", "ScheduleDuration"} <= {
        a.name() for a in schema.declaration_by_name("IfcScheduleTimeControl").all_attributes()
    }


def test_costs():
    model, facts = build()
    (item,) = ifcopenshell.util.cost.get_root_cost_items(model.by_type("IfcCostSchedule")[0])
    rate = ifcopenshell.util.cost.calculate_applied_value(item, item.CostValues[0])
    assert rate == 100 and rate * ifcopenshell.util.cost.get_total_quantity(item) == pytest.approx(
        facts["cost_total"], abs=0.01
    )
    assert model.by_type("IfcMonetaryUnit")[0].Currency == facts["currency"]


def test_price_for_a_hundred_square_metres():
    model, facts = build()
    (item,) = ifcopenshell.util.cost.get_root_cost_items(model.by_type("IfcCostSchedule")[0])
    (value,) = item.CostValues
    unit = model.create_entity("IfcSIUnit", UnitType="AREAUNIT", Name="SQUARE_METRE")
    value.UnitBasis = model.create_entity("IfcMeasureWithUnit", model.create_entity("IfcAreaMeasure", 100.0), unit)
    assert ifcopenshell.util.cost.calculate_applied_value(item, value) == 100, "still the price of 100 m2"


def test_cost_item_without_quantities():
    model, _ = build()
    item = api.cost.add_cost_item(model, cost_schedule=model.by_type("IfcCostSchedule")[0])
    value = api.cost.add_cost_value(model, parent=item)
    api.cost.edit_cost_value(model, cost_value=value, attributes={"AppliedValue": 250.0})
    assert ifcopenshell.util.cost.get_total_quantity(item) is None
    assert ifcopenshell.util.cost.calculate_applied_value(item, value) == 250


def test_cost_items_skip_elements_without_quantities():
    model, facts = build()
    item = api.cost.add_cost_item(model, cost_schedule=model.by_type("IfcCostSchedule")[0])
    api.cost.assign_cost_item_quantity(
        model, cost_item=item, products=model.by_type("IfcWall"), prop_name="NetSideArea"
    )
    assert len(item.CostQuantities) == facts["walls_with_quantities"] < facts["walls"]


# ---- ifc/clashes.md ------------------------------------------------------------------------------


def test_collision_misses_what_lies_completely_inside():
    import models

    b = quiet(models.Builder, "IFC4", "mm")
    slab = b.box(b.make("IfcSlab", "Slab", at=models.matrix()), 4.0, 4.0, 0.4)
    pipe = b.box(b.make("IfcPipeSegment", "Pipe", at=models.matrix(1, 1, 0.15)), 2.0, 0.1, 0.1)
    b.done()
    try:
        tree = ifcopenshell.geom.tree(backend="opencascade.trianglebvh")
        assert not OLD
    except TypeError:
        tree = ifcopenshell.geom.tree()
        assert OLD
    shapes = ifcopenshell.geom.iterator(ifcopenshell.geom.settings(), b.m, 1, include=[slab, pipe])
    shapes.initialize()
    while True:
        tree.add_element(shapes.get())
        if not shapes.next():
            break
    assert len(tree.clash_intersection_many([slab], [pipe], tolerance=0.002, check_all=True)) == 1
    assert len(tree.clash_collision_many([slab], [pipe], allow_touching=False)) == 0


def test_clearance():
    from common import code_blocks

    model = ifcopenshell.open(house_file()[0])
    column, wall = named(model, "Column C1"), named(model, "Wall G Inner")  # 2.30 m apart
    code = code_blocks(SKILLS / "ifc/clashes.md")[0].split("found = ")[0]
    names = dict(model_a=model, model_b=model, group_a=[column], group_b=[wall])
    exec(code, names)
    near = lambda gap: names["tree"].clash_clearance_many([column], [wall], clearance=gap, check_all=True)
    assert not near(2.2) and near(2.4)[0].distance == pytest.approx(2.3, abs=0.01)
