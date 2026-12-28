"""Check a model you have just built or edited for the mistakes that viewers do not show.

    python check_model.py model.ifc [--limit 10]

Prints JSON and exits with 1 when something under "problems" needs attention. Read-only.
It is meant for your own work. Files from other programs often show "hollow opening" and
"not in a wall" without being wrong: many export walls with the holes already cut.

  wrong size       a door 24 cm wide, a wall 3 mm high: metres and project units were mixed up
  no container     the element is on no storey, so many programs hide it
  no shape         the element has no body, or the geometry engine cannot build it
  wrong height     the element is far from the storey it belongs to
  storey mismatch  the Elevation attribute differs from where the storey really is
  not in a wall    a door or window that fills no opening, or lies outside it
  hollow opening   an opening that cuts nothing out of its wall or slab
  overlap          two solids share space (more than 1 cm deep)
  twice            two elements of one class in the same place
  floating         nothing within 5 cm below a wall, column, stair or piece of furniture
  schema           what ifcopenshell.validate reports
"""

import argparse
import collections
import json
import multiprocessing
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
    "IfcWall": ((0.02, 3.0), (0.1, 60.0)), "IfcSlab": ((0.01, 5.0), None), "IfcColumn": ((0.03, 5.0), (0.3, 60.0)),
    "IfcBeam": ((0.02, 5.0), None), "IfcSpace": ((0.2, 300.0), (1.5, 60.0)), "IfcStairFlight": ((0.02, 10.0), (0.1, 30.0)),
}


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


def world_shapes(model, elements, openings=True):
    """GlobalId -> (lowest corner, highest corner, volume), in metres."""
    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    settings.set("disable-opening-subtractions", not openings)
    found = {}
    for shape in shapes(model, elements, settings):
        faces = np.array(shape.geometry.faces, dtype=int).reshape(-1, 3)
        if len(faces):
            v = np.array(shape.geometry.verts, dtype=float).reshape(-1, 3)
            t = v[faces] - v.mean(0)
            volume = abs(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6)
            found[shape.guid] = (v.min(0), v.max(0), float(volume))
    return found


def overlaps(model, elements, shapes, tolerance=0.01):
    """Pairs of solids that share space, with how deep."""
    try:
        tree = ifcopenshell.geom.tree(backend="opencascade.trianglebvh")  # 0.9 needs this one
    except TypeError:
        tree = ifcopenshell.geom.tree()
    iterator = ifcopenshell.geom.iterator(ifcopenshell.geom.settings(), model, multiprocessing.cpu_count(), include=elements)
    if not iterator.initialize():
        return {}
    while True:
        tree.add_element(iterator.get())
        if not iterator.next():
            break
    pairs = {}
    for clash in tree.clash_intersection_many(elements, elements, tolerance=tolerance, check_all=True):
        a, b = sorted((clash.a.get_argument(0), clash.b.get_argument(0)))  # either may come first
        if a == b:
            continue
        # Faces that only touch are sometimes reported as a deep clash; their boxes hardly overlap.
        shared = np.minimum(shapes[a][1], shapes[b][1]) - np.maximum(shapes[a][0], shapes[b][0])
        if shared.min() > tolerance:
            pairs[a, b] = max(pairs.get((a, b), 0.0), min(clash.distance, float(shared.min())))
    return pairs


def check(path):
    model = ifcopenshell.open(path)
    metres = unit_util.calculate_unit_scale(model)
    elements = [e for e in model.by_type("IfcElement") if not e.is_a("IfcFeatureElement")]
    openings, spaces = list(model.by_type("IfcOpeningElement")), list(model.by_type("IfcSpace"))
    shapes = world_shapes(model, [*elements, *openings, *spaces])
    problems, by_id = collections.defaultdict(list), {e.GlobalId: e for e in [*elements, *openings, *spaces]}

    def report(kind, element, detail):
        problems[kind].append({"GlobalId": element.GlobalId, "class": element.is_a(), "name": element.Name, "detail": detail})

    for e in [*elements, *spaces]:
        if e.GlobalId not in shapes:
            if not element_util.get_parts(e):  # an assembly may leave its shape to its parts
                report("no shape", e, "has a representation the engine cannot build" if e.Representation else "has no representation")
            continue
        low, high, volume = shapes[e.GlobalId]
        size = high - low
        for cls, (thin, tall) in SIZES.items():
            if e.is_a(cls):
                if not thin[0] <= size.min() <= max(thin[1], 0) and not (size.min() > thin[1] and cls == "IfcWall"):
                    report("wrong size", e, f"thinnest side {size.min():.3f} m, box {np.round(size, 3).tolist()}")
                elif tall and not tall[0] <= size[2] <= tall[1]:
                    report("wrong size", e, f"height {size[2]:.3f} m, box {np.round(size, 3).tolist()}")
                break
        else:
            if size.max() < 0.005 or size.max() > 1000:
                report("wrong size", e, f"box {np.round(size, 4).tolist()} m")
        if volume < 1e-9 and size.min() > 1e-6:
            report("no shape", e, "the shape has no volume: an open or inside-out surface")

    for e in elements:
        if element_util.get_container(e) is None:
            report("no container", e, "not on any storey, directly or through its parent")

    storeys = sorted(model.by_type("IfcBuildingStorey"), key=lambda s: placement_util.get_storey_elevation(s))
    heights = {}
    for s in storeys:
        z = placement_util.get_local_placement(s.ObjectPlacement)[2, 3] * metres if s.ObjectPlacement else 0.0
        heights[s.GlobalId] = z
        if s.Elevation is not None and abs(s.Elevation * metres - z) > 0.001:
            report("storey mismatch", s, f"Elevation says {s.Elevation * metres:.3f} m, its placement {z:.3f} m")
    levels = sorted(heights.values())
    for e in elements:
        storey = element_util.get_container(e, ifc_class="IfcBuildingStorey")
        if storey is None or e.GlobalId not in shapes or storey.GlobalId not in heights:
            continue
        z, above = heights[storey.GlobalId], [v for v in levels if v > heights[storey.GlobalId] + 0.01]
        bottom, top = shapes[e.GlobalId][0][2], shapes[e.GlobalId][1][2]
        if bottom > (above[0] if above else z + 30) + 0.5 or top < z - 5:
            report("wrong height", e, f"from {bottom:.2f} to {top:.2f} m, but {storey.Name} is at {z:.2f} m")

    for e in elements:
        if not (e.is_a("IfcDoor") or e.is_a("IfcWindow")) or e.GlobalId not in shapes:
            continue
        fills = getattr(e, "FillsVoids", ())
        if not fills:
            if element_util.get_aggregate(e) is None:
                report("not in a wall", e, "fills no opening")
            continue
        hole = fills[0].RelatingOpeningElement
        if hole.GlobalId in shapes:
            a, b = shapes[e.GlobalId], shapes[hole.GlobalId]
            middle = (a[0] + a[1]) / 2
            if (middle < b[0] - 0.05).any() or (middle > b[1] + 0.05).any():
                report("not in a wall", e, "lies outside the opening it fills")
    solid = world_shapes(model, [e for e in elements if getattr(e, "HasOpenings", ())], openings=False)
    for guid, (low, high, before) in solid.items():
        for relation in by_id[guid].HasOpenings:
            hole = relation.RelatedOpeningElement
            if hole.GlobalId not in shapes:
                report("no shape", hole, f"the opening in {by_id[guid].Name} has no shape")
                continue
            shared = np.minimum(high, shapes[hole.GlobalId][1]) - np.maximum(low, shapes[hole.GlobalId][0])
            if shared.min() < 0.001 or (guid in shapes and before - shapes[guid][2] < 1e-6):
                report("hollow opening", hole, f"cuts nothing out of {by_id[guid].Name}")

    seen = collections.defaultdict(list)
    for e in elements:
        if e.GlobalId in shapes:
            low, high, volume = shapes[e.GlobalId]
            seen[(e.is_a(), *np.round(low, 2), *np.round(high, 2), round(volume, 4))].append(e)
    for same in seen.values():
        for e in same[1:]:
            report("twice", e, f"same place and shape as {same[0].Name} ({same[0].GlobalId})")

    solids = [e for e in elements if e.GlobalId in shapes and any(
        e.is_a(c) for c in ("IfcWall", "IfcSlab", "IfcColumn", "IfcBeam", "IfcStairFlight", "IfcRoof", "IfcFooting",
                            "IfcFurnishingElement", "IfcDistributionElement"))]
    twice = {p["GlobalId"] for p in problems.get("twice", ())}
    for (a, b), depth in overlaps(model, solids, shapes).items():
        if a not in twice and b not in twice:
            report("overlap", by_id[a], f"{depth:.3f} m into {by_id[b].is_a()} {by_id[b].Name} ({b})")

    boxes = [(g, *shapes[g][:2]) for g in shapes if g in by_id and not by_id[g].is_a("IfcSpace") and not by_id[g].is_a("IfcOpeningElement")]
    for e in elements:
        if e.GlobalId in shapes and any(e.is_a(c) for c in ("IfcWall", "IfcColumn", "IfcStairFlight", "IfcFurnishingElement")):
            low, high, _ = shapes[e.GlobalId]
            held = any(g != e.GlobalId and (l[:2] < high[:2]).all() and (h[:2] > low[:2]).all()
                       and l[2] - 0.05 <= low[2] <= h[2] + 0.05 for g, l, h in boxes)
            if not held and low[2] > min(b[1][2] for b in boxes) + 0.05:
                report("floating", e, f"its lowest point is at {low[2]:.2f} m and nothing is below it")

    log = ifcopenshell.validate.json_logger()
    try:
        ifcopenshell.validate.validate(model, log, express_rules=True)
        rules = "attributes and all schema rules"
    except ImportError:  # the full rules need the pytest package
        log = ifcopenshell.validate.json_logger()
        ifcopenshell.validate.validate(model, log)
        rules = "attributes only; install pytest to check the schema's own rules as well"
    for s in log.statements:
        problems["schema"].append({"detail": " ".join(str(s.get("message")).split())[:200], "where": str(s.get("instance"))[:120]})

    extent = np.array([s[:2] for g, s in shapes.items()])
    return {
        "file": path, "schema": model.schema_identifier, "elements": len(elements),
        "by_class": dict(collections.Counter(e.is_a() for e in elements).most_common()),
        "size_m": np.round(extent[:, 1].max(0) - extent[:, 0].min(0), 2).tolist() if len(extent) else None,
        "storeys": {s.Name: round(heights[s.GlobalId], 3) for s in storeys},
        "without_type": sum(element_util.get_type(e) is None for e in elements),
        "without_material": sum(element_util.get_material(e) is None for e in elements),
        "schema_check": rules, "problems": dict(problems),
    }


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("model")
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    result = check(args.model)
    result["problems"] = {k: {"count": len(v), "sample": v[: args.limit]} for k, v in result["problems"].items()}
    print(json.dumps(result, indent=1, ensure_ascii=False))
    sys.exit(1 if result["problems"] else 0)
