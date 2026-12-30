"""Draw an IFC model to a PNG, so an agent can look at the geometry it is talking about.

    python snapshot.py model.ifc out.png [--view iso] [--storey "Ground Floor"] [--cut 1.2]
                       [--only IfcWall,IfcSlab] [--hide IfcRoof] [--mark GUID,GUID]
                       [--colours class|model] [--size 1200x900]

Needs only IfcOpenShell and the numpy that comes with it. Read-only.

--view    iso, iso-back, top, south, north, east, west, or azimuth,elevation in degrees
--storey  only what stands on this storey (and its parts)
--cut     remove everything higher than this many metres above the storey (or above zero):
          with --view top it gives a floor plan
--mark    draw these elements in red and everything else in pale grey
--colours class (default) gives every class its own colour; model uses the colours in the file

Prints what was drawn as JSON. An element listed under "no_shape" is in the file
but has no geometry the engine can draw, so it is missing from the picture.
"""

import argparse
import json
import math
import multiprocessing
import os
import struct
import zlib

import numpy as np

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element as element_util
import ifcopenshell.util.placement as placement_util
import ifcopenshell.util.representation as representation_util
import ifcopenshell.util.unit as unit_util

AT_ONCE = 3_000_000  # pixels to fill in one go, so that memory stays small
FAST = {  # what the faster geometry engine draws right
    "IfcExtrudedAreaSolid", "IfcFacetedBrep", "IfcTriangulatedFaceSet", "IfcPolygonalFaceSet",
    "IfcFaceBasedSurfaceModel", "IfcShellBasedSurfaceModel",
}
VIEWS = {
    "iso": (225, 30), "iso-back": (45, 30), "top": (270, 90),
    "south": (270, 0), "north": (90, 0), "east": (0, 0), "west": (180, 0),
}  # where the camera stands: azimuth anticlockwise from +x, elevation above the ground
COLOURS = {
    "IfcWall": (217, 201, 170), "IfcSlab": (178, 178, 178), "IfcRoof": (168, 84, 62), "IfcDoor": (139, 94, 52),
    "IfcWindow": (120, 185, 215), "IfcColumn": (128, 128, 128), "IfcBeam": (150, 110, 70),
    "IfcStair": (190, 170, 140), "IfcRailing": (90, 90, 90), "IfcCurtainWall": (120, 185, 215),
    "IfcPlate": (150, 200, 220), "IfcMember": (110, 110, 110), "IfcFurnishingElement": (196, 140, 90),
    "IfcDistributionElement": (88, 140, 200), "IfcSite": (150, 175, 120), "IfcGeographicElement": (110, 160, 90),
    "IfcSpace": (200, 215, 235),
}
RED, PALE = (214, 40, 40), (222, 222, 222)
SKIP = ("IfcOpeningElement", "IfcSpace", "IfcVirtualElement", "IfcGrid", "IfcAnnotation")


def colour(element, marked):
    if marked:
        return RED if element.GlobalId in marked else PALE
    return next((rgb for name, rgb in COLOURS.items() if element.is_a(name)), (224, 160, 96))


def own_colours(geometry, fallback):
    """One colour per triangle from the styles in the file, where there are any."""
    table = [fallback]
    for material in geometry.materials:
        c = material.diffuse
        table.append([255 * v for v in (c.r(), c.g(), c.b())])
    return np.array(table, dtype=float)[np.array(geometry.material_ids, dtype=int) + 1]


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


def with_parts(elements):
    """A stair, a curtain wall or a roof often has no shape of its own. Only its parts have one."""
    found = list(elements)
    for element in found:  # the list grows meanwhile: parts can have parts
        found += element_util.get_parts(element)
    return found


def triangles(model, elements, marked, colours_from="class"):
    """World-space triangles in metres, one colour and one element number per triangle, and the GlobalIds."""
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    corners, colours, owners, drawn = [], [], [], []
    for shape in shapes(model, elements, settings):
        geometry = shape.geometry
        faces = np.array(geometry.faces, dtype=int).reshape(-1, 3)
        if len(faces):
            vertices = np.array(geometry.verts, dtype=float).reshape(-1, 3)
            corners.append(vertices[faces])
            rgb = colour(model.by_id(shape.id), marked)
            if colours_from == "model" and not marked:
                colours.append(own_colours(geometry, rgb))
            else:
                colours.append(np.tile(rgb, (len(faces), 1)))
            owners.append(np.full(len(faces), len(owners)))
            drawn.append(shape.guid)
    if not corners:
        raise SystemExit("Nothing to draw: no element in this selection has geometry.")
    return np.concatenate(corners), np.concatenate(colours).astype(float), np.concatenate(owners), drawn


def camera(view):
    try:
        azimuth, elevation = VIEWS.get(view) or [float(x) for x in view.split(",")]
    except ValueError:
        names = ", ".join(VIEWS)
        raise SystemExit(f"No view is called {view!r}. Use {names}, or azimuth,elevation such as 200,20") from None
    a, e = math.radians(azimuth), math.radians(elevation)
    towards = np.array([math.cos(a) * math.cos(e), math.sin(a) * math.cos(e), math.sin(e)])
    right = np.array([-math.sin(a), math.cos(a), 0.0])
    return np.array([right, np.cross(towards, right), towards])  # rows: right, up, towards the camera


def fill(points, height_of, limit, width, height):
    """What each triangle covers, as far as it is not higher than the limit: pixels, how near, and which triangle.

    For every row of pixels that a triangle crosses it fills the stretch that lies inside. So long thin
    triangles, such as those of reinforcing bars, cost no more than the few pixels they cover."""
    edge1, edge2 = points[:, 1] - points[:, 0], points[:, 2] - points[:, 0]
    area = edge1[:, 0] * edge2[:, 1] - edge1[:, 1] * edge2[:, 0]
    top = np.maximum(np.floor(points[:, :, 1].min(1)).astype(int), 0)
    rows = np.minimum(np.ceil(points[:, :, 1].max(1)).astype(int), height - 1) - top + 1
    order = np.argsort(-points[:, :, 2].max(1).round(6), kind="stable")  # the nearest first: they hide most others
    needed = (np.abs(area) > 1e-9) & (rows > 0) & (limit is None or height_of.min(1) <= limit)
    order = order[needed[order]]
    portion = np.cumsum(np.abs(area[order]) / 2 + 4 * rows[order]) // AT_ONCE
    for t in np.split(order, np.flatnonzero(np.diff(portion)) + 1) if len(order) else ():
        row = np.repeat(np.arange(len(t)), rows[t])
        y = top[t][row] + np.arange(len(row)) - (np.cumsum(rows[t]) - rows[t])[row]

        def along(a, b, c):
            """A value with a, b and c at the corners: what it is in each row at x = 0, and how it grows with x."""
            b, c = b - a, c - a
            by_x = (b * edge2[t, 1] - c * edge1[t, 1]) / area[t]
            by_y = (c * edge1[t, 0] - b * edge2[t, 0]) / area[t]
            start = a + (0.5 - points[t, 0, 0]) * by_x + (0.5 - points[t, 0, 1]) * by_y
            return start[row] + y * by_y[row], by_x[row]

        first, last = np.zeros(len(row)), np.full(len(row), width - 1.0)
        inside = [along(*corner) for corner in 1e-6 + np.eye(3)]  # the share of each corner is not negative
        if limit is not None:
            inside.append(along(*(limit - height_of[t]).T))
        for value, growth in inside:
            with np.errstate(divide="ignore", invalid="ignore"):
                zero = -value / growth
            first = np.where(growth > 0, np.maximum(first, zero), first)
            last = np.where(growth < 0, np.minimum(last, zero), last)
            last[(growth == 0) & (value < 0)] = -1
        first = np.minimum(np.ceil(first), width)
        count = np.maximum(np.floor(last) - first + 1, 0).astype(int)
        near, growth = along(*points[t, :, 2].T)
        stretch = np.repeat(np.arange(len(row)), count)
        step = np.arange(len(stretch)) - (np.cumsum(count) - count)[stretch]
        near = np.round((near + first * growth)[stretch] + step * growth[stretch], 6)
        yield (y * width + first.astype(int))[stretch] + step, near, t[row[stretch]]


def rasterise(points, height_of, limit, width, height):
    """Z-buffer. Returns the triangle seen at each pixel, or -1, and how near it is."""
    depth, seen = np.full(width * height, -np.inf), np.full(width * height, -1)
    for pixel, near, triangle in fill(points, height_of, limit, width, height):
        closer = np.flatnonzero(near > depth[pixel])[::-1]  # of two surfaces in the same place the first one stays
        closer = closer[np.argsort(near[closer], kind="stable")]  # the nearest last, because the last one is kept
        depth[pixel[closer]], seen[pixel[closer]] = near[closer], triangle[closer]
    return seen.reshape(height, width), depth.reshape(height, width)


def cut_through(points, height_of, limit, owners, width, height):
    """For each element that the cut goes through: one of its triangles, a part of the picture, and the pixels in it
    where the cut lies inside the solid. There, a line to the camera leaves the solid once more than it enters it.
    The whole line must do both equally often. Otherwise the surface is not closed and has no inside."""
    edge1, edge2 = points[:, 1] - points[:, 0], points[:, 2] - points[:, 0]
    side = np.sign(edge1[:, 0] * edge2[:, 1] - edge1[:, 1] * edge2[:, 0])
    limit += 1e-6  # a solid that ends at the cut is not cut
    for owner in np.intersect1d(owners[height_of.min(1) < limit], owners[height_of.max(1) > limit]):
        own = slice(*np.searchsorted(owners, (owner, owner + 1)))
        flat = points[own][:, :, :2].reshape(-1, 2)
        left, top = np.clip(flat.min(0), 0, (width, height)).astype(int)
        right, bottom = np.clip(flat.max(0) + 1, 0, (width, height)).astype(int)
        shape = max(bottom - top, 0), max(right - left, 0)
        moved = points[own] - (left + 0.0123, top + 0.0321, 0)  # no edge exactly on a pixel, which would count twice
        whole, above = np.zeros((2, shape[0] * shape[1]))
        for times, heights, highest in ((whole, None, None), (above, -height_of[own], -limit)):
            for pixel, _, triangle in fill(moved, heights, highest, *shape[::-1]):
                times += np.bincount(pixel, side[own][triangle], len(times))
        yield own.start, np.s_[top:bottom, left:right], ((whole == 0) & (above != 0)).reshape(shape)


def write_png(path, image):
    height, width, _ = image.shape
    rows = np.concatenate([np.zeros((height, 1), np.uint8), image.reshape(height, -1)], axis=1).tobytes()

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)))
        f.write(chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def draw(
    model, path, view="iso", storey=None, cut=None, only=(), hide=(), marked=(), size=(1200, 900), colours_from="class"
):
    elements, base = [], 0.0
    if storey:
        named = [s for s in model.by_type("IfcBuildingStorey") if storey in (s.Name, s.GlobalId)]
        if len(named) != 1:
            names = [s.Name for s in model.by_type("IfcBuildingStorey")]
            raise SystemExit(f"{len(named)} storeys are called {storey!r}. This model has: {names}")
        elements = list(element_util.get_decomposition(named[0]))
        scale = unit_util.calculate_unit_scale(model)
        base = placement_util.get_local_placement(named[0].ObjectPlacement)[2, 3] * scale
    else:
        elements = [*model.by_type("IfcElement"), *(model.by_type("IfcSpatialStructureElement") if only else ())]

    def chosen(classes):
        return set(with_parts(e for e in elements if any(e.is_a(c) for c in classes)))

    try:
        for name in (*only, *hide):
            ifcopenshell.ifcopenshell_wrapper.schema_by_name(model.schema_identifier).declaration_by_name(name)
        marked = {e.GlobalId for e in with_parts(model.by_guid(guid) for guid in marked)}
    except RuntimeError as error:  # no such class, or no such GlobalId
        raise SystemExit(error) from None
    keep = chosen(only) if only else set(elements) - chosen((*SKIP, *hide))
    elements = [e for e in elements if e in keep and getattr(e, "Representation", None)]
    basis = camera(view)
    corners, colours, owners, drawn = triangles(model, elements, marked, colours_from)
    heights, limit = corners[:, :, 2], None if cut is None else base + cut
    below = np.full(len(corners), True) if cut is None else heights.min(1) <= limit
    if not below.any():
        raise SystemExit("Nothing lies below that cut.")

    seen_from = corners @ basis.T
    width, height = size[0] * 2, size[1] * 2  # twice the size, averaged down for smooth edges
    low, high = seen_from[below].reshape(-1, 3).min(0), seen_from[below].reshape(-1, 3).max(0)
    scale = 0.92 * min(width / max(high[0] - low[0], 1e-6), height / max(high[1] - low[1], 1e-6))
    middle = (low + high) / 2
    points = np.empty_like(seen_from)
    points[:, :, 0] = (seen_from[:, :, 0] - middle[0]) * scale + width / 2
    points[:, :, 1] = height / 2 - (seen_from[:, :, 1] - middle[1]) * scale
    points[:, :, 2] = seen_from[:, :, 2]
    normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    normal /= np.maximum(np.linalg.norm(normal, axis=1), 1e-12)[:, None]
    seen, depth = rasterise(points, heights, limit, width, height)
    dark = np.zeros_like(seen, dtype=bool)
    if cut is not None and basis[2, 2] > 0:  # inside a solid nothing else is seen, such as the floor it stands in
        for triangle, part, opened in cut_through(points, heights, limit, owners, width, height):
            seen[part][opened], depth[part][opened], dark[part][opened] = triangle, limit, True

    light = np.array([0.35, 0.45, 0.82]) @ basis
    shade = 0.62 + 0.38 * np.abs(normal @ (light / np.linalg.norm(light)))
    image = np.full((height, width, 3), 255.0)
    hit = seen >= 0
    image[hit] = (colours * shade[:, None])[seen[hit]]
    image[dark] = colours[seen[dark]] * 0.3  # as in a drawn plan

    # Outlines where the element or the direction of the surface changes, and where it steps.
    key = np.where(hit, owners[seen], -1)
    faces = np.where(hit[:, :, None], normal[seen], 0)
    depth = np.where(hit, depth, 0)
    line = np.zeros_like(hit)
    line[:, 1:] |= (key[:, 1:] != key[:, :-1]) | (np.abs(faces[:, 1:] - faces[:, :-1]).max(2) > 0.3)
    line[1:] |= (key[1:] != key[:-1]) | (np.abs(faces[1:] - faces[:-1]).max(2) > 0.3)
    line[:, 2:] |= np.abs(depth[:, 2:] - 2 * depth[:, 1:-1] + depth[:, :-2]) > 0.03  # metres
    line[2:] |= np.abs(depth[2:] - 2 * depth[1:-1] + depth[:-2]) > 0.03
    image[line] *= 0.35
    image = image.reshape(size[1], 2, size[0], 2, 3).mean((1, 3))
    write_png(path, np.clip(image, 0, 255).astype(np.uint8))

    extent = corners[below].reshape(-1, 3)
    missing = sorted({e.GlobalId for e in elements} - set(drawn))
    visible = np.unique(owners[np.unique(seen[hit])])
    return {
        "picture": path,
        "view": view,
        "drawn": len(np.unique(owners[below])),
        "no_shape": len(missing),
        "no_shape_sample": missing[:10],
        "size_m": [round(float(v), 2) for v in extent.max(0) - extent.min(0)],
        "lowest_point_m": round(float(extent[:, 2].min()), 2),
        "marked_visible": len(marked & {drawn[n] for n in visible}) if marked else None,
    }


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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("model")
    parser.add_argument("picture", type=results)
    parser.add_argument("--view", default="iso")
    parser.add_argument("--storey")
    parser.add_argument("--cut", type=float)
    parser.add_argument("--only", default="")
    parser.add_argument("--hide", default="")
    parser.add_argument("--mark", default="")
    parser.add_argument("--colours", choices=("class", "model"), default="class")
    parser.add_argument("--size", default="1200x900")
    args = parser.parse_args()
    answer = os.fdopen(os.dup(1), "w", encoding="utf-8", errors="replace")
    os.dup2(2, 1)  # IfcOpenShell 0.9.0 prints notes about some shapes, which must not end up in the answer
    split = lambda text: tuple(x.strip() for x in text.split(",") if x.strip())
    result = draw(
        load(args.model), args.picture, args.view, args.storey, args.cut,
        split(args.only), split(args.hide), split(args.mark), tuple(int(x) for x in args.size.split("x")),
        args.colours,
    )
    print(json.dumps(result), file=answer, flush=True)
