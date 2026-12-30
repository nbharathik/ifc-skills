"""The repository fits together: versions, links, sizes, manifests, house style."""

import ast
import collections
import json
import re
import subprocess

import pytest
from common import GUIDES, ROOT, SKILLS, code_blocks

SKILL_FILES = sorted(SKILLS.glob("*/SKILL.md"))
PROGRAMS = sorted(SKILLS.glob("*/scripts/*.py"))


def frontmatter(path):
    head = path.read_text(encoding="utf-8").split("---\n")[1]
    fields = dict(re.findall(r"^(\w+): (.+)$", head, re.M))
    fields["version"] = re.search(r'^  version: "(.+)"$', head, re.M).group(1)
    return fields


@pytest.mark.parametrize("path", SKILL_FILES, ids=lambda p: p.parent.name)
def test_frontmatter(path):
    fields = frontmatter(path)
    assert fields["name"] == path.parent.name
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", fields["name"]) and len(fields["name"]) <= 64
    assert 50 < len(fields["description"]) <= 1024 and not re.search(r"[<>]", fields["description"])
    assert fields["license"] == "MIT"


def test_one_version_everywhere():
    versions = {str(p.relative_to(ROOT)): frontmatter(p)["version"] for p in SKILL_FILES}
    versions["plugin.json"] = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
    versions["CITATION.cff"] = re.search(
        r"^version: (\S+)$", (ROOT / "CITATION.cff").read_text(encoding="utf-8"), re.M
    ).group(1)
    versions["CHANGELOG.md"] = re.search(
        r"^## (\d\S*)", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M
    ).group(1)
    assert len(set(versions.values())) == 1, versions


def test_manifests():
    plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
    assert plugin["name"] in [p["name"] for p in market["plugins"]]


@pytest.mark.parametrize("path", GUIDES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_guides_stay_short(path):
    lines = len(path.read_text(encoding="utf-8").splitlines())
    assert lines < (400 if path.name == "SKILL.md" else 100)


@pytest.mark.parametrize("path", GUIDES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_every_file_a_guide_mentions_exists(path):
    text = path.read_text(encoding="utf-8")
    places = [path.parent, SKILLS / "ifc"]
    for name in set(re.findall(r"`([\w-]+\.md)`", text)):
        assert any((place / name).exists() for place in places), name
    for name in set(re.findall(r"\b(\w+\.py)\b", text)):
        if name not in ("ifcs.py",):  # copied into the user's project
            assert any((place / "scripts" / name).exists() for place in places), name
    for skill in set(re.findall(r"`(ifc-[a-z]+)`", text)):
        assert (SKILLS / skill / "SKILL.md").exists(), skill


def test_every_guide_is_listed_in_the_skill():
    text = (SKILLS / "ifc/SKILL.md").read_text(encoding="utf-8")
    missing = [p.name for p in (SKILLS / "ifc").glob("*.md") if p.name != "SKILL.md" and f"`{p.name}`" not in text]
    assert not missing


def test_readme_lists_every_skill():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert not [p.parent.name for p in SKILL_FILES if f"`{p.parent.name}`" not in text]


@pytest.mark.parametrize("name", ["README.md", "CONTRIBUTING.md", "CHANGELOG.md"])
def test_links_work_on_main(name):
    """tests/ and evals/ are only on the dev branch, so links to them need the full address."""
    links = re.findall(r'(?:\]\(|src="|srcset="|href=")([^)"#]+)', (ROOT / name).read_text(encoding="utf-8"))
    local = [link for link in links if "://" not in link]
    assert not [link for link in local if link.startswith(("tests", "evals")) or not (ROOT / link).exists()]


@pytest.mark.parametrize("path", GUIDES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_punctuation(path):
    assert not re.search("[\u2014\u00b7]", path.read_text(encoding="utf-8")), "no em dashes or middle dots"


@pytest.mark.parametrize("path", PROGRAMS, ids=lambda p: f"{p.parent.parent.name}/{p.name}")
def test_programs_explain_themselves(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    assert path.name in (ast.get_docstring(tree) or ""), "the docstring shows how to run it"


def test_no_models_in_the_repository():
    listed = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True)
    files = listed.stdout.split("\n") if listed.returncode == 0 else [str(p) for p in ROOT.rglob("*")]
    assert not [f for f in files if f.lower().endswith((".ifc", ".ifczip", ".ifcxml"))]


def test_unit_helper_is_the_same_everywhere():
    """si_factor is copied so that every program stands alone. All copies must do the same."""
    sources = {
        p.name: p.read_text(encoding="utf-8") for p in PROGRAMS if "def si_factor" in p.read_text(encoding="utf-8")
    }
    sources["SKILL.md"] = next(b for b in code_blocks(SKILLS / "ifc/SKILL.md") if "def si_factor" in b)
    assert len(sources) >= 3
    bodies = set()
    for source in sources.values():
        function = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == "si_factor")
        bodies.add(ast.dump(ast.Module(function.body[1:], [])))  # without the docstring
    assert len(bodies) == 1


def test_shape_helper_is_the_same_everywhere():
    """shapes() gives every element to the geometry engine that can draw it. Nothing else may use the faster one."""
    engine, copies = "cgal", collections.defaultdict(list)
    names = ("FAST", "body", "drawn_as", "solid_ids", "has_opening", "shapes")
    for path in PROGRAMS:
        source = path.read_text(encoding="utf-8")
        if engine in source:
            parts = {
                getattr(n, "name", None) or getattr(n.targets[0], "id", None): ast.get_source_segment(source, n)
                for n in ast.parse(source).body if isinstance(n, (ast.FunctionDef, ast.Assign))
            }
            assert source.count(engine) == parts["shapes"].count(engine), path.name
            for name in names:
                copies[name].append(parts[name])
    assert {name: (len(every), len(set(every))) for name, every in copies.items()} == dict.fromkeys(names, (5, 1))


def test_other_helpers_are_the_same_everywhere():
    """load() refuses a model that was cut off, results() never lets a program write over a model, and shared()
    measures what two shapes have in common, with the help of the others."""
    copies = dict(load=7, results=5, storey_of=2, wholes=2)
    copies |= dict.fromkeys(
        ("LINES", "Mesh", "turn", "world_shapes", "boxes", "meetings", "crossings", "widths", "filled", "shared"), 2)
    found = collections.defaultdict(list)
    for path in PROGRAMS:
        source = path.read_text(encoding="utf-8")
        for node in ast.parse(source).body:
            name = getattr(node, "name", None) or isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None)
            if name in copies:
                found[name].append(ast.get_source_segment(source, node))
    counted = {name: (len(every), len(set(every))) for name, every in found.items()}
    assert counted == {name: (number, 1) for name, number in copies.items()}
