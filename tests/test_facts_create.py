"""What ifc-create/SKILL.md says about the IfcOpenShell API is true. See test_facts_core.py."""

import math

import models
import numpy as np
import pytest
from common import build, quiet, volumes

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.owner
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.style
import ifcopenshell.api.type
import ifcopenshell.geom
import ifcopenshell.util.placement as placement_util
import ifcopenshell.util.representation
from ifcopenshell.util.shape_builder import ShapeBuilder

api = ifcopenshell.api


@pytest.fixture
def b():
    """An empty millimetre project with a site, a building and a first floor at 3 m."""
    builder = quiet(models.Builder, "IFC4", "mm")
    site, building = (
        builder.make("IfcSite", "Site", at=models.matrix()),
        builder.make("IfcBuilding", "Building", at=models.matrix()),
    )
    builder.storey = builder.make("IfcBuildingStorey", "First", at=models.matrix(z=3.0))
    for child, parent in ((site, builder.project), (building, site), (builder.storey, building)):
        api.aggregate.assign_object(builder.m, products=[child], relating_object=parent)
    yield builder
    builder.done()


def size(b, representation):
    """Size in metres of an element that has this shape."""
    element = b.shape(b.make("IfcBuildingElementProxy", "x", at=models.matrix()), representation)
    _, low, high = volumes(b.m, [element])[element.GlobalId]
    return np.round(high - low, 3).tolist()


def test_calls_that_take_metres(b):
    g, m = api.geometry, b.m
    assert size(b, g.add_wall_representation(m, context=b.body, length=5.0, height=2.5, thickness=0.2)) == [
        5.0,
        0.2,
        2.5,
    ]
    assert size(
        b,
        g.add_slab_representation(
            m, context=b.body, depth=0.2, polyline=[(0.0, 0.0), (4.0, 0.0), (4.0, 3.0), (0.0, 3.0)]
        ),
    ) == [4.0, 3.0, 0.2]
    vertices = [[(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)]]
    faces = [[(0, 2, 1), (0, 1, 3), (1, 2, 3), (0, 3, 2)]]
    assert size(b, g.add_mesh_representation(m, context=b.body, vertices=vertices, faces=faces)) == [1.0, 1.0, 1.0]
    profile = m.create_entity("IfcRectangleProfileDef", ProfileType="AREA", XDim=300.0, YDim=200.0)  # project units
    assert size(b, g.add_profile_representation(m, context=b.body, profile=profile, depth=2.7)) == [0.3, 0.2, 2.7]
    wall = b.make("IfcWall", "Two points")
    b.shape(
        wall,
        g.create_2pt_wall(
            m, element=wall, context=b.body, p1=(1.0, 1.0), p2=(5.0, 1.0), elevation=0.0, height=2.5, thickness=0.2
        ),
    )
    _, low, high = volumes(m, [wall])[wall.GlobalId]
    assert np.round(high - low, 3).tolist() == [4.0, 0.2, 2.5]


def test_calls_that_take_project_units(b):
    g, m = api.geometry, b.m
    door = lambda width, height: size(
        b, g.add_door_representation(m, context=b.body, overall_width=width, overall_height=height)
    )
    assert door(900.0, 2100.0)[2] == pytest.approx(2.1, abs=0.03)
    assert door(0.9, 2.1)[0] == pytest.approx(0.24, abs=0.03), "in metres you get a door 24 cm wide, and no error"
    window = size(b, g.add_window_representation(m, context=b.body, overall_width=1200.0, overall_height=1000.0))
    assert (window[0], window[2]) == pytest.approx((1.2, 1.0), abs=0.01)
    shapes = ShapeBuilder(m)
    solid = shapes.extrude(shapes.rectangle(size=np.array((2000.0, 1000.0))), magnitude=500.0)
    assert size(b, shapes.get_representation(b.body, [solid])) == [2.0, 1.0, 0.5]


@pytest.mark.parametrize("options, k, direction", [({}, 1.0, -90), ({"is_si": False}, 1000.0, 21.74)])
def test_create_2pt_wall_is_right_only_in_metres(b, options, k, direction):
    """A wall from (5, 8) to (5, 2) runs to the south."""
    wall, ends = b.make("IfcWall", "Wall"), {"p1": (5 * k, 8 * k), "p2": (5 * k, 2 * k), "elevation": 0.0}
    api.geometry.create_2pt_wall(
        b.m, element=wall, context=b.body, height=2.5 * k, thickness=0.2 * k, **ends, **options)
    matrix = placement_util.get_local_placement(wall.ObjectPlacement)
    assert math.degrees(math.atan2(matrix[1, 0], matrix[0, 0])) == pytest.approx(direction, abs=0.01)


def test_placement_is_in_world_coordinates(b):
    height = lambda e: placement_util.get_local_placement(e.ObjectPlacement)[2, 3]
    chairs = []
    for contain_first in (True, False):
        chair = api.root.create_entity(b.m, ifc_class="IfcFurniture", name="Chair")
        steps = [
            lambda: api.spatial.assign_container(b.m, products=[chair], relating_structure=b.storey),
            lambda: api.geometry.edit_object_placement(b.m, product=chair, matrix=models.matrix(1, 1, 3)),
        ]
        for step in steps if contain_first else steps[::-1]:
            step()
        assert height(chair) == 3000 and chair.ObjectPlacement.RelativePlacement.Location.Coordinates[2] == 0
        chairs.append(chair)
    api.geometry.edit_object_placement(b.m, product=b.storey, matrix=models.matrix(z=3.5))
    assert [height(c) for c in chairs] == [3000, 3000], "moving a storey leaves its contents"
    api.geometry.edit_object_placement(
        b.m, product=b.storey, matrix=models.matrix(z=4.5), should_transform_children=True
    )
    assert [height(c) for c in chairs] == [4000, 4000]


def test_colour_of_a_material(b):
    """Shows on elements of one material, not on layered ones; those need the style on the shape."""
    m = b.m

    def colour(element):
        shape = ifcopenshell.geom.create_shape(ifcopenshell.geom.settings(), element)
        found = [
            (round(c.r(), 2), round(c.g(), 2), round(c.b(), 2)) for c in (x.diffuse for x in shape.geometry.materials)
        ]
        return found == [(0.7, 0.3, 0.2)]

    style = api.style.add_style(m, name="Brick")
    api.style.add_surface_style(
        m,
        style=style,
        ifc_class="IfcSurfaceStyleShading",
        attributes={"SurfaceColour": {"Name": None, "Red": 0.7, "Green": 0.3, "Blue": 0.2}, "Transparency": 0.0},
    )
    brick = api.material.add_material(m, name="Brick")
    api.style.assign_material_style(m, material=brick, style=style, context=b.body)
    plain = b.wall("Plain", b.storey, models.matrix(0, 0, 3), 3.0, 0.2)
    api.material.assign_material(m, products=[plain], material=brick)
    layered = b.wall("Layered", b.storey, models.matrix(0, 5, 3), 3.0, 0.2)
    layers = api.material.add_material_set(m, name="Set", set_type="IfcMaterialLayerSet")
    for material, thickness in ((brick, 100.0), (api.material.add_material(m, name="Plaster"), 100.0)):
        api.material.edit_layer(
            m,
            layer=api.material.add_layer(m, layer_set=layers, material=material),
            attributes={"LayerThickness": thickness},
        )
    api.material.assign_material(m, products=[layered], type="IfcMaterialLayerSet", material=layers)
    assert colour(plain) and not colour(layered)
    api.style.assign_representation_styles(
        m, shape_representation=layered.Representation.Representations[0], styles=[style]
    )
    assert colour(layered)


def test_type_does_not_fill_in_the_door_size(b):
    m = b.m
    kind = api.root.create_entity(m, ifc_class="IfcDoorType", name="D90", predefined_type="DOOR")
    shape = api.geometry.add_door_representation(m, context=b.body, overall_width=900.0, overall_height=2100.0)
    api.geometry.assign_representation(m, product=kind, representation=shape)
    door = b.make("IfcDoor", "Door", b.storey, models.matrix(0, 0, 3))
    api.type.assign_type(m, related_objects=[door], relating_type=kind)
    assert door.OverallWidth is None and door.OverallHeight is None
    assert volumes(m, [door])[door.GlobalId][2][2] == pytest.approx(5.1, abs=0.03), "it takes the shape of the type"


def test_context_for_new_shapes():
    find = lambda m: ifcopenshell.util.representation.get_context(m, "Model", "Body", "MODEL_VIEW")
    assert find(build(bare=True)[0]).ContextIdentifier == "Body"
    old = ifcopenshell.file(schema="IFC2X3")
    old.create_entity("IfcGeometricRepresentationContext", ContextType="Model", CoordinateSpaceDimension=3)
    plain, builder = ifcopenshell.util.representation.get_context(old, "Model"), ShapeBuilder(old)
    cube = builder.extrude(builder.rectangle((1.0, 1.0)), 1.0)
    assert find(old) is None and builder.get_representation(plain, [cube]).RepresentationIdentifier is None


def test_ifc2x3_needs_a_user():
    with pytest.raises(Exception):
        api.root.create_entity(ifcopenshell.file(schema="IFC2X3"), ifc_class="IfcWall", name="W")


def test_ifc2x3_has_other_names():
    schema = ifcopenshell.schema_by_name("IFC2X3")
    classes = {e.name() for e in schema.entities()}
    assert {"IfcDoorStyle", "IfcWindowStyle"} <= classes and not {"IfcDoorType", "IfcWindowType"} & classes
    attributes = lambda name: {a.name() for a in schema.declaration_by_name(name).all_attributes()}
    assert "OperationType" in attributes("IfcDoorStyle") & attributes("IfcWindowStyle")
    assert "PartitioningType" not in attributes("IfcWindowStyle")
    assert "NumberOfRiser" in attributes("IfcStairFlight")
    assert "Transparency" not in attributes("IfcSurfaceStyleShading")


def test_ifc2x3_stairs_need_a_shape_type():
    """The API writes the kind of the stair into ObjectType there, and leaves the mandatory attribute empty."""
    b = quiet(models.Builder, "IFC2X3", "mm")
    stair = b.make("IfcStair", "Stair", predefined="STRAIGHT_RUN_STAIR")
    b.done()
    assert (stair.ObjectType, stair.ShapeType) == ("STRAIGHT_RUN_STAIR", None)
    attributes = ifcopenshell.schema_by_name("IFC2X3").declaration_by_name("IfcStair").all_attributes()
    assert [a.optional() for a in attributes if a.name() == "ShapeType"] == [False]


def test_layers_count_along_y_in_walls_and_upwards_in_slabs():
    b = models.Builder("IFC4", "mm")
    for cls, axis in (("IfcWall", "AXIS2"), ("IfcSlab", "AXIS3")):
        element, kind = b.make(cls, cls), b.make(f"{cls}Type", cls)
        layers = api.material.add_material_set(b.m, name=cls, set_type="IfcMaterialLayerSet")
        api.material.add_layer(b.m, layer_set=layers, material=api.material.add_material(b.m, name="Concrete"))
        api.material.assign_material(b.m, products=[kind], type="IfcMaterialLayerSet", material=layers)
        api.type.assign_type(b.m, related_objects=[element], relating_type=kind)
        usage = ifcopenshell.util.element.get_material(element)
        assert (usage.LayerSetDirection, usage.DirectionSense, usage.OffsetFromReferenceLine) == (axis, "POSITIVE", 0)
    b.done()


def test_ifc2x3_filling_leaves_the_owner_empty():
    b = quiet(models.Builder, "IFC2X3", "mm")
    wall, door, opening = (b.make(c, c) for c in ("IfcWall", "IfcDoor", "IfcOpeningElement"))
    api.feature.add_feature(b.m, feature=opening, element=wall)
    relation = api.feature.add_filling(b.m, opening=opening, element=door)
    b.done()
    assert relation.OwnerHistory is None
