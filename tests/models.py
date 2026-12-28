"""Small IFC models with known answers, built by script so no .ifc file is ever committed.

    python tests/models.py out.ifc [--schema IFC4] [--unit mm|m] [--bare]

`house()` returns the model and a dictionary of facts about it. All dimensions
below are in metres; the model itself is in millimetres unless told otherwise,
because millimetre files are where unit mistakes show.

Plan of the ground floor (10 m x 8 m outside, walls 0.3 m, one 0.1 m partition):

    y=8  +----W----------W----+      W = window 1.2 x 1.2
         |         |          |      D = door
         |  Office |  Living  |      C = column 0.3 x 0.3
         |         D     C    |
         |         |          |      A round duct runs along x at y = 6 and
    y=0  +---D-----+----------+      crosses the partition without an opening.
        x=0       x=5        x=10
"""

import argparse
import math
import sys

import numpy as np

import ifcopenshell
import ifcopenshell.api.aggregate
import ifcopenshell.api.attribute
import ifcopenshell.api.context
import ifcopenshell.api.cost
import ifcopenshell.api.feature
import ifcopenshell.api.geometry
import ifcopenshell.api.georeference
import ifcopenshell.api.material
import ifcopenshell.api.nest
import ifcopenshell.api.owner
import ifcopenshell.api.owner.settings
import ifcopenshell.api.project
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.sequence
import ifcopenshell.api.spatial
import ifcopenshell.api.system
import ifcopenshell.api.type
import ifcopenshell.api.unit
import ifcopenshell.util.unit

api = ifcopenshell.api

LENGTH, DEPTH, HEIGHT = 10.0, 8.0, 2.7
EXTERNAL, INTERNAL, SLAB = 0.3, 0.1, 0.3
CLEAR = DEPTH - 2 * EXTERNAL  # 7.4 m, the length of the west, east and inner walls
STOREY = 3.0

EASTING, NORTHING, ELEVATION, ROTATION = 312700.0, 5997300.0, 14.0, 30.0  # Rostock, EPSG:25833


def matrix(x=0.0, y=0.0, z=0.0, degrees=0.0):
    m = np.eye(4)
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    m[:2, :2] = [[c, -s], [s, c]]
    m[:3, 3] = (x, y, z)
    return m


class Builder:
    def __init__(self, schema="IFC4", unit="mm"):
        self.m = api.project.create_file(version=schema)
        self.schema, self.unit = schema, unit
        self.owner()
        self.project = api.root.create_entity(self.m, ifc_class="IfcProject", name="Test House")
        raw = "MILLIMETERS" if unit == "mm" else "METERS"
        api.unit.assign_unit(
            self.m,
            length={"is_metric": True, "raw": raw},
            area={"is_metric": True, "raw": "METERS"},
            volume={"is_metric": True, "raw": "METERS"},
        )
        self.k = 1 / ifcopenshell.util.unit.calculate_unit_scale(self.m)  # project units per metre
        model = api.context.add_context(self.m, context_type="Model")
        self.body = api.context.add_context(
            self.m, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=model
        )
        self.axis = api.context.add_context(
            self.m, context_type="Model", context_identifier="Axis", target_view="GRAPH_VIEW", parent=model
        )

    def owner(self):
        """IFC2X3 refuses to create anything without a user and an application."""
        m = self.m
        person = api.owner.add_person(m, identification="emustermann", family_name="Mustermann", given_name="Erika")
        organisation = api.owner.add_organisation(m, identification="MA", name="Architekturbüro Muster GmbH")
        self.user = api.owner.add_person_and_organisation(m, person=person, organisation=organisation)
        self.application = api.owner.add_application(
            m,
            application_developer=organisation,
            version="1.0",
            application_full_name="ifc-skills test models",
            application_identifier="ifc-skills-tests",
        )
        self._saved = (api.owner.settings.get_user, api.owner.settings.get_application)
        api.owner.settings.get_user = lambda f: self.user
        api.owner.settings.get_application = lambda f: self.application

    def done(self):
        api.owner.settings.get_user, api.owner.settings.get_application = self._saved

    def make(self, cls, name, container=None, at=None, predefined=None):
        element = api.root.create_entity(self.m, ifc_class=cls, name=name, predefined_type=predefined)
        if at is not None:
            api.geometry.edit_object_placement(self.m, product=element, matrix=at)
        if container is not None:
            api.spatial.assign_container(self.m, products=[element], relating_structure=container)
        return element

    def shape(self, element, representation):
        api.geometry.assign_representation(self.m, product=element, representation=representation)
        return element

    def box(self, element, x, y, z):
        """A box from the element's origin; add_slab_representation takes metres."""
        corners = [(0.0, 0.0), (x, 0.0), (x, y), (0.0, y)]
        return self.shape(
            element, api.geometry.add_slab_representation(self.m, context=self.body, depth=z, polyline=corners)
        )

    def wall(self, name, storey, at, length, thickness, wall_type=None, external=True):
        wall = self.make("IfcWall", name, storey, at)
        representation = api.geometry.add_wall_representation(
            self.m, context=self.body, length=length, height=HEIGHT, thickness=thickness
        )
        self.shape(wall, representation)
        if wall_type is not None:
            api.type.assign_type(self.m, related_objects=[wall], relating_type=wall_type)
        self.pset(wall, "Pset_WallCommon", {"IsExternal": external})
        return wall

    def opening(self, host, at, x, y, z, filling=None):
        opening = self.make("IfcOpeningElement", f"Opening in {host.Name}", at=at)
        self.box(opening, x, y, z)
        api.feature.add_feature(self.m, feature=opening, element=host)
        if filling is not None:
            relation = api.feature.add_filling(self.m, opening=opening, element=filling)
            if self.schema == "IFC2X3":  # mandatory there, and the API leaves it empty
                relation.OwnerHistory = api.owner.create_owner_history(self.m)
        return opening

    def pset(self, element, name, properties):
        pset = api.pset.add_pset(self.m, product=element, name=name)
        api.pset.edit_pset(self.m, pset=pset, properties=properties)

    def qto(self, element, name, quantities):
        """Lengths go in as project units; areas and volumes are square and cubic metres."""
        qto = api.pset.add_qto(self.m, product=element, name="BaseQuantities" if self.schema == "IFC2X3" else name)
        api.pset.edit_qto(self.m, qto=qto, properties=quantities)


def house(schema="IFC4", unit="mm", bare=False):
    """Build the house. `bare` leaves out services, schedule, costs and georeferencing."""
    b = Builder(schema, unit)
    m, k = b.m, b.k
    facts = {"schema": schema, "unit_scale": 1 / k}

    site = b.make("IfcSite", "Test Site", at=matrix())
    building = b.make("IfcBuilding", "Haus Müller", at=matrix())
    ground = b.make("IfcBuildingStorey", "Ground Floor", at=matrix(z=0))
    first = b.make("IfcBuildingStorey", "First Floor", at=matrix(z=STOREY))
    ground.Elevation, first.Elevation = 0.0, STOREY * k
    api.aggregate.assign_object(m, products=[site], relating_object=b.project)
    api.aggregate.assign_object(m, products=[building], relating_object=site)
    api.aggregate.assign_object(m, products=[ground, first], relating_object=building)

    # Wall types: the external one carries the fire rating, so occurrences only inherit it.
    ext_type = api.root.create_entity(m, ifc_class="IfcWallType", name="EXT-300", predefined_type="STANDARD")
    int_type = api.root.create_entity(m, ifc_class="IfcWallType", name="INT-100", predefined_type="STANDARD")
    for wall_type, layers in (
        (ext_type, [("Plaster", 0.015), ("Concrete C30/37", 0.2), ("Mineral wool", 0.085)]),
        (int_type, [("Gypsum block", 0.1)]),
    ):
        layer_set = api.material.add_material_set(m, name=wall_type.Name, set_type="IfcMaterialLayerSet")
        for material_name, thickness in layers:
            material = next((x for x in m.by_type("IfcMaterial") if x.Name == material_name), None)
            material = material or api.material.add_material(m, name=material_name)
            layer = api.material.add_layer(m, layer_set=layer_set, material=material)
            api.material.edit_layer(m, layer=layer, attributes={"LayerThickness": thickness * k})
        api.material.assign_material(m, products=[wall_type], type="IfcMaterialLayerSet", material=layer_set)
    b.pset(ext_type, "Pset_WallCommon", {"FireRating": "F90", "ThermalTransmittance": 0.24})

    def outside(storey, z, label):
        inner = z == 0
        return {
            "south": b.wall(f"{label} South", storey, matrix(0, 0, z), LENGTH, EXTERNAL, ext_type),
            "north": b.wall(f"{label} North", storey, matrix(0, DEPTH - EXTERNAL, z), LENGTH, EXTERNAL, ext_type),
            # The first floor's west wall has no type, so it has no fire rating at all.
            "west": b.wall(
                f"{label} West", storey, matrix(EXTERNAL, EXTERNAL, z, 90), CLEAR, EXTERNAL, ext_type if inner else None
            ),
            "east": b.wall(f"{label} East", storey, matrix(LENGTH, EXTERNAL, z, 90), CLEAR, EXTERNAL, ext_type),
        }

    lower, upper = outside(ground, 0, "Wall G"), outside(first, STOREY, "Wall 1")
    inner = b.wall("Wall G Inner", ground, matrix(5.05, EXTERNAL, 0, 90), CLEAR, INTERNAL, int_type, external=False)

    # Doors and windows. Their representations take project units, unlike walls and slabs.
    def door(name, storey, at, width, height):
        element = b.make("IfcDoor", name, storey, at)
        element.OverallWidth, element.OverallHeight = width * k, height * k
        return b.box(element, width, 0.05, height)

    def window(name, storey, at, width, height):
        element = b.make("IfcWindow", name, storey, at)
        element.OverallWidth, element.OverallHeight = width * k, height * k
        return b.box(element, width, 0.05, height)

    front = door("Front Door", ground, matrix(2, 0.1, 0), 1.0, 2.1)
    b.opening(lower["south"], matrix(2, -0.1, 0), 1.0, 0.5, 2.1, front)
    middle = door("Inner Door", ground, matrix(5.0, 4.0, 0, 90), 0.9, 2.1)
    b.opening(inner, matrix(5.15, 4.0, 0, 90), 0.9, 0.3, 2.1, middle)
    for host, storey, y, z, where in ((lower["north"], ground, 7.8, 0, "G"), (upper["south"], first, 0.1, STOREY, "1")):
        for i, x in enumerate((2.0, 7.0), start=1):
            pane = window(f"Window {where}{i}", storey, matrix(x, y, z + 0.9), 1.2, 1.2)
            b.opening(host, matrix(x, y - 0.2, z + 0.9), 1.2, 0.5, 1.2, pane)

    slabs = []
    for name, storey, z, kind in (
        ("Base Slab", ground, -SLAB, "BASESLAB"),
        ("Floor Slab", first, STOREY - SLAB, "FLOOR"),
        ("Roof Slab", first, 2 * STOREY - SLAB, "ROOF"),
    ):
        slabs.append(b.box(b.make("IfcSlab", name, storey, matrix(0, 0, z), kind), LENGTH, DEPTH, SLAB))

    profile = m.create_entity(
        "IfcRectangleProfileDef", ProfileType="AREA", ProfileName="300x300", XDim=0.3 * k, YDim=0.3 * k
    )
    if schema == "IFC2X3":
        profile.Position = m.create_entity("IfcAxis2Placement2D", m.create_entity("IfcCartesianPoint", (0.0, 0.0)))
    column = b.make("IfcColumn", "Column C1", ground, matrix(7.5, 4.0, 0))
    b.shape(column, api.geometry.add_profile_representation(m, context=b.body, profile=profile, depth=HEIGHT))
    proxy = b.box(b.make("IfcBuildingElementProxy", "Heat pump", ground, matrix(8.5, 0.5, 0)), 0.8, 0.6, 1.2)

    # Rooms, with the areas of the clear plan.
    spaces = []
    for name, long_name, x0, x1 in (("G.01", "Büro Müller", 0.3, 4.95), ("G.02", "Living", 5.05, 9.7)):
        space = b.make("IfcSpace", name, at=matrix(x0, EXTERNAL, 0))
        space.LongName = long_name
        if schema == "IFC2X3":  # mandatory there; IFC4 dropped it
            space.InteriorOrExteriorSpace = "INTERNAL"
        b.box(space, x1 - x0, CLEAR, HEIGHT)
        api.aggregate.assign_object(m, products=[space], relating_object=ground)
        b.qto(space, "Qto_SpaceBaseQuantities", {"NetFloorArea": round((x1 - x0) * CLEAR, 4), "Height": HEIGHT * k})
        spaces.append(space)

    # Only the ground floor walls carry quantities.
    door_area, inner_door_area, window_area = 1.0 * 2.1, 0.9 * 2.1, 1.2 * 1.2
    net_side = {
        lower["south"]: LENGTH * HEIGHT - door_area,
        lower["north"]: LENGTH * HEIGHT - 2 * window_area,
        lower["west"]: CLEAR * HEIGHT,
        lower["east"]: CLEAR * HEIGHT,
        inner: CLEAR * HEIGHT - inner_door_area,
    }
    for wall, net in net_side.items():
        length = LENGTH if wall in (lower["south"], lower["north"]) else CLEAR
        thickness = INTERNAL if wall == inner else EXTERNAL
        b.qto(
            wall,
            "Qto_WallBaseQuantities",
            {
                "Length": length * k,
                "Height": HEIGHT * k,
                "Width": thickness * k,
                "GrossSideArea": round(length * HEIGHT, 4),
                "NetSideArea": round(net, 4),
                "GrossVolume": round(length * HEIGHT * thickness, 4),
                "NetVolume": round(net * thickness, 4),
            },
        )

    walls = [*lower.values(), inner, *upper.values()]
    upper_net = 2 * LENGTH * HEIGHT - 2 * window_area + 2 * CLEAR * HEIGHT
    facts.update(
        walls=len(walls),
        walls_with_quantities=len(net_side),
        stored_net_side_area=round(sum(net_side.values()), 4),
        true_net_side_area=round(sum(net_side.values()) + upper_net, 4),
        stored_net_volume=round(sum(n * (INTERNAL if w == inner else EXTERNAL) for w, n in net_side.items()), 4),
        walls_without_fire_rating=sorted([inner.GlobalId, upper["west"].GlobalId]),
        slab_volume_each=round(LENGTH * DEPTH * SLAB, 4),
        column_volume=round(0.3 * 0.3 * HEIGHT, 4),
        net_floor_area=round(2 * 4.65 * CLEAR, 4),
        doors=2,
        windows=4,
        openings=6,
        storeys={"Ground Floor": 0.0, "First Floor": STOREY},
        guids={
            "south": lower["south"].GlobalId,
            "north": lower["north"].GlobalId,
            "inner": inner.GlobalId,
            "column": column.GlobalId,
            "proxy": proxy.GlobalId,
            "office": spaces[0].GlobalId,
            "roof": slabs[2].GlobalId,
            "front_door": front.GlobalId,
        },
    )

    if not bare:
        services(b, ground, facts)
        if schema != "IFC2X3":
            georeference(b, facts)
            schedule(b, [slabs[0], *lower.values()], facts)
            costs(b, list(lower.values()), facts)
    b.done()
    return m, facts


def services(b, storey, facts):
    """Unit - duct - elbow - duct - terminal, in one system, crossing the partition at y = 6."""
    m, k = b.m, b.k
    old = b.schema == "IFC2X3"  # IFC2X3 has only the generic flow classes
    unit = b.box(
        b.make("IfcFlowMovingDevice" if old else "IfcFan", "AHU 1", storey, matrix(0.5, 5.75, 2.0)), 0.5, 0.5, 0.5
    )
    circle = m.create_entity("IfcCircleProfileDef", ProfileType="AREA", Radius=0.1 * k)
    if old:
        circle.Position = m.create_entity("IfcAxis2Placement2D", m.create_entity("IfcCartesianPoint", (0.0, 0.0)))
    segment = "IfcFlowSegment" if old else "IfcDuctSegment"
    along_x = np.array([[0.0, 0, 1, 0], [1, 0, 0, 6.0], [0, 1, 0, 2.25], [0, 0, 0, 1]])
    ducts = []
    for name, x, length in (("Duct 1", 1.0, 2.0), ("Duct 2", 3.2, 4.0)):
        at = along_x.copy()
        at[0, 3] = x
        duct = b.make(segment, name, storey, at)
        b.shape(duct, api.geometry.add_profile_representation(m, context=b.body, profile=circle, depth=length))
        ducts.append(duct)
    joint = b.box(
        b.make("IfcFlowFitting" if old else "IfcDuctFitting", "Coupling", storey, matrix(3.0, 5.9, 2.15)), 0.2, 0.2, 0.2
    )
    outlet = b.box(
        b.make("IfcFlowTerminal" if old else "IfcAirTerminal", "Diffuser", storey, matrix(7.2, 5.85, 2.1)),
        0.3,
        0.3,
        0.3,
    )
    chain = [unit, ducts[0], joint, ducts[1], outlet]
    previous = None
    for element in chain:
        inlet, outflow = (api.system.add_port(m, element=element) for _ in range(2))
        inlet.Name, outflow.Name = "In", "Out"
        inlet.FlowDirection, outflow.FlowDirection = "SINK", "SOURCE"
        if previous is not None:
            api.system.connect_port(m, port1=previous, port2=inlet, direction="SOURCE")
        previous = outflow
    system = api.system.add_system(m, ifc_class="IfcSystem" if old else "IfcDistributionSystem")
    system.Name = "Supply Air 01"
    api.system.assign_system(m, products=chain, system=system)
    facts.update(
        system="Supply Air 01",
        system_members=5,
        ports=10,
        connected_ports=8,
        open_ports=2,  # the unit's inlet and the diffuser's outlet
        clash=(facts["guids"]["inner"], ducts[1].GlobalId),
        clash_count_duct_wall=1,
    )
    facts["guids"].update(unit=unit.GlobalId, duct1=ducts[0].GlobalId, duct2=ducts[1].GlobalId, outlet=outlet.GlobalId)


def georeference(b, facts):
    m = b.m
    api.georeference.add_georeferencing(m)
    metre = m.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE")
    api.georeference.edit_georeferencing(
        m,
        projected_crs={"Name": "EPSG:25833", "MapUnit": metre},
        coordinate_operation={
            "Eastings": EASTING,
            "Northings": NORTHING,
            "OrthogonalHeight": ELEVATION,
            "XAxisAbscissa": math.cos(math.radians(ROTATION)),
            "XAxisOrdinate": math.sin(math.radians(ROTATION)),
            "Scale": 1 / b.k,
        },
    )
    c, s = math.cos(math.radians(ROTATION)), math.sin(math.radians(ROTATION))
    facts["map_corner"] = (  # the plan corner at x = 10, y = 0
        round(EASTING + LENGTH * c, 4),
        round(NORTHING + LENGTH * s, 4),
        ELEVATION,
    )


def schedule(b, products, facts):
    m = b.m
    work = api.sequence.add_work_schedule(m, name="Construction")
    tasks = []
    for name, start, duration in (
        ("Base slab", "2027-03-01T08:00:00", "P5D"),
        ("Ground floor walls", "2027-03-08T08:00:00", "P10D"),
    ):
        task = api.sequence.add_task(m, work_schedule=work, name=name, identification=str(len(tasks) + 1))
        time = api.sequence.add_task_time(m, task=task)
        api.sequence.edit_task_time(
            m, task_time=time, attributes={"ScheduleStart": start, "ScheduleDuration": duration}
        )
        tasks.append(task)
    api.sequence.assign_sequence(m, relating_process=tasks[0], related_process=tasks[1])
    for task, outputs in zip(tasks, (products[:1], products[1:])):
        for product in outputs:
            api.sequence.assign_product(m, relating_product=product, related_object=task)
    facts.update(tasks=2, first_task_start="2027-03-01")


def costs(b, walls, facts):
    m = b.m
    api.unit.assign_unit(m, units=[api.unit.add_monetary_unit(m, currency="EUR")])
    bill = api.cost.add_cost_schedule(m, name="Estimate", predefined_type="BUDGET")
    item = api.cost.add_cost_item(m, cost_schedule=bill)
    api.cost.edit_cost_item(m, cost_item=item, attributes={"Name": "External walls, ground floor"})
    value = api.cost.add_cost_value(m, parent=item)
    api.cost.edit_cost_value(m, cost_value=value, attributes={"AppliedValue": 100.0})
    api.cost.assign_cost_item_quantity(m, cost_item=item, products=walls, prop_name="NetSideArea")
    area = 2 * LENGTH * HEIGHT - 2.1 - 2 * 1.44 + 2 * CLEAR * HEIGHT
    facts.update(cost_total=round(100 * area, 2), currency="EUR")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("output")
    parser.add_argument("--schema", default="IFC4", choices=["IFC2X3", "IFC4", "IFC4X3"])
    parser.add_argument("--unit", default="mm", choices=["mm", "m"])
    parser.add_argument("--bare", action="store_true")
    args = parser.parse_args()
    model, known = house(args.schema, args.unit, args.bare)
    model.write(args.output)
    print(known, file=sys.stderr)
