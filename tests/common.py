"""Shared by all tests. The models are built by models.py, so no .ifc file is ever needed or committed."""

import contextlib
import functools
import importlib.util
import io
import pathlib
import re
import tempfile

with contextlib.redirect_stdout(io.StringIO()):  # IfcOpenShell prints a note when networkx is missing
    import ifcopenshell
    import ifcopenshell.api.aggregate
    import ifcopenshell.api.material
    import ifcopenshell.api.type
    import models

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKILLS = ROOT / "skills"
GUIDES = sorted(SKILLS.glob("*/*.md"))
SCHEMAS = ("IFC2X3", "IFC4", "IFC4X3")
VERSION = tuple(int(part) for part in ifcopenshell.version.split(".")[:3])  # (0, 8, 5)
TEMP = pathlib.Path(tempfile.mkdtemp(prefix="ifc-skills-"))


def quiet(function, *args, **kwargs):
    """Call something that prints more than anyone wants to read."""
    with contextlib.redirect_stdout(io.StringIO()):
        return function(*args, **kwargs)


def build(schema="IFC4", unit="mm", bare=False):
    """A fresh Test House in memory, and the facts about it."""
    return quiet(models.house, schema, unit, bare)


def house_file(schema="IFC4", unit="mm", bare=False):
    """The same house on disk, written once per test run. Do not write to it."""
    return _house_file(schema, unit, bare)


@functools.lru_cache(maxsize=None)
def _house_file(schema, unit, bare):
    model, facts = build(schema, unit, bare)
    path = TEMP / f"house-{schema}-{unit}{'-bare' if bare else ''}.ifc"
    model.write(str(path))
    return str(path), facts


def save(model, name):
    path = str(TEMP / name)
    model.write(path)
    return path


@functools.lru_cache(maxsize=None)
def program(skill, name):
    """Import one of the programs that ship with a skill, without running it."""
    path = SKILLS / skill / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"{skill.replace('-', '_')}_{name}", path)
    module = importlib.util.module_from_spec(spec)
    quiet(spec.loader.exec_module, module)
    return module


def code_blocks(path, language="python"):
    """Fenced code blocks of a guide, with the indentation of a surrounding list removed."""
    blocks = []
    for indent, body in re.findall(rf"^( *)```{language}\n(.*?)^\1```", path.read_text(encoding="utf-8"), re.M | re.S):
        blocks.append("\n".join(line[len(indent) :] for line in body.split("\n")))
    return blocks


def named(model, name, ifc_class="IfcElement"):
    return next(e for e in model.by_type(ifc_class) if e.Name == name)


def volumes(model, elements, settings=(), **engine):
    """GlobalId -> (volume in m3, lowest corner, highest corner), by default with IfcOpenShell's default engine."""
    import ifcopenshell.geom
    import ifcopenshell.util.shape
    import numpy as np

    options = ifcopenshell.geom.settings()
    options.set("use-world-coords", True)
    for name, value in dict(settings).items():
        options.set(name, value)
    found = {}
    for element in elements:
        shape = ifcopenshell.geom.create_shape(options, element, **engine)
        points = np.array(shape.geometry.verts).reshape(-1, 3)
        found[element.GlobalId] = (ifcopenshell.util.shape.get_volume(shape.geometry), points.min(0), points.max(0))
    return found


def rectangle(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def drawn(b, cls, name, *solids, height=3.0, layers=None, at=None):
    """An element made of upright solids. Each is given by the corners of its plan; everything is in metres."""
    items = []
    for corners in solids:
        points = [b.m.create_entity("IfcCartesianPoint", (float(x * b.k), float(y * b.k))) for x, y in corners]
        line = b.m.create_entity("IfcPolyline", [*points, points[0]])
        profile = b.m.create_entity("IfcArbitraryClosedProfileDef", "AREA", None, line)
        place = b.m.create_entity("IfcAxis2Placement3D", b.m.create_entity("IfcCartesianPoint", (0.0, 0.0, 0.0)))
        up = b.m.create_entity("IfcDirection", (0.0, 0.0, 1.0))
        items.append(b.m.create_entity("IfcExtrudedAreaSolid", profile, place, up, height * b.k))
    element = b.make(cls, name, b.storey, at)
    b.shape(element, b.m.create_entity("IfcShapeRepresentation", b.body, "Body", "SweptSolid", items))
    if layers:
        api = ifcopenshell.api.material
        layer_set = api.add_material_set(b.m, name=name, set_type="IfcMaterialLayerSet")
        layer = api.add_layer(b.m, layer_set=layer_set, material=api.add_material(b.m, name=name))
        layer.LayerThickness = layers * b.k
        api.assign_material(b.m, products=[element], type="IfcMaterialLayerSet", material=layer_set)
    return element


def cut_cabinets(b, count=1, whole=False):
    """Cabinets of 1 m3 with one type, which holds their shape, as exporters write furniture. Half of the first is
    cut away by an opening. With whole=True the opening belongs to the assembly that this cabinet is part of."""
    first = drawn(b, "IfcFurniture", "Cabinet 1", rectangle(0, 0, 1, 1), height=1.0)
    kind = b.make("IfcFurnitureType", "Cabinet")
    b.shape(kind, first.Representation.Representations[0])
    first.Representation = None
    more = [b.make("IfcFurniture", f"Cabinet {i + 1}", b.storey, models.matrix(2 * i)) for i in range(1, count)]
    cabinets = [first, *more]
    ifcopenshell.api.type.assign_type(b.m, related_objects=cabinets, relating_type=kind)
    host = first
    if whole:
        host = b.make("IfcElementAssembly", "Kitchen", b.storey, models.matrix())
        ifcopenshell.api.aggregate.assign_object(b.m, products=[first], relating_object=host)
    b.opening(host, models.matrix(0.5, -0.5), 1, 2, 1)
    return cabinets


def bench(schema="IFC4", unit="mm"):
    """An empty storey to put odd shapes on."""
    b = quiet(models.Builder, schema, unit)
    b.storey = b.make("IfcBuildingStorey", "Ground", at=models.matrix())
    return b


def add_ring(b, element, radians=1.5):
    """Give an element a second solid that is revolved: 0.3 m3 for 1.5 radians. Returns that solid."""
    entity, shape = b.m.create_entity, element.Representation.Representations[0]
    upright = shape.Items[0]
    corners = rectangle(5, 0, 5.2, 0.2 / 1.02)
    points = [entity("IfcCartesianPoint", (float(x * b.k), float(y * b.k))) for x, y in corners]
    profile = entity("IfcArbitraryClosedProfileDef", "AREA", None, entity("IfcPolyline", [*points, points[0]]))
    axis = entity(
        "IfcAxis1Placement", entity("IfcCartesianPoint", (0.0, 0.0, 0.0)), entity("IfcDirection", (0.0, 1.0, 0.0))
    )
    solid = entity("IfcRevolvedAreaSolid", profile, upright.Position, axis, float(radians))
    shape.Items = [upright, solid]
    return solid
