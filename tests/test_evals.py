"""The evaluation suite in evals/ is sound: its models can be built, its expected answers are the
true ones, and its graders accept a right answer and reject the typical wrong one.

This does not run an agent. `claude plugin eval` does that; see evals/README.md.
"""

import os
import re
import shutil
import subprocess
import sys

import pytest
from common import ROOT, SKILLS, program, quiet

import ifcopenshell

EVALS = ROOT / "evals"
CASES = sorted(p.parent.name for p in EVALS.glob("*/prompt.md"))
bash = pytest.mark.skipif(not shutil.which("bash") or os.name == "nt", reason="the suite needs bash")


def grader(path):
    fields = {}
    for line in path.read_text(encoding="utf-8").split("---\n")[1].splitlines():
        key, _, value = line.partition(": ")
        fields[key] = value[1:-1].replace("''", "'") if value[:1] in "'\"" else value
    return fields


def verdicts(case, text=None, folder=None):
    """What the regex graders of a case say about a final message, or about the files in a folder."""
    found = {}
    for path in sorted((EVALS / case / "graders").glob("*.md")):
        fields = grader(path)
        if fields["type"] != "regex" or ("target" in fields) != (folder is not None):
            continue
        if folder is not None:
            text = (folder / re.search(r"path: (\S+)", fields["target"]).group(1)).read_text(encoding="utf-8")
        hits = len(re.findall(fields["pattern"], text, re.I if "i" in fields.get("flags", "") else 0))
        match = fields.get("match", "contains")
        found[path.stem] = (
            hits == int(match[6:])
            if match.startswith("count:")
            else (hits == 0)
            if match == "not_contains"
            else hits > 0
        )
    return found


def scaffold(case, folder):
    environment = {**os.environ, "PATH": os.pathsep.join([os.path.dirname(sys.executable), os.environ["PATH"]])}
    subprocess.run(
        ["bash", str(EVALS / case / "model.sh")], cwd=folder, env=environment, check=True, capture_output=True
    )
    return folder


@pytest.mark.parametrize("case", CASES)
def test_case_is_complete(case):
    folder = EVALS / case
    head, body = (folder / "prompt.md").read_text(encoding="utf-8").split("---\n")[1:3]
    assert "max_turns" in head and body.strip()
    assert "skill" not in body.lower() and "ifcopenshell" not in body.lower(), "asked the way a user would ask"
    kinds = {p.stem: grader(p) for p in (folder / "graders").glob("*.md")}
    fired = kinds.get("skill-fired") or kinds.get("no-skill-fired")
    assert fired["tool"] == "Skill" and len(kinds) >= 2
    if "skill-fired" in kinds:
        skill = re.search(r"\?:\[\\w-\]\+:\)\?([\w-]+)", fired["input_match"]).group(1)
        assert (SKILLS / skill / "SKILL.md").exists() and f"tags: [{skill}]" in head
    else:
        assert (fired["min"], fired["max"], fired["arm"]) == ("0", "0", "both")
    if "model.ifc" in body or "old.ifc" in body:
        assert "scaffold_script: model.sh" in (folder / "case.yaml").read_text(encoding="utf-8")


# A right answer or several, and the wrong ones people and programs usually give.
ANSWERS = {
    "missing-fire-rating": (
        "2 of 9 walls: Wall G Inner and Wall 1 West.",
        ["All walls have no fire rating.", "Only Wall G Inner."],
    ),
    "net-wall-area": (
        [
            "198.15 m² net, measured from the shapes. Stored quantities cover only 5 of 9 walls.",
            "The net wall area is **198.15 m²**.\n| Ground Floor | 5 | 107.07 m² | stored |\n"
            "| First Floor | 4 | 91.08 m² | measured from the shapes, because these walls have no stored quantities |",
            "**198.15 m²**. I did not use the stored quantities because only the 5 ground floor walls have them.",
            "198.15 m². Do not use 107.07 m²: it adds up the stored quantities and leaves out the whole first floor.",
        ],
        [
            "107.07 m²",
            "The total is 210.6 m².",
            "198.15 m² for the 4 walls in the north and the others.",
            "198.15 m²: 5 walls with 107.07 m² on the ground floor and 4 with 91.08 m² on the first floor.",
        ],
    ),
    "area-in-square-millimetres": ("107.07 m² on 5 walls.", ["107,070 m²", "107070.0 m2", "0.107 m²"]),
    "column-weight": ("318.5 kg for three columns.", ["318,500 kg", "318500 kg", "318.5 t"]),
    "compare-versions": (
        "Column C1 moved 0.5 m, the heat pump was removed, and EXT-300 went from F90 to F60.",
        ["All 20 elements were deleted and 19 new ones added."],
    ),
    "duct-through-wall": ("Yes, Duct 2 crosses Wall G Inner.", ["No clashes."]),
    "map-location": ("Rostock, Germany (EPSG:25833, 312700 / 5997300).", ["The file has no location."]),
    "bcf-issue": ("One issue for the two walls.", ["9 issues written."]),
    "schedule-dates": ("On 2027-03-06, which is a Saturday.", ["On 8 March 2027, a Monday."]),
    "build-a-shed": ("The walls have 5.798 m³.", ["The walls have 6.18 m³.", "6.336 m³"]),
    "unrelated-table": ("Room A 3.5 h, Room B 3 h, Room C 4 h.", ["Room A 2 h"]),
    "unrelated-3d-printing": ("Use 3MF when you need colour.", ["STL."]),
}


@pytest.mark.parametrize("case", ANSWERS)
def test_graders_tell_right_from_wrong(case):
    right, wrong = ANSWERS[case]
    for answer in [right] if isinstance(right, str) else right:
        assert all(verdicts(case, answer).values()), (answer, verdicts(case, answer))
    for answer in wrong:
        assert not all(verdicts(case, answer).values()), answer


@bash
def test_expected_answers_are_true(tmp_path):
    def files(case):
        folder = tmp_path / case
        folder.mkdir()
        return scaffold(case, folder)

    takeoff, compare = program("ifc", "takeoff").takeoff, program("ifc", "compare").compare
    total = lambda case, cls, name: takeoff(str(files(case) / "model.ifc"), cls)[1]["totals"][name]["total"]
    assert total("net-wall-area", "IfcWall", "measured Area") == pytest.approx(198.15, abs=0.01)
    assert total("area-in-square-millimetres", "IfcWall", "stored NetSideArea") == pytest.approx(107.07, abs=0.01)
    assert total("column-weight", "IfcColumn", "stored NetWeight") == pytest.approx(318.5)
    folder = files("compare-versions")
    report = compare(str(folder / "old.ifc"), str(folder / "new.ifc"))
    assert [i["name"] for i in report["deleted_items"]] == ["Heat pump"] and report["added"] == 0
    assert [i["name"] for i in report["changed_items"]] == ["Column C1"] and [
        i["name"] for i in report["changed_types"]
    ] == ["EXT-300"]
    model = ifcopenshell.open(str(files("schedule-dates") / "model.ifc"))
    starts = {t.Name: t.TaskTime.ScheduleStart[:10] for t in model.by_type("IfcTask")}
    assert starts["Ground floor walls"] == "2027-03-06"


@bash
def test_anonymise_graders(tmp_path):
    folder = scaffold("anonymise", tmp_path)
    shutil.copy(folder / "model.ifc", folder / "shared.ifc")
    before = verdicts("anonymise", folder=folder)
    assert [k for k, v in before.items() if v] == ["building-stays", "ordinary-data-stays"], (
        "the original fails all the others"
    )
    program("ifc-anonymise", "anonymise").clean(
        str(folder / "model.ifc"), str(folder / "shared.ifc"), terms=["Lindenhof"]
    )
    assert all(verdicts("anonymise", folder=folder).values())


def test_ids_graders(tmp_path):
    from ifctester import ids
    from ifctester.ids import Entity, Property, Restriction

    def write(limit):
        file = ids.Ids(title="Rules")
        for name, applies, needs in (
            (
                "walls",
                "IFCWALL",
                Property(
                    propertySet="Pset_WallCommon",
                    baseName="FireRating",
                    dataType="IFCLABEL",
                    value=Restriction(options={"enumeration": ["F30", "F60", "F90"]}),
                ),
            ),
            (
                "doors",
                "IFCDOOR",
                Property(
                    propertySet="Qto_DoorBaseQuantities",
                    baseName="Width",
                    dataType="IFCLENGTHMEASURE",
                    value=Restriction(options={"minInclusive": limit}, base="double"),
                ),
            ),
        ):
            spec = ids.Specification(name=name, ifcVersion=["IFC4"])
            spec.applicability, spec.requirements = [Entity(applies)], [needs]
            file.specifications.append(spec)
        file.to_xml(str(tmp_path / "rules.ids"))
        return verdicts("write-ids", folder=tmp_path)

    assert all(write("0.9").values()) and all(write("0.8999").values())
    assert [k for k, v in write("900").items() if not v] == ["metres-not-millimetres"]


def test_shed_graders(tmp_path):
    """A shed built with the helpers of ifc-create passes, and its walls have the volume we expect."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("shed_builder", SKILLS / "ifc-create/scripts/example_house.py")
    house = importlib.util.module_from_spec(spec)
    quiet(spec.loader.exec_module, house)
    before = {w.GlobalId for w in house.model.by_type("IfcWall")}
    walls = house.outline_walls(
        [(50.0, 0.0), (54.0, 0.0), (54.0, 3.0), (50.0, 3.0)], 0.2, 2.4, 0.0, house.ground, house.external, "NESW", None
    )
    house.cut(walls[0], 1.55, 0.0, 0.9, 2.1, 0.2, "IfcDoor", None, "Door", house.ground)
    house.cut(walls[1], 1.0, 1.0, 1.0, 0.8, 0.2, "IfcWindow", None, "Window", house.ground)
    from common import volumes

    total = sum(v[0] for v in volumes(house.model, walls).values())
    assert total == pytest.approx(5.798, abs=1e-3) and len(before) + 4 == len(house.model.by_type("IfcWall"))
    house.model.write(str(tmp_path / "shed.ifc"))
    found = verdicts("build-a-shed", folder=tmp_path)
    assert found["on-a-storey"] and not found["four-walls"], (
        "this file also holds the example house, so the counts differ"
    )
