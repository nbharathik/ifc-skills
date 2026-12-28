"""Compare two versions of an IFC model and report what changed.

    python compare.py old.ifc new.ifc [--out changes.json] [--no-geometry] [--limit 10]

Prints a JSON summary; --out writes every change. Read-only.

Elements are matched by GlobalId, then by Tag, then by class, name and place, because
some exporters write new GlobalIds every time. `matched_by` says how it went. Everything
is compared in SI units, so a millimetre file and a metre file compare correctly.
A change on a type is reported once, on the type, with the number of elements it affects.
Shapes are compared after openings are cut, with a tolerance of 1 mm.
"""

import argparse
import collections
import json
import multiprocessing
import os
import sys

import numpy as np

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.classification as classification_util
import ifcopenshell.util.element as element_util
import ifcopenshell.util.placement as placement_util
import ifcopenshell.util.unit as unit_util

KERNEL = "hybrid-cgal-simple-opencascade"  # faster than the default, and right on open surface models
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


class Model:
    def __init__(self, path, geometry=True):
        self.path, self.file = path, ifcopenshell.open(path)
        self.schema = ifcopenshell.ifcopenshell_wrapper.schema_by_name(self.file.schema_identifier)
        self.simple = {}  # class -> its plain attributes and the unit each is in
        f = self.file
        self.factor = {kind: si_factor(unit_util.get_project_unit(f, kind)) for kind in UNIT_OF}
        spatial = "IfcSpatialStructureElement" if f.schema == "IFC2X3" else "IfcSpatialElement"
        self.elements = [e for e in f.by_type("IfcElement") if not e.is_a("IfcFeatureElement")]
        self.items = [*self.elements, *f.by_type(spatial), *f.by_type("IfcTypeObject")]
        self.shapes = self.measure() if geometry else {}

    def measure(self):
        """Per GlobalId: surface area, volume, centre and spread. None depends on the triangulation."""
        settings = ifcopenshell.geom.settings()
        settings.set("use-world-coords", True)
        settings.set("circle-segments", 64)  # with the default, round shapes come out 2.5 % too small
        shaped = [e for e in self.items if getattr(e, "Representation", None)]
        found = {}
        if not shaped:
            return found
        iterator = ifcopenshell.geom.iterator(
            settings, self.file, multiprocessing.cpu_count(), include=shaped, geometry_library=KERNEL
        )
        if not iterator.initialize():
            return found
        while True:
            shape = iterator.get()  # keep the shape alive while its geometry is read
            geometry = shape.geometry
            faces = np.array(geometry.faces, dtype=int).reshape(-1, 3)
            if len(faces):
                t = np.array(geometry.verts, dtype=float).reshape(-1, 3)[faces]
                normal = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
                area = np.linalg.norm(normal, axis=1) / 2
                total = area.sum()
                if total > 0:
                    centre = (t.mean(1) * area[:, None]).sum(0) / total
                    c = t - centre
                    volume = abs(np.einsum("ij,ij->i", c[:, 0], np.cross(c[:, 1], c[:, 2])).sum() / 6)
                    s = c.sum(1)
                    spread = np.einsum("n,nki,nkj->ij", area, c, c) + np.einsum("n,ni,nj->ij", area, s, s)
                    found[shape.guid] = (float(total), float(volume), centre, spread / (12 * total))
            if not iterator.next():
                break
        return found

    def place(self, item):
        """Where the item is, in metres: the centre of its shape, or else its placement."""
        if item.GlobalId in self.shapes:
            return self.shapes[item.GlobalId][2]
        placement = getattr(item, "ObjectPlacement", None)
        if placement is None:
            return None
        return placement_util.get_local_placement(placement)[:3, 3] * self.factor["LENGTHUNIT"]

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
        kind = kind_of(measure)
        if kind is None or isinstance(value, bool) or not isinstance(value, (int, float)):
            return value
        own = getattr(prop, "Unit", None)
        return value * (si_factor(own) if own is not None and own.is_a("IfcNamedUnit") else self.factor[kind])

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
            facts["group"] = sorted(str(g.Name) for g in element_util.get_groups(item)) or None
        for definition in sets:
            for each in (definition if isinstance(definition, tuple) else (definition,)):
                members = getattr(each, "HasProperties", None) or getattr(each, "Quantities", None) or ()
                label = "quantity" if each.is_a("IfcElementQuantity") else "property"
                for prop in members:
                    for name, value in self.flatten(prop):
                        facts[f"{label}.{each.Name}.{name}"] = value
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
            return [[x.Material.Name if x.Material else None, round(x.LayerThickness * unit, 6)] for x in m.MaterialLayers]
        names = [getattr(m, "Name", None)]
        for members in ("MaterialConstituents", "MaterialProfiles"):
            if getattr(m, members, None):
                names = [x.Material.Name if x.Material else None for x in getattr(m, members)]
        if m.is_a("IfcMaterialList"):
            names = [x.Name for x in m.Materials]
        return names if len(names) > 1 else names[0]  # a list of one says the same as the material itself


def same(a, b):
    if a in (None, "", []) and b in (None, "", []):
        return True
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= max(1e-6, 1e-6 * max(abs(a), abs(b)))
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def family(item):
    return item.is_a().replace("StandardCase", "").replace("ElementedCase", "")


def match(old, new):
    """Pairs of items that are the same thing, and how each pair was found."""
    pairs, how = [], collections.Counter()
    left = {i.GlobalId: i for i in old.items}
    right = {i.GlobalId: i for i in new.items}
    for guid in [g for g in left if g in right]:
        pairs.append((left.pop(guid), right.pop(guid)))
        how["GlobalId"] += 1

    def by(key, label):
        a, b = collections.defaultdict(list), collections.defaultdict(list)
        for source, table in ((left, a), (right, b)):
            for item in source.values():
                if (k := key(item)) is not None:
                    table[k].append(item)
        for k in a:
            if len(a[k]) == 1 and len(b.get(k, ())) == 1:
                pairs.append((left.pop(a[k][0].GlobalId), right.pop(b[k][0].GlobalId)))
                how[label] += 1

    by(lambda i: (family(i), i.Tag) if getattr(i, "Tag", None) else None, "Tag")
    candidates = collections.defaultdict(list)
    for item in right.values():
        if item.is_a("IfcElement") and (where := new.place(item)) is not None:
            candidates[(family(item), item.Name)].append((where, item))
    for item in [i for i in left.values() if i.is_a("IfcElement")]:
        where = old.place(item)
        near = [(np.abs(p - where).max(), i.GlobalId) for p, i in candidates[(family(item), item.Name)]
                if where is not None and i.GlobalId in right]
        if near and min(near)[0] <= 0.01:
            pairs.append((left.pop(item.GlobalId), right.pop(min(near)[1])))
            how["place"] += 1

    # Types often get new ids and share names, so follow their elements first.
    follow = collections.defaultdict(set)
    for a, b in pairs:
        x, y = (element_util.get_type(i) if i.is_a("IfcElement") else None for i in (a, b))
        if x and y and x.GlobalId in left and y.GlobalId in right and family(x) == family(y):
            follow[x.GlobalId].add(y.GlobalId)
    for x, ys in follow.items():
        if len(ys) == 1 and (y := ys.pop()) in right:
            pairs.append((left.pop(x), right.pop(y)))
            how["its elements"] += 1
    by(lambda i: (i.is_a(), i.Name) if i.Name and not i.is_a("IfcElement") else None, "name")
    return pairs, how, list(left.values()), list(right.values())


def shape_change(a, b):
    if a is None and b is None:
        return None
    if a is None or b is None:
        return "shape", "none" if a is None else "present", "none" if b is None else "present"
    size = np.sqrt(a[0])
    if abs(a[0] - b[0]) > TOLERANCE * size or abs(a[1] - b[1]) > TOLERANCE * a[0]:
        return ("shape", {"area_m2": round(a[0], 4), "volume_m3": round(a[1], 4)},
                {"area_m2": round(b[0], 4), "volume_m3": round(b[1], 4)})
    if np.abs(a[2] - b[2]).max() > TOLERANCE:
        return "position", [round(float(v), 4) for v in a[2]], [round(float(v), 4) for v in b[2]]
    if np.abs(a[3] - b[3]).max() > TOLERANCE * size:
        return "orientation", "as drawn before", "turned or mirrored in place"
    return None


def compare(old_path, new_path, geometry=True):
    old, new = Model(old_path, geometry), Model(new_path, geometry)
    pairs, how, gone, fresh = match(old, new)
    changes, moves = [], collections.Counter()
    for a, b in pairs:
        before, after = old.describe(a), new.describe(b)
        found = [(k, before.get(k), after.get(k)) for k in {**before, **after} if not same(before.get(k), after.get(k))]
        if geometry:
            moved = shape_change(old.shapes.get(a.GlobalId), new.shapes.get(b.GlobalId))
            if moved:
                found.append(moved)
                if moved[0] == "position":
                    moves[tuple(round(y - x, 2) for x, y in zip(moved[1], moved[2]))] += 1
        elif not a.is_a("IfcTypeObject"):
            p, q = old.place(a), new.place(b)
            if p is not None and q is not None and np.abs(p - q).max() > TOLERANCE:
                found.append(("position", [round(float(v), 4) for v in p], [round(float(v), 4) for v in q]))
        if found:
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
    if moves and moves.most_common(1)[0][1] > 0.8 * max(len(elements), 1):
        warnings.append(f"The whole model was shifted by {moves.most_common(1)[0][0]} m; this is one change, not many.")
    if old.factor["LENGTHUNIT"] != new.factor["LENGTHUNIT"]:
        warnings.append("The two files use different length units. Values were compared in SI units.")
    lost = collections.Counter(
        a.is_a() for a, b in pairs if a.GlobalId in old.shapes and b.GlobalId not in new.shapes)
    if lost:
        warnings.append(f"These had a shape in the old file and have none in the new one: {dict(lost)}")

    def facts(model):
        f = model.file
        conversion = f.by_type("IfcMapConversion") if f.schema != "IFC2X3" else []
        return {
            "file": os.path.basename(model.path), "schema": f.schema_identifier,
            "metres_per_length_unit": model.factor["LENGTHUNIT"], "written_by": f.header.file_name.originating_system,
            "exported": f.header.file_name.time_stamp, "elements": len(model.elements),
            "map_origin": [conversion[0].Eastings, conversion[0].Northings] if conversion else None,
        }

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
    what = collections.Counter(x["what"] for c in changes + on_types for x in c["changes"])
    kinds = collections.Counter()
    for fact, count in what.items():
        kinds[fact.split(".")[0]] += count
    return {
        "old": facts(old), "new": facts(new), "matched_by": dict(how),
        "added": len(fresh), "deleted": len(gone), "changed": len(changes), "unchanged": kept - len(changes),
        "added_by_class": dict(collections.Counter(i.is_a() for i in fresh).most_common()),
        "deleted_by_class": dict(collections.Counter(i.is_a() for i in gone).most_common()),
        "types": {"added": len(new_types), "deleted": len(old_types), "changed": len(on_types)},
        "changes_by_kind": dict(kinds.most_common()), "most_changed": dict(what.most_common(12)),
        "warnings": warnings,
        "not_compared": ["port connections", "schedules and costs", "colours and layers"]
        + ([] if geometry else ["shapes and opening sizes"]),
        "added_items": [brief(i) for i in fresh], "deleted_items": [brief(i) for i in gone],
        "changed_items": changes, "changed_types": on_types,
        "added_types": [brief(i) for i in new_types], "deleted_types": [brief(i) for i in old_types],
    }


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("old")
    parser.add_argument("new")
    parser.add_argument("--out", help="write every change to this JSON file")
    parser.add_argument("--no-geometry", action="store_true", help="faster; misses changed shapes and openings")
    parser.add_argument("--limit", type=int, default=10, help="how many of each kind to print")
    args = parser.parse_args()
    report = compare(args.old, args.new, not args.no_geometry)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1, default=str, ensure_ascii=False)
    for key in ("added_items", "deleted_items", "changed_items", "changed_types", "added_types", "deleted_types"):
        report[key] = report[key][: args.limit]
    print(json.dumps(report, indent=1, default=str, ensure_ascii=False))
