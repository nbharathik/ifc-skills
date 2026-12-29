"""Check a model you have just built or edited for the mistakes that viewers do not show.

    python check_model.py model.ifc [--limit 10]

Prints JSON and exits with 1 when something under "problems" needs attention. Read-only.
It is meant for your own work. Files from other programs often show "wrong opening" and
"not in a wall" without being wrong: many export walls with the holes already cut.

  wrong size       a door 24 cm wide, a wall 3 mm high: metres and project units were mixed up
  no container     the element is on no storey, so many programs hide it
  no shape         the element has no body, or the geometry engine cannot build it
  wrong height     the element is not on the storey it belongs to
  storey mismatch  the Elevation attribute is not the height of the storey above the zero level of the building
  wrong layers     the material layers do not lie where the wall or slab is, or do not add up to its thickness
  not in a wall    a door or window that fills no opening, or does not fit into it
  wrong opening    an opening that cuts nothing out of its wall or slab, or leaves nothing of it
  overlap          two walls, slabs, columns, beams, stairs, roofs, pieces of furniture or equipment share space,
                   or two rooms, or a room and a wall
  twice            two elements of one class, or two openings of one wall, in the same place
  floating         nothing within 5 cm below a wall, column, stair or piece of furniture
  schema           what ifcopenshell.validate reports
"""

import argparse
import collections
import json
import math
import multiprocessing
import os
import sys

import numpy as np

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element as element_util
import ifcopenshell.util.placement as placement_util
import ifcopenshell.util.representation as representation_util
import ifcopenshell.util.unit as unit_util
import ifcopenshell.validate

FAST = {  # what the faster geometry engine draws right
    "IfcExtrudedAreaSolid", "IfcFacetedBrep", "IfcTriangulatedFaceSet", "IfcPolygonalFaceSet",
    "IfcFaceBasedSurfaceModel", "IfcShellBasedSurfaceModel",
}
# Sensible sizes in metres: (smallest, largest) for the thinnest side and for the height.
SIZES = {
    "IfcDoor": ((0.02, 1.0), (1.5, 8.0)), "IfcWindow": ((0.01, 1.5), (0.15, 12.0)),
    "IfcWall": ((0.02, 60.0), (0.1, 60.0)), "IfcSlab": ((0.01, 30.0), None), "IfcColumn": ((0.03, 5.0), (0.3, 60.0)),
    "IfcBeam": ((0.02, 30.0), None), "IfcSpace": ((0.2, 300.0), (1.5, 60.0)),
    "IfcStairFlight": ((0.02, 10.0), (0.1, 30.0)),
}
STANDING = ("IfcWall", "IfcColumn", "IfcStairFlight", "IfcFurnishingElement")  # these need something below them
SOLID = (*STANDING, "IfcSlab", "IfcBeam", "IfcRoof", "IfcFooting", "IfcDistributionElement")  # these must not overlap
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


class Shape:
    """The faces of an element as triangles, in metres."""

    def __init__(self, triangles):
        self.triangles = triangles
        self.low, self.high = self.box()
        a, b, c = np.moveaxis(triangles - triangles[0, 0], 1, 0)
        normals = np.cross(b - a, c - a)
        self.volume = float(abs(np.einsum("ij,ij", a, normals)) / 6)
        # Where the upright faces look in plan. The fourth power makes the four sides of a box count alike.
        sides = normals[:, 0] + 1j * normals[:, 1]
        self.angle = float(np.angle((sides**4 / np.maximum(abs(sides), 1e-12) ** 3).sum())) / 4
        self.size = np.subtract(*self.box(self.angle)[::-1])

    def turned(self, angle):
        """The triangles as seen by someone who looks along this direction."""
        c, s = math.cos(angle), math.sin(angle)
        return self.triangles @ np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])

    def box(self, angle=0.0):
        corners = self.turned(angle).reshape(-1, 3)
        return corners.min(0), corners.max(0)


def world_shapes(model, elements, openings=True):
    """GlobalId -> Shape"""
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    settings.set("disable-opening-subtractions", not openings)
    found = {}
    for shape in shapes(model, elements, settings):
        faces = np.array(shape.geometry.faces, dtype=int).reshape(-1, 3)
        if len(faces):
            found[shape.guid] = Shape(np.array(shape.geometry.verts, dtype=float).reshape(-1, 3)[faces])
    return found


def crossings(triangles, points):
    """Where upright lines at these points go through the faces: which line, how high, and 1 or -1 for in or out.
    Lines that go in and never out, as on an open surface, are left out and counted."""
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
    return line[closed[line]], height[closed[line]], way[closed[line]], np.count_nonzero(~closed)


def shared(a, b, tolerance=0.01):
    """Cubic metres that two shapes share, without what is thinner than the tolerance. None if open surfaces hide it."""
    views = []
    for angle in {round(a.angle, 4), round(b.angle, 4)}:
        (low_a, high_a), (low_b, high_b) = a.box(angle), b.box(angle)
        low, high = np.maximum(low_a, low_b), np.minimum(high_a, high_b)
        if (high - low).min() <= tolerance:
            return 0.0
        views.append((np.prod(high - low), angle, low[:2], (high - low)[:2]))
    _, angle, low, size = min(views, key=lambda view: view[0])  # where the box that both have in common is smallest
    points = low + size * LINES[: int(min(max(500, np.prod(size) / 0.1**2), len(LINES)))]  # one for every 10 cm
    (line_a, z_a, way_a, open_a), (line_b, z_b, way_b, open_b) = (crossings(s.turned(angle), points) for s in (a, b))
    line, z = np.append(line_a, line_b), np.append(z_a, z_b)
    order = np.lexsort((z, line))
    in_a, in_b = (np.cumsum(way[order]) != 0 for way in (np.append(way_a, 0 * way_b), np.append(0 * way_a, way_b)))
    lengths = np.diff(z[order], append=0)[in_a & in_b]
    volume = float(lengths[lengths > tolerance].sum() * np.prod(size) / len(points))
    return volume or (None if open_a or open_b else 0.0)


def boxes(elements, shapes):
    """The lowest and the highest corners of these elements, one row for each."""
    return (np.array([getattr(shapes[e.GlobalId], side) for e in elements]).reshape(-1, 3) for side in ("low", "high"))


def meetings(group, others, shapes):
    """Pairs whose boxes have more than a centimetre in common."""
    low, high = boxes(others, shapes)
    for i, e in enumerate(group):
        s = shapes[e.GlobalId]
        for j in np.nonzero((np.minimum(s.high, high) - np.maximum(s.low, low)).min(1) > 0.01)[0]:
            if group is not others or j > i:
                yield e, others[j]


def load(path):
    """The model. IfcOpenShell also opens a file that was cut off, and then says nothing about what is missing."""
    if path.lower().endswith(".ifc"):
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 100_000))
            if b"END-ISO-10303-21" not in f.read():
                raise SystemExit(f"{path} was cut off: it does not end with END-ISO-10303-21. Get a complete copy.")
    return ifcopenshell.open(path)


def check(path):
    model = load(path)
    metres = unit_util.calculate_unit_scale(model)
    elements = [e for e in model.by_type("IfcElement") if not e.is_a("IfcFeatureElement")]
    openings, rooms = list(model.by_type("IfcOpeningElement")), list(model.by_type("IfcSpace"))
    shapes = world_shapes(model, [*elements, *openings, *rooms])
    whole = world_shapes(model, [e for e in elements if getattr(e, "HasOpenings", ())], openings=False)
    problems, one_of = collections.defaultdict(list), lambda e, classes: any(e.is_a(c) for c in classes)
    drawn = lambda group, *classes: [e for e in group if e.GlobalId in shapes and (not classes or one_of(e, classes))]

    def report(kind, e, detail):
        problems[kind].append({"GlobalId": e.GlobalId, "class": e.is_a(), "name": e.Name, "detail": detail})

    for e in [*elements, *rooms]:
        if e.GlobalId not in shapes:
            if e.GlobalId in whole:
                report("no shape", e, "its openings leave nothing of it")
            elif not element_util.get_parts(e):  # an assembly may leave its shape to its parts
                report("no shape", e, "the engine cannot build it" if e.Representation else "has no representation")
            continue
        size = shapes[e.GlobalId].size
        text = f"its size is {np.round(size, 3).tolist()} m"
        thin, tall = next((limits for cls, limits in SIZES.items() if e.is_a(cls)), ((0, 1000), None))
        if not thin[0] <= size.min() <= thin[1] or tall and not tall[0] <= size[2] <= tall[1] or size.max() < 0.005:
            report("wrong size", e, text)
        for name in ("OverallWidth", "OverallHeight"):
            stated = (getattr(e, name, None) or 0) * metres
            if stated and not 0.1 < stated / size.max() < 10:
                report("wrong size", e, f"{name} says {stated:.3f} m, but {text}")
        if shapes[e.GlobalId].volume < 1e-9 and size.min() > 1e-6:
            report("no shape", e, "the shape has no volume: an open or inside-out surface")

    for e in elements:
        if element_util.get_container(e) is None:
            report("no container", e, "not on any storey, directly or through its parent")

    storeys = sorted(model.by_type("IfcBuildingStorey"), key=lambda s: placement_util.get_storey_elevation(s))
    place = lambda e: placement_util.get_local_placement(e.ObjectPlacement) if e and e.ObjectPlacement else np.eye(4)
    heights = {s.GlobalId: place(s)[2, 3] * metres for s in storeys}
    for s in storeys:
        z = heights[s.GlobalId] - place(element_util.get_aggregate(s))[2, 3] * metres  # above the zero of the building
        if s.Elevation is not None and abs(s.Elevation * metres - z) > 0.001:
            report("storey mismatch", s, f"Elevation says {s.Elevation * metres:.3f} m, its placement {z:.3f} m")
    for e in drawn(elements):
        storey = element_util.get_container(e, ifc_class="IfcBuildingStorey")
        if storey is None or storey.GlobalId not in heights:
            continue
        z, bottom, top = heights[storey.GlobalId], shapes[e.GlobalId].low[2], shapes[e.GlobalId].high[2]
        above, lowest = min((h for h in heights.values() if h > z + 0.01), default=z + 30), min(heights.values())
        strict = one_of(e, (*STANDING, "IfcDoor", "IfcWindow"))  # other things may reach into the next storey
        if bottom > above + (-0.1 if strict else 0.5) or top < z + (0.01 if strict and z > lowest else -5):
            report("wrong height", e, f"from {bottom:.2f} to {top:.2f} m, but {storey.Name} is at {z:.2f} m")

    for e in drawn(elements):
        usage = element_util.get_material(e)
        if usage and usage.is_a("IfcMaterialLayerSetUsage") and usage.LayerSetDirection in ("AXIS2", "AXIS3"):
            matrix, axis = place(e), 1 if usage.LayerSetDirection == "AXIS2" else 2  # local y in walls, z in slabs
            body = (shapes[e.GlobalId].triangles.reshape(-1, 3) - matrix[:3, 3] * metres) @ matrix[:3, axis]
            thick = sum(layer.LayerThickness for layer in usage.ForLayerSet.MaterialLayers) * metres
            start = usage.OffsetFromReferenceLine * metres - (thick if usage.DirectionSense == "NEGATIVE" else 0)
            if abs(np.ptp(body) - thick) > 0.002:
                report("wrong layers", e, f"the layers add up to {thick:.3f} m, the body to {np.ptp(body):.3f} m")
            elif axis == 1 and abs(start - body.min()) > 0.002:
                report("wrong layers", e, f"the layers lie {start - body.min():.3f} m beside the body")

    for e in drawn(elements, "IfcDoor", "IfcWindow"):
        if not getattr(e, "FillsVoids", ()):
            if element_util.get_aggregate(e) is None:
                report("not in a wall", e, "fills no opening")
            continue
        hole = e.FillsVoids[0].RelatingOpeningElement
        host = hole.VoidsElements[0].RelatingBuildingElement if hole.VoidsElements else None
        if host and {hole.GlobalId, host.GlobalId} <= set(shapes):
            angle = shapes[host.GlobalId].angle
            (low, high), (a, b), (c, d) = (shapes[x.GlobalId].box(angle) for x in (e, hole, host))
            through = np.arange(3) == np.argmin(d - c)  # the direction through the wall
            middle = (low + high) / 2
            if ((middle < c - 0.05) | (middle > d + 0.05))[through].any():
                report("not in a wall", e, f"stands beside {host.Name}")
            elif ((low < a - 0.15) | (high > b + 0.15))[~through].any():
                report("not in a wall", e, "does not fit into its opening")

    for e in (e for e in elements if e.GlobalId in whole):
        for hole in (relation.RelatedOpeningElement for relation in e.HasOpenings):
            cut = shared(whole[e.GlobalId], shapes[hole.GlobalId], 0.001) if hole.GlobalId in shapes else None
            if hole.GlobalId not in shapes:
                report("no shape", hole, f"the opening in {e.Name} has no shape")
            elif cut == 0:
                report("wrong opening", hole, f"cuts nothing out of {e.Name}")
            elif cut and cut > 0.99 * whole[e.GlobalId].volume:  # the default engine then shows the wall uncut
                report("wrong opening", hole, f"is larger than {e.Name} and leaves nothing of it")

    seen = collections.defaultdict(list)
    for e in drawn([*elements, *openings]):
        s, host = shapes[e.GlobalId], [v.RelatingBuildingElement.id() for v in getattr(e, "VoidsElements", ())]
        seen[(e.is_a(), *host, *np.round(s.low, 2), *np.round(s.high, 2), round(s.volume, 4))].append(e)
    for same in seen.values():
        for e in same[1:]:
            report("twice", e, f"same place and shape as {same[0].Name} ({same[0].GlobalId})")

    twice = {p["GlobalId"] for p in problems.get("twice", ())}
    solids, spaces = [e for e in drawn(elements, *SOLID) if e.GlobalId not in twice], drawn(rooms)
    groups = (solids, solids), (spaces, spaces), (spaces, drawn(elements, "IfcWall"))
    pairs = [(shared(shapes[a.GlobalId], shapes[b.GlobalId]), a, b)
             for group, others in groups for a, b in meetings(group, others, shapes)]
    for volume, a, b in sorted((pair for pair in pairs if pair[0]), key=lambda pair: -pair[0]):  # the largest first
        report("overlap", a, f"shares {volume:.4f} m3 with {b.is_a()} {b.Name} ({b.GlobalId})")

    low, high = boxes(drawn(elements), shapes)
    for e in drawn(elements, *STANDING):
        s = shapes[e.GlobalId]
        below = (low[:, :2] < s.high[:2]) & (high[:, :2] > s.low[:2])
        held = below.all(1) & (low[:, 2] - 0.05 <= s.low[2]) & (s.low[2] <= high[:, 2] + 0.05)  # includes itself
        if held.sum() < 2 and s.low[2] > low[:, 2].min() + 0.05:
            report("floating", e, f"its lowest point is at {s.low[2]:.2f} m and nothing is below it")

    log = ifcopenshell.validate.json_logger()
    try:
        ifcopenshell.validate.validate(model, log, express_rules=True)
        rules = "attributes and all schema rules"
    except ImportError:  # the full rules need the pytest package
        log = ifcopenshell.validate.json_logger()
        ifcopenshell.validate.validate(model, log)
        rules = "attributes only; install pytest to check the schema's own rules as well"
    for s in log.statements:
        text = " ".join(str(s.get("message")).split())
        problems["schema"].append({"detail": text[:200], "where": str(s.get("instance"))[:120]})

    low, high = boxes(drawn([*elements, *openings, *rooms]), shapes)
    return {
        "file": path, "schema": model.schema_identifier, "elements": len(elements),
        "by_class": dict(collections.Counter(e.is_a() for e in elements).most_common()),
        "size_m": np.round(high.max(0) - low.min(0), 2).tolist() if len(low) else None,
        "storeys": {s.Name: round(heights[s.GlobalId], 3) for s in storeys},
        "without_type": sum(element_util.get_type(e) is None for e in elements),
        "without_material": sum(element_util.get_material(e) is None for e in elements),
        "schema_check": rules, "problems": dict(problems),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("model")
    parser.add_argument("--limit", type=int, default=10, help="how many of each kind to print")
    args = parser.parse_args()
    answer = os.fdopen(os.dup(1), "w", encoding="utf-8", errors="replace")
    os.dup2(2, 1)  # IfcOpenShell 0.9.0 prints notes about some shapes, which must not end up in the answer
    result = check(args.model)
    result["problems"] = {k: {"count": len(v), "sample": v[: args.limit]} for k, v in result["problems"].items()}
    print(json.dumps(result, indent=1, ensure_ascii=False), file=answer, flush=True)
    sys.exit(1 if result["problems"] else 0)
