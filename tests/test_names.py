"""Every IFC class, attribute, property set, property, function and argument that a guide names must exist.

This is what keeps invented names out. A guide may name something that does not exist only
as an example of a mistake, and then it is listed in MISTAKES.
"""

import builtins
import functools
import importlib
import inspect
import pkgutil
import re

import bcf.bcfxml
import bcf.v2.bcfxml
import bcf.v2.model
import bcf.v2.topic
import bcf.v2.visinfo
import ifc5d.qto
import ifccsv
import ifcpatch
import ifcpatch.recipes
import ifctester.ids
import ifctester.reporter
import pyproj
import pytest
from common import GUIDES, SKILLS, quiet

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.geom
import ifcopenshell.util.pset
import ifcopenshell.util.shape_builder
import ifcopenshell.validate

PRODUCTS = {"IfcOpenShell", "IfcConvert", "IfcDiff", "IfcCSV", "IfcCsv", "IfcPatch", "IfcClash", "IfcTester"}
MISTAKES = {"Pset_WallCommon.ThermalRating", "Pset_AgentAuthored"}
OTHERS = {  # capitalised names that are no attributes, properties, recipes or parts of the library
    "BaseQuantities", "SearchText", "ThermalRating", "ZipFile", "XmlDateTime", "Body", "Model",
}
SCHEMAS = [ifcopenshell.ifcopenshell_wrapper.schema_by_name(s) for s in ("IFC2X3", "IFC4", "IFC4X3_ADD2")]
# How the guides shorten module names, as introduced in SKILL.md or in the guide itself.
SHORT = {
    "element_util": "ifcopenshell.util.element",
    "unit_util": "ifcopenshell.util.unit",
    "geolocation": "ifcopenshell.util.geolocation",
    "inspect": "inspect",
    "csv": "csv",
    "difflib": "difflib",
    "os": "os",
    "sys": "sys",
    "multiprocessing": "multiprocessing",
    "bcf": "bcf",
}
# Keys and attributes of results. The test_facts files read each of them from a real result.
RESULTS = {
    "dir",
    "logger.statements",
    "total_applicable",
    "total_applicable_pass",
    "global_id",
    "spec_url",
    "supertype",
    "subtypes",
    "predefined_type",
    "task.TaskTime",
}
PACKAGES = ("ifcopenshell", "ifctester", "ifcpatch", "ifccsv", "ifc5d", "bcf", "pyproj")


def spans(path):
    """Inline code in a guide, without the fenced blocks (test_guides.py runs those)."""
    text = re.sub(r"^( *)```.*?^\1```", "", path.read_text(encoding="utf-8"), flags=re.M | re.S)
    return [re.sub(r"\s+", " ", s) for s in re.findall(r"`([^`]+)`", text)]


@functools.lru_cache(maxsize=None)
def library():
    """Name -> the functions, classes and constants of that name in IfcOpenShell and its companions."""
    found = {}
    modules = [
        ifcopenshell,
        ifcopenshell.geom,
        ifcopenshell.validate,
        ifcopenshell.file,
        ifcopenshell.geom.settings,
        ifcopenshell.geom.tree,
        ifcopenshell.entity_instance,
    ]
    for parent in ("ifcopenshell.util", "ifcopenshell.api"):
        for info in pkgutil.iter_modules(importlib.import_module(parent).__path__):
            try:
                modules.append(quiet(importlib.import_module, f"{parent}.{info.name}"))
            except ImportError:  # a helper with a dependency of its own
                continue
    modules += [
        bcf.bcfxml,
        bcf.v2.bcfxml.BcfXml,
        bcf.v2.topic.TopicHandler,
        bcf.v2.visinfo.VisualizationInfoHandler,
        bcf.v2.model,
        bcf.v2.model.Topic,
        ifccsv,
        ifccsv.IfcCsv,
        ifc5d.qto,
        ifcpatch,
        ifctester.ids,
        ifctester.ids.Ids,
        ifctester.ids.Specification,
        ifctester.reporter,
        pyproj,
        ifcopenshell.util.shape_builder,
    ]
    for module in modules:
        for name in dir(module):
            if not name.startswith("__"):
                found.setdefault(name, []).append(getattr(module, name))
    return found


def resolve(dotted):
    """`root.remove_product` or `element_util.get_psets` -> the objects it can mean."""
    first, _, rest = dotted.partition(".")
    paths = [dotted, f"{SHORT.get(first, first)}.{rest}", f"ifcopenshell.api.{dotted}", f"ifcopenshell.{dotted}"]
    for path in paths:
        parts = path.strip(".").split(".")
        for cut in [*range(len(parts) - 1, 0, -1), len(parts)]:  # api functions share their module's name
            try:
                thing = quiet(importlib.import_module, ".".join(parts[:cut]))
                for name in parts[cut:]:
                    thing = getattr(thing, name)
                return [thing]
            except (ImportError, AttributeError):
                continue
    return library().get(dotted.rsplit(".", 1)[-1], [])


@functools.lru_cache(maxsize=None)
def capitalised():
    """The attributes of all classes, the properties of all standard sets, IfcPatch's recipes, Python's own names."""
    entities = [d.as_entity() for s in SCHEMAS for d in s.declarations() if d.as_entity()]
    found = {a.name() for e in entities for a in (*e.all_attributes(), *e.all_inverse_attributes())}
    for schema in ("IFC2X3", "IFC4", "IFC4X3"):
        for file in ifcopenshell.util.pset.get_template(schema).templates:
            found |= {p.Name for p in file.by_type("IfcPropertyTemplate")}
    return found | {m.name for m in pkgutil.iter_modules(ifcpatch.recipes.__path__)} | set(dir(builtins))


def takes(function, argument):
    try:
        parameters = inspect.signature(function).parameters
    except (TypeError, ValueError):
        return True
    return argument in parameters or any(p.kind is p.VAR_KEYWORD for p in parameters.values())


def declaration(name):
    for schema in SCHEMAS:
        try:
            yield schema.declaration_by_name(name)
        except RuntimeError:
            continue


@pytest.mark.parametrize("path", GUIDES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_ifc_names(path):
    text, wrong = path.read_text(encoding="utf-8"), []
    for name, attribute in set(re.findall(r"\b(Ifc[A-Z]\w+\*?)(?:\.([A-Z]\w+))?", text)):
        if name in PRODUCTS or name.endswith("*") or name + "*" in text and not list(declaration(name)):
            continue
        found = list(declaration(name))
        if not found:
            wrong.append(name)
        elif attribute:
            names = {a.name() for d in found for a in (*d.all_attributes(), *d.all_inverse_attributes())}
            if attribute not in names:
                wrong.append(f"{name}.{attribute}")
    assert not wrong, "not in IFC2X3, IFC4 or IFC4X3"


@pytest.mark.parametrize("path", GUIDES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_property_names(path):
    text, wrong = path.read_text(encoding="utf-8"), []
    templates = [ifcopenshell.util.pset.get_template(s) for s in ("IFC2X3", "IFC4", "IFC4X3")]
    for name, prop in set(re.findall(r"\b((?:Pset|Qto)_[A-Z]\w+)(?:\.([A-Z]\w+))?", text)):
        if {name, f"{name}.{prop}"} & MISTAKES or name.startswith("Pset_Revit"):
            continue
        sets = [s for s in (t.get_by_name(name) for t in templates) if s]
        if not sets:
            wrong.append(name)
        elif prop and prop not in {p.Name for s in sets for p in s.HasPropertyTemplates or ()}:
            wrong.append(f"{name}.{prop}")
    assert not wrong, "not a standard property set or property"


@pytest.mark.parametrize("path", GUIDES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_attribute_names(path):
    """Names such as HasFillings or ScheduleFinish, which mostly stand there without their class."""
    code = "\n".join([*re.findall(r"```.*?```", path.read_text(encoding="utf-8"), re.S), *spans(path)])
    names = set(re.findall(r"(?<![\w.$/#-])(?:[A-Z][a-z0-9]+){2,}(?![\w-])", code))
    names |= set(re.findall(r"\.((?:[A-Z][a-z0-9]+)+)\b", code))
    names |= {span for span in spans(path) if re.fullmatch("[A-Z][a-z]+", span)}
    unknown = {n for n in names if not n.startswith("Ifc")} - capitalised() - set(library()) - OTHERS
    assert not unknown, "no attribute, property, recipe or name of the library"


@pytest.mark.parametrize("path", GUIDES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_functions_and_arguments(path):
    known = set()  # names that belong to our own programs: report keys, options, helper functions
    for folder in {path.parent, SKILLS / "ifc"}:
        for file in folder.glob("scripts/*.py"):
            known |= set(re.findall(r"\w+", file.read_text(encoding="utf-8")))
    for block in re.findall(r"```.*?```", path.read_text(encoding="utf-8"), re.S):
        known |= set(re.findall(r"\w+", block))
    wrong = []
    for span in spans(path):
        call = re.match(r"^((?:[a-zA-Z_]\w*\.)*[a-zA-Z_]\w*)\((.*)\)", span)
        dotted = re.match(r"^((?:[a-z_]\w*\.)+[a-zA-Z_]\w*)$", span)
        plain = re.match(r"^([a-z]+(?:_[a-z0-9]+)+)$", span)
        name = (call or dotted or plain) and (call or dotted or plain).group(1)
        if not name or name in RESULTS or re.search(r"\.(ifc|py|md|json|ids|csv|png|bcf|version)$", name):
            continue
        last = name.rsplit(".", 1)[-1]
        ours = last in known and (plain or not name.startswith(PACKAGES))
        targets = [*resolve(name), *(library().get(last, []) if "." not in name else [])]
        if not targets and not ours:
            wrong.append(name)
        elif call:
            for argument in re.findall(r"(?:^|[(, ])(\w+)=", call.group(2)):
                if targets and not any(takes(t, argument) for t in targets if callable(t)):
                    wrong.append(f"{name}({argument}=)")
    assert not wrong, "not found in IfcOpenShell or its companions"


def test_the_check_itself_notices_invented_names():
    assert not list(declaration("IfcWallThing")) and not resolve("root.remove_everything")
    assert not resolve("get_all_the_walls") and not takes(resolve("root.create_entity")[0], "ifc_klass")
