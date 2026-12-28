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
import struct
import zlib

import numpy as np

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element as element_util
import ifcopenshell.util.placement as placement_util
import ifcopenshell.util.representation as representation_util
import ifcopenshell.util.unit as unit_util

FAST = {  # what the faster geometry engine draws right
    "IfcExtrudedAreaSolid", "IfcHalfSpaceSolid", "IfcPolygonalBoundedHalfSpace", "IfcFacetedBrep",
    "IfcTriangulatedFaceSet", "IfcPolygonalFaceSet", "IfcFaceBasedSurfaceModel", "IfcShellBasedSurfaceModel",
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
    for name, rgb in COLOURS.items():
        try:
            if element.is_a(name):
                return rgb
        except RuntimeError:  # a class this schema does not have
            pass
    return (224, 160, 96)


def own_colours(geometry, fallback):
    """One colour per triangle from the styles in the file, where there are any."""
    table = [fallback]
    for material in geometry.materials:
        c = material.diffuse
        table.append([255 * v for v in (c.r(), c.g(), c.b())])
    return np.array(table, dtype=float)[np.array(geometry.material_ids, dtype=int) + 1]


def drawn_as(element):
    """What the body is made of, such as IfcExtrudedAreaSolid or IfcAdvancedBrep."""
    every = element.Representation.Representations
    body = [r for r in every if r.RepresentationIdentifier == "Body"] or every
    return {item.is_a() for r in body for item in representation_util.resolve_base_items(r)}


def has_opening(element):
    """Whether something is cut out of the element, or out of a whole that it is part of."""
    while element is not None:
        if getattr(element, "HasOpenings", ()):
            return True
        element = element_util.get_aggregate(element)
    return False


def shapes(model, elements, settings):
    """The shape of every element that has one. Keep each in a variable while you read it.

    The faster engine is also right on surface models that the default engine gets wrong. But it says nothing when it
    leaves out a solid that it cannot draw, or a whole element that has an opening. The default engine gets those.
    """
    groups = {"hybrid-cgal-simple-opencascade": [], "opencascade": []}
    for element in elements:
        if getattr(element, "Representation", None):
            default = drawn_as(element) - FAST or has_opening(element)
            groups["opencascade" if default else "hybrid-cgal-simple-opencascade"].append(element)
    for engine, group in groups.items():
        if group:
            iterator = ifcopenshell.geom.iterator(
                settings, model, multiprocessing.cpu_count(), include=group, geometry_library=engine
            )
            more = iterator.initialize()
            while more:
                yield iterator.get()
                more = iterator.next()


def triangles(model, elements, marked, colours_from="class"):
    """World-space triangles in metres, one colour and one element number per triangle."""
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    corners, colours, owners, drawn = [], [], [], set()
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
            drawn.add(shape.guid)
    if not corners:
        raise SystemExit("Nothing to draw: no element in this selection has geometry.")
    return np.concatenate(corners), np.concatenate(colours).astype(float), np.concatenate(owners), drawn


def camera(view):
    azimuth, elevation = VIEWS.get(view) or tuple(float(x) for x in view.split(","))
    a, e = math.radians(azimuth), math.radians(elevation)
    towards = np.array([math.cos(a) * math.cos(e), math.sin(a) * math.cos(e), math.sin(e)])
    right = np.array([-math.sin(a), math.cos(a), 0.0])
    return np.array([right, np.cross(towards, right), towards])  # rows: right, up, towards the camera


def rasterise(points, height_of, limit, width, height):
    """Z-buffer. Returns the triangle seen at each pixel, or -1, and how near it is."""
    depth, seen = np.full(width * height, -np.inf), np.full(width * height, -1)
    low = np.maximum(np.floor(points[:, :, :2].min(1)).astype(int), 0)
    high = np.minimum(np.ceil(points[:, :, :2].max(1)).astype(int), [width - 1, height - 1])
    edge1, edge2 = points[:, 1] - points[:, 0], points[:, 2] - points[:, 0]
    area = edge1[:, 0] * edge2[:, 1] - edge1[:, 1] * edge2[:, 0]
    usable = (np.abs(area) > 1e-9) & (high >= low).all(1)
    span = np.where(usable, (high - low).max(1) + 1, 0)
    order = np.argsort(span, kind="stable")
    order = order[span[order] > 0]
    start = 0
    while start < len(order):  # triangles of similar size together, so little work is wasted
        side = int(span[order[start]] * 1.5) + 1
        stop = min(np.searchsorted(span[order], side), start + max(1, 2_000_000 // (side * side)))
        t = order[start : max(stop, start + 1)]
        start = max(stop, start + 1)
        w, h = (high[t] - low[t]).max(0) + 1
        gx, gy = np.meshgrid(np.arange(w), np.arange(h))
        x, y = low[t, 0][:, None] + gx.ravel(), low[t, 1][:, None] + gy.ravel()
        dx, dy = x + 0.5 - points[t, 0, 0][:, None], y + 0.5 - points[t, 0, 1][:, None]
        u = (dx * edge2[t, 1][:, None] - dy * edge2[t, 0][:, None]) / area[t][:, None]
        v = (dy * edge1[t, 0][:, None] - dx * edge1[t, 1][:, None]) / area[t][:, None]
        inside = (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6) & (x < width) & (y < height)
        if limit is not None:
            z = height_of[t, 0][:, None] + u * (height_of[t, 1] - height_of[t, 0])[:, None]
            inside &= z + v * (height_of[t, 2] - height_of[t, 0])[:, None] <= limit
        near = points[t, 0, 2][:, None] + u * edge1[t, 2][:, None] + v * edge2[t, 2][:, None]
        pixel, near = (y * width + x)[inside], near[inside]
        which = np.broadcast_to(t[:, None], inside.shape)[inside]
        closer = near > depth[pixel]
        pixel, near, which = pixel[closer], near[closer], which[closer]
        nearest_last = np.lexsort((near, pixel))
        pixel, near, which = pixel[nearest_last], near[nearest_last], which[nearest_last]
        winner = np.flatnonzero(np.diff(pixel, append=-1))
        depth[pixel[winner]], seen[pixel[winner]] = near[winner], which[winner]
    return seen.reshape(height, width), depth.reshape(height, width)


def write_png(path, image):
    height, width, _ = image.shape
    rows = np.concatenate([np.zeros((height, 1), np.uint8), image.reshape(height, -1)], axis=1).tobytes()

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)))
        f.write(chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def draw(model, path, view="iso", storey=None, cut=None, only=(), hide=(), marked=(), size=(1200, 900), colours_from="class"):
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

    def wanted(e):
        if not getattr(e, "Representation", None):
            return False
        if only:
            return any(e.is_a(c) for c in only)
        return not any(e.is_a(c) for c in (*SKIP, *hide))

    elements = [e for e in elements if wanted(e)]
    corners, colours, owners, drawn = triangles(model, elements, set(marked), colours_from)
    basis = camera(view)
    if cut is not None:
        below = corners[:, :, 2].min(1) <= base + cut
        corners, colours, owners = corners[below], colours[below], owners[below]
        if not len(corners):
            raise SystemExit("Nothing lies below that cut.")

    seen_from = corners @ basis.T
    width, height = size[0] * 2, size[1] * 2  # twice the size, averaged down for smooth edges
    low, high = seen_from.reshape(-1, 3).min(0), seen_from.reshape(-1, 3).max(0)
    scale = 0.92 * min(width / max(high[0] - low[0], 1e-6), height / max(high[1] - low[1], 1e-6))
    middle = (low + high) / 2
    points = np.empty_like(seen_from)
    points[:, :, 0] = (seen_from[:, :, 0] - middle[0]) * scale + width / 2
    points[:, :, 1] = height / 2 - (seen_from[:, :, 1] - middle[1]) * scale
    points[:, :, 2] = seen_from[:, :, 2]
    normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    normal /= np.maximum(np.linalg.norm(normal, axis=1), 1e-12)[:, None]
    inner = normal @ basis[2] < -1e-6  # seen from behind: we are looking into a solid that was cut open
    if cut is not None:
        points[inner, :, 2] += 0.002  # win against a surface touching it from outside
    seen, depth = rasterise(points, corners[:, :, 2], None if cut is None else base + cut, width, height)

    light = np.array([0.35, 0.45, 0.82]) @ basis
    shade = 0.62 + 0.38 * np.abs(normal @ (light / np.linalg.norm(light)))
    image = np.full((height, width, 3), 255.0)
    hit = seen >= 0
    painted = colours * shade[:, None]
    if cut is not None:
        painted[inner] = colours[inner] * 0.3  # cut solids are filled dark, as in a drawn plan
    image[hit] = painted[seen[hit]]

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

    extent = corners.reshape(-1, 3)
    missing = [e.GlobalId for e in elements if e.GlobalId not in drawn]
    return {
        "picture": path,
        "view": view,
        "drawn": len(drawn),
        "no_shape": len(missing),
        "no_shape_sample": missing[:10],
        "size_m": [round(float(v), 2) for v in extent.max(0) - extent.min(0)],
        "lowest_point_m": round(float(extent[:, 2].min()), 2),
        "marked_drawn": len(set(marked) & drawn) if marked else None,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("model")
    parser.add_argument("picture")
    parser.add_argument("--view", default="iso")
    parser.add_argument("--storey")
    parser.add_argument("--cut", type=float)
    parser.add_argument("--only", default="")
    parser.add_argument("--hide", default="")
    parser.add_argument("--mark", default="")
    parser.add_argument("--colours", choices=("class", "model"), default="class")
    parser.add_argument("--size", default="1200x900")
    args = parser.parse_args()
    split = lambda text: tuple(x.strip() for x in text.split(",") if x.strip())
    result = draw(
        ifcopenshell.open(args.model), args.picture, args.view, args.storey, args.cut,
        split(args.only), split(args.hide), split(args.mark), tuple(int(x) for x in args.size.split("x")),
        args.colours,
    )
    print(json.dumps(result))
