"""Compare two versions of an IFC model and report what changed.

    python compare.py old.ifc new.ifc [--out changes.json] [--no-geometry] [--limit 10]

Prints a JSON summary; --out writes every change. Read-only.

Elements are matched by GlobalId, then by Tag, then by class, name and place, because
some exporters write new GlobalIds every time. `matched_by` says how it went. Lengths,
areas, volumes and masses are compared in SI units, so a millimetre file and a metre file
compare correctly. New data on a type or a storey is reported once, there, and for a type
with the number of elements it affects. Shapes are compared after openings are cut, and
the openings on their own as well, with a tolerance of 1 mm.
"""

import argparse
import collections
import json
import math
import multiprocessing
import os

import numpy as np

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.classification as classification_util
import ifcopenshell.util.element as element_util
import ifcopenshell.util.geolocation as geolocation_util
import ifcopenshell.util.placement as placement_util
import ifcopenshell.util.representation as representation_util
import ifcopenshell.util.unit as unit_util

FAST = {  # what the faster geometry engine draws right
    "IfcExtrudedAreaSolid", "IfcFacetedBrep", "IfcTriangulatedFaceSet", "IfcPolygonalFaceSet",
    "IfcFaceBasedSurfaceModel", "IfcShellBasedSurfaceModel",
}
TOLERANCE = 0.001  # metres
UNIT_OF = {
    "LENGTHUNIT": ("LengthMeasure", "QuantityLength"), "AREAUNIT": ("AreaMeasure", "QuantityArea"),
    "VOLUMEUNIT": ("VolumeMeasure", "QuantityVolume"), "MASSUNIT": ("MassMeasure", "QuantityWeight"),
}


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


def kind_of(measure):
    """The unit a measure or quantity class is expressed in, for the four that matter here."""
    for kind, endings in UNIT_OF.items():
        if measure.endswith(endings):
            return kind
    return None


Shape = collections.namedtuple("Shape", "area volume centre spread closed box")


def measured(geometry):
    """What a triangulated shape is like, in numbers that do not depend on the triangles."""
    faces = np.array(geometry.faces, dtype=int).reshape(-1, 3)
    t = np.array(geometry.verts, dtype=float).reshape(-1, 3)[faces]
    normals = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]) / 2
    area = np.linalg.norm(normals, axis=1)
    total = area.sum()
    if not total:
        return None
    centre = (t.mean(1) * area[:, None]).sum(0) / total
    c = t - centre
    moment = c.mean(1).T @ normals  # for a closed surface: the volume times the unit matrix
    volume = abs(np.trace(moment)) / 3
    s = c.sum(1)
    spread = np.einsum("n,nki,nkj->ij", area, c, c) + np.einsum("n,ni,nj->ij", area, s, s)
    closed = abs(abs(moment) - volume * np.eye(3)).max() <= 0.02 * volume
    box = np.array((t.min((0, 1)), t.max((0, 1))))
    return Shape(float(total), float(volume), centre, spread / (12 * total), bool(closed), box)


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


class Model:
    def __init__(self, path, geometry=True):
        self.path, self.file = path, load(path)
        self.schema = ifcopenshell.ifcopenshell_wrapper.schema_by_name(self.file.schema_identifier)
        self.simple = {}  # class -> its plain attributes and the unit each is in
        f = self.file
        units = getattr(unit_util.get_unit_assignment(f), "Units", ())
        self.units = {unit.UnitType: unit for unit in units if hasattr(unit, "UnitType")}
        self.factor = {kind: si_factor(self.units.get(kind)) for kind in UNIT_OF}
        spatial = "IfcSpatialStructureElement" if f.schema == "IFC2X3" else "IfcSpatialElement"
        self.elements = [e for e in f.by_type("IfcElement") if not e.is_a("IfcFeatureElement")]
        self.items = [*self.elements, *f.by_type(spatial), *f.by_type("IfcTypeObject")]
        self.shapes = self.measure() if geometry else {}

    def measure(self):
        """Entity id -> Shape, for everything that has one, and for what is cut out of it."""
        settings = ifcopenshell.geom.settings()
        settings.set("use-world-coords", True)
        settings.set("circle-segments", 64)  # with the default, round shapes come out up to 4 % too small
        cut = [relation.RelatedOpeningElement for relation in self.file.by_type("IfcRelVoidsElement")]
        found = {shape.id: measured(shape.geometry) for shape in shapes(self.file, [*self.items, *cut], settings)}
        return {key: shape for key, shape in found.items() if shape}

    def openings(self, item):
        ids = [relation.RelatedOpeningElement.id() for relation in getattr(item, "HasOpenings", ())]
        return [self.shapes[id_] for id_ in ids if id_ in self.shapes]

    def in_opening(self, item):
        """How far a door or window is from the middle of its opening, and how large both are."""
        for hole in (self.shapes.get(r.RelatingOpeningElement.id()) for r in getattr(item, "FillsVoids", ())):
            if hole and (own := self.shapes.get(item.id())):
                return np.linalg.norm(own.centre - hole.centre), own.area, hole.area

    def place(self, item):
        """Where the item is, in metres: the centre of its shape, or else its placement."""
        if item.id() in self.shapes:
            return self.shapes[item.id()].centre
        return None if (matrix := self.placement(item)) is None else matrix[:3, 3]

    def placement(self, item):
        """The matrix that places the item in the world, in metres."""
        if getattr(item, "ObjectPlacement", None) is None:
            return None
        matrix = placement_util.get_local_placement(item.ObjectPlacement).copy()
        matrix[:3, 3] *= self.factor["LENGTHUNIT"]
        return matrix

    def flatten(self, prop, prefix=""):
        """Every kind of property and quantity as (name, value in SI) pairs."""
        name = prefix + (prop.Name or "")
        for nested in ("HasProperties", "HasQuantities"):  # complex properties and quantities
            if hasattr(prop, nested):
                for child in getattr(prop, nested):
                    yield from self.flatten(child, name + ".")
                return
        if prop.is_a("IfcPhysicalSimpleQuantity"):
            yield name, self.to_si(prop[3], prop.is_a(), prop)
            return
        values = []
        for attribute in ("NominalValue", "EnumerationValues", "ListValues", "LowerBoundValue",
                          "UpperBoundValue", "SetPointValue", "DefiningValues", "DefinedValues"):
            value = getattr(prop, attribute, None)
            for v in value if isinstance(value, tuple) else (value,):
                if v is not None:
                    values.append(self.to_si(v.wrappedValue, v.is_a(), prop))
        yield name, values[0] if len(values) == 1 else values or None

    def to_si(self, value, measure, prop):
        """In metres, square metres, cubic metres or kilograms. Other values stay as written, with their own unit."""
        kind, own = kind_of(measure), getattr(prop, "Unit", None)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return value
        if kind:
            return value * (si_factor(own) if own is not None and own.is_a("IfcNamedUnit") else self.factor[kind])
        if own is None or alike(own, self.units.get(getattr(own, "UnitType", None))):
            return value
        names = (getattr(own, name, None) for name in ("Prefix", "Name", "Currency", "UnitType"))
        return [value, " ".join(name for name in names if name)]

    def attributes(self, item):
        """Plain attributes such as Name, PredefinedType and OverallHeight, lengths in metres."""
        cls = item.is_a()
        if cls not in self.simple:
            self.simple[cls] = []
            for index, attribute in enumerate(self.schema.declaration_by_name(cls).all_attributes()):
                declared = str(attribute.type_of_attribute())
                if "<entity" not in declared and "<select" not in declared and attribute.name() != "GlobalId":
                    measure = declared.split(":")[0].replace("<type ", "")
                    self.simple[cls].append((index, attribute.name(), kind_of(measure)))
        for index, name, kind in self.simple[cls]:
            value = item[index]
            if isinstance(value, float) and kind:
                value *= self.factor[kind]
            yield name, list(value) if isinstance(value, tuple) else value

    def describe(self, item):
        """Everything stored directly on the item, flat, so that two versions can be compared key by key."""
        facts = {"class": item.is_a()}
        facts.update(("attribute." + name, value) for name, value in self.attributes(item))
        is_type = item.is_a("IfcTypeObject")
        if is_type:
            sets = item.HasPropertySets or ()
        else:
            sets = [r.RelatingPropertyDefinition for r in getattr(item, "IsDefinedBy", ())
                    if r.is_a("IfcRelDefinesByProperties")]
            type_ = element_util.get_type(item)
            facts["type"] = type_.Name if type_ else None
            container = element_util.get_container(item, should_get_direct=True)
            facts["storey"] = container.Name if container else None
            parent = element_util.get_aggregate(item)
            facts["part of"] = (parent.Name or parent.is_a()) if parent else None
            wall = host(item)
            facts["in opening of"] = (wall.Name or wall.is_a()) if wall else None
            facts["group"] = sorted(str(g.Name) for g in element_util.get_groups(item)) or None
        several = collections.defaultdict(list)  # some exporters write a set or a quantity twice
        for definition in sets:
            for each in (definition if isinstance(definition, tuple) else (definition,)):
                members = getattr(each, "HasProperties", None) or getattr(each, "Quantities", None) or ()
                label = "quantity" if each.is_a("IfcElementQuantity") else "property"
                for prop in members:
                    for name, value in self.flatten(prop):
                        several[f"{label}.{each.Name}.{name}"].append(value)
        for key, values in several.items():
            facts[key] = values[0] if all(same(values[0], v) for v in values) else sorted(values, key=str)
        facts["material"] = self.material(item)
        codes = []
        for reference in classification_util.get_references(item, should_inherit=False):
            code = getattr(reference, "Identification", None) or getattr(reference, "ItemReference", None)
            codes.append(str(code or reference.Name))
        facts["classification"] = sorted(codes) or None
        return facts

    def material(self, item):
        m = element_util.get_material(item, should_skip_usage=True, should_inherit=False)
        if m is None:
            return None
        if m.is_a("IfcMaterialLayerSet"):
            unit = self.factor["LENGTHUNIT"]
            return [
                [x.Material.Name if x.Material else None, round(x.LayerThickness * unit, 6)] for x in m.MaterialLayers
            ]
        names = [getattr(m, "Name", None)]
        for members in ("MaterialConstituents", "MaterialProfiles"):
            if getattr(m, members, None):
                names = [x.Material.Name if x.Material else None for x in getattr(m, members)]
        if m.is_a("IfcMaterialList"):
            names = [x.Name for x in m.Materials]
        return names if len(names) > 1 else names[0]  # a list of one says the same as the material itself


def host(item):
    """The wall or roof whose opening a door or window fills."""
    for fills in getattr(item, "FillsVoids", ()):
        for voids in fills.RelatingOpeningElement.VoidsElements:
            return voids.RelatingBuildingElement


def same(a, b):
    if a in (None, "", []) and b in (None, "", []):
        return True
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= max(1e-9, 1e-6 * max(abs(a), abs(b)))  # 1e-6 m2 is the difference between two cables
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def family(item):
    return item.is_a().replace("StandardCase", "").replace("ElementedCase", "")


def match(old, new):
    """Pairs of items that are the same thing, and how each pair was found."""
    pairs, how = [], collections.Counter()
    left, right = {i.id(): i for i in old.items}, {i.id(): i for i in new.items}

    def pair(a, b, label):
        pairs.append((left.pop(a.id()), right.pop(b.id())))
        how[label] += 1

    def by(key, label):
        """Pair what has the same key, if it is the only one of its file."""
        a, b = collections.defaultdict(list), collections.defaultdict(list)
        for source, table in ((left, a), (right, b)):
            for item in source.values():
                if (k := key(item)) is not None:
                    table[k].append(item)
        for k in a:
            if len(a[k]) == 1 and len(b.get(k, ())) == 1:
                pair(a[k][0], b[k][0], label)

    by(lambda i: i.GlobalId, "GlobalId")
    by(lambda i: (family(i), i.Tag) if getattr(i, "Tag", None) else None, "Tag")
    candidates = collections.defaultdict(list)
    for item in right.values():
        if item.is_a("IfcElement") and (where := new.place(item)) is not None:
            candidates[(family(item), item.Name)].append((where, item))
    places = {key: (np.array([p for p, _ in found], dtype=float), [i for _, i in found])
              for key, found in candidates.items()}
    for item in [i for i in left.values() if i.is_a("IfcElement")]:
        where, there = old.place(item), places.get((family(item), item.Name))
        if where is None or there is None:
            continue
        apart = np.abs(there[0] - where).max(1)
        if apart[near := apart.argmin()] <= 0.01:
            pair(item, there[1][near], "place")
            there[0][near] = np.inf  # taken

    # Types often get new ids and share names, so follow their elements first.
    follow = collections.defaultdict(set)
    for a, b in pairs:
        x, y = (element_util.get_type(i) if i.is_a("IfcElement") else None for i in (a, b))
        if x and y and x.id() in left and y.id() in right and family(x) == family(y):
            follow[x.id()].add(y.id())
    for x, ys in follow.items():
        if len(ys) == 1 and (y := ys.pop()) in right:
            pair(left[x], right[y], "its elements")
    by(lambda i: None if i.is_a("IfcElement") else (i.is_a(), i.Name or ""), "name")
    return pairs, how, list(left.values()), list(right.values())


def alike(a, b):
    """Whether two entities, or tuples of them, say exactly the same, whatever their numbers in the files are."""
    todo, seen = [(a, b)], set()
    while todo:
        a, b = todo.pop()
        if isinstance(a, ifcopenshell.entity_instance) and isinstance(b, ifcopenshell.entity_instance):
            if a.id() and (a.id(), b.id()) in seen:
                continue
            seen.add((a.id(), b.id()))
            if a.is_a() != b.is_a():
                return False
            todo += zip(a, b)
        elif isinstance(a, tuple) and isinstance(b, tuple):
            if len(a) != len(b):
                return False
            todo += zip(a, b)
        elif a != b and not (isinstance(a, float) and isinstance(b, float) and math.isclose(a, b, rel_tol=1e-12)):
            return False  # IfcOpenShell 0.8.4 writes 15 digits of a number, others 16
    return True


def drawn_alike(a, b):
    """Whether both files define this shape in the same words. Then it has not changed, even if the measurements
    differ: for a few curved members IfcOpenShell makes a different mesh in every run."""
    def drawing(element):
        found, whole = [element], element
        while whole is not None:  # an opening in the whole cuts its parts as well
            found += [r.RelatedOpeningElement for r in getattr(whole, "HasOpenings", ())]
            found += [r.RelatedFeatureElement for r in getattr(whole, "HasProjections", ())]
            whole = element_util.get_aggregate(whole)
        return tuple(getattr(e, part) for e in found for part in ("ObjectPlacement", "Representation"))

    return alike(drawing(a), drawing(b))


def in_numbers(shape):
    return {
        "size_m": [round(float(v), 3) for v in shape.box[1] - shape.box[0]],
        "centre_m": [round(float(v), 4) for v in shape.centre], "area_m2": round(shape.area, 4),
        **({"volume_m3": round(shape.volume, 4)} if shape.closed else {}),
    }


def shape_changes(a, b, cut=None):
    """What is different about a shape. Another opening is reason enough for it to weigh more on one side."""
    if a is None and b is None:
        return []
    if a is None or b is None:
        return [("shape", "none" if a is None else "present", "none" if b is None else "present")]
    size, apart = np.sqrt(a.area), np.abs(a.centre - b.centre).max()
    turned = np.abs(a.spread - b.spread).max() > TOLERANCE * size
    bent = np.abs(np.linalg.eigvalsh(a.spread) - np.linalg.eigvalsh(b.spread)).max() > TOLERANCE * size
    wide = np.abs(a.box - a.centre - b.box + b.centre).max() > TOLERANCE  # all there is to see on a square column
    larger = abs(a.area - b.area) > TOLERANCE * size or abs(a.volume - b.volume) > TOLERANCE * a.area
    if larger or not cut and (turned and bent or wide and abs(a.area - b.area) > 1e-4 * a.area):
        return [("shape", in_numbers(a), in_numbers(b))]
    found = []
    if apart > TOLERANCE and np.abs(a.box - b.box).max() > TOLERANCE:
        found.append(("position", *([round(float(v), 4) for v in s.centre] for s in (a, b))))
    if not cut and (turned or wide or apart > TOLERANCE and not found):
        found.append(("orientation", "as drawn before", "turned or mirrored"))
    return found


def opening_change(x, y, before, after, placed, places):
    """The openings that only one of the files has, if they leave a mark on the shape: some exporters make them deeper,
    or draw the hole at once. Openings that stay where they are, or move or turn with their element, are the same."""
    if not x or not y or (abs(x.area - y.area) < 1e-7 and np.abs(x.centre - y.centre).max() < 1e-7
                          and np.abs(x.spread - y.spread).max() < 1e-7):
        return None
    shift, found = np.eye(4), None
    shift[:3, 3] = y.box[0] - x.box[0]
    for by in (np.eye(4), shift, *([] if placed is None or places is None else [places @ np.linalg.inv(placed)])):
        turn = by[:3, :3]
        moved = [s._replace(centre=turn @ s.centre + by[:3, 3], spread=turn @ s.spread @ turn.T) for s in before]
        same_hole = lambda m, s: not shape_changes(m._replace(box=s.box), s)
        gone = [in_numbers(s) for s, m in zip(before, moved) if not any(same_hole(m, other) for other in after)]
        fresh = [in_numbers(s) for s in after if not any(same_hole(m, s) for m in moved)]
        if not gone and not fresh:
            return None
        found = found or ("opening", gone, fresh)
    return found


def facts(model):
    """What the report says about each file."""
    f, metres = model.file, model.factor["LENGTHUNIT"]
    place = geolocation_util.get_helmert_transformation_parameters(f)
    if place and f.schema == "IFC2X3":
        system = element_util.get_pset(f.by_type("IfcProject")[0], "ePSet_ProjectedCRS", "Name")
    elif place:
        system = getattr(f.by_type("IfcCoordinateOperation")[0].TargetCRS, "Name", None)
    return {
        "file": os.path.basename(model.path), "schema": f.schema_identifier, "metres_per_length_unit": metres,
        "written_by": f.header.file_name.originating_system, "exported": f.header.file_name.time_stamp,
        "elements": len(model.elements), "map": place and {
            "system": system, "origin": [round(v, 4) for v in (place.e, place.n, place.h)],
            "x_axis_degrees": round(math.degrees(math.atan2(place.xao, place.xaa)), 6),
            "map_units_per_metre": round(place.scale / metres, 9),
        },
        "true_north_degrees": round(geolocation_util.get_true_north(f), 6),
    }


def tell_once(old, new, a, b, before, after, partner):
    """Leave out what the type, the storey or the whole will say itself, such as its new name."""
    storey = lambda item: element_util.get_container(item, should_get_direct=True)
    for what, find in (("type", element_util.get_type), ("storey", storey), ("part of", element_util.get_aggregate),
                       ("in opening of", host)):
        x, y = find(a), find(b)
        if x is None or y is None:
            continue
        if partner.get(x.id()) == y.id():
            del before[what], after[what]
            if what == "type":  # it also tells its layers, unless the element has its own
                if same(old.material(x), before["material"]) and same(new.material(y), after["material"]):
                    del before["material"], after["material"]
        elif what != "type" and x.id() in partner and same(x.Name, y.Name):  # another storey with the same name
            before[what], after[what] = (f"{i.Name} ({i.GlobalId})" for i in (x, y))
        elif what == "type" and same(x.Name, y.Name):  # another type with the same name: say what is different
            for facts, model, type_ in ((before, old, x), (after, new, y)):
                facts.update((f"type.{k}", v) for k, v in model.describe(type_).items() if k != "attribute.Tag")


def compare(old_path, new_path, geometry=True):
    old, new = Model(old_path, geometry), Model(new_path, geometry)
    pairs, how, gone, fresh = match(old, new)
    changes, moves, redrawn = [], [], collections.Counter()
    same_units = alike(*(tuple(model.file.by_type("IfcUnitAssignment")) for model in (old, new)))
    partner = {a.id(): b.id() for a, b in pairs}
    for a, b in pairs:
        before, after = old.describe(a), new.describe(b)
        if not a.is_a("IfcTypeObject"):
            tell_once(old, new, a, b, before, after, partner)
        found = [(k, before.get(k), after.get(k)) for k in {**before, **after} if not same(before.get(k), after.get(k))]
        x, y = old.shapes.get(a.id()), new.shapes.get(b.id())
        p, q = (None, None) if a.is_a("IfcTypeObject") else (old.placement(a), new.placement(b))
        cut = opening_change(x, y, old.openings(a), new.openings(b), p, q)
        drawn = shape_changes(x, y, cut)
        if (drawn or cut) and same_units and drawn_alike(a, b):
            drawn, cut = [], None
        reshaped = bool(drawn) and drawn[0][0] == "shape"
        if reshaped and x and y and (was := drawn_as(a)) and (now := drawn_as(b)) and not was & now:
            drawn[0][1]["drawn_as"], drawn[0][2]["drawn_as"] = names = [" + ".join(sorted(k)) for k in (was, now)]
            redrawn[" to ".join(names)] += np.abs(x.box - y.box).max() <= TOLERANCE
        if cut:
            drawn.append(cut)
        if x and y and not reshaped:
            moves.append((y.centre - x.centre, b))
        if not x and not y and p is not None and q is not None:  # without a shape, only the placement tells
            moves.append((q[:3, 3] - p[:3, 3], b))
            if np.abs(moves[-1][0]).max() > TOLERANCE:
                drawn.append(("position", *([round(float(v), 4) for v in m[:3, 3]] for m in (p, q))))
            if np.abs(p[:3, :3] - q[:3, :3]).max() > TOLERANCE:
                drawn.append(("orientation", "as placed before", "turned"))
        if found := drawn + found:
            entry = {"GlobalId": b.GlobalId, "class": b.is_a(), "name": b.Name}
            if a.GlobalId != b.GlobalId:
                entry["old_GlobalId"] = a.GlobalId
            if b.is_a("IfcTypeObject"):
                entry["elements_affected"] = len(element_util.get_types(b))
            entry["changes"] = [{"what": k, "old": x, "new": y} for k, x, y in found]
            changes.append(entry)

    warnings = []
    elements = [(a, b) for a, b in pairs if a.is_a("IfcElement")]
    smaller = min(len(old.elements), len(new.elements))
    if smaller and len(elements) < 0.1 * smaller:
        warnings.append("These files cannot be compared element by element: almost nothing matches by GlobalId, "
                        "Tag or place. Compare totals per class instead, and do not report the added and deleted "
                        "counts as real changes.")
    elif elements and sum(a.GlobalId != b.GlobalId for a, b in elements) > 0.5 * len(elements):
        warnings.append("The exporter did not keep GlobalIds. Most elements were matched another way; see matched_by.")
    by = np.array([vector for vector, _ in moves]).reshape(-1, 3)
    shift = np.median(by, 0) if moves else np.zeros(3)
    along = abs(by - shift).max(1) <= TOLERANCE
    if abs(shift).max() > TOLERANCE and along.mean() > 0.8:
        warnings.append(f"The whole model was shifted by {shift.round(3).tolist()} m; this is one change, not many.")
        others = [b.GlobalId for (_, b), with_it in zip(moves, along) if b.is_a("IfcElement") and not with_it]
        if others:
            warnings.append(f"{len(others)} elements did not move with the whole model: {', '.join(others[:5])}")
    if sum(redrawn.values()):
        shapes = sum(c["what"] == "shape" for i in changes for c in i["changes"])
        warnings.append(f"{sum(redrawn.values())} of {shapes} changed shapes still fill the same box but are drawn in "
                        f"another way, mostly {redrawn.most_common(1)[0][0]}. That is usually the export and not the "
                        "design, so look at one before you report them.")
    if old.factor["LENGTHUNIT"] != new.factor["LENGTHUNIT"]:
        warnings.append("The two files use different length units. Values were compared in SI units.")
    others = old.units.keys() & new.units.keys() - {*UNIT_OF, "USERDEFINED"}
    if others := sorted(kind for kind in others if not alike(old.units[kind], new.units[kind])):
        warnings.append(f"The two files use different units for {others}. These values were compared as written.")
    about = [facts(model) for model in (old, new)]
    if any(about[0][key] != about[1][key] for key in ("map", "true_north_degrees")):
        warnings.append("The georeferencing of the two files differs: see `map` and `true_north_degrees` of both.")
    for model in (old, new):
        twice = sum(n for n in collections.Counter(i.GlobalId for i in model.items).values() if n > 1)
        if twice:
            warnings.append(f"{os.path.basename(model.path)}: {twice} items share their GlobalId with another one, "
                            "which IFC forbids. They were matched by Tag, place or name, or else count as added or "
                            "deleted.")
    unfilled = {o.GlobalId for o in new.file.by_type("IfcOpeningElement") if o.VoidsElements and not o.HasFillings}
    holes = [r.RelatingOpeningElement.GlobalId for i in gone for r in getattr(i, "FillsVoids", ())]
    if holes := [guid for guid in holes if guid in unfilled]:
        warnings.append(f"{len(holes)} deleted doors or windows have left their opening in the wall: "
                        + ", ".join(holes[:5]))
    loose = [b.GlobalId for a, b in elements if (x := old.in_opening(a)) and (y := new.in_opening(b))
             and abs(x[0] - y[0]) > TOLERANCE and np.allclose(x[1:], y[1:], rtol=0.001)]
    if loose:
        warnings.append(f"{len(loose)} doors or windows are not where they were in their opening, as if only the wall "
                        f"or only the opening had been moved: {', '.join(loose[:5])}")
    lost = collections.Counter(
        a.is_a() for a, b in pairs if a.id() in old.shapes and b.id() not in new.shapes)
    if lost:
        warnings.append(f"These had a shape in the old file and have none in the new one: {dict(lost)}")

    def brief(item):
        return {"GlobalId": item.GlobalId, "class": item.is_a(), "name": item.Name}

    def split(items):  # elements and spaces first, types apart: a new type id is rarely news
        types = [i for i in items if i.is_a("IfcTypeObject")]
        return [i for i in items if not i.is_a("IfcTypeObject")], types

    fresh, new_types = split(fresh)
    gone, old_types = split(gone)
    on_types = [c for c in changes if "elements_affected" in c]
    changes = [c for c in changes if "elements_affected" not in c]
    kept = sum(not a.is_a("IfcTypeObject") for a, _ in pairs)
    changes.sort(key=lambda c: c["changes"][0]["what"] not in ("shape", "opening", "position", "orientation"))
    by_class = collections.defaultdict(collections.Counter)
    for c in changes:
        by_class[c["class"]].update({x["what"].split(".")[0] for x in c["changes"]})
    what = collections.Counter(x["what"] for c in changes + on_types for x in c["changes"])
    kinds = collections.Counter()
    for fact, count in what.items():
        kinds[fact.split(".")[0]] += count
    return {
        "old": about[0], "new": about[1], "matched_by": dict(how),
        "added": len(fresh), "deleted": len(gone), "changed": len(changes), "unchanged": kept - len(changes),
        "added_by_class": dict(collections.Counter(i.is_a() for i in fresh).most_common()),
        "deleted_by_class": dict(collections.Counter(i.is_a() for i in gone).most_common()),
        "changed_by_class": {name: dict(kinds.most_common()) for name, kinds in sorted(by_class.items())},
        "types": {"added": len(new_types), "deleted": len(old_types), "changed": len(on_types)},
        "changes_by_kind": dict(kinds.most_common()), "most_changed": dict(what.most_common(12)),
        "warnings": warnings,
        "not_compared": [*([] if geometry else ["shapes and openings"]), "the project itself",
                         "data of groups, zones and systems", "grids, alignments and annotations",
                         "port connections", "schedules and costs", "colours and layers", "documents",
                         "properties of materials", "linings and panels of doors and windows"],
        "added_items": [brief(i) for i in fresh], "deleted_items": [brief(i) for i in gone],
        "changed_items": changes, "changed_types": on_types,
        "added_types": [brief(i) for i in new_types], "deleted_types": [brief(i) for i in old_types],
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
    parser.add_argument("old")
    parser.add_argument("new")
    parser.add_argument("--out", type=results, help="write every change to this JSON file")
    parser.add_argument("--no-geometry", action="store_true", help="faster; misses changed shapes and openings")
    parser.add_argument("--limit", type=int, default=10, help="how many elements to print, each with up to 5 changes")
    args = parser.parse_args()
    answer = os.fdopen(os.dup(1), "w", encoding="utf-8", errors="replace")
    os.dup2(2, 1)  # IfcOpenShell 0.9.0 prints notes about some shapes, which must not end up in the answer
    report = compare(args.old, args.new, not args.no_geometry)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1, default=str, ensure_ascii=False)
    for key in ("added_items", "deleted_items", "changed_items", "changed_types", "added_types", "deleted_types"):
        report[key] = report[key][: args.limit]
        for item in report[key]:
            if len(changes := item.get("changes", ())) > 5:
                item.update(changes=changes[:5], changes_not_shown=len(changes) - 5)
    print(json.dumps(report, indent=1, default=str, ensure_ascii=False), file=answer, flush=True)
