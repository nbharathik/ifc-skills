"""Find the elements of two groups that go through each other, or come too close to each other.

    python clash.py arc.ifc "IfcWall, IfcSlab" mep.ifc "IfcDuctSegment" [--out clashes.csv]
        [--tolerance 0.01] [--clearance 0.05] [--limit 20]

The groups are queries in the selector syntax of IfcOpenShell. To check a model against itself,
name the same file twice. Openings are cut first, so a duct through an opening is no clash.

  clash      the two share space that is thicker than the tolerance (in metres), or than nine tenths of
             the thinner one. `depth_m` is about its shortest side, and x, y, z a point in it.
  too close  no clash, but less than --clearance between them
  unclear    a surface is not closed, so nobody can say what lies inside it

Prints JSON, the largest clashes first. --out writes every pair to a CSV file. Read-only.
"""

import argparse
import collections
import csv
import json
import math
import multiprocessing
import os

import numpy as np

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element as element_util
import ifcopenshell.util.representation as representation_util
import ifcopenshell.util.selector as selector

FAST = {  # what the faster geometry engine draws right
    "IfcExtrudedAreaSolid", "IfcFacetedBrep", "IfcTriangulatedFaceSet", "IfcPolygonalFaceSet",
    "IfcFaceBasedSurfaceModel", "IfcShellBasedSurfaceModel",
}
COLUMNS = (
    "result", "shared_m3", "depth_m", "distance_m", "x", "y", "z",
    "a", "a_class", "a_name", "a_storey", "b", "b_class", "b_name", "b_storey",
)
LINES = np.arange(5000)[:, None] * (0.7548776662, 0.5698402910) % 1  # the first n of them fill a square evenly


def body(element):
    """The representations that are drawn."""
    every = element.Representation.Representations
    return [r for r in every if r.RepresentationIdentifier == "Body"] or every


def drawn_as(element):
    """What the body is made of, such as IfcExtrudedAreaSolid or IfcAdvancedBrep."""
    return {item.is_a() for r in body(element) for item in representation_util.resolve_base_items(r)}


def solid_ids(items):
    """The ids of all solids and surfaces. A shape names those that it consists of in `geometry.item_ids`."""
    found = set()
    for item in items:
        if item.is_a("IfcMappedItem"):
            found |= solid_ids(item.MappingSource.MappedRepresentation.Items)
        elif item.is_a("IfcFaceBasedSurfaceModel"):
            found |= solid_ids(item.FbsmFaces)
        elif item.is_a("IfcShellBasedSurfaceModel"):
            found |= solid_ids(item.SbsmBoundary)
        else:
            found.add(item.id())
    return found


def has_opening(element):
    """Whether something is cut out of the element, or out of a whole that it is part of."""
    while element is not None:
        if getattr(element, "HasOpenings", ()):
            return True
        element = element_util.get_aggregate(element)
    return False


def shapes(model, elements, settings):
    """The shape of every element that has one. Read each before you ask for the next: on 0.8 it is gone then.

    The faster engine is also right on surface models that the default engine gets wrong. But it cuts no openings, and
    it says nothing when it leaves out a solid. So the default engine draws every element that has an opening or a
    solid that the faster one cannot draw, whether that is known before or only seen afterwards.
    """
    fast, default, drawn = [], [], set()
    for element in elements:
        if getattr(element, "Representation", None):
            (default if drawn_as(element) - FAST or has_opening(element) else fast).append(element)
    for engine, group in (("cgal-simple", fast), ("opencascade", default)):
        if group:
            iterator = ifcopenshell.geom.iterator(
                settings, model, multiprocessing.cpu_count(), include=group, geometry_library=engine
            )
            more = iterator.initialize()
            while more:
                shape = iterator.get()
                wanted = {i for r in body(model.by_id(shape.id)) for i in solid_ids(r.Items)}
                if group is default or wanted <= set(shape.geometry.item_ids):
                    drawn.add(shape.id)
                    yield shape
                more = iterator.next()
        if group is fast:
            default += [element for element in fast if element.id() not in drawn]


class Mesh:
    """An element and its faces as triangles, in metres."""

    def __init__(self, element, triangles):
        self.element, self.triangles = element, triangles
        self.low, self.high = self.box()
        a, b, c = np.moveaxis(triangles - triangles[0, 0], 1, 0)
        normals = np.cross(b - a, c - a)
        self.volume = float(abs(np.einsum("ij,ij", a, normals)) / 6)
        self.thickness = 4 * self.volume / max(np.linalg.norm(normals, axis=1).sum(), 1e-12)  # of a sheet
        # Where the upright faces look in plan. The fourth power makes the four sides of a box count alike.
        sides = normals[:, 0] + 1j * normals[:, 1]
        self.angle = float(np.angle((sides**4 / np.maximum(abs(sides), 1e-12) ** 3).sum())) / 4
        self.size = np.subtract(*self.box(self.angle)[::-1])

    def turned(self, angle):
        """The triangles as seen by someone who looks along this direction."""
        return self.triangles @ turn(angle)

    def box(self, angle=0.0):
        corners = self.turned(angle).reshape(-1, 3)
        return corners.min(0), corners.max(0)


def turn(angle):
    c, s = math.cos(angle), math.sin(angle)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def world_shapes(model, elements, openings=True):
    """Entity id -> Mesh"""
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    settings.set("disable-opening-subtractions", not openings)
    settings.set("circle-segments", 64)  # with the default, round shapes come out up to 4 % too small
    found = {}
    for shape in shapes(model, elements, settings):
        faces = np.array(shape.geometry.faces, dtype=int).reshape(-1, 3)
        if len(faces):
            corners = np.array(shape.geometry.verts, dtype=float).reshape(-1, 3)
            found[shape.id] = Mesh(model.by_id(shape.id), corners[faces])
    return found


def boxes(group):
    """The lowest and the highest corner of every shape, one row for each."""
    return (np.array([getattr(shape, side) for shape in group]).reshape(-1, 3) for side in ("low", "high"))


def meetings(group, others):
    """Pairs of shapes whose boxes meet."""
    low, high = boxes(others)
    for i, s in enumerate(group):
        for j in np.nonzero((np.minimum(s.high, high) - np.maximum(s.low, low)).min(1) > 0)[0]:
            if group is not others or j > i:
                yield s, others[j]


def crossings(triangles, points):
    """Where upright lines at these points go through the faces: which line, how high, and 1 or -1 for in or out.
    Lines that go in and never out are left out. If they are many, the surface is open, says the last value."""
    near = (triangles[:, :, :2].max(1) >= points.min(0)) & (triangles[:, :, :2].min(1) <= points.max(0))
    triangles, found = triangles[near.all(1)], []
    for part in np.array_split(triangles, len(triangles) // 200 + 1):
        to = part[None, :, :, :2] - points[:, None, None]  # from every line to every corner, in plan
        b, c = np.roll(to, -1, 2), np.roll(to, -2, 2)
        weights = b[..., 0] * c[..., 1] - b[..., 1] * c[..., 0]
        area = weights.sum(2)
        line, face = np.nonzero((abs(area) > 1e-12) & ((weights > 0).all(2) | (weights < 0).all(2)))
        weights, area = weights[line, face], area[line, face]
        found.append((line, (weights * part[face, :, 2]).sum(1) / area, np.sign(area)))
    line, height, way = (np.concatenate(values) for values in zip(*found))
    closed = np.bincount(line, way, len(points)) == 0
    is_open = np.count_nonzero(~closed) > 0.1 * len(np.unique(line))
    return line[closed[line]], height[closed[line]], way[closed[line]], is_open


def widths(a, b, angle, points):
    """How wide the space that two shapes share is around each of these points: first along x, then along y."""
    for order in ([1, 2, 0], [2, 0, 1]):
        at, low, high = points[:, order], np.full(len(points), -np.inf), np.full(len(points), np.inf)
        for s in (a, b):
            line, z, *_ = crossings(s.turned(angle)[:, :, order], at[:, :2])
            away = z - at[line, 2]
            np.maximum.at(low, line[away < 0], away[away < 0])
            np.minimum.at(high, line[away > 0], away[away > 0])
        yield high - low


def shared(a, b, tolerance=0.01):
    """The space that two shapes share, if they do more than touch: cubic metres, its sides along one of the two, and a
    point in it. The volume is None if an open surface hides the answer.

    The space must be thicker than the tolerance, or nearly as thick as the thinner of the two: a pipe of 6 mm goes
    through a wall, but can never be 10 mm deep in it."""
    touch, thin = (min(tolerance, *(0.9 * t for t in sizes))
                   for sizes in ((a.size.min(), b.size.min()), (a.thickness, b.thickness)))
    views = []
    for angle in {round(a.angle, 4), round(b.angle, 4)}:
        (low_a, high_a), (low_b, high_b) = a.box(angle), b.box(angle)
        low, high = np.maximum(low_a, low_b), np.minimum(high_a, high_b)
        if (high - low).min() <= touch:
            return 0.0, None, None
        views.append((np.prod(high - low), angle, low[:2], (high - low)[:2]))
    _, angle, low, sides = min(views, key=lambda view: view[0])  # where the box that both have in common is smallest
    # One line for every 10 cm, and so many that some 40 hit the four sides of a duct of thin sheet. If few hit, all.
    enough = max(500, np.prod(sides) / 0.1**2, 10 * sides.max() / max(min(a.thickness, b.thickness), 1e-4))
    for lines in LINES[: int(enough)], LINES:
        points = low + sides * lines
        (line_a, z_a, way_a, open_a), (line_b, z_b, way_b, open_b) = (
            crossings(s.turned(angle), points) for s in (a, b))
        line, z = np.append(line_a, line_b), np.append(z_a, z_b)
        order = np.lexsort((z, line))
        in_a, in_b = (np.cumsum(way[order]) != 0 for way in (np.append(way_a, 0 * way_b), np.append(0 * way_a, way_b)))
        lengths = np.diff(z[order], append=0) * (in_a & in_b)
        nothing = None if open_a or open_b else 0.0, None, None
        if lengths.max(initial=0) <= thin:
            return nothing
        where, foot, lengths = (values[lengths > 1e-6] for values in (points[line[order]], z[order], lengths))
        hits = len(np.unique(where[:, 0]))
        if hits > 50:
            break
    # From the first to the last of n lines in a strip it is only (n - 1) / (n + 1) of its width.
    spans = np.append(np.ptp(where, 0) * (hits + 1) / max(hits - 1, 1), (foot + lengths).max() - foot.min())
    if spans.min() <= touch:
        return nothing
    middles = np.c_[where, foot + lengths / 2]
    some = slice(None, None, len(middles) // 200 + 1)
    if np.min([lengths[some], *widths(a, b, angle, middles[some])], axis=0).max() <= thin:
        return nothing  # only slivers, such as those around a duct that is 1 mm larger than its opening
    point = middles[((middles - middles.mean(0)) ** 2).sum(1).argmin()] @ turn(angle).T
    return float(lengths.sum() * np.prod(sides) / len(points)), spans, point


def storey_of(element):
    """The storey an element is on. A chair stands in a room, and a room is part of a storey."""
    return element_util.get_container(element, ifc_class="IfcBuildingStorey") or next(
        (whole for whole in wholes(element) if whole.is_a("IfcBuildingStorey")), None)


def wholes(element):
    """What the element is part of, what that is part of, and so on."""
    while (element := element_util.get_aggregate(element)) is not None:
        yield element


def load(path):
    """The model. IfcOpenShell also opens a file that was cut off or damaged, and leaves out what it cannot read."""
    if path.lower().endswith(".ifc"):
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 100_000))
            if b"END-ISO-10303-21" not in f.read():
                raise SystemExit(f"{path} was cut off: it does not end with END-ISO-10303-21. Get a complete copy.")
    ifcopenshell.get_log()  # reading the log empties it
    model = ifcopenshell.open(path)
    lost = [line for line in ifcopenshell.get_log().splitlines() if "not found" in line or "Overwriting" in line]
    if lost:
        raise SystemExit(f"{path} has lines that IfcOpenShell cannot read, so elements may be missing: {lost[0][:200]}")
    return model


def results(path):
    """A file to write results to, and its folder. A model is refused, because it may be the user's only copy."""
    if path.lower().endswith((".ifc", ".ifczip", ".ifcxml")):
        raise argparse.ArgumentTypeError(f"{path} is a model, and results must not replace it")
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    ignore = os.path.join(folder, ".gitignore")
    if os.path.basename(folder) == ".ifc-skills" and not os.path.exists(ignore):
        with open(ignore, "w", encoding="utf-8") as f:
            f.write("*\n")  # nothing in this folder belongs into git
    return path


def closer_than(clearance, files, groups):
    """(a, b, metres) for shapes with less than that between them, the closest first. What touches has 0 metres.
    Some pairs that go through each other are missing here."""
    try:
        tree = ifcopenshell.geom.tree(backend="opencascade.trianglebvh")  # needed from 0.9 on
    except TypeError:
        tree = ifcopenshell.geom.tree()
    elements = [[shape.element for shape in group] for group in groups]
    settings = ifcopenshell.geom.settings()
    settings.set("circle-segments", 64)  # with the default, a round pipe is up to some millimetres too thin
    for model, wanted in zip(files, elements):
        for shape in shapes(model, wanted, settings):
            tree.add_element(shape)
    pairs = [*tree.clash_collision_many(*elements, allow_touching=True),
             *tree.clash_clearance_many(*elements, clearance=clearance, check_all=True)]
    by_guid = [{shape.element.GlobalId: shape for shape in group} for group in groups]
    for found in sorted(pairs, key=lambda pair: pair.distance):
        a, b = found.a.get_argument(0), found.b.get_argument(0)  # either may come from either group
        a, b = (a, b) if a in by_guid[0] and b in by_guid[1] else (b, a)
        yield by_guid[0][a], by_guid[1][b], found.distance


def row(result, a, b, volume=None, sides=(), point=(), distance=None):
    line = dict.fromkeys(COLUMNS) | {"result": result}
    if volume:  # measured on single lines, so more than two digits would be a pretence
        line |= {"shared_m3": float(f"{volume:.2g}"), "depth_m": float(f"{min(sides):.2g}")}
        line |= zip("xyz", np.round(point, 3).tolist())
    if distance is not None:
        line["distance_m"] = round(distance, 3)
    for side, element in (("a", a.element), ("b", b.element)):
        line |= {side: element.GlobalId, f"{side}_class": element.is_a(), f"{side}_name": element.Name,
                 f"{side}_storey": getattr(storey_of(element), "Name", None)}
    return line


def clash(path_a, query_a, path_b, query_b, tolerance=0.01, clearance=0.0):
    """One row for every pair, and a summary."""
    same, files = os.path.samefile(path_a, path_b), [load(path_a)]
    files.append(files[0] if same else load(path_b))
    groups, corners, report = [], [], {"notes": []}
    for side, path, model, query in zip("ab", (path_a, path_b), files, (query_a, query_b)):
        chosen = [e for e in selector.filter_elements(model, query)
                  if not e.is_a("IfcFeatureElement") or e.is_a() in query]  # openings only if they are asked for
        group = list(world_shapes(model, sorted(chosen, key=lambda e: e.id())).values())
        if not group:
            raise SystemExit(f"{path} has no element with a shape that fits {query!r}")
        low, high = boxes(group)
        groups.append(group)
        corners.append((low.min(0), high.max(0)))
        report[side] = {"file": path, "query": query, "elements": len(chosen), "with_shape": len(group),
                        "from_xyz_m": corners[-1][0].round(1).tolist(), "to_xyz_m": corners[-1][1].round(1).tolist()}
    (low_a, high_a), (low_b, high_b) = corners
    gap = np.maximum(low_a - high_b, low_b - high_a).max()
    if gap > 1:
        report["notes"].append(f"the two groups are {gap:.1f} m apart: do both files use the same origin?")

    found = {}  # every pair once: its row, or None if the two have nothing in common
    pair = lambda a, b: frozenset((a.element.id(), b.element.id())) if same else (a.element.id(), b.element.id())
    for a, b in meetings(*groups):
        if pair(a, b) not in found and not (same and a.element == b.element):
            volume, sides, point = shared(a, b, tolerance)
            found[pair(a, b)] = row("clash", a, b, volume, sides, point) if volume else (
                row("unclear", a, b) if volume is None else None)
    for a, b, distance in closer_than(clearance, files, groups) if clearance else ():
        found[pair(a, b)] = found.get(pair(a, b)) or row("too close", a, b, distance=distance)

    rows = [r for r in found.values() if r]
    rows.sort(key=lambda r: (r["result"], -(r["shared_m3"] or 0), r["distance_m"] or 0, r["a"], r["b"]))
    clashes = [r for r in rows if r["result"] == "clash"]
    count = lambda values: dict(collections.Counter(values).most_common())
    report["results"] = count(r["result"] for r in rows)
    report["elements_that_clash"] = {side: len({r[side] for r in clashes}) for side in "ab"}
    report["clashes_by_class"] = count(f"{r['a_class']} / {r['b_class']}" for r in clashes)
    return rows, report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    for side in "ab":
        parser.add_argument(f"model_{side}")
        parser.add_argument(f"query_{side}")
    parser.add_argument("--out", type=results, help="write one row per pair to this CSV file")
    parser.add_argument("--tolerance", type=float, default=0.01, help="metres")
    parser.add_argument("--clearance", type=float, default=0.0, help="metres")
    parser.add_argument("--limit", type=int, default=20, help="how many pairs to print")
    args = parser.parse_args()
    answer = os.fdopen(os.dup(1), "w", encoding="utf-8", errors="replace")
    os.dup2(2, 1)  # IfcOpenShell 0.9.0 prints notes about some shapes, which must not end up in the answer
    table, summary = clash(args.model_a, args.query_a, args.model_b, args.query_b, args.tolerance, args.clearance)
    if args.out:
        with open(args.out, "w", newline="", encoding="utf-8-sig") as f:  # the mark makes Excel read umlauts
            writer = csv.DictWriter(f, COLUMNS)
            writer.writeheader()
            writer.writerows(table)
    summary["pairs_not_shown"] = max(0, len(table) - args.limit)
    summary["pairs"] = [{k: v for k, v in r.items() if v is not None} for r in table[: args.limit]]
    print(json.dumps(summary, indent=1, ensure_ascii=False), file=answer, flush=True)
