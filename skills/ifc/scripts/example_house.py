"""A small gabled house built with the IfcOpenShell API. Copy it and change it.

    python example_house.py house.ifc

It shows every technique once: outline walls with clean corners, openings that cut,
typed doors and windows, sloped roofs and gables, a stair through a hole in the slab,
rooms, materials with layers, colours and properties.

Every number below is in metres. The file is in millimetres, so `K` converts wherever
the API wants project units. Which call wants which is the easiest thing to get wrong;
the table is in change/creating.md.
"""

import contextlib
import io
import math
import sys

import numpy as np

import ifcopenshell

with contextlib.redirect_stdout(io.StringIO()):  # an optional module announces itself on stdout
    import ifcopenshell.api.aggregate
    import ifcopenshell.api.context
    import ifcopenshell.api.feature
    import ifcopenshell.api.geometry
    import ifcopenshell.api.material
    import ifcopenshell.api.project
    import ifcopenshell.api.pset
    import ifcopenshell.api.root
    import ifcopenshell.api.spatial
    import ifcopenshell.api.style
    import ifcopenshell.api.type
    import ifcopenshell.api.unit
import ifcopenshell.util.placement as placement_util
from ifcopenshell.util.shape_builder import ShapeBuilder

api = ifcopenshell.api

# ---- the design, in metres -------------------------------------------------------------
LENGTH, WIDTH = 10.0, 8.0  # outside
OUTLINE = [(0.0, 0.0), (LENGTH, 0.0), (LENGTH, WIDTH), (0.0, WIDTH)]  # outer face, anticlockwise
WALL, PARTITION, SLAB, ROOF = 0.365, 0.115, 0.25, 0.22  # thicknesses
STOREY = 3.0  # floor to floor
KNEE = 0.8  # height of the attic walls under the eaves
PITCH, OVERHANG = 40.0, 0.5

# ---- project, units, contexts ----------------------------------------------------------
model = api.project.create_file(version="IFC4")
project = api.root.create_entity(model, ifc_class="IfcProject", name="Example House")
api.unit.assign_unit(
    model,
    length={"is_metric": True, "raw": "MILLIMETERS"},
    area={"is_metric": True, "raw": "METERS"},
    volume={"is_metric": True, "raw": "METERS"},
)
K = 1000.0  # project units per metre
root_context = api.context.add_context(model, context_type="Model")
BODY = api.context.add_context(
    model, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=root_context
)
shapes = ShapeBuilder(model)


# ---- helpers ---------------------------------------------------------------------------
def at(x=0.0, y=0.0, z=0.0, degrees=0.0, pitch=0.0):
    """Where something stands: always world coordinates, also for things on an upper storey.
    `degrees` turns it in plan. `pitch` then lifts its y axis, for the slabs of a roof."""
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    along, up = math.cos(math.radians(pitch)), math.sin(math.radians(pitch))
    return np.array([[c, -s * along, s * up, x], [s, c * along, -c * up, y], [0, up, along, z], [0, 0, 0, 1.0]])


def make(ifc_class, name, storey, matrix, body, element_type=None, predefined=None, style=None):
    """Create, place, put on a storey, give it a type, a shape and a colour."""
    element = api.root.create_entity(model, ifc_class=ifc_class, name=name, predefined_type=predefined)
    api.geometry.edit_object_placement(model, product=element, matrix=matrix)  # metres
    if storey is not None:
        api.spatial.assign_container(model, products=[element], relating_structure=storey)
    if element_type is not None:
        api.type.assign_type(model, related_objects=[element], relating_type=element_type)
    if body is not None:
        representation = shapes.get_representation(BODY, [body])
        api.geometry.assign_representation(model, product=element, representation=representation)
        if style is not None:  # needed for layered elements: they do not take the colour of a material
            api.style.assign_representation_styles(model, shape_representation=representation, styles=[style])
    return element


def flat(points, height):
    """A plan polygon pulled upwards."""
    curve = shapes.polyline([(x * K, y * K) for x, y in points], closed=True)
    return shapes.extrude(curve, magnitude=height * K)


def upright(points, depth):
    """A polygon in the local x-z plane, pulled along local y from 0 to depth: gables and stairs."""
    curve = shapes.polyline([(x * K, z * K) for x, z in points], closed=True)
    return shapes.extrude(
        curve, magnitude=depth * K, position=(0.0, depth * K, 0.0),
        position_z_axis=(0.0, -1.0, 0.0), position_x_axis=(1.0, 0.0, 0.0),
    )


def profile(points, length):
    """A section in the local y-z plane, pulled along local x from 0 to length: roofs, walls with a sloping top."""
    curve = shapes.polyline([(y * K, z * K) for y, z in points], closed=True)
    return shapes.extrude(
        curve, magnitude=length * K, position_z_axis=(1.0, 0.0, 0.0), position_x_axis=(0.0, 1.0, 0.0),
    )


def box(x, y, z):
    return flat([(0, 0), (x, 0), (x, y), (0, y)], z)


def inset(points, distance):
    """The outline moved inwards. Sharing its corners between neighbours gives mitred walls:
    no overlap and no gap at any angle, also around inner corners."""
    result = []
    for i, p in enumerate(points):
        a, b = np.subtract(p, points[i - 1]), np.subtract(points[(i + 1) % len(points)], p)
        n1, n2 = (np.array([-d[1], d[0]]) / np.linalg.norm(d) for d in (a, b))
        result.append(tuple(np.array(p) + (n1 + n2) * distance / (1 + n1 @ n2)))
    return result


def outline_walls(points, thickness, height, z, storey, wall_type, names, style):
    """One wall per side, each with its own x axis along the outer face and y pointing inwards."""
    walls, inner = [], inset(points, thickness)
    for i, name in enumerate(names):
        start, end = np.array(points[i]), np.array(points[(i + 1) % len(points)])
        angle = math.atan2(*(end - start)[::-1])
        matrix = at(*start, z, math.degrees(angle))
        corners = [start, end, inner[(i + 1) % len(points)], inner[i]]
        turn = matrix[:2, :2].T
        body = flat([tuple(turn @ (np.array(c) - start)) for c in corners], height)
        walls.append(make("IfcWall", name, storey, matrix, body, wall_type, style=style))
    return walls


def world(element):
    """The element's placement in metres."""
    matrix = placement_util.get_local_placement(element.ObjectPlacement).copy()
    matrix[:3, 3] /= K
    return matrix


def cut(host, x, sill, width, height, depth, filling=None, filling_type=None, name=None, storey=None):
    """An opening `x` metres along the wall, and the door or window that fills it."""
    base = world(host)
    opening = make("IfcOpeningElement", f"Opening in {host.Name}", None,
                   base @ at(x, -0.1, sill), box(width, depth + 0.2, height))  # sticks out on both sides
    api.feature.add_feature(model, feature=opening, element=host)
    if filling is None:
        return opening
    element = make(filling, name, storey, base @ at(x, depth / 2 - 0.05, sill), None, filling_type)
    element.OverallWidth, element.OverallHeight = width * K, height * K  # not taken from the type
    api.feature.add_filling(model, opening=opening, element=element)
    return element


def layered(name, layers):
    """A layer set. Thicknesses are in project units."""
    layer_set = api.material.add_material_set(model, name=name, set_type="IfcMaterialLayerSet")
    for material_name, thickness in layers:
        layer = api.material.add_layer(model, layer_set=layer_set, material=MATERIALS[material_name])
        api.material.edit_layer(model, layer=layer, attributes={"LayerThickness": thickness * K})
    return layer_set


def properties(element, pset_name, values):
    pset = api.pset.add_pset(model, product=element, name=pset_name)
    api.pset.edit_pset(model, pset=pset, properties=values)


# ---- site, building, storeys -----------------------------------------------------------
site, building = make("IfcSite", "Site", None, at(), None), make("IfcBuilding", "House", None, at(), None)
ground = make("IfcBuildingStorey", "Ground Floor", None, at(z=0.0), None)
attic = make("IfcBuildingStorey", "Attic", None, at(z=STOREY), None)
ground.Elevation, attic.Elevation = 0.0, STOREY * K  # an attribute of its own: set it as well as the placement
api.aggregate.assign_object(model, products=[site], relating_object=project)
api.aggregate.assign_object(model, products=[building], relating_object=site)
api.aggregate.assign_object(model, products=[ground, attic], relating_object=building)

# ---- materials, colours, types ---------------------------------------------------------
MATERIALS, STYLES = {}, {}
for name, colour, transparency in (
    ("Brick", (0.72, 0.36, 0.26), 0.0), ("Insulation", (0.93, 0.85, 0.55), 0.0), ("Concrete", (0.72, 0.72, 0.7), 0.0),
    ("Plasterboard", (0.93, 0.93, 0.9), 0.0), ("Roof tiles", (0.35, 0.2, 0.17), 0.0),
    ("Timber", (0.6, 0.42, 0.25), 0.0),
):
    MATERIALS[name] = api.material.add_material(model, name=name)
    style = api.style.add_style(model, name=name)
    api.style.add_surface_style(model, style=style, ifc_class="IfcSurfaceStyleShading", attributes={
        "SurfaceColour": dict(zip(("Name", "Red", "Green", "Blue"), (None, *colour))), "Transparency": transparency})
    api.style.assign_material_style(model, material=MATERIALS[name], style=style, context=BODY)
    STYLES[name] = style


def typed(ifc_class, name, predefined, material_set=None, material=None):
    entity = api.root.create_entity(model, ifc_class=ifc_class, name=name, predefined_type=predefined)
    if material_set or material:
        kind = "IfcMaterialLayerSet" if material_set else "IfcMaterial"
        api.material.assign_material(model, products=[entity], type=kind, material=material_set or material)
    return entity


brickwork = layered("EXT-365", [("Brick", 0.115), ("Insulation", 0.12), ("Concrete", 0.13)])  # from outside inwards
external = typed("IfcWallType", "EXT-365", "STANDARD", brickwork)
partition = typed("IfcWallType", "INT-115", "PARTITIONING", layered("INT-115", [("Plasterboard", 0.115)]))
floor = typed("IfcSlabType", "SLAB-250", "FLOOR", layered("SLAB-250", [("Concrete", SLAB)]))
roof_type = typed("IfcSlabType", "ROOF-220", "ROOF", layered("ROOF-220", [("Roof tiles", ROOF)]))
stair_type = typed("IfcStairFlightType", "Timber stair", "STRAIGHT", material=MATERIALS["Timber"])
properties(external, "Pset_WallCommon", {"IsExternal": True, "LoadBearing": True, "ThermalTransmittance": 0.24})
properties(partition, "Pset_WallCommon", {"IsExternal": False, "LoadBearing": False})


def door_type(name, width, height, swing):
    entity = typed("IfcDoorType", name, "DOOR")
    entity.OperationType = swing
    # Doors and windows take project units, unlike walls and slabs.
    body = api.geometry.add_door_representation(
        model, context=BODY, overall_width=width * K, overall_height=height * K, operation_type=swing)
    api.geometry.assign_representation(model, product=entity, representation=body)
    return entity


def window_type(name, width, height):
    entity = typed("IfcWindowType", name, "WINDOW")
    entity.PartitioningType = "SINGLE_PANEL"
    body = api.geometry.add_window_representation(
        model, context=BODY, overall_width=width * K, overall_height=height * K, partition_type="SINGLE_PANEL")
    api.geometry.assign_representation(model, product=entity, representation=body)
    return entity


front_door = door_type("D-1010", 1.01, 2.26, "SINGLE_SWING_LEFT")
room_door = door_type("D-885", 0.885, 2.135, "SINGLE_SWING_RIGHT")
wide, small = window_type("W-150x120", 1.5, 1.2), window_type("W-100x100", 1.0, 1.0)

# ---- ground floor ----------------------------------------------------------------------
CLEAR = STOREY - SLAB  # wall height, from the top of one slab to the underside of the next
make("IfcSlab", "Base slab", ground, at(z=-SLAB), flat(OUTLINE, SLAB), floor, "BASESLAB")
names = ["South wall", "East wall", "North wall", "West wall"]
south, east, north, west = outline_walls(OUTLINE, WALL, CLEAR, 0.0, ground, external, names, STYLES["Brick"])
cut(south, 1.5, 0.0, 1.01, 2.26, WALL, "IfcDoor", front_door, "Front door", ground)
cut(south, 6.0, 0.9, 1.5, 1.2, WALL, "IfcWindow", wide, "Window south", ground)
cut(north, 2.0, 0.9, 1.5, 1.2, WALL, "IfcWindow", wide, "Window north", ground)  # measured from its own start
cut(east, 3.0, 0.9, 1.5, 1.2, WALL, "IfcWindow", wide, "Window east", ground)

MIDDLE = 5.0  # where the partition stands
inside_x, inside_y = LENGTH - 2 * WALL, WIDTH - 2 * WALL
middle = make(
    "IfcWall", "Partition", ground, at(MIDDLE + PARTITION, WALL, 0.0, 90), box(inside_y, PARTITION, CLEAR), partition)
cut(middle, 1.0, 0.0, 0.885, 2.135, PARTITION, "IfcDoor", room_door, "Room door", ground)

# ---- attic: slab with a stair opening, knee walls, gables, roof -------------------------
upper = make("IfcSlab", "Attic slab", attic, at(z=STOREY - SLAB), flat(OUTLINE, SLAB), floor, "FLOOR")
RISERS, GOING, STAIR = 16, 0.26, 1.0
rise, run = STOREY / RISERS, (RISERS - 1) * GOING
foot = 0.6, WIDTH - WALL - STAIR
hole = make("IfcOpeningElement", "Stair opening", None, at(*foot, STOREY - SLAB - 0.1), box(run, STAIR, SLAB + 0.2))
api.feature.add_feature(model, feature=hole, element=upper)
steps = [(0.0, 0.0)]
for i in range(RISERS - 1):  # the last riser lands on the slab
    steps += [(i * GOING, (i + 1) * rise), ((i + 1) * GOING, (i + 1) * rise)]
steps += [(run, (RISERS - 1) * rise - 0.35), (GOING, 0.0)]  # the sloping underside
stair = make("IfcStair", "Stair", ground, at(*foot, 0.0), None, predefined="STRAIGHT_RUN_STAIR")
flight = make("IfcStairFlight", "Flight", None, at(*foot, 0.0), upright(steps, STAIR), stair_type)
flight.NumberOfRisers, flight.NumberOfTreads = RISERS, RISERS - 1
flight.RiserHeight, flight.TreadLength = rise * K, GOING * K
api.aggregate.assign_object(model, products=[flight], relating_object=stair)

# The attic walls stand like the walls below: x runs along the outer face and y points inwards, as the layers do.
slope = math.tan(math.radians(PITCH))
under = lambda y: KNEE + slope * min(y, WIDTH - y)  # underside of the roof above the attic floor
section = [(0.0, 0.0), (WALL, 0.0), (WALL, under(WALL)), (0.0, under(0.0))]
gable = [(0.0, 0.0), (WIDTH, 0.0), (WIDTH, KNEE), (WIDTH / 2, under(WIDTH / 2)), (0.0, KNEE)]
attic_walls = [
    make("IfcWall", name, attic, place, body, external, style=STYLES["Brick"]) for name, place, body in (
        ("Knee wall south", at(WALL, 0.0, STOREY), profile(section, inside_x)),
        ("Knee wall north", at(LENGTH - WALL, WIDTH, STOREY, 180), profile(section, inside_x)),
        ("Gable east", at(LENGTH, 0.0, STOREY, 90), upright(gable, WALL)),
        ("Gable west", at(0.0, WIDTH, STOREY, -90), upright(gable, WALL)),
    )]
for wall, name in zip(attic_walls[2:], ("Attic window east", "Attic window west")):
    cut(wall, WIDTH / 2 - 0.5, 1.2, 1.0, 1.0, WALL, "IfcWindow", small, name, attic)

# Each half of the roof lies on its slope, so that its layers do too. Its ends are cut upright, at ridge and eaves.
roof = make("IfcRoof", "Roof", attic, at(z=STOREY), None, predefined="GABLE_ROOF")
rafter = (WIDTH / 2 + OVERHANG) / math.cos(math.radians(PITCH))
half = [(0.0, 0.0), (rafter, 0.0), (rafter + ROOF * slope, ROOF), (ROOF * slope, ROOF)]
eaves = STOREY + KNEE - slope * OVERHANG
for name, place in (("Roof south", at(-OVERHANG, -OVERHANG, eaves, 0, PITCH)),
                    ("Roof north", at(LENGTH + OVERHANG, WIDTH + OVERHANG, eaves, 180, PITCH))):
    side = make("IfcSlab", name, None, place, profile(half, LENGTH + 2 * OVERHANG), roof_type, "ROOF")
    api.aggregate.assign_object(model, products=[side], relating_object=roof)

# ---- rooms -----------------------------------------------------------------------------
for number, long_name, x0, x1 in (
    ("0.01", "Living", WALL, MIDDLE), ("0.02", "Kitchen", MIDDLE + PARTITION, LENGTH - WALL),
):
    space = make("IfcSpace", number, None, at(x0, WALL, 0.0), box(x1 - x0, inside_y, CLEAR), predefined="INTERNAL")
    space.LongName = long_name
    api.aggregate.assign_object(model, products=[space], relating_object=ground)
    areas = api.pset.add_qto(model, product=space, name="Qto_SpaceBaseQuantities")
    api.pset.edit_qto(model, qto=areas, properties={"NetFloorArea": round((x1 - x0) * inside_y, 3)})

if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "example_house.ifc"
    if not path.lower().endswith(".ifc"):
        sys.exit(f"{path} does not end with .ifc")  # writing model.ifczip would delete a model.ifc next to it
    model.write(path)
    elements = [e for e in model.by_type("IfcElement") if not e.is_a("IfcFeatureElement")]  # openings are none
    print(f"{path}: {len(elements)} elements on {len(model.by_type('IfcBuildingStorey'))} storeys")
