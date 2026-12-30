"""Check a model you have just built or edited for the mistakes that viewers do not show.

    python check_model.py model.ifc [--limit 10]

Prints JSON and exits with 1 when something under "problems" needs attention. Read-only.
It is meant for your own work. Files from other programs often show dozens of "overlap",
"wrong opening" and "wrong layers", for example because walls are exported with the holes
already cut.

  wrong size       a wall 3 mm high, or a beam 4 km long or away: metres and project units were mixed up. Or
                   a door or window whose OverallWidth or OverallHeight is missing or not that of its shape
  no container     the element is on no storey, so many programs hide it
  no shape         the element has no body, or the geometry engine cannot build it
  wrong height     the element or room is not on the storey it belongs to
  storey mismatch  the Elevation is missing, or is not the height of the storey above the zero level of the building
  wrong layers     the material layers do not lie where the wall or slab is, or do not add up to its thickness.
                   Round walls are left out
  not in a wall    a door or window that fills no opening, does not fit into it or reaches past the wall
  wrong opening    an opening that cuts nothing out of its wall or slab, leaves nothing of it, or has a door
                   or window but does not go through
  overlap          two walls, slabs, columns, beams, stairs, roofs, pieces of furniture or equipment share space,
                   or two doors or windows, or two rooms, or a room and a wall
  twice            two elements of one class, or two openings of one wall, in the same place
  floating         nothing within 5 cm below a wall or column, or below or beside a stair or piece of furniture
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
    "IfcDoor": ((0.02, 5.0), (0.5, 8.0)), "IfcWindow": ((0.01, 1.5), (0.15, 12.0)),
    "IfcWall": ((0.02, 60.0), (0.1, 60.0)), "IfcSlab": ((0.01, 30.0), None), "IfcColumn": ((0.03, 5.0), (0.3, 60.0)),
    "IfcBeam": ((0.02, 30.0), None), "IfcSpace": ((0.2, 300.0), (1.5, 60.0)),
    "IfcStairFlight": ((0.02, 10.0), (0.1, 30.0)),
}
STANDING = ("IfcWall", "IfcColumn", "IfcStairFlight", "IfcFurnishingElement")  # these need something below them
SOLID = (*STANDING, "IfcSlab", "IfcBeam", "IfcRoof", "IfcFooting", "IfcDistributionElement")  # these must not overlap
LINES = np.arange(5000)[:, None] * (0.7548776662, 0.5698402910) % 1  # points that fill a square evenly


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
        for j in np.nonzero((np.minimum(s.high, high) - np.maximum(s.low, low)).min(1) >= 0)[0]:
            if group is not others or j > i:
                yield s, others[j]


def crossings(triangles, points):
    """Where upright lines at these points go through the faces: which line, how high, and 1 or -1 for in or out.
    Lines that go in and never out are left out. If they are many, the surface is open, says the last value."""
    low, high = triangles[:, :, :2].min(1), triangles[:, :, :2].max(1)
    by_x, found = np.argsort(points[:, 0]), []  # so that each face only has to look at the lines beside it
    first, last = (np.searchsorted(points[by_x, 0], side[:, 0]) for side in (low, high))
    for part in np.array_split(np.arange(len(triangles)), (last - first).sum() // 1_000_000 + 1):
        count = (last - first)[part]
        face = np.repeat(part, count)
        line = by_x[np.arange(len(face)) + np.repeat(first[part] + count - np.cumsum(count), count)]
        near = (low[face, 1] < points[line, 1]) & (points[line, 1] < high[face, 1])
        face, line = face[near], line[near]
        to = triangles[face, :, :2] - points[line, None]  # from the line to the corners, in plan
        b, c = np.roll(to, -1, 1), np.roll(to, -2, 1)
        weights = b[..., 0] * c[..., 1] - b[..., 1] * c[..., 0]
        area = weights.sum(1)
        through = (abs(area) > 1e-12) & ((weights > 0).all(1) | (weights < 0).all(1))
        heights = (weights[through] * triangles[face[through], :, 2]).sum(1) / area[through]
        found.append((line[through], heights, np.sign(area[through])))
    line, height, way = (np.concatenate(values) for values in zip(*found))
    closed = np.bincount(line, way, len(points)) == 0
    is_open = np.count_nonzero(~closed) > 0.1 * len(np.unique(line))
    return line[closed[line]], height[closed[line]], way[closed[line]], is_open


def widths(a, b, points):
    """How wide the space that two shapes share is around each of these points: first along x, then along y."""
    for order in ([1, 2, 0], [2, 0, 1]):
        at, low, high = points[:, order], np.full(len(points), -np.inf), np.full(len(points), np.inf)
        for triangles in (a, b):
            line, z, *_ = crossings(triangles[:, :, order], at[:, :2])
            away = z - at[line, 2]
            np.maximum.at(low, line[away < 0], away[away < 0])
            np.minimum.at(high, line[away > 0], away[away > 0])
        yield high - low


def filled(triangles):
    """How much of the box around a shape you see filled when you look along x, y and z: 1 for a block, 0 for the open
    end of a duct drawn without its ends, and little for a sheet seen from its edge."""
    a, b, c = np.moveaxis(triangles, 1, 0)
    x, y, z = np.ptp(triangles, axis=(0, 1))
    return np.minimum(abs(np.cross(b - a, c - a)).sum(0) / 4 / np.maximum((y * z, z * x, x * y), 1e-9), 1)


def shared(a, b, tolerance=0.01):
    """The space that two shapes share, if they do more than touch: cubic metres, how deep they go into each other, and
    a point in it. The volume is None if an open surface hides the answer.

    The space must be thicker than the tolerance, or nearly as thick as the thinner of the two: a pipe of 6 mm goes
    through a wall, but can never be 10 mm deep in it."""
    touch, thin = (min(tolerance, *(0.9 * t for t in sizes))
                   for sizes in ((a.size.min(), b.size.min()), (a.thickness, b.thickness)))
    views = []
    for angle in {round(a.angle, 4), round(b.angle, 4)}:
        (low_a, high_a), (low_b, high_b) = a.box(angle), b.box(angle)
        low, high = np.maximum(low_a, low_b), np.minimum(high_a, high_b)
        if (high - low).min() < touch:
            return 0.0, None, None
        views.append((np.prod(high - low), angle, low, high - low))
    _, angle, low, sides = min(views, key=lambda view: view[0])  # where the box that both have in common is smallest
    a, b = a.turned(angle), b.turned(angle)
    # Lines through this box, along the axis on which they hit most: upright ones would pass by the thin legs of a frame
    # that stands in a large slab, and also run through a duct without ends.
    order = np.roll(range(3), 2 - np.argmax(np.maximum(sides, 1e-4) * np.minimum(filled(a), filled(b))))
    a, b, low, sides = a[:, :, order], b[:, :, order], low[order], sides[order]
    points = low[:2] + sides[:2] * LINES
    (line_a, z_a, way_a, open_a), (line_b, z_b, way_b, open_b) = (crossings(shape, points) for shape in (a, b))
    line, z = np.append(line_a, line_b), np.append(z_a, z_b)
    by_line = np.lexsort((z, line))
    in_a, in_b = (np.cumsum(way[by_line]) != 0 for way in (np.append(way_a, 0 * way_b), np.append(0 * way_a, way_b)))
    lengths = np.diff(z[by_line], append=0) * (in_a & in_b)
    where, foot, lengths = (values[lengths > 1e-6] for values in (points[line[by_line]], z[by_line], lengths))
    hits, nothing = len(np.unique(where[:, 0])), (None if open_a or open_b else 0.0, None, None)
    if hits < 2 or lengths.max() <= thin:
        return nothing
    # From the first to the last of n lines in a strip it is only (n - 1) / (n + 1) of its width.
    more = (hits + 1) / (hits - 1)
    spans = np.append(np.ptp(where, 0) * more, (foot + lengths).max() - foot.min())
    if spans.min() <= touch:
        return nothing
    middles = np.c_[where, foot + lengths / 2]
    some = slice(None, None, len(middles) // 200 + 1)
    if np.min([lengths[some], *widths(a, b, middles[some])], axis=0).max() <= thin:
        return nothing  # only slivers, such as those around a duct that is 1 mm larger than its opening
    ends = np.r_[np.c_[where, foot], np.c_[where, foot + lengths]]
    slope = np.linalg.eigh(np.cov(ends.T))[1]  # what lies in a pitched roof is as deep as it is across the roof
    depth = min(spans.min(), np.ptp(ends @ slope, 0).min() * more)
    point = middles[((middles - middles.mean(0)) ** 2).sum(1).argmin()]
    return float(lengths.sum() * np.prod(sides[:2]) / len(points)), depth, turn(angle) @ point[np.argsort(order)]


def load(path):
    """The model. IfcOpenShell also opens a file that was cut off or damaged, and leaves out what it cannot read."""
    if path.lower().endswith(".ifc"):
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - 100_000))
            if b"END-ISO-10303-21" not in f.read():
                raise SystemExit(f"{path} was cut off: it does not end with END-ISO-10303-21. Get a complete copy.")
    ifcopenshell.get_log()  # reading the log empties it
    model = ifcopenshell.open(path)
    lost = [line for line in ifcopenshell.get_log().splitlines()
            if "not found" in line or "Overwriting" in line or "Token '" in line]
    if lost:
        raise SystemExit(f"{path} has lines that IfcOpenShell cannot read, so elements may be missing: {lost[0][:200]}")
    return model


def fit(filling, fillings, hole, wall, axes):
    """What is wrong with a door or window in its opening, and whether the opening goes through its wall or roof.
    `fillings` are all that share the opening, such as a door and the window beside it."""
    # Look along the sides of the opening, as walls stand at any angle and roofs slope.
    axes = min(turn(wall.angle), axes, key=lambda axes: np.prod(np.ptp(hole.triangles.reshape(-1, 3) @ axes, axis=0)))
    filling, hole, wall, *fillings = (Mesh(s.element, s.triangles @ axes) for s in (filling, hole, wall, *fillings))
    middle = hole.low + (hole.high - hole.low) * (0.51, 0.52, 0.53)  # not quite, as triangles may meet in the middle
    faces = wall.triangles
    thick = [*(width[0] for width in widths(faces, faces, middle[None])), np.inf]  # just here, as walls can be round
    k = np.argmin(np.minimum(thick, wall.high - wall.low))  # the direction through the wall
    _, places, *_ = crossings(faces[:, :, [k - 2, k - 1, k]], middle[None, [k - 2, k - 1]])
    goes_through = not any((places > end).sum() % 2 for end in (hole.low[k] - 0.01, hole.high[k] + 0.01))

    along, name = np.arange(3) != k, wall.element.Name
    past = lambda s: np.maximum(s.low - filling.low, filling.high - s.high)  # how far it reaches past something
    first, last = np.min([s.low for s in fillings], 0), np.max([s.high for s in fillings], 0)
    free = np.maximum(first - hole.low, hole.high - last)[along].max()
    detail = (
        f"stands beside {name}" if past(wall)[k] > (filling.high - filling.low)[k] / 2 + 0.05
        else "does not fit into its opening" if past(hole)[along].max() > 0.15
        else f"reaches past the end or the top of {name}" if past(wall)[along].max() > 0.1
        else f"leaves {free:.2f} m of its opening free" if free > 0.25 else None)
    return detail, goes_through


def check(path):
    model = load(path)
    metres = unit_util.calculate_unit_scale(model)
    elements = [e for e in model.by_type("IfcElement") if not e.is_a("IfcFeatureElement")]
    openings, rooms = list(model.by_type("IfcOpeningElement")), list(model.by_type("IfcSpace"))
    shapes = world_shapes(model, [*elements, *openings, *rooms])
    whole = world_shapes(model, [e for e in elements if getattr(e, "HasOpenings", ())], openings=False)
    problems, one_of = collections.defaultdict(list), lambda e, classes: any(e.is_a(c) for c in classes)
    drawn = lambda group, *classes: [e for e in group if e.id() in shapes and (not classes or one_of(e, classes))]
    place = lambda e: placement_util.get_local_placement(e.ObjectPlacement) if e and e.ObjectPlacement else np.eye(4)

    def report(kind, e, detail):
        problems[kind].append({"GlobalId": e.GlobalId, "class": e.is_a(), "name": e.Name, "detail": detail})

    centre = np.median([s.low for s in shapes.values()] or [[0, 0, 0]], 0)
    for e in [*elements, *rooms]:
        if e.id() not in shapes:
            if e.id() in whole:
                report("no shape", e, "its openings leave nothing of it")
            elif not element_util.get_parts(e):  # an assembly may leave its shape to its parts
                report("no shape", e, "the engine cannot build it" if e.Representation else "has no representation")
            continue
        size = shapes[e.id()].size
        text = f"its size is {[float(f'{side:.4g}') for side in size]} m"
        thin, tall = next((limits for cls, limits in SIZES.items() if e.is_a(cls)), ((0.0005, 1000), None))
        height = size.max() if one_of(e, ("IfcDoor", "IfcWindow")) else size[2]  # a skylight or a hatch lies flat
        good = thin[0] <= size.min() <= thin[1] and 0.005 <= size.max() <= 1000
        if not good or tall and not tall[0] <= height <= tall[1]:
            report("wrong size", e, text)
        away = abs(shapes[e.id()].low - centre).max()
        if away > 1000:
            report("wrong size", e, f"it stands {away / 1000:.1f} km from the rest: was it placed in millimetres?")
        if one_of(e, ("IfcDoor", "IfcWindow")):
            stated = [value and round(value * metres, 3) for value in (e.OverallWidth, e.OverallHeight)]
            own = Mesh(e, shapes[e.id()].triangles @ place(e)[:3, :3])  # along its own axes, as roof windows are tilted
            sides = np.sort(min(size, own.high - own.low, key=np.prod))[1:]
            if None in stated or (abs(np.sort(stated) - sides) > 0.3).any():  # a frame may be a bit larger
                report("wrong size", e, f"OverallWidth and OverallHeight say {stated} m, but {text}")
        if shapes[e.id()].volume < 1e-9 and size.min() > 1e-6:
            report("no shape", e, "the shape has no volume: an open or inside-out surface")

    for e in [*elements, *rooms]:
        inside = getattr(e, "ContainedInStructure", ()) or element_util.get_aggregate(e)
        if not (e.is_a("IfcSpace") or getattr(e, "FillsVoids", ())):  # a door would get the storey of its wall here
            inside = element_util.get_container(e)
        if not inside:
            report("no container", e, "not on any storey, directly or through its parent")

    storeys = sorted(model.by_type("IfcBuildingStorey"), key=lambda s: placement_util.get_storey_elevation(s))
    heights = {s.id(): place(s)[2, 3] * metres for s in storeys}
    for s in storeys:
        z = heights[s.id()] - place(element_util.get_aggregate(s))[2, 3] * metres  # above the zero of the building
        if s.Elevation is None:
            report("storey mismatch", s, f"its Elevation is missing, its placement says {z:.3f} m")
        elif abs(s.Elevation * metres - z) > 0.001:
            report("storey mismatch", s, f"Elevation says {s.Elevation * metres:.3f} m, its placement {z:.3f} m")
    for e in drawn([*elements, *rooms]):
        storey = element_util.get_container(e, ifc_class="IfcBuildingStorey") or element_util.get_aggregate(e)
        if storey is None or storey.id() not in heights:
            continue
        z, bottom, top = heights[storey.id()], shapes[e.id()].low[2], shapes[e.id()].high[2]
        above = min((h for h in heights.values() if h > z + 1.5), default=z + 30)  # not the other half of a split level
        strict = one_of(e, (*STANDING, "IfcDoor", "IfcWindow", "IfcSpace"))  # others may reach into the next storey
        deep = 5 if z == min(heights.values()) else 0 if strict else 1.5  # how far below its storey it may end
        if bottom > above + (-0.1 if strict else 0.5) or bottom < z - 0.01 and top < z - deep + 0.01:
            report("wrong height", e, f"from {bottom:.2f} to {top:.2f} m, but {storey.Name} is at {z:.2f} m")

    for e in drawn(elements):
        usage = element_util.get_material(e)
        if usage and usage.is_a("IfcMaterialLayerSetUsage") and usage.LayerSetDirection in ("AXIS2", "AXIS3"):
            matrix, axis = place(e), 1 if usage.LayerSetDirection == "AXIS2" else 2  # local y in walls, z in slabs
            a, b, c = np.moveaxis(shapes[e.id()].triangles, 1, 0)
            faces = np.cross(b - a, c - a) @ matrix[:3, :2]  # how much of each looks along local x and y
            upright = np.linalg.norm(faces, axis=1)
            if axis == 1 and upright[abs(faces).max(1) > 0.999 * upright].sum() < 0.5 * upright.sum():
                continue  # a round wall
            body = (shapes[e.id()].triangles.reshape(-1, 3) - matrix[:3, 3] * metres) @ matrix[:3, axis]
            thick = sum(layer.LayerThickness for layer in usage.ForLayerSet.MaterialLayers) * metres
            start = usage.OffsetFromReferenceLine * metres - (thick if usage.DirectionSense == "NEGATIVE" else 0)
            if abs(np.ptp(body) - thick) > 0.002:
                report("wrong layers", e, f"the layers add up to {thick:.3f} m, the body to {np.ptp(body):.3f} m")
            elif abs(start - body.min()) > 0.002:
                report("wrong layers", e, f"the layers lie {start - body.min():.3f} m beside the body")

    blind = set()  # openings with a door or window that end inside the wall
    for e in drawn(elements, "IfcDoor", "IfcWindow"):
        if not getattr(e, "FillsVoids", ()):
            if element_util.get_aggregate(e) is None:
                report("not in a wall", e, "fills no opening")
            continue
        hole = e.FillsVoids[0].RelatingOpeningElement
        host = hole.VoidsElements[0].RelatingBuildingElement if hole.VoidsElements else None
        if host and hole.id() in shapes and host.id() in whole:
            every = [shapes[f.id()] for f in drawn(r.RelatedBuildingElement for r in hole.HasFillings)]
            detail, goes_through = fit(shapes[e.id()], every, shapes[hole.id()], whole[host.id()], place(hole)[:3, :3])
            if detail:
                report("not in a wall", e, detail)
            if not goes_through:
                blind.add(hole.id())

    for e in (e for e in elements if e.id() in whole):
        for hole in (relation.RelatedOpeningElement for relation in e.HasOpenings):
            if hole.id() not in shapes:
                report("no shape", hole, f"the opening in {e.Name} has no shape")
                continue
            cut, *_ = shared(whole[e.id()], shapes[hole.id()], 0.001)
            if cut == 0:
                report("wrong opening", hole, f"cuts nothing out of {e.Name}")
            elif cut and cut > 0.99 * whole[e.id()].volume:  # the default engine then shows the wall uncut
                report("wrong opening", hole, f"is larger than {e.Name} and leaves nothing of it")
            elif hole.id() in blind:
                report("wrong opening", hole, f"does not go through {e.Name}")

    kinds, twice = collections.defaultdict(list), set()
    for e in drawn([*elements, *openings]):
        host = [v.RelatingBuildingElement.id() for v in getattr(e, "VoidsElements", ())]
        kinds[(e.is_a(), *host)].append(shapes[e.id()])
    for kind in kinds.values():
        corners = np.hstack([*boxes(kind)])
        for i, s in enumerate(kind):
            for other in (kind[j] for j in np.nonzero(abs(corners[:i] - corners[i]).max(1) < 0.005)[0]):
                turned = abs(np.subtract(s.box(0.5), other.box(0.5))).max()  # tells apart the two halves of a square
                if turned < 0.005 and abs(s.volume - other.volume) < 1e-4 + 0.01 * s.volume:
                    twice.add(s.element.id())
                    first = other.element
                    report("twice", s.element, f"same place and shape as {first.Name} ({first.GlobalId})")
                    break

    solids, spaces, walls, fillings = ([shapes[e.id()] for e in group if e.id() not in twice] for group in (
        drawn(elements, *SOLID), drawn(rooms), drawn(elements, "IfcWall"), drawn(elements, "IfcDoor", "IfcWindow")))
    groups = (solids, solids), (spaces, spaces), (spaces, walls), (fillings, fillings)
    whole_of = lambda s: element_util.get_aggregate(s.element)  # a part lies inside its whole
    found = [(*shared(a, b), a.element, b.element) for group in groups for a, b in meetings(*group)
             if a.element != whole_of(b) and b.element != whole_of(a)]
    for volume, _, point, a, b in sorted((f for f in found if f[0]), key=lambda f: -f[0]):  # the largest first
        where = "around " + ", ".join(f"{value:.2f}" for value in point)
        report("overlap", a, f"shares {volume:.2g} m3 with {b.is_a()} {b.Name} ({b.GlobalId}) {where}")

    low, high = boxes([shapes[e.id()] for e in drawn(elements)])
    # What holds an element starts lower: the next wall can float as well, and the door in it does not hold it. Only a
    # landing may have the same underside as the stair beside it.
    lower = np.array([0.001 if e.is_a("IfcSlab") else -0.001 for e in drawn(elements)])
    for e in drawn(elements, *STANDING):  # a cupboard can hang on a wall, and a stair can start at the edge of a slab
        s, side = shapes[e.id()], 0.05 if one_of(e, ("IfcFurnishingElement", "IfcStairFlight")) else 0
        beside = ((low[:, :2] < s.high[:2] + side) & (high[:, :2] > s.low[:2] - side)).all(1)
        holds = beside & (low[:, 2] < s.low[2] + lower) & (s.low[2] <= high[:, 2] + 0.05)
        if not holds.any() and s.low[2] > low[:, 2].min() + 0.05:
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

    return {
        "file": path, "schema": model.schema_identifier, "elements": len(elements),
        "by_class": dict(collections.Counter(e.is_a() for e in elements).most_common()),
        "size_m": np.round(high.max(0) - low.min(0), 2).tolist() if len(low) else None,
        "storeys": {s.Name: round(heights[s.id()], 3) for s in storeys},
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
