"""snapshot.py, ifcs.py, check_model.py, example_house.py, prove_ids.py and anonymise.py."""

import json
import os
import pathlib
import shutil
import socket
import struct
import subprocess
import sys
import time
import uuid
import zlib

import models
import numpy as np
import pytest
from common import SCHEMAS, SKILLS, TEMP, box, build, command, faces, house_file, named, prism, program, quiet, save

import ifcopenshell
import ifcopenshell.api
import ifcopenshell.api.classification
import ifcopenshell.api.geometry
import ifcopenshell.api.owner
import ifcopenshell.api.pset
import ifcopenshell.guid
import ifcopenshell.util.element as element_util
import ifcopenshell.util.placement as placement_util
import ifcopenshell.validate
from ifctester import ids

api = ifcopenshell.api


@pytest.mark.parametrize("skill, name, arguments", [
    ("ifc", "takeoff", ["model.ifc", "IfcWall", "--out", "model.ifc"]),
    ("ifc", "compare", ["model.ifc", "model.ifc", "--out", "model.ifc"]),
    ("ifc", "snapshot", ["model.ifc", "model.ifc"]),
    ("ifc", "clash", ["model.ifc", "IfcWall", "model.ifc", "IfcSlab", "--out", "model.ifc"]),
    ("ifc-anonymise", "anonymise", ["scan", "model.ifc", "--out", "model.ifc"]),
    ("ifc-anonymise", "anonymise", ["clean", "model.ifc", "new.ifc", "--out", "model.ifc"]),
    ("ifc-anonymise", "anonymise", ["clean", "model.ifc", "model.ifc"]),
    ("ifc-anonymise", "anonymise", ["clean", "model.ifc", "model.ifczip"]),
    ("ifc-create", "example_house", ["model.ifczip"]),
])
def test_no_program_writes_over_a_model(skill, name, arguments, tmp_path):
    """The last two are a trap of IfcOpenShell: to write a zip, it writes model.ifc first and then deletes it."""
    model = tmp_path / "model.ifc"
    shutil.copy(house_file()[0], model)
    before = model.read_bytes()
    path = SKILLS / skill / "scripts" / f"{name}.py"
    done = subprocess.run([sys.executable, path, *arguments], capture_output=True, text=True, cwd=tmp_path)
    assert model.is_file() and model.read_bytes() == before
    assert done.returncode and "Traceback" not in done.stderr and "model" in done.stderr, done.stderr


@pytest.mark.parametrize("skill, name, arguments", [
    ("ifc", "takeoff", ["cut.ifc", "IfcWall"]), ("ifc", "compare", ["model.ifc", "cut.ifc"]),
    ("ifc", "snapshot", ["cut.ifc", "new.png"]), ("ifc-create", "check_model", ["cut.ifc"]),
    ("ifc", "clash", ["model.ifc", "IfcWall", "cut.ifc", "IfcSlab", "--out", "new.csv"]),
    ("ifc-ids", "prove_ids", ["rules.ids", "cut.ifc"]), ("ifc-anonymise", "anonymise", ["scan", "cut.ifc"]),
    ("ifc-anonymise", "anonymise", ["clean", "cut.ifc", "new.ifc"]),
])
def test_programs_refuse_a_model_that_was_cut_off(skill, name, arguments, tmp_path):
    """IfcOpenShell opens what is left of a broken download, says nothing, and finds no walls on any storey."""
    text = pathlib.Path(house_file()[0]).read_bytes()
    (tmp_path / "model.ifc").write_bytes(text)
    (tmp_path / "cut.ifc").write_bytes(text[: text.rindex(b"\n", 0, len(text) * 98 // 100) + 1])
    rules, walls = ids.Ids(title="Rules"), ids.Specification(name="Walls", ifcVersion=["IFC4"])
    walls.applicability, rules.specifications = [ids.Entity("IFCWALL")], [walls]
    rules.to_xml(str(tmp_path / "rules.ids"))
    count = "import ifcopenshell, sys; print(len(ifcopenshell.open(sys.argv[1]).by_type('IfcWall')))"
    opened = subprocess.run([sys.executable, "-c", count, "cut.ifc"], capture_output=True, text=True, cwd=tmp_path)
    assert (opened.returncode, opened.stdout, opened.stderr) == (0, "9\n", "")
    done = command(SKILLS / skill / "scripts" / f"{name}.py", *arguments, folder=tmp_path)
    assert done.returncode == 1 and "cut.ifc was cut off" in done.stderr and not list(tmp_path.glob("new.*"))


@pytest.mark.parametrize("skill, name, arguments", [
    ("ifc", "takeoff", ["model.ifc", "IfcColumn", "--out"]), ("ifc", "compare", ["model.ifc", "model.ifc", "--out"]),
    ("ifc", "snapshot", ["model.ifc"]), ("ifc-anonymise", "anonymise", ["scan", "model.ifc", "--out"]),
    ("ifc", "clash", ["model.ifc", "IfcWall", "model.ifc", "IfcDuctSegment", "--out"]),
])
def test_programs_make_the_folder_for_their_results(skill, name, arguments, tmp_path):
    shutil.copy(house_file()[0], tmp_path / "model.ifc")
    for folder in (".ifc-skills", "elsewhere"):
        command(SKILLS / skill / "scripts" / f"{name}.py", *arguments, f"{folder}/result", folder=tmp_path)
        assert (tmp_path / folder / "result").stat().st_size
    assert (tmp_path / ".ifc-skills/.gitignore").read_text() == "*\n"
    assert not (tmp_path / "elsewhere/.gitignore").exists(), "a folder of the user is not changed"


# ---- ifc/scripts/snapshot.py ---------------------------------------------------------------------


def pixels(path):
    """Read a PNG with 8-bit RGB pixels, using nothing but the standard library."""
    data = pathlib.Path(path).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    at, packed = 8, b""
    while at < len(data):
        length, kind = struct.unpack(">I4s", data[at : at + 8])
        body = data[at + 8 : at + 8 + length]
        if kind == b"IHDR":
            width, height, depth, colour = struct.unpack(">IIBB", body[:10])
            assert (depth, colour) == (8, 2)
        packed += body if kind == b"IDAT" else b""
        at += 12 + length
    raw = np.frombuffer(zlib.decompress(packed), np.uint8).reshape(height, 1 + 3 * width)
    assert not raw[:, 0].any(), "rows are stored without filters"
    return raw[:, 1:].reshape(height, width, 3)


def picture(*options, model=None):
    out = TEMP / "picture.png"
    done = command(SKILLS / "ifc/scripts/snapshot.py", model or house_file()[0], out, "--size", "600x450", *options)
    assert done.returncode == 0, done.stderr
    return pixels(out), json.loads(done.stdout)


def share(image):
    """How much of the picture is not background."""
    return float((np.abs(image.astype(int) - image[0, 0].astype(int)).sum(2) > 30).mean())


def test_snapshot_draws_every_view():
    seen = set()
    for view in ("iso", "iso-back", "top", "south", "north", "east", "west", "30,20"):
        image, _ = picture("--view", view)
        assert image.shape == (450, 600, 3) and 0.15 < share(image) < 0.95, view
        seen.add(image.tobytes())
    assert len(seen) == 8
    call = [sys.executable, str(SKILLS / "ifc/scripts/snapshot.py"), house_file()[0], str(TEMP / "x.png")]
    refused = subprocess.run([*call, "--view", "right"], capture_output=True, text=True)
    assert refused.returncode != 0 and "north, east, west" in refused.stderr and "Traceback" not in refused.stderr


def test_snapshot_marks_and_filters():
    _, facts = house_file()
    plain, _ = picture("--view", "south")
    marked, _ = picture("--view", "south", "--mark", facts["guids"]["front_door"])
    changed = (plain != marked).any(2)
    rows, columns = np.where(changed)
    assert 0.002 < changed.mean() < 0.9
    only, _ = picture("--view", "top", "--only", "IfcColumn")
    everything, _ = picture("--view", "top")
    assert only.tobytes() != everything.tobytes()


@pytest.mark.parametrize("limit, at_once", [(None, 3_000_000), (0.5, 3_000_000), (None, 300)])
def test_snapshot_fills_exactly_the_pixels_inside_each_triangle(limit, at_once, monkeypatch):
    """Against the slow way, which asks every pixel about every triangle. Some triangles are long and thin, some reach
    over the edge of the picture, and with a limit everything higher than that is cut off."""
    random, width, height = np.random.default_rng(5), 60, 40
    points, height_of = random.uniform(-15, 70, (50, 3, 3)), random.uniform(0, 1, (50, 3))
    points[:44, 2, :2] = points[:44, 1, :2] + random.uniform(0, 2, (44, 2))
    monkeypatch.setattr(program("ifc", "snapshot"), "AT_ONCE", at_once)
    seen, depth = program("ifc", "snapshot").rasterise(points, height_of, limit, width, height)
    x, y = np.meshgrid(np.arange(width) + 0.5, np.arange(height) + 0.5)
    pixels_at = np.stack([x.ravel(), y.ravel(), np.ones(width * height)])
    nearest, expected = np.full(width * height, -np.inf), np.full(width * height, -1)
    for i, corners in enumerate(points):
        share = np.linalg.solve(np.stack([*corners[:, :2].T, np.ones(3)]), pixels_at)  # of each corner
        near = corners[:, 2] @ share
        hit = (share >= 0).all(0) & (near > nearest) & (limit is None or height_of[i] @ share <= limit)
        nearest[hit], expected[hit] = near[hit], i
    assert -1 in expected and len(set(expected)) > 20, "this test needs many triangles and some background"
    assert (seen.ravel() == expected).all()
    assert np.allclose(depth.ravel(), nearest, atol=1e-5)


def dark(image):
    """How much of the picture is as dark as a solid that was cut through."""
    return float((image.max(2) < 90).mean())


def test_snapshot_cuts_a_floor_plan():
    whole, _ = picture("--view", "top")
    plan, _ = picture("--view", "top", "--storey", "Ground Floor", "--cut", "1.2")
    assert dark(plan) > dark(whole) + 0.02, "cut walls are drawn dark"


def scene(*things, schema="IFC4"):
    """A 10 x 8 m floor with things on it. Each is a class, a name, x, y, z and its size, or its faces."""
    b = models.Builder(schema)
    storey = b.make("IfcBuildingStorey", "Level", at=models.matrix())
    api.aggregate.assign_object(b.m, products=[storey], relating_object=b.project)
    b.box(b.make("IfcSlab", "Floor", storey, models.matrix(0, 0, -0.3)), 10, 8, 0.3)
    for ifc_class, name, x, y, z, *size in things:
        element = b.make(ifc_class, name, storey, models.matrix(x, y, z))
        if len(size) == 3:
            b.box(element, *size)
        else:
            body = b.m.create_entity("IfcFacetedBrep", b.m.create_entity("IfcClosedShell", faces(b, size[0])))
            b.shape(element, b.m.create_entity("IfcShapeRepresentation", b.body, "Body", "Brep", [body]))
    b.done()
    return b


PLAN = ("--storey", "Level", "--cut", "1.2", "--view", "top")


def cut_area(view, *things):
    """How many square metres of the picture show a solid that was cut through, and how many elements are drawn."""
    image, report = picture(*PLAN, "--view", view, model=save(scene(*things).m, "plan.ifc"))
    metre = 0.92 * (450 / 8 if view == "top" else 600 / 10)  # in pixels
    return dark(image) * image[:, :, 0].size / metre**2, report["drawn"]


@pytest.mark.parametrize("base", [0.0, -0.05, -0.2])
def test_snapshot_shows_a_wall_that_starts_inside_the_floor(base):
    """In public Revit files the partitions stand on the raw floor, a few cm below the finished one."""
    wall = ("IfcWall", "Wall", 2, 4, base, 5, 0.3)
    assert cut_area("top", (*wall, 3)) == (pytest.approx(1.5, abs=0.12), 2)
    outlines, drawn = cut_area("270,45", (*wall, 1))
    assert cut_area("270,45", (*wall, 3)) == (pytest.approx(outlines + 1.5 * 0.5**0.5, abs=0.12), drawn)


INSIDE_OUT = {size: [side[::-1] for side in box(*size)] for size in ((2, 1, 0.5), (2, 1, 3))}
GATE = prism([(0, 0), (1, 0), (1, 2), (3, 2), (3, 0), (4, 0), (4, 3), (0, 3)], 1)
CROWN = [(0, 0, 2), (2, 0, 2), (2, 2, 2), (0, 2, 2)]
TREE = [[p, q, (1, 1, 3)] for p, q in zip(CROWN, CROWN[1:] + CROWN[:1])] + [box(0.2, 0.2, 0.1)[1]]


@pytest.mark.parametrize("polygons, area", [(INSIDE_OUT[2, 1, 0.5], 0), (INSIDE_OUT[2, 1, 3], 2), (GATE, 2), (TREE, 0)],
                         ids=["low and inside out", "high and inside out", "open below", "no underside"])
def test_snapshot_paints_only_what_is_cut_through(polygons, area):
    """Beds and walls in public files are drawn inside out, and trees are surfaces that are not closed."""
    assert cut_area("top", ("IfcBuildingElementProxy", "Thing", 3, 3, 0, polygons))[0] == pytest.approx(area, abs=0.25)


def test_snapshot_says_what_it_shows():
    """Not what it would show without the cut, or if nothing stood in front."""
    b = scene(("IfcWall", "Low", 2, 4, 0, 5, 0.3, 1), ("IfcSlab", "Lid", 1, 3, 1, 7, 3, 0.1),
              ("IfcWall", "High", 2, 1, 2, 5, 0.3, 1))
    path, guids = save(b.m, "hidden.ifc"), {e.Name: e.GlobalId for e in b.m.by_type("IfcElement")}
    assert picture(*PLAN, model=path)[1]["drawn"] == 3
    top, south = ("--view", "top"), ("--view", "south")
    for name, options, visible in (("Low", top, 0), ("Low", south, 1), ("High", top, 1), ("High", PLAN, 0)):
        image, report = picture(*options, "--mark", guids[name], model=path)
        red = (image[:, :, 0].astype(int) - image[:, :, 1] > 60).any()
        assert (report["marked_visible"], red) == (visible, bool(visible)), (name, options)
    for option, unknown in (("--mark", "2O2Fr$t4X7Zf8NOew3FKau"), ("--only", "IfcWal"), ("--hide", "IfcRof")):
        refused = command(SKILLS / "ifc/scripts/snapshot.py", path, TEMP / "x.png", option, unknown)
        assert refused.returncode != 0 and unknown in refused.stderr


def test_snapshot_finds_the_parts_of_a_stair():
    """Stairs, curtain walls and roofs often have no shape of their own."""
    b = scene(("IfcStairFlight", "Flight", 2, 2, 0, 1, 3, 2), ("IfcRailing", "Rail", 3, 2, 0, 0.1, 3, 1))
    stair, landing = b.make("IfcStair", "Stair"), b.make("IfcSlab", "Landing group")
    storey = b.m.by_type("IfcBuildingStorey")[0]
    api.spatial.assign_container(b.m, products=[stair], relating_structure=storey)
    api.aggregate.assign_object(b.m, products=[landing], relating_object=stair)
    api.aggregate.assign_object(b.m, products=[named(b.m, "Flight")], relating_object=stair)
    api.aggregate.assign_object(b.m, products=[named(b.m, "Rail")], relating_object=landing)
    path = save(b.m, "stair.ifc")
    assert picture("--only", "IfcStair", model=path)[1]["drawn"] == 2
    assert picture("--hide", "IfcStair", model=path)[1]["drawn"] == 1
    assert picture("--mark", stair.GlobalId, model=path)[1]["marked_visible"] == 2


# ---- ifc/scripts/ifcs.py (fast mode) -------------------------------------------------------------


@pytest.fixture
def fast_mode(tmp_path):
    """Run a script in fast mode, in a folder of its own where model.ifc is open. Also gives the folder."""
    shutil.copy(house_file()[0], tmp_path / "model.ifc")
    scratch = tmp_path / ".ifc-skills"
    scratch.mkdir()
    shutil.copy(SKILLS / "ifc/scripts/ifcs.py", scratch)

    def run(*arguments, code=None):
        if code:
            (scratch / "script.py").write_text(code, encoding="utf-8")
            arguments = ("exec", ".ifc-skills/script.py")
        return subprocess.run(
            [sys.executable, ".ifc-skills/ifcs.py", *arguments],
            cwd=tmp_path, capture_output=True, text=True, encoding="utf-8",
        )

    try:
        assert json.loads(run("open", "model.ifc").stdout)["ok"]
        yield run, tmp_path
    finally:
        closed = json.loads(run("close").stdout)
    assert closed["stopped"]


def open_session(folder):
    return json.loads((folder / ".ifc-skills/session.json").read_text(encoding="utf-8"))


def test_fast_mode_reads_the_file_once_and_again_when_it_changes(fast_mode):
    run, folder = fast_mode
    count, first = "print(len(model.by_type('IfcWall')))", open_session(folder)["pid"]
    assert [run(code=count).stdout.strip() for _ in range(2)] == ["9", "9"] and open_session(folder)["pid"] == first
    model = ifcopenshell.open(str(folder / "model.ifc"))
    api.root.remove_product(model, product=named(model, "Wall G Inner"))
    model.write(str(folder / "model.ifc"))
    again = run(code=count)
    assert again.stdout.strip() == "8" and '"reloaded": true' in again.stderr


@pytest.mark.parametrize("ending, exit_code, message, edited", [
    ("raise ValueError('half way')", 1, "half way", 0),
    ("print('done')", 0, "did not save it", 0),
    ("model.write(IFC_PATH)", 0, "", 9),
], ids=["fails", "is not saved", "is saved"])
def test_fast_mode_answers_from_the_file_after_an_edit_that(fast_mode, ending, exit_code, message, edited):
    """Memory must not hold a change that the file does not have."""
    run, _ = fast_mode
    done = run(code=f"for wall in model.by_type('IfcWall'): wall.Description = 'edited'\n{ending}")
    assert done.returncode == exit_code and message in done.stderr and bool(done.stderr) == bool(message)
    answer = run(code="print(sum(wall.Description == 'edited' for wall in model.by_type('IfcWall')))")
    assert answer.stdout.strip() == str(edited)


def test_fast_mode_runs_a_script_like_python_does(fast_mode):
    """Most scripts end with a main(), import a helper that may be corrected later, and may change the folder."""
    run, folder = fast_mode
    code = """
import os, sys, helper
def main():
    with open("result.txt", "w") as f:
        f.write(helper.ANSWER)
    os.chdir(".ifc-skills")
    print(os.path.relpath(__file__), len(model.by_type("IfcWall")))
    sys.exit(0)
if __name__ == "__main__":
    main()"""
    for answer in ("first", "corrected"):
        (folder / ".ifc-skills/helper.py").write_text(f"ANSWER = {answer!r}")
        done = run(code=code)
        assert (done.returncode, done.stdout, done.stderr) == (0, "script.py 9\n", "")
        assert (folder / "result.txt").read_text() == answer
    done = run(code="import sys; print('looking'); sys.exit('there is no such wall')")
    assert done.returncode == 1 and done.stdout == "looking\n" and "there is no such wall" in done.stderr


def test_fast_mode_never_answers_from_another_model_than_asked(fast_mode):
    run, folder = fast_mode
    run(code="print(IFC_PATH)")
    done = run("exec", ".ifc-skills/script.py", "other.ifc")
    assert done.returncode == 1 and "gets the model that is open" in done.stdout
    text = (folder / "model.ifc").read_bytes()
    (folder / "cut.ifc").write_bytes(text[:-1000])
    done = run("open", "cut.ifc")
    assert done.returncode == 1 and "was cut off" in done.stdout


def test_fast_mode_holds_one_of_two_models_opened_at_the_same_time(fast_mode):
    run, folder = fast_mode
    command, opened = [sys.executable, ".ifc-skills/ifcs.py", "open"], {}
    for name in ("a.ifc", "b.ifc"):
        shutil.copy(folder / "model.ifc", folder / name)
    both = [subprocess.Popen([*command, name], cwd=folder, stdout=subprocess.PIPE) for name in ("a.ifc", "b.ifc")]
    for name, process in zip(("a.ifc", "b.ifc"), both):
        opened[name] = json.loads(process.communicate(timeout=60)[0])["ok"]
    assert opened[os.path.basename(run(code="print(IFC_PATH)").stdout.strip())]


def test_fast_mode_ignores_other_programs(fast_mode):
    run, folder = fast_mode
    first = open_session(folder)
    with socket.create_connection(("127.0.0.1", first["port"])) as silent:
        with socket.create_connection(("127.0.0.1", first["port"])) as browser:
            browser.sendall(b"GET / HTTP/1.1\r\n\r\n")
        assert run(code="print('here')").stdout == "here\n" and open_session(folder) == first
        assert silent


def test_fast_mode_lets_a_second_script_wait(fast_mode):
    """An agent often runs two at the same time. That must not load the model into a second server."""
    run, folder = fast_mode
    first = open_session(folder)
    (folder / ".ifc-skills/slow.py").write_text("import time; time.sleep(11); print('slow')")
    slow = subprocess.Popen(
        [sys.executable, ".ifc-skills/ifcs.py", "exec", ".ifc-skills/slow.py"], cwd=folder, stdout=subprocess.PIPE)
    time.sleep(0.5)
    assert run(code="print('fast')").stdout == "fast\n" and open_session(folder) == first
    assert slow.communicate(timeout=30)[0].split() == [b"slow"]


def test_fast_mode_ends_a_script_whose_command_was_stopped(fast_mode):
    run, folder = fast_mode
    beat = folder / "beat.txt"
    (folder / ".ifc-skills/endless.py").write_text(
        "import time\nwhile True:\n    print('x', file=open('beat.txt', 'a'), end='')\n    time.sleep(0.05)")
    command = subprocess.Popen([sys.executable, ".ifc-skills/ifcs.py", "exec", ".ifc-skills/endless.py"], cwd=folder)
    while not beat.exists():
        time.sleep(0.05)
    command.kill()
    command.wait()
    time.sleep(1)
    size = beat.stat().st_size
    time.sleep(0.5)
    assert beat.stat().st_size == size
    assert run(code="print(len(model.by_type('IfcWall')))").stdout == "9\n"


def test_fast_mode_says_when_python_ended(fast_mode):
    run, _ = fast_mode
    done = run(code="import os; os._exit(139)")
    assert done.returncode == 1 and "Python ended without a message" in done.stderr
    assert run(code="print(len(model.by_type('IfcWall')))").stdout == "9\n"


def test_fast_mode_runs_code_only_for_its_own_user(fast_mode):
    _, folder = fast_mode
    if os.name != "nt":
        assert (folder / ".ifc-skills/session.json").stat().st_mode & 0o777 == 0o600, "it holds the token"
    with socket.create_connection(("127.0.0.1", open_session(folder)["port"]), timeout=10) as connection:
        connection.sendall(json.dumps({"op": "exec", "code": "print(1)", "token": "a guess"}).encode() + b"\n")
        assert json.loads(connection.makefile().readline()) == {"ok": False, "error": "unauthorized"}


# ---- ifc-create ----------------------------------------------------------------------------------


def builder(model):
    """Go on building in an existing model with the helpers from models.py."""
    b = models.Builder.__new__(models.Builder)
    b.m, b.schema, b.unit, b.k = model, model.schema, "mm", 1000.0
    b.body = next(c for c in model.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
    return b


M = models.matrix


def terrace_wall(b, storey, along=0.0, across=0.0, width=1.0):
    """A wall on the terrace, 20 cm thick, and a door in it that may be in the wrong place or too wide."""
    wall = b.wall("Wall", storey, M(22, 5, 0), 6, 0.2)
    door = b.box(b.make("IfcDoor", "Door", storey, M(23 + along, 5.075 + across, 0)), width, 0.05, 2.1)
    door.OverallWidth, door.OverallHeight = 1000.0, 2100.0
    b.opening(wall, M(23, 4.9, 0), 1.0, 0.4, 2.1, door)
    return wall, door


def layered_wall(b, storey, thickness, offset=0.0):
    """A wall whose type has layers of 30 cm, from the origin of the wall along local y."""
    wall = b.make("IfcWall", "Wall", storey, M(22, 5, 0))
    size = dict(length=4.0, height=2.7, thickness=thickness, offset=offset)
    b.shape(wall, api.geometry.add_wall_representation(b.m, context=b.body, **size))
    api.type.assign_type(b.m, related_objects=[wall], relating_type=named(b.m, "EXT-300", "IfcWallType"))


def room(b, storey, name, at, x, y):
    space = b.box(b.make("IfcSpace", name, at=at), x, y, 2.5)
    api.aggregate.assign_object(b.m, products=[space], relating_object=storey)


def cut_away(b, wall):
    for x in (21, 24):
        b.opening(wall, M(x, 4, -1), 3, 2, 5)


def metre_door(b, storey):
    door = b.make("IfcDoor", "Door", storey, M(25, 4, 0))
    shape = api.geometry.add_door_representation(b.m, context=b.body, overall_width=0.9, overall_height=2.1)
    b.shape(door, shape)


thing = lambda b, cls, storey, at, *size: b.box(b.make(cls, "Thing", storey, at), *size)
MISTAKES = {  # what is wrong: how to build it on a terrace beside the house (g and f are the storeys), what to report
    "nothing": (lambda b, g, f: terrace_wall(b, g), []),
    "a door in metres": (
        lambda b, g, f: metre_door(b, g), ["not in a wall: Door", "schema", "wrong size: Door"]),
    "a door height in metres": (
        lambda b, g, f: setattr(terrace_wall(b, g)[1], "OverallHeight", 2.1), ["wrong size: Door"]),
    "a chair on no storey": (
        lambda b, g, f: thing(b, "IfcFurniture", None, M(23, 3, 0), 0.5, 0.5, 0.9), ["no container: Thing"]),
    "a chair without a shape": (lambda b, g, f: b.make("IfcFurniture", "Chair", g, M(23, 3, 0)), ["no shape: Chair"]),
    "a chair of the wrong storey": (
        lambda b, g, f: thing(b, "IfcFurniture", f, M(23, 3, 0), 0.5, 0.5, 0.9), ["wrong height: Thing"]),
    "a wall of the storey below": (lambda b, g, f: b.wall("Wall", g, M(3, 3, 3), 2, 0.1), ["wrong height: Wall"]),
    "a storey without its elevation": (
        lambda b, g, f: setattr(f, "Elevation", 0.0), ["storey mismatch: First Floor"]),
    "a window in no wall": (
        lambda b, g, f: thing(b, "IfcWindow", g, M(23, 3, 1), 1, 0.05, 1), ["not in a wall: Thing"]),
    "a door beside its wall": (lambda b, g, f: terrace_wall(b, g, across=0.2), ["not in a wall: Door"]),
    "a door beside its opening": (lambda b, g, f: terrace_wall(b, g, along=0.3), ["not in a wall: Door"]),
    "a door too wide for its opening": (lambda b, g, f: terrace_wall(b, g, width=1.6), ["not in a wall: Door"]),
    "a second opening beside the wall": (
        lambda b, g, f: b.opening(terrace_wall(b, g)[0], M(25, 5.4, 1), 1, 0.5, 1),
        ["wrong opening: Opening in Wall"]),
    "an opening larger than its wall": (
        lambda b, g, f: b.opening(b.wall("Wall", g, M(22, 5, 0), 4, 0.2), M(21, 4, -1), 6, 2, 5),
        ["wrong opening: Opening in Wall"]),
    "two openings that leave nothing of the wall": (
        lambda b, g, f: cut_away(b, b.wall("Wall", g, M(22, 5, 0), 4, 0.2)), ["no shape: Wall"]),
    "an opening that is there twice": (
        lambda b, g, f: b.opening(terrace_wall(b, g)[0], M(23, 4.9, 0), 1.0, 0.4, 2.1), ["twice: Opening in Wall"]),
    "two walls that run to the same corner": (
        lambda b, g, f: [b.wall("A", g, M(22, 5, 0), 4, 0.2), b.wall("B", g, M(22.2, 5, 0, 90), 4, 0.2)],
        ["overlap: A"]),
    "two walls that meet": (
        lambda b, g, f: [b.wall("A", g, M(22, 5, 0), 4, 0.2), b.wall("B", g, M(22.2, 5.2, 0, 90), 4, 0.2)], []),
    "a column inside a wall": (
        lambda b, g, f: [b.wall("A", g, M(22, 5, 0), 4, 0.3), thing(b, "IfcColumn", g, M(23, 5.05, 0), 0.2, 0.2, 2.7)],
        ["overlap: Thing"]),
    "two rooms on top of each other": (
        lambda b, g, f: [room(b, g, "A", M(22, 5, 0), 4, 4), room(b, g, "B", M(24, 6, 0), 4, 2)], ["overlap: A"]),
    "a room that reaches into a wall": (
        lambda b, g, f: [b.wall("Wall", g, M(22, 5, 0), 4, 0.2), room(b, g, "Room", M(22, 5.1, 0), 4, 4)],
        ["overlap: Room"]),
    "layers thicker than the wall": (lambda b, g, f: layered_wall(b, g, 0.2), ["wrong layers: Wall"]),
    "layers beside the wall": (lambda b, g, f: layered_wall(b, g, 0.3, offset=-0.3), ["wrong layers: Wall"]),
    "two columns in one place": (
        lambda b, g, f: [thing(b, "IfcColumn", g, M(23, 3, 0), 0.3, 0.3, 2.7) for _ in "ab"], ["twice: Thing"]),
    "a floating column": (
        lambda b, g, f: thing(b, "IfcColumn", g, M(23, 3, 0.5), 0.3, 0.3, 2.0), ["floating: Thing"]),
    "a site outside the project": (lambda b, g, f: b.m.remove(b.m.by_type("IfcSite")[0].Decomposes[0]), ["schema"]),
}


def move(model, matrix):
    """The whole building somewhere else, and turned."""
    for product in model.by_type("IfcProduct"):
        if product.ObjectPlacement and product.ObjectPlacement.PlacementRelTo is None:
            now = placement_util.get_local_placement(product.ObjectPlacement).copy()
            now[:3, 3] /= 1000
            api.geometry.edit_object_placement(
                model, product=product, matrix=matrix @ now, should_transform_children=True)


@pytest.mark.parametrize("name", MISTAKES)
def test_check_model_finds_exactly_the_mistake(name, monkeypatch):
    """In a house along the axes, and in the same one turned by 30 degrees and 12 m above the sea."""
    plant, expected = MISTAKES[name]
    model, _ = build(bare=True)
    b, (ground, first) = builder(model), (named(model, f"{n} Floor", "IfcBuildingStorey") for n in ("Ground", "First"))
    b.box(b.make("IfcSlab", "Terrace", ground, M(20, 0, -0.25)), 20, 20, 0.25)
    plant(b, ground, first)
    for place in ("along the axes", "turned"):
        if place == "turned":
            move(model, M(500, 200, 12, 30))
            expected = [problem for problem in expected if problem != "schema"]
        if "schema" not in expected:  # all the rules of the schema take 5 seconds
            monkeypatch.setattr(ifcopenshell.validate, "validate", lambda *_, **__: None)
        problems = quiet(program("ifc-create", "check_model").check, save(model, "mistake.ifc"))["problems"]
        found = [f"{kind}: {p['name']}" if "name" in p else kind for kind in problems for p in problems[kind]]
        assert sorted(set(found)) == expected and len(found) == len(expected), (place, problems)


@pytest.fixture(scope="module")
def example():
    path = TEMP / "example.ifc"
    command(SKILLS / "ifc-create/scripts/example_house.py", path)
    return str(path)


def test_example_house_is_sound(example):
    done = command(SKILLS / "ifc-create/scripts/check_model.py", example)
    report = json.loads(done.stdout)
    assert done.returncode == 0 and report["problems"] == {}
    assert report["schema_check"] == "attributes and all schema rules"
    rows, takeoff = program("ifc", "takeoff").takeoff(example, "IfcWall")
    assert (len(rows), takeoff["totals"]["measured Volume"]["total"]) == (9, pytest.approx(54.14, abs=0.02))


def test_example_house_has_the_brick_outside(example):
    model = ifcopenshell.open(example)
    walls = named(model, "EXT-365", "IfcWallType").Types[0].RelatedObjects
    for wall in walls:
        matrix = placement_util.get_local_placement(wall.ObjectPlacement)
        assert matrix[:2, 1] @ ([5000, 4000] - matrix[:2, 3]) > 3000, f"{wall.Name}: y must point to the middle"
    assert len(walls) == 8


def test_example_house_follows_its_design(tmp_path):
    text = (SKILLS / "ifc-create/scripts/example_house.py").read_text(encoding="utf-8")
    for old, new in (
        ("LENGTH, WIDTH = 10.0, 8.0", "LENGTH, WIDTH = 12.0, 9.0"), ("OVERHANG = 40.0, 0.5", "OVERHANG = 30.0, 0.5"),
        ('"raw": "MILLIMETERS"', '"raw": "METERS"'), ("K = 1000.0", "K = 1.0"),
    ):
        assert text.count(old) == 1
        text = text.replace(old, new)
    (tmp_path / "house.py").write_text(text, encoding="utf-8")
    command(tmp_path / "house.py", tmp_path / "house.ifc")
    report = quiet(program("ifc-create", "check_model").check, str(tmp_path / "house.ifc"))
    assert report["problems"] == {} and report["size_m"][:2] == [13.0, 10.0], "the roof covers the larger house"


def polygon_area(points):
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1]))) / 2


@pytest.mark.parametrize(
    "outline",
    [
        [(0, 0), (12, 0), (12, 5), (5, 5), (5, 9), (0, 9)],
        [(0, 0), (8, 0), (3, 6)],
        [(0, 0), (6, 0), (9, 4), (6, 8), (0, 8)],
    ],
    ids=["L-shape", "triangle", "five corners"],
)
def test_walls_around_any_outline_have_no_gap_and_no_overlap(outline, tmp_path):
    """The volume of mitred walls equals the area between the two outlines times the height."""
    import importlib.util

    from common import volumes

    spec = importlib.util.spec_from_file_location("example_house_copy", SKILLS / "ifc-create/scripts/example_house.py")
    house = importlib.util.module_from_spec(spec)
    quiet(spec.loader.exec_module, house)
    points = [(50.0 + x, float(y)) for x, y in outline]
    walls = house.outline_walls(
        points, 0.3, 2.5, 0.0, house.ground, house.external, [f"W{i}" for i in range(len(points))], None
    )
    total = sum(v[0] for v in volumes(house.model, walls).values())
    assert total == pytest.approx((polygon_area(points) - polygon_area(house.inset(points, 0.3))) * 2.5, rel=1e-6)


# ---- ifc-ids -------------------------------------------------------------------------------------


def rule_set():
    """(name, applies to, must have, usage, the verdict prove_ids must give)"""
    from ifctester.ids import Attribute, Classification, Entity, Material, PartOf, Property, Restriction

    wall = [Entity("IFCWALL")]
    outside = lambda pset, value="true": [
        *wall,
        Property(propertySet=pset, baseName="IsExternal", value=value, dataType="IFCBOOLEAN"),
    ]
    fire = lambda name="FireRating", **k: Property(
        propertySet="Pset_WallCommon", baseName=name, dataType="IFCLABEL", **k
    )
    text = lambda **k: Restriction(options=k)
    length = lambda name="Length", **k: Property(
        propertySet="Qto_WallBaseQuantities",
        baseName=name,
        dataType="IFCLENGTHMEASURE",
        value=Restriction(options=k, base="double"),
    )
    return [
        ("walls have a fire rating", wall, [fire()], "required", "proven"),
        ("misspelt filter", outside("Pset_WallComon"), [fire()], "optional", "untested"),
        ("misspelt requirement", wall, [fire("FireRatng")], "required", "only fails"),
        ("millimetres instead of metres", wall, [length(minInclusive="7000")], "required", "only fails"),
        ("length in metres", wall, [length(minInclusive="7")], "required", "proven"),
        ("width at most half a metre", wall, [length("Width", maxInclusive="0.5")], "required", "proven"),
        (
            "fire class from a list",
            wall,
            [fire(value=Restriction(options={"enumeration": ["F30", "F90"]}))],
            "required",
            "proven",
        ),
        (
            "pattern that accepts anything",
            wall,
            [fire(value=Restriction(options={"pattern": ".*"}))],
            "required",
            "toothless",
        ),
        ("doors have a name", [Entity("IFCDOOR")], [Attribute(name="Name")], "required", "proven"),
        ("walls have a material", wall, [Material()], "required", "proven"),
        (
            "columns are classified",
            [Entity("IFCCOLUMN")],
            [Classification(system="Uniclass 2015")],
            "required",
            "proven",
        ),
        (
            "walls stand on a storey",
            wall,
            [PartOf(name="IFCBUILDINGSTOREY", relation="IFCRELCONTAINEDINSPATIALSTRUCTURE")],
            "required",
            "proven",
        ),
        (
            "ducts are in a system",
            [Entity("IFCDUCTSEGMENT")],
            [PartOf(name="IFCDISTRIBUTIONSYSTEM", relation="IFCRELASSIGNSTOGROUP")],
            "required",
            "proven",
        ),
        ("no proxies", [Entity("IFCBUILDINGELEMENTPROXY")], [], "prohibited", "proven"),
        ("optional value", wall, [fire(value="F90", cardinality="optional")], "required", "proven"),
        ("names in plain letters", wall, [Attribute("Name", text(pattern="[A-Za-z0-9_ .-]+"))], "required", "proven"),
        ("names of at least two letters", wall, [Attribute("Name", text(minLength="2"))], "required", "proven"),
        # IfcTester reads these in another way than the standard: "FALSE" selects what is true, and so on.
        ("boolean in capitals", outside("Pset_WallCommon", "FALSE"), [fire()], "optional", "not standard"),
        ("class in mixed case", [Entity("IfcWall")], [fire()], "required", "not standard"),
        ("pattern with anchors", wall, [fire(value=text(pattern="^F[0-9]+$"))], "required", "not standard"),
        ("prohibited, but with a requirement", wall, [fire()], "prohibited", "not standard"),
        ("no proxies, but the usage was forgotten", [Entity("IFCBUILDINGELEMENTPROXY")], [], "optional", "toothless"),
        (  # in a millimetre file IfcTester compares 0.5 with 900, so every door passes
            "door width as an attribute",
            [Entity("IFCDOOR")],
            [Attribute("OverallWidth", Restriction(options={"minInclusive": "0.5"}, base="double"))],
            "required",
            "partly",
        ),
        (
            "doors sit in a wall",
            [Entity("IFCDOOR")],
            [PartOf(name="IFCWALL", relation="IFCRELVOIDSELEMENT IFCRELFILLSELEMENT")],
            "required",
            "partly",
        ),
        ("pattern that IfcTester cannot read", wall, [fire(value=text(pattern="(?i)f30"))], "required", "stopped"),
    ]


def test_prove_ids_verdicts():
    model, _ = build()
    system = api.classification.add_classification(model, classification="Uniclass 2015")
    api.classification.add_reference(
        model, products=[named(model, "Column C1")], identification="Ss_20_30", name="Columns", classification=system
    )
    file, expected = ids.Ids(title="Rules"), {}
    for name, applicability, requirements, usage, verdict in rule_set():
        spec = ids.Specification(name=name, ifcVersion=["IFC4"])
        spec.set_usage(usage)
        spec.applicability, spec.requirements = applicability, requirements
        file.specifications.append(spec)
        expected[name] = verdict
    rules, path = str(TEMP / "rules.ids"), save(model, "rules.ifc")
    file.to_xml(rules)
    before = pathlib.Path(path).read_bytes()
    report = quiet(program("ifc-ids", "prove_ids").prove, rules, path)
    assert {s["specification"]: s["verdict"] for s in report["specifications"]} == expected
    assert pathlib.Path(path).read_bytes() == before, "the model on disk is untouched"
    json.dumps(report)


def test_prove_ids_reports_a_broken_file():
    path = TEMP / "broken.ids"
    path.write_text("<ids>not an ids file</ids>")
    done = command(SKILLS / "ifc-ids/scripts/prove_ids.py", path, house_file()[0])
    assert done.returncode == 1 and json.loads(done.stdout)["valid_file"] is False


# ---- ifc-anonymise -------------------------------------------------------------------------------

SECRETS = (
    "Mustermann",
    "Erika",
    "erika@example.com",
    "Architekturbüro Muster GmbH",
    "Hafenstraße 12",
    "18055",
    "Haus Müller",
    "+49 381 1234567",
    "Lindner",
    "server01",
    r"C:\Users",
)


def secret_house(schema):
    """The Test House with a person, an office, an address, a login, a phone number and a client in it."""
    model, facts = build(schema)
    header = model.header.file_name
    header.author, header.organization = ("Erika Mustermann",), ("Architekturbüro Muster GmbH",)
    header.name = r"C:\Users\erika\Projekte\Haus Müller.ifc"
    wall = model.by_guid(facts["guids"]["south"])
    api.pset.edit_pset(
        model,
        pset=api.pset.add_pset(model, product=wall, name="Company_Info"),
        properties={
            "Bearbeiter": "E. Mustermann",
            "Kontakt": "erika@example.com",
            "Bauherr": "Familie Lindner",
            "Quelle": r"\\server01\projekte\2026\Haus.rvt",
            "Material": "Kalksandstein",
            "Bemerkung": "Rückfragen an Mustermann, Tel. +49 381 1234567",
        },
    )
    site = model.by_type("IfcSite")[0]
    site.RefLatitude, site.RefLongitude = (54, 5, 32, 640000), (12, 5, 56, 760000)
    site.SiteAddress = model.create_entity(
        "IfcPostalAddress", AddressLines=("Hafenstraße 12",), Town="Rostock", PostalCode="18055"
    )
    model.by_type("IfcPerson")[0].Addresses = (
        model.create_entity("IfcTelecomAddress", ElectronicMailAddresses=("erika@example.com",)),
    )
    return save(model, f"secret-{schema}.ifc")


def schema_issues(path):
    logger = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(ifcopenshell.open(path), logger)
    return len(logger.statements)


@pytest.mark.parametrize("schema", SCHEMAS)
def test_anonymise_removes_everything_personal_and_nothing_else(schema):
    source, target = secret_house(schema), str(TEMP / f"shared-{schema}.ifc")
    original = pathlib.Path(source).read_bytes()
    report = program("ifc-anonymise", "anonymise").clean(
        source, target, terms=["Büro Müller=Office 1", "Lindner"], properties=["Bauherr"]
    )
    assert report["still_present"] == {} and report["before"] == report["after"]
    assert pathlib.Path(source).read_bytes() == original

    # An independent look, without the program's own search: every string of every entity, decoded.
    clean = ifcopenshell.open(target)
    header = clean.header.file_name
    texts = [str(e) for e in clean] + [
        str(header.name),
        str(header.author),
        str(header.organization),
        str(header.authorization),
    ]
    raw = pathlib.Path(target).read_text(encoding="utf-8")
    for secret in SECRETS:
        assert not [t for t in texts if secret.lower() in t.lower()] and secret not in raw, secret
    assert "Kalksandstein" in "".join(texts), "ordinary data stays"
    assert not (clean.by_type("IfcMapConversion") if schema != "IFC2X3" else ())

    changes = program("ifc", "compare").compare(source, target)
    assert (changes["added"], changes["deleted"]) == (0, 0)
    assert set(changes["changes_by_kind"]) <= {"attribute", "property", "part of"}, "shapes, types and materials stay"
    assert schema_issues(target) == schema_issues(source) == 0


def note(model, element, **properties):
    """Add a property set. A second call for the same element adds to it."""
    pset = element_util.get_pset(element, "Notes", should_inherit=False)
    pset = model.by_id(pset["id"]) if pset else api.pset.add_pset(model, product=element, name="Notes")
    api.pset.edit_pset(model, pset=pset, properties=properties)


@pytest.mark.parametrize("schema", SCHEMAS)
def test_anonymise_is_never_silent(schema):
    """What it cannot replace safely, such as a short name or a coordinate in a property, it has to mention."""
    model, _ = build(schema)
    person, office = model.by_type("IfcPerson")[0], model.by_type("IfcOrganization")[0]
    person.FamilyName, person.GivenName, office.Name = "Ott", "Eva", "Nordbau Ingenieure GmbH"
    site, building, wall = model.by_type("IfcSite")[0], model.by_type("IfcBuilding")[0], model.by_type("IfcWall")[0]
    site.SiteAddress = model.create_entity("IfcPostalAddress", Town="Rostock", PostalCode="18055")
    number = lambda kind, value: model.create_entity(kind, value)
    known = {
        "Verfasser": "K. Petersen",
        "Project Number": "2026-0417",
        "PLZ": number("IfcInteger", 18055),
        "Rechtswert": number("IfcReal", 312700.25),
        "Hochwert": number("IfcLengthMeasure", 5997310.5),
    }
    note(model, site, **known)
    note(model, building, Lage="Am Kanal 5")
    note(model, wall, Verfasser="H. Jansen", Flurstueck="Warnow 12/7", Latitude=number("IfcReal", 54.125))
    note(model, wall, Bemerkung="Ott fragen, 18055, (0381) 498-1234, Statik von Nordbau")
    model.by_type("IfcSlab")[0].Description = "wie bei Hansen"
    report = program("ifc-anonymise", "anonymise").clean(save(model, "hints.ifc"), str(TEMP / "hints-clean.ifc"))

    clean = ifcopenshell.open(report["written"])
    notes = element_util.get_pset(clean.by_type("IfcSite")[0], "Notes")
    assert {name: notes[name] for name in known} == dict.fromkeys(known, "removed"), "on the site also the numbers go"
    texts, said = " ".join(map(str, clean)), json.dumps(report["you_decide"], ensure_ascii=False).casefold()
    left = ("Ott", "18055", "(0381) 498-1234", "Nordbau", "H. Jansen", "Warnow 12/7", "54.125", "Am Kanal 5", "Hansen")
    for secret in left:
        assert secret in texts and secret.casefold() in said, secret
    for secret in ("Nordbau Ingenieure", "Rostock", "K. Petersen", "2026-0417", "312700.25", "5997310.5"):
        assert secret not in texts, secret
    assert "Bemerkung" in report["names_of_other_text_properties"]
    assert report["result"].startswith("0 of ") and "A person still has to look at" in report["result"]
    assert schema_issues(report["written"]) == 0


def test_anonymise_notices_shapes_at_map_coordinates():
    model, _ = build()
    run = program("ifc-anonymise", "anonymise").clean
    label = "the shapes themselves sit at map coordinates"
    assert label not in run(save(model, "near.ifc"), str(TEMP / "near-clean.ifc"))["you_decide"]
    corner = [312_700_000.0, 5_997_300_000.0, 0.0]  # in mm, inside the shape: the placement stays at the origin
    points = model.create_entity(
        "IfcCartesianPointList3D", [corner, [corner[0] + 1000, corner[1], 0.0], [0.0, 0.0, 0.0]]
    )
    mesh = model.create_entity("IfcTriangulatedFaceSet", Coordinates=points, CoordIndex=[(1, 2, 3)])
    body = next(c for c in model.by_type("IfcGeometricRepresentationSubContext") if c.ContextIdentifier == "Body")
    shape = model.create_entity("IfcShapeRepresentation", body, "Body", "Tessellation", [mesh])
    api.geometry.assign_representation(model, product=model.by_type("IfcSite")[0], representation=shape)
    report = run(save(model, "far.ifc"), str(TEMP / "far-clean.ifc"))
    assert report["you_decide"][label]["most_common"][0]["value"] == "up to 5,997,300 m from the origin"


def test_anonymise_leaves_ordinary_words_and_the_software_alone():
    model, _ = build()
    application, maker = model.by_type("IfcApplication")[0], api.owner.add_organisation(model, name="Planwerk Software")
    application.ApplicationFullName, application.ApplicationDeveloper = "Planwerk 2026", maker
    model.by_type("IfcPerson")[0].FamilyName = "Weiß"
    model.by_type("IfcBuilding")[0].Name = "Office Building"
    note(model, model.by_type("IfcProject")[0], Bauherr="Planwerk", Projektstatus="Projektstatus")
    note(model, model.by_type("IfcWall")[0], Farbe="Putz Weiß", Nutzung="Office Building", Quelle="Planwerk, WEISS")
    source, run = save(model, "ordinary.ifc"), program("ifc-anonymise", "anonymise").clean

    def notes(report, cls):
        clean = ifcopenshell.open(report["written"])  # a name of its own: 0.9.0 forgets elements of a closed model
        return element_util.get_pset(clean.by_type(cls)[0], "Notes")

    report = run(source, str(TEMP / "ordinary-1.ifc"))
    wall, project = notes(report, "IfcWall"), notes(report, "IfcProject")
    assert (wall["Farbe"], wall["Nutzung"], wall["Quelle"]) == ("Putz removed", "Office Building", "Planwerk, removed")
    assert (project["Bauherr"], project["Projektstatus"]) == ("removed", "Projektstatus"), "the second is a template"
    assert "planwerk" in json.dumps(report["you_decide"]), "the client has the same name as the software"
    assert report["also_replaced_elsewhere"] == {"Weiß": 1, "WEISS": 1}, "so that a person can see it was a colour"
    assert report["software_stays"] == ["Planwerk 2026", "Planwerk Software"]

    for same in ("Weiß=Weiß", "weiss=weiss"):  # the way to say: leave this word alone
        report = run(source, str(TEMP / "ordinary-2.ifc"), terms=[same])
        assert notes(report, "IfcWall")["Farbe"] == "Putz Weiß" and report["still_present"] == {}


def cleaned(name, texts, people=(), prepare=None, **options):
    """(what became of each text, the report). The texts are properties of a wall, the people are in the file."""
    model, _ = build()
    person, office = model.by_type("IfcPerson")[0], model.by_type("IfcOrganization")[0]
    person.FamilyName, person.GivenName, office.Name = *people, *("Nobody", None, "Company")[len(people):]
    note(model, model.by_type("IfcWall")[0], **{f"Text {i}": text for i, text in enumerate(texts)})
    if prepare:
        prepare(model)
    report = program("ifc-anonymise", "anonymise").clean(
        save(model, f"{name}.ifc"), str(TEMP / f"{name}-clean.ifc"), **options
    )
    result = ifcopenshell.open(report["written"])  # in a variable, because 0.9 needs it as long as its elements
    after = element_util.get_pset(result.by_type("IfcWall")[0], "Notes")
    return [after[f"Text {i}"] for i in range(len(texts))], report


def test_anonymise_finds_a_name_in_every_spelling():
    """Next to an underscore, which many type names use, and with an umlaut or without."""
    texts = ["Mueller_Wand_24", "Wand Müller", "WAND MÜLLER", "Wand von Krueger", "Nord_Krüger", "Krügerstraße 3"]
    after, report = cleaned("spelling", texts, ["Mueller", None, "Architekten Krüger"], terms=["HM=X"])
    assert after == ["removed_Wand_24", "Wand removed", "WAND removed", *texts[3:]] and not report["still_present"]
    parts = report["you_decide"]["parts of removed names in other texts"]["most_common"]
    assert [p["times"] for p in parts] == [2], "a single word of a longer name is not replaced, but reported"
    assert list(report["inside_longer_words"]) == ["Krüger"]
    assert "Nothing matched --term HM" in report["result"]


def test_anonymise_leaves_levels_and_rebar_alone():
    """They look like phone numbers and e-mail addresses."""
    ordinary = [
        "EG +0.00 (112.50)", "OG +3.50 (115.20)", "+10.5 (112.50)", "OKFF +0.000 - 3.500", "Bügel 12@12.5cm",
        "Rebar #4@12.5", "HA10@15.0", "Trennwand mobil 1200 / 2400", "https://www.example.com/media/x.png", "M 1:50",
    ]
    assert cleaned("ordinary-texts", ordinary)[0] == ordinary
    private = [
        "+49 381 1234567", "+49 (0)381 498-1234", "+1.415.555.2671", "+49.381 1234567", "mobil 0171 1234567",
        "Tel. 0381/498-1234", "a.b@mail.example.com", "D:/Projekte/Dreyer/Haus.rvt", r"D:\Projekte\Haus.rvt",
        "/home/erika/haus.ifc",
    ]
    assert cleaned("private-texts", private)[0] == [
        *["removed"] * 4, "mobil removed", "Tel. removed", *["removed"] * 4
    ]


def test_anonymise_proof_is_not_misled_by_ids_and_keywords():
    """A short name is in some GlobalId by chance, "Axis" is the name of a shape, and "Port" is part of a class."""
    chance = "0Hahn0000000000000000A"
    texts, report = cleaned(
        "chance", ["Bauteil"], ["Hahn", None, "Axis"], terms=["Port"],
        prepare=lambda model: setattr(model.by_type("IfcSlab")[0], "GlobalId", chance),
    )
    assert report["still_present"] == {}
    clean = ifcopenshell.open(report["written"])
    assert clean.by_guid(chance) and "Axis" in {
        c.ContextIdentifier for c in clean.by_type("IfcGeometricRepresentationSubContext")
    }


def test_anonymise_names_what_it_leaves():
    """Text without letters may be a coordinate or a postal code, and IFC4X3 calls the description of a property so."""
    _, report = cleaned("numbers-as-text", ["48.137154, 11.576124", "80331", "F90", "12"])
    assert {"Text 0", "Text 1"} <= set(report["names_of_other_text_properties"])
    assert "Text 3" not in report["names_of_other_text_properties"]
    model, _ = build("IFC4X3")
    note(model, model.by_type("IfcWall")[0], Zustand="gut")
    next(p for p in model.by_type("IfcProperty") if p.Name == "Zustand").Specification = "laut Hansen"
    report = program("ifc-anonymise", "anonymise").clean(save(model, "4x3.ifc"), str(TEMP / "4x3-clean.ifc"))
    assert "laut Hansen" in json.dumps(report["you_decide"]["descriptions"])


def test_anonymise_says_when_an_option_did_nothing():
    source, run = secret_house("IFC4"), program("ifc-anonymise", "anonymise").clean
    options = dict(terms=["Hafenstraße 12", "Lindnr"], properties=["Bauherr", "Bauher"])
    report = run(source, str(TEMP / "options.ifc"), **options)
    assert report["your_options"]["--term Hafenstraße 12"], "it went with its field"
    assert "Nothing matched --property Bauher, --term Lindnr: check the spelling" in report["result"]
    with pytest.raises(SystemExit, match="starts with the word"):
        run(source, str(TEMP / "options.ifc"), terms=["=x"])


def test_anonymise_can_keep_groups_and_change_ids():
    source = secret_house("IFC4")
    run = program("ifc-anonymise", "anonymise").clean
    report = run(source, str(TEMP / "kept.ifc"), keep=("location", "project"))
    kept = ifcopenshell.open(report["written"])
    assert kept.by_type("IfcMapConversion") and kept.by_type("IfcBuilding")[0].Name == "Haus Müller"
    assert not [e for e in kept.by_type("IfcPerson") if e.FamilyName == "Mustermann"]
    model = ifcopenshell.open(source)
    wall, other = model.by_type("IfcWall")[:2]
    as_uuid = lambda element: str(uuid.UUID(ifcopenshell.guid.expand(element.GlobalId)))
    note(model, wall, IfcGUID=wall.GlobalId, Both=f"{wall.GlobalId}|{other.GlobalId}")
    wall.Tag = as_uuid(wall).upper()  # ArchiCAD writes it like this, Revit writes two ids into the name of a connection
    source = save(model, "ids.ifc")
    report = run(source, str(TEMP / "new-ids.ifc"), new_ids=True)
    ids = lambda model: {r.GlobalId for r in model.by_type("IfcRoot")}
    before, model = ifcopenshell.open(source), ifcopenshell.open(report["written"])
    assert not ids(before) & ids(model)
    wall = model.by_type("IfcWall")[0]
    notes = element_util.get_pset(wall, "Notes")
    assert notes["IfcGUID"] == wall.GlobalId, "some programs write the id a second time"
    assert notes["Both"] == f"{wall.GlobalId}|{model.by_type('IfcWall')[1].GlobalId}"
    assert wall.Tag == as_uuid(wall).upper()
    assert report["still_present"] == {}
    assert set(json.loads(pathlib.Path(report["ids_file"]).read_text())) == ids(before)


def test_anonymise_on_the_command_line():
    source = secret_house("IFC4")
    tool = SKILLS / "ifc-anonymise/scripts/anonymise.py"
    found = json.loads(command(tool, "scan", source).stdout)
    assert {"people", "organisations", "addresses", "location", "project", "texts"} <= set(found["clean_removes"])
    assert found["you_decide"]["room names"]["different_values"] == 4
    done = command(tool, "clean", source, TEMP / "cli.ifc")
    assert done.returncode == 0 and json.loads(done.stdout)["still_present"] == {}
    refused = subprocess.run([sys.executable, str(tool), "clean", source, source], capture_output=True, text=True)
    assert refused.returncode != 0 and "original must stay" in refused.stderr


def test_anonymise_keeps_its_list_out_of_git(tmp_path):
    """The list holds every name that was found, so `git add .` must not take it along."""
    tool, scratch = SKILLS / "ifc-anonymise/scripts/anonymise.py", tmp_path / ".ifc-skills"
    command(tool, "scan", secret_house("IFC4"), "--out", scratch / "findings.json")
    assert json.loads((scratch / "findings.json").read_text(encoding="utf-8"))["clean_removes"]["people"]
    assert (scratch / ".gitignore").read_text() == "*\n"
    command(tool, "scan", secret_house("IFC4"), "--out", tmp_path / "elsewhere/findings.json")
    assert not (tmp_path / "elsewhere/.gitignore").exists(), "a folder of the user is not changed"
