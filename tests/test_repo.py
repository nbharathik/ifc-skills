"""The repository fits together: versions, links, sizes, manifests, house style."""

import ast
import collections
import json
import re
import subprocess

import pytest
import yaml
from common import GUIDES, ROOT, SKILL, code_blocks

PROGRAMS = sorted(SKILL.glob("scripts/*.py"))
CATEGORIES = ("measure", "check", "change", "share")


def header_and_body(path):
    """The header of a file as a dictionary, and the text below it."""
    start, head, body = path.read_text(encoding="utf-8").split("---\n", 2)
    assert not start, "the header comes first"
    return yaml.safe_load(head), body


def test_there_is_one_skill_with_four_categories():
    """The general part is two files: SKILL.md, and essentials.md about IFC itself. All else is a sub-skill."""
    assert [p.name for p in SKILL.parent.iterdir()] == ["ifc"] and not list(SKILL.glob("*/SKILL.md"))
    assert {p.name for p in SKILL.iterdir() if p.is_dir()} == {*CATEGORIES, "scripts"}
    assert {p.name for p in SKILL.glob("*.md")} == {"SKILL.md", "essentials.md"}


@pytest.mark.parametrize("path", GUIDES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_every_file_has_the_same_format(path):
    """SKILL.md as https://agentskills.io/specification asks. The guides have the same header, which says what the
    file is about and when to read it, then a title and sections. The pitfalls are always the last one."""
    fields, body = header_and_body(path)
    main = path.name == "SKILL.md"
    assert list(fields) == ["name", "description", *(["license", "compatibility", "metadata"] if main else [])]
    assert fields["name"] == (path.parent if main else path).stem
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", fields["name"]) and len(fields["name"]) <= 64
    assert 50 < len(fields["description"]) <= 1024 and not re.search(r"[<>]", fields["description"])
    assert ("Use for " if main else "Read ") in fields["description"], "says when"
    text = re.sub(r"^( *)```.*?^\1```", "", body, flags=re.M | re.S)
    titles, sections = re.findall(r"^# (.+)$", text, re.M), re.findall(r"^## (.+)$", text, re.M)
    assert len(titles) == 1 and text.startswith(f"\n# {titles[0]}\n\n")
    assert len(set(sections)) == len(sections) and "Pitfalls" not in sections[:-1]


def test_skill_header():
    fields, _ = header_and_body(SKILL / "SKILL.md")
    assert fields["license"] == "MIT" and len(fields["compatibility"]) <= 500
    assert all(isinstance(value, str) for value in fields["metadata"].values())


def test_one_version_everywhere():
    versions = {"SKILL.md": header_and_body(SKILL / "SKILL.md")[0]["metadata"]["version"]}
    versions["plugin.json"] = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))["version"]
    versions["CHANGELOG.md"] = re.search(
        r"^## (\d\S*)", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M
    ).group(1)
    assert len(set(versions.values())) == 1, versions


def test_manifests():
    plugin = json.loads((ROOT / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
    market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
    assert plugin["name"] in [p["name"] for p in market["plugins"]]


@pytest.mark.parametrize("path", GUIDES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_files_stay_short(path):
    """An agent reads SKILL.md for every question. The format recommends fewer than 5,000 tokens for that, which
    are about 12,500 characters of this text, and a table of contents for other files of more than 100 lines."""
    _, body = header_and_body(path)
    lines = len(body.splitlines())
    if path.name == "SKILL.md":
        assert len(body) < 12_500
    else:
        assert lines < 150 and (lines <= 100 or re.search("^Contents: ", body, re.M))


@pytest.mark.parametrize("path", GUIDES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_every_file_a_guide_mentions_exists(path):
    """An agent reads one guide after the other, so each name of a guide says in which folder it is."""
    text = path.read_text(encoding="utf-8")
    for name in {*re.findall(r"`([\w/-]+\.md)`", text), *re.findall(r"[\w-]+/[\w-]+\.md\b", text)}:
        assert (SKILL / name).exists(), name
    for name in set(re.findall(r"\b(\w+\.py)\b", text)):
        assert (SKILL / "scripts" / name).exists(), name


def test_skill_links_every_guide():
    """Directly, because agents may read only the start of a file that another guide sends them to."""
    links = re.findall(r"\]\(([^)]+)\)", (SKILL / "SKILL.md").read_text(encoding="utf-8"))
    assert sorted(links) == sorted(p.relative_to(SKILL).as_posix() for p in GUIDES if p.name != "SKILL.md")


def test_a_guide_names_every_program():
    text = "".join(path.read_text(encoding="utf-8") for path in GUIDES)
    assert not [p.name for p in PROGRAMS if f"scripts/{p.name}" not in text]


def test_readme_lists_every_guide():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    listed = re.findall(r"^\| \[([\w-]+)\]\(skills/ifc/([\w-]+/[\w-]+)\.md\) \| [^|]+ \| [^|]+ \|$", text, re.M)
    guides = [p.relative_to(SKILL).with_suffix("").as_posix() for p in GUIDES if p.parent != SKILL]
    assert sorted(path for _, path in listed) == sorted(guides)
    assert all(f"](skills/ifc/{p.name})" in text for p in GUIDES if p.parent == SKILL), "the general part"
    assert all(path.endswith(f"/{name}") for name, path in listed) and f"{len(guides)} sub-skills" in text
    assert not [name for name in CATEGORIES if f"**[{name.title()}](skills/ifc/{name})**" not in text]


@pytest.mark.parametrize("name", ["README.md", "INSTALL.md", "CONTRIBUTING.md", "CHANGELOG.md"])
def test_links_work_on_main(name):
    """tests/ and evals/ are only on the dev branch, so links to them need the full address."""
    links = re.findall(r'(?:\]\(|src="|srcset="|href=")([^)"#]+)', (ROOT / name).read_text(encoding="utf-8"))
    local = [link for link in links if "://" not in link]
    assert not [link for link in local if link.startswith(("tests", "evals")) or not (ROOT / link).exists()]


def test_update_has_both_commands():
    """Without the first one, Claude Code says that the installed version is already the latest."""
    text = (ROOT / "INSTALL.md").read_text(encoding="utf-8")
    both = ["claude plugin marketplace update ifc-skills", "claude plugin update ifc-skills@ifc-skills"]
    assert re.findall(r"^ *(claude .+)$", text.split("\n## Update\n")[1], re.M) == both


@pytest.mark.parametrize("path", GUIDES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_punctuation(path):
    assert not re.search("[\u2014\u00b7]", path.read_text(encoding="utf-8")), "no em dashes or middle dots"


@pytest.mark.parametrize("path", PROGRAMS, ids=lambda p: p.name)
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
    sources["SKILL.md"] = next(b for b in code_blocks(SKILL / "SKILL.md") if "def si_factor" in b)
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
