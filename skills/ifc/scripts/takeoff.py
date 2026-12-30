"""Quantity takeoff that checks the stored numbers against the shapes.

    python takeoff.py model.ifc IfcWall [--by type|storey|material|name|Set.Property] [--out rows.csv] [--limit 20]

Prints a JSON summary; --out writes one row per element. Read-only. All values are in
metres, square metres, cubic metres and kilograms, whatever units the file uses.

For every element it reads the stored quantities and measures the volume of the shape,
after openings are cut. For walls, slabs, coverings, plates and roofs it also measures the
area, as seen along the thin direction, for rooms the floor area, for doors and windows
their opening, and for pipes, ducts, beams, columns and members the length. It flags what
cannot be right: a net value larger than the gross one, a stored area or volume that
disagrees with the shape, a zero.
Exporters do write such values, so read `flags` before quoting a total.
"""

import argparse
import collections
import csv
import json
import math
import multiprocessing
import os

import numpy as np
import shapely

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element as element_util
import ifcopenshell.util.placement as placement_util
import ifcopenshell.util.representation as representation_util
import ifcopenshell.util.shape as shape_util
import ifcopenshell.util.system as system_util
import ifcopenshell.util.unit as unit_util

FAST = {  # what the faster geometry engine draws right
    "IfcExtrudedAreaSolid", "IfcFacetedBrep", "IfcTriangulatedFaceSet", "IfcPolygonalFaceSet",
    "IfcFaceBasedSurfaceModel", "IfcShellBasedSurfaceModel",
}
SOLIDS = ("IfcSolidModel", "IfcBooleanResult", "IfcCsgPrimitive3D", "IfcTessellatedFaceSet", "IfcConnectedFaceSet")
KINDS = {
    "IfcQuantityLength": "LENGTHUNIT", "IfcQuantityArea": "AREAUNIT",
    "IfcQuantityVolume": "VOLUMEUNIT", "IfcQuantityWeight": "MASSUNIT",
}
UNITS = {"LENGTHUNIT": "m", "AREAUNIT": "m2", "VOLUMEUNIT": "m3", "MASSUNIT": "kg"}
ADDS_UP = ("Area", "Volume", "Length", "Perimeter", "Weight")  # widths, heights and depths do not
FLAT = ("IfcWall", "IfcSlab", "IfcCovering", "IfcPlate", "IfcRoof")
LONG = ("IfcFlowSegment", "IfcBeam", "IfcColumn", "IfcMember", "IfcPile")
FRONT = ("IfcDoor", "IfcWindow")
DISAGREE = 0.05  # a stored area or volume further than this from the shape is flagged
SAME = 0.02  # closer than this counts as equal when shapes are compared with themselves
PARALLEL = 0.985  # cosine of 10 degrees
# Least and most are the smallest and largest area another program can fairly store for the same shape, and with all
# its openings closed the area is `closed` times as large.
Shape = collections.namedtuple(
    "Shape", "volume surface area least most thickness closed how length", defaults=(None,) * 9)


def si_factor(unit):
    """How many metres, square metres, cubic metres or kilograms one unit is.

    calculate_unit_scale counts masses in grams and, before IfcOpenShell 0.9, is wrong for mm2 and mm3.
    """
    if unit is None:
        return 1.0
    if unit.is_a("IfcConversionBasedUnit"):
        factor = unit.ConversionFactor
        return factor.ValueComponent.wrappedValue * si_factor(factor.UnitComponent)
    prefix = getattr(unit, "Prefix", None)
    power = {"SQUARE_METRE": 2, "CUBIC_METRE": 3}.get(unit.Name, 1)
    factor = (unit_util.get_prefix_multiplier(prefix) if prefix else 1.0) ** power
    return factor / 1000 if unit.Name == "GRAM" else factor


def standard(set_name):
    return set_name.startswith("Qto_") or set_name == "BaseQuantities"


def stored(element, factors):
    """Quantities stored on the element: name -> (value in SI, unit, set name)."""
    found = {}
    for relation in getattr(element, "IsDefinedBy", ()):
        if not relation.is_a("IfcRelDefinesByProperties"):
            continue
        definition = relation.RelatingPropertyDefinition
        for each in definition if isinstance(definition, tuple) else (definition,):
            if not each.is_a("IfcElementQuantity"):
                continue
            set_name = each.Name or "a set without a name"
            for quantity in each.Quantities or ():  # nested, per-material quantities are not totals
                kind = KINDS.get(quantity.is_a())
                if kind and quantity[3] is not None and (standard(set_name) or quantity.Name not in found):
                    factor = si_factor(quantity.Unit) if quantity.Unit else factors[kind]
                    found[quantity.Name] = (quantity[3] * factor, UNITS[kind], set_name)
    return found


def declared_thickness(element, quantities, metres):
    """How thick the file says a flat element is, and where. The standard has it in Width; Depth is something else."""
    material = element_util.get_material(element, should_skip_usage=True)
    if material is not None and material.is_a("IfcMaterialLayerSet"):
        return sum(layer.LayerThickness for layer in material.MaterialLayers) * metres, "material layers"
    for name in ("Width", "Thickness"):
        if quantities.get(name, (0,))[0] > 0:
            return quantities[name][0], f"stored {name}"
    return 0.0, ""


def same(a, b):
    return abs(a - b) <= max(SAME * b, 0.002)


def without_copies(corners, items):
    """Which triangles to count. Revit writes the solid of some duct fittings three times, all in the same place.

    Bodies are the same if their extent, their middle and their surface are, also along three oblique directions:
    without those, two braces that cross would be taken for one."""
    along = corners @ np.array([[1, 0, 0, 1, -3, 2], [0, 1, 0, 2, 1, -3], [0, 0, 1, 3, 2, 1]])
    size = np.linalg.norm(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1)
    bodies, keep = np.unique(items), np.ones(len(items), dtype=bool)
    seen = np.full((len(bodies), 19), np.inf)
    for n, body in enumerate(bodies):
        own = items == body
        middle = size[own] @ along[own].mean(1) / max(size[own].sum(), 1e-12)
        place = np.r_[along[own].min((0, 1)), along[own].max((0, 1)), middle, size[own].sum() ** 0.5]
        if (abs(seen - place).max(1) < 1e-4).any():
            keep[own] = False
        else:
            seen[n] = place
    return keep


def outwards(faces, corners, normals, items):
    """Turn back every body of an element that is drawn inside out, or its volume would be subtracted from the rest.

    A body inside another one of the same item is a hollow space, so it is turned only together with that one."""
    part = np.arange(faces.max() + 1)
    while (part[faces] != part[faces[:, :1]]).any():  # what hangs together gets the same number
        np.minimum.at(part, faces, part[faces].min(1)[:, None])
        part = part[part]
    numbers, body_of = np.unique(part[faces[:, 0]], return_inverse=True)
    volumes = np.bincount(body_of, np.einsum("ij,ij->i", corners.mean(1), normals))
    if (volumes < 0).any():
        bodies = [np.flatnonzero(body_of == n) for n in range(len(numbers))]
        boxes = [(corners[b].min((0, 1)), corners[b].max((0, 1)), items[b[0]]) for b in bodies]
        turned = {}
        for n in sorted(range(len(bodies)), key=lambda n: -(boxes[n][1] - boxes[n][0]).sum()):  # the outer ones first
            low, high, item = boxes[n]
            around = [o for o in turned if boxes[o][2] == item
                      and (boxes[o][0] <= low).all() and (boxes[o][1] >= high).all()]
            turned[n] = turned[around[0]] if around else volumes[n] < 0
            if turned[n]:
                normals[bodies[n]] *= -1


def enclosed(faces, corners, items):
    """The area vector of every triangle, and the volume inside, or None for a surface that is not closed.

    Before 0.9, IfcOpenShell turns one end cap of each swept disk inwards. Reinforcing bars are swept disks, and the
    sum over their triangles then gives anything from a tenth to ten times the volume. Those caps are turned back."""
    normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]) / 2
    for repaired in (False, True):
        if repaired:  # neighbours that face the same way run along their common edge in opposite directions
            count = faces.max() + 1
            edges, times = np.unique(faces.ravel() * count + np.roll(faces, -1, axis=1).ravel(), return_counts=True)
            rim = edges[times > 1]
            normals[np.isin(faces, [rim // count, rim % count]).all(1)] *= -1
        outwards(faces, corners, normals, items)
        moment = corners.mean(1).T @ normals  # for a closed surface: the volume times the unit matrix
        volume = abs(np.trace(moment)) / 3
        if volume > 1e-9 and abs(abs(moment) - volume * np.eye(3)).max() <= SAME * volume:
            return normals, volume
    return normals, None


def main_face(element, corners, normals, volume, up, declared):
    """The area of a wall, slab or plate as seen along its thin direction: (area, least, most, thickness, closed).

    Openings do not count. With one solid per layer, the layers count once. The thickness is None if it varies.
    Returns None for shapes that are not flat: curved walls, folded roofs, pieces that face each other."""
    size = np.linalg.norm(normals, axis=1)
    corners, normals, size = (each[size > 1e-10] for each in (corners, normals, size))
    unit = normals / size[:, None]
    allowed, steep = size > 0, abs(unit @ up)
    if element.is_a("IfcWall"):
        allowed = steep < 0.7  # the largest face of a low, thick wall is its top
    elif element.is_a("IfcSlab") or element.is_a("IfcRoof"):
        allowed = steep > 0.1
    if not allowed.any():
        return None
    tries = unit[allowed][np.argsort(-size[allowed])[:50]]
    faces = (abs(tries @ unit.T) > PARALLEL) @ size
    if element.is_a("IfcWall"):  # a short piece of wall can be thicker than it is long
        fits = [same(depth, declared) for depth in np.ptp(corners.reshape(-1, 3) @ tries.T, axis=0)]
        faces = faces * fits if any(fits) else faces
    main = tries[faces.argmax()]
    parallel = abs(unit @ main) > PARALLEL
    direction = (normals * np.sign(unit @ main)[:, None])[parallel].sum(0)
    direction /= np.linalg.norm(direction)
    seen, thick = abs(normals @ direction), np.ptp(corners @ direction)
    front, everything = seen[parallel].sum() / 2, seen.sum() / 2
    if thick < 1e-4 or front < 0.5 * everything:
        return None
    across = np.linalg.svd(direction[None])[2][1:].T
    closed = shapely.MultiPoint(corners.reshape(-1, 3) @ across).convex_hull.area * thick / volume
    if front > (1 - SAME) * everything and abs(front * thick - volume) <= SAME * volume:
        return front, front, front, thick, closed  # one plain plate, like most elements
    outline = shapely.union_all(shapely.polygons(corners[seen > 0.01 * size] @ across), grid_size=1e-6).area
    if not outline:
        return None
    times = front / outline  # 1.5 if a second layer stands in front of half of the wall, which does not change its area
    layers = round(times)
    if abs(times - layers) > 0.06 * layers:  # they differ in size, so their average is not the area
        layers = 1
    area = outline if layers < 2 else min(everything / layers, outline)
    if layers > 1 and abs(front / layers * thick - volume) <= SAME * volume:
        return front / layers, volume / thick, outline, thick, closed
    return (area, volume / thick, outline, None, closed) if volume >= 0.5 * area * thick else None


def straight(element, corners, normals, volume, metres):
    """The length of a pipe, duct, beam and the like: the side that gives the volume when it is multiplied by the
    cross-section. None if there is no such side, because it is bent, or if it may be the width of a short piece.
    Pipes and ducts often have a connection at each end, which settles it. A profile with a name, such as
    IfcRectangleProfileDef, is mostly the cross-section, but some programs draw a beam lying on its side."""
    size = np.linalg.norm(normals, axis=1)
    axes = np.linalg.eigh(normals.T @ (normals / np.maximum(size, 1e-12)[:, None]))[1]
    sides, sections = np.ptp(corners.reshape(-1, 3) @ axes, axis=0), abs(normals @ axes).sum(0) / 2
    fits, (_, second, longest) = sides[abs(sides * sections - volume) <= 0.1 * volume], np.sort(sides)
    ports = [placement_util.get_local_placement(p.ObjectPlacement)[:3, 3] * metres
             for p in system_util.get_ports(element) if p.ObjectPlacement]
    if len(ports) == 2:
        for side in fits:
            if same(side, np.linalg.norm(ports[0] - ports[1])):
                return side
    solids = [item for r in body(element) for item in representation_util.resolve_base_items(r)]
    drawn = [s.Depth * metres for s in solids if s.is_a("IfcExtrudedAreaSolid")
             and s.SweptArea.is_a("IfcParameterizedProfileDef") and len(solids) == 1]
    clear = len(fits) == 1 or longest > (2 if all(same(depth, longest) for depth in drawn) else 8) * second
    return longest if longest in fits and clear else None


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


def incomplete(model, element, geometry):
    """Whether a solid is missing. On 0.9 the default engine can lose some of them while it cuts an opening."""
    lost = {i for r in body(element) for i in solid_ids(r.Items)} - set(geometry.item_ids)
    return any(model.by_id(i).is_a(kind) for i in lost for kind in SOLIDS)


def measure(model, elements, quantities, metres):
    """Entity id -> Shape in metres, with openings cut. A surface that is not closed or not complete has no volume."""
    found, fronts = {}, {}
    holes = {r.RelatingOpeningElement.id(): None for e in elements for r in getattr(e, "FillsVoids", ())}
    settings = ifcopenshell.geom.settings()
    settings.set("circle-segments", 64)  # with the default, round shapes come out up to 4 % too small
    settings.set("mesher-angular-deflection", 0.35)  # and reinforcing bars 1 %; finer than this gets slow
    for shape in shapes(model, [*elements, *map(model.by_id, holes)], settings):
        geometry, element, matrix = shape.geometry, model.by_id(shape.id), shape_util.get_shape_matrix(shape)
        faces = np.array(geometry.faces, dtype=int).reshape(-1, 3)
        if len(faces):
            vertices = np.array(geometry.verts, dtype=float).reshape(-1, 3)
            corners, items = vertices[faces] - vertices.mean(0), np.array(geometry.item_ids)
            once = without_copies(corners, items)
            corners = corners[once]
            normals, volume = enclosed(faces[once], corners, items[once])
            if shape.id in holes:
                holes[shape.id] = normals @ matrix[:3, :3].T
                continue
            if any(map(element.is_a, FRONT)):  # its thinnest side goes through the wall, if it is clear which that is
                sides = np.ptp(vertices, axis=0)
                thin, width, height = np.sort(sides)
                fronts[shape.id] = (matrix[:3, sides.argmin()], width * height) if thin < width / 2 else (None, 0)
            if volume is None or incomplete(model, element, geometry):
                found[shape.id] = Shape()
                continue
            surface = np.linalg.norm(normals, axis=1).sum()
            area, how, up, long = (None,) * 5, None, matrix[2, :3], None
            if element.is_a("IfcSpace"):
                area, how = (abs(normals @ up).sum() / 2,) * 3 + (None,) * 2, "floor of the room, seen from above"
            elif any(map(element.is_a, LONG)):
                long = straight(element, corners, normals, volume, metres)
            elif any(map(element.is_a, FLAT)):
                declared, where = declared_thickness(element, quantities[shape.id], metres)
                flat, how = main_face(element, corners, normals, volume, up, declared), "main face of the shape"
                if flat:
                    area = flat
                elif declared and 0.3 * surface <= volume / declared <= 0.5 * surface:
                    area = (volume / declared,) * 3 + (None,) * 2
                    how = f"volume / {where}, because the shape is not flat"
            found[shape.id] = Shape(volume, surface, *area, how, long)
    for i, (through, front) in fronts.items():
        area, how, element = front, "width times height of the shape, frame included", model.by_id(i)
        if through is None:
            area = (element.OverallWidth or 0) * (element.OverallHeight or 0) * metres**2 or None
            how = "OverallWidth times OverallHeight, because the shape is about as deep as wide"
        for normals in (holes[r.RelatingOpeningElement.id()] for r in element.FillsVoids):
            if normals is not None and through is not None:
                hole = abs(normals @ through)[abs(normals @ through) > PARALLEL * np.linalg.norm(normals, axis=1)]
                if abs(hole.sum() / 2 - front) <= 0.3 * front:  # or it is for more than this one, or in another wall
                    area, how = hole.sum() / 2, "opening of the door or window"
        found[i] = found[i]._replace(area=area, how=how)
    return found


def material_name(element):
    names = [m.Name for m in element_util.get_materials(element)]
    return " + ".join(dict.fromkeys(n or "unnamed" for n in names)) or "no material"


def check(element, quantities, shape, declared, where):
    """What cannot be right about the stored numbers of one element: (names of the quantities, what is wrong)."""
    value = lambda name: quantities.get(name, (None,))[0]
    wrong, times = [], 3 * (shape.closed or 1)  # a gate can leave little of a wall
    if any(map(element.is_a, FRONT)) and all(map(value, ("Area", "Width", "Height"))):
        if value("Area") > (1 + DISAGREE) * value("Width") * value("Height"):
            wrong.append((("Area",), "stored Area is larger than Width times Height"))
    for what in ("Volume", "SideArea", "Area", "FloorArea"):
        gross, net = value("Gross" + what), value("Net" + what)
        if gross is not None and net is not None and net > gross * 1.001 + 1e-6:
            wrong.append((("Net" + what, "Gross" + what), f"Net{what} is larger than Gross{what}"))
    if shape.volume:
        net, gross = value("NetVolume"), value("GrossVolume")
        if net is not None and abs(net - shape.volume) > max(DISAGREE * shape.volume, 2e-6):
            wrong.append((("NetVolume",), "stored NetVolume disagrees with the shape"))
        if gross is not None and gross > times * shape.volume + 1e-3:
            wrong.append((("GrossVolume",), "stored GrossVolume is over 3 times the shape"))
        if gross and gross < (1 - DISAGREE) * shape.volume - 2e-6:
            wrong.append((("GrossVolume",), "stored GrossVolume is smaller than the shape"))
        for name in ("OuterSurfaceArea", "GrossSurfaceArea", "NetSurfaceArea"):
            if value(name) and value(name) > 1.5 * shape.surface:
                wrong.append(((name,), f"stored {name} is larger than the surface of the shape"))
    if shape.least:
        least, most = shape.least * (1 - DISAGREE) - 1e-3, shape.most * (1 + DISAGREE) + 1e-3
        for name in ("NetSideArea", "NetArea"):
            if value(name) and abs(value(name) - shape.surface) < 0.01 * shape.surface:
                wrong.append(((name,), f"stored {name} is the whole surface: front, back and edges"))
            elif value(name) and not least <= value(name) <= most:
                wrong.append(((name,), f"stored {name} disagrees with the shape"))
        for name in ("NetFloorArea", "GrossFloorArea"):  # to the middle of the walls or to their face
            if value(name) and not 0.5 * shape.area < value(name) < 1.5 * shape.area:
                wrong.append(((name,), f"stored {name} disagrees with the shape"))
        for name in ("GrossSideArea", "GrossArea"):
            if value(name) and value(name) < least:
                wrong.append(((name,), f"stored {name} is smaller than the shape"))
            if value(name) and value(name) > times * most:
                wrong.append(((name,), f"stored {name} is over 3 times the shape"))
    if declared and shape.thickness and not same(declared, shape.thickness):
        wrong.append(((where.removeprefix("stored "),), f"{where}: not the thickness of the shape"))
    for name, (amount, _, set_name) in quantities.items():
        if amount <= 0 and standard(set_name):  # other sets say 0 where there is nothing, such as holes
            wrong.append(((name,), f"stored {name} is zero or negative"))
    return wrong


def of_class(model, ifc_class):
    """All elements of a class, and a note. IFC2X3 has no IfcPipeSegment: there only the type says that it is a pipe."""
    try:
        return model.by_type(ifc_class), []
    except RuntimeError:
        kind = f"{ifc_class}Type"
        found = [e for e in model.by_type("IfcElement") if (type_ := element_util.get_type(e)) and type_.is_a(kind)]
        if not found:
            raise SystemExit(f"{model.schema} has no class {ifc_class}, and no element has an {kind}")
        return found, [f"{model.schema} has no class {ifc_class}, so these are the elements with an {kind}"]


def storey_of(element):
    """The storey an element is on. A chair stands in a room, and a room is part of a storey."""
    return element_util.get_container(element, ifc_class="IfcBuildingStorey") or next(
        (whole for whole in wholes(element) if whole.is_a("IfcBuildingStorey")), None)


def wholes(element):
    """What the element is part of, what that is part of, and so on."""
    while (element := element_util.get_aggregate(element)) is not None:
        yield element


def has_shape(element):
    """Whether it has a shape of its own. The axis of a wall is none."""
    lines = {"Axis", "FootPrint", "Box"}
    return element.Representation and any(r.RepresentationIdentifier not in lines for r in body(element))


def pieces(element):
    """What an element without a shape of its own is made of."""
    for part in element_util.get_parts(element):
        yield part
        if not has_shape(part):
            yield from pieces(part)


def takeoff(path, ifc_class, by="type"):
    model = load(path)
    factors = {kind: si_factor(unit_util.get_project_unit(model, kind)) for kind in UNITS}
    every, notes = of_class(model, ifc_class)
    selected = {e.id(): e for e in every if not e.is_a("IfcFeatureElement")}  # some files use a GlobalId twice
    left_out = len(every) - len(selected)
    for element in list(selected.values()):
        if element.is_a("IfcElement") and not has_shape(element):  # a roof often has its shape in its slabs
            selected |= {part.id(): part for part in pieces(element)}
    quantities = {i: stored(e, factors) for i, e in selected.items()}
    shapes = measure(model, list(selected.values()), quantities, factors["LENGTHUNIT"])
    for i, element in selected.items():
        if quantities[i] and i not in shapes:  # it stands for its parts, so it also has their volume
            volumes = [shapes[part.id()].volume for part in pieces(element) if part.id() in shapes]
            if volumes and all(volumes):
                shapes[i] = Shape(sum(volumes), math.inf)

    # A roof and its slabs, or a wall and its parts, must not be counted twice.
    inside, empty = set(), set()
    for i, element in selected.items():
        for whole in wholes(element):
            if whole.id() in selected:
                if whole.id() in shapes or quantities[whole.id()]:
                    inside.add(i)
                    break
                empty.add(whole.id())
    counted = [e for i, e in selected.items() if i not in inside | empty]

    rows, doubts, flags = [], {}, collections.defaultdict(list)
    sources, methods, missing = collections.Counter(), collections.Counter(), collections.Counter()
    for element in counted:
        numbers, shape = quantities[element.id()], shapes.get(element.id(), Shape())
        asked = [element, *(whole for whole in wholes(element) if whole.id() in empty)]  # it may stand for a whole
        type_ = next(filter(None, map(element_util.get_type, asked)), None)
        storey = storey_of(element)
        name, long = element.Name or "", getattr(element, "LongName", None) or ""  # often a room's number and its name
        row = {
            "GlobalId": element.GlobalId, "class": element.is_a(),
            "name": (name if long in name else f"{name} {long}").strip() or "no name",
            "type": type_.Name if type_ else "no type", "storey": storey.Name if storey else "no storey",
            "material": material_name(element),
        }
        if "." in by:
            values = (element_util.get_pset(e, *by.split(".", 1)) for e in asked)
            row[by] = str(next((value for value in values if value is not None), "no value"))
        row.update({f"stored {name}": round(v[0], 6) for name, v in numbers.items()})
        row.update({f"measured {name.title()}": round(float(value), 6)
                    for name in ("volume", "area", "length") if (value := getattr(shape, name))})
        if shape.area:
            methods[shape.how] += 1
        flat = any(map(element.is_a, FLAT))
        if element.id() not in shapes:
            missing["shape"] += 1
        else:
            missing["volume"] += not shape.volume
            missing["area"] += not shape.area and any(e.is_a(cls) for e in asked for cls in FLAT + FRONT)
            missing["length"] += not shape.length and any(map(element.is_a, LONG))
        declared = declared_thickness(element, numbers, factors["LENGTHUNIT"]) if flat else (0.0, "")
        wrong = check(element, numbers, shape, *declared)
        doubts[id(row)] = {f"stored {name}" for names, _ in wrong for name in names}
        row["flags"] = "; ".join(what for _, what in wrong)
        for _, what in wrong:
            flags[what].append(element.GlobalId)
        for name in {v[2] for v in numbers.values()}:
            sources[name] += 1
        rows.append(row)

    names = [n for n in dict.fromkeys(k for r in rows for k in r) if n.startswith(("stored ", "measured "))]
    adds = [n for n in names if n.endswith(ADDS_UP) and "CrossSection" not in n]

    def total(group):
        out = {}
        for name in adds:
            values = [r[name] for r in group if name in r]
            if values:
                out[name] = {"total": round(sum(values), 6), "from": len(values)}
                flagged = sum(name in doubts[id(r)] for r in group)
                if flagged:
                    out[name]["flagged"] = flagged
        return out

    ranges = {}
    for name in [n for n in names if n not in adds]:
        values = [r[name] for r in rows if name in r]
        ranges[name] = {"min": round(min(values), 4), "max": round(max(values), 4), "from": len(values)}
    groups = collections.defaultdict(list)
    for r in rows:
        groups[r[by]].append(r)
    if unit_util.get_project_unit(model, "LENGTHUNIT") is None:
        notes.append("the file names no unit of length, so its numbers were taken as metres")
    if left_out:
        notes.append(f"{left_out} openings and other features are left out")
    if grown := sum(bool(getattr(e, "HasProjections", ())) for e in counted):
        notes.append(f"{grown} elements have projections, which are not in the measured numbers")
    if inside:
        notes.append(f"{len(inside)} parts are left out because the element they belong to is counted")
    if empty:
        parts = collections.Counter(e.is_a() for e in counted if any(w.id() in empty for w in wholes(e)))
        notes.append(f"{len(empty)} assemblies without a shape are left out because their parts are counted: "
                     + ", ".join(f"{n} {name}" for name, n in parts.most_common()))
    if rows and not sources:
        notes.append("no stored quantities: every number here was measured from the shapes")
    if missing["shape"]:
        notes.append(f"{missing['shape']} of {len(rows)} elements have no shape to measure")
    if missing["volume"]:
        notes.append(f"no volume for {missing['volume']} elements: the shape is not closed or not complete")
    if missing["area"]:
        notes.append(f"no area for {missing['area']} elements: not closed, not flat, or in parts, and the file gives "
                     "no size that fits")
    if missing["length"]:
        notes.append(f"no length for {missing['length']} elements: not closed, bent, with holes, in parts, or too "
                     "short to tell")
    twice = sum(n for n in collections.Counter(r["GlobalId"] for r in rows).values() if n > 1)
    if twice:
        notes.append(f"{twice} elements share their GlobalId with another one, which IFC forbids; all are counted")
    return rows, {
        "file": path, "class": ifc_class, "elements": len(rows), "units": ", ".join(UNITS.values()),
        "totals": total(rows), "ranges": ranges, "by": by,
        "groups": [{by: k, "count": len(g), **total(g)} for k, g in sorted(
            groups.items(), key=lambda x: (-sum(r.get("measured Volume", 0) for r in x[1]), -len(x[1])))],
        "stored_in": dict(sources.most_common()), "measured_area_method": dict(methods),
        "flags": {w: {"count": len(g), "sample": g[:5]} for w, g in sorted(flags.items(), key=lambda x: -len(x[1]))},
        "notes": notes,
    }


def grouping(text):
    if text not in ("type", "storey", "material", "name") and "." not in text:
        raise argparse.ArgumentTypeError("type, storey, material, name or a property, as in Pset_WallCommon.FireRating")
    return text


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
    parser.add_argument("ifc_class")
    parser.add_argument("--by", type=grouping, default="type", help="type, storey, material, name or Set.Property")
    parser.add_argument("--out", type=results, help="write one row per element to this CSV file")
    parser.add_argument("--limit", type=int, default=20, help="how many groups to print")
    args = parser.parse_args()
    answer = os.fdopen(os.dup(1), "w", encoding="utf-8", errors="replace")
    os.dup2(2, 1)  # IfcOpenShell 0.9.0 prints notes about some shapes, which must not end up in the answer
    table, report = takeoff(args.model, args.ifc_class, args.by)
    if args.out:
        columns = list(dict.fromkeys(k for r in table for k in r if k != "flags")) + ["flags"]
        with open(args.out, "w", newline="", encoding="utf-8-sig") as f:  # the mark makes Excel read umlauts
            writer = csv.DictWriter(f, columns)
            writer.writeheader()
            writer.writerows(table)
    report["groups_not_shown"] = max(0, len(report["groups"]) - args.limit)
    report["groups"] = report["groups"][: args.limit]
    print(json.dumps(report, indent=1, ensure_ascii=False), file=answer, flush=True)
