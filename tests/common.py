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
