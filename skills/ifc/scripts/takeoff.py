"""Quantity takeoff that checks the stored numbers against the shapes.

    python takeoff.py model.ifc IfcWall [--by type|storey|material] [--out rows.csv] [--limit 20]

Prints a JSON summary; --out writes one row per element. Read-only. All values are in
metres, square metres, cubic metres and kilograms, whatever units the file uses.

For every element it reads the stored quantities and measures the volume of the shape,
after openings are cut. It flags what cannot be right: a net value larger than the gross
one, a stored volume that disagrees with the shape, a zero. Exporters do write such
values, so read `flags` before quoting a total.
"""

import argparse
import collections
import csv
import json
import multiprocessing
import sys

import numpy as np

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element as element_util
import ifcopenshell.util.unit as unit_util

KERNEL = "hybrid-cgal-simple-opencascade"  # faster than the default, and right on open surface models
KINDS = {
    "IfcQuantityLength": "LENGTHUNIT", "IfcQuantityArea": "AREAUNIT",
    "IfcQuantityVolume": "VOLUMEUNIT", "IfcQuantityWeight": "MASSUNIT",
}
UNITS = {"LENGTHUNIT": "m", "AREAUNIT": "m2", "VOLUMEUNIT": "m3", "MASSUNIT": "kg"}
ADDS_UP = ("Area", "Volume", "Length", "Perimeter", "Weight")  # widths, heights and depths do not
FLAT = ("IfcWall", "IfcSlab", "IfcCovering", "IfcPlate", "IfcRoof")
DISAGREE = 0.05  # a stored volume further than this from the shape is flagged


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
            standard = each.Name.startswith("Qto_") or each.Name == "BaseQuantities"
            for quantity in each.Quantities or ():  # nested, per-material quantities are not totals
                kind = KINDS.get(quantity.is_a())
                if kind and (standard or quantity.Name not in found):
                    factor = si_factor(quantity.Unit) if quantity.Unit else factors[kind]
                    found[quantity.Name] = (quantity[3] * factor, UNITS[kind], each.Name)
    return found


def measure(model, elements):
    """GlobalId -> (volume in m3, smallest side of the shape in its own axes in m)."""
    shaped, found = [e for e in elements if e.Representation], {}
    if not shaped:
        return found
    settings = ifcopenshell.geom.settings()
    settings.set("circle-segments", 64)  # with the default, round shapes come out 2.5 % too small
    iterator = ifcopenshell.geom.iterator(
        settings, model, multiprocessing.cpu_count(), include=shaped, geometry_library=KERNEL
    )
    if not iterator.initialize():
        return found
    while True:
        shape = iterator.get()  # keep the shape alive while its geometry is read
        geometry = shape.geometry
        faces = np.array(geometry.faces, dtype=int).reshape(-1, 3)
        if len(faces):
            vertices = np.array(geometry.verts, dtype=float).reshape(-1, 3)
            t = vertices[faces] - vertices.mean(0)
            volume = abs(np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2])).sum() / 6)
            found[shape.guid] = (float(volume), float((vertices.max(0) - vertices.min(0)).min()))
        if not iterator.next():
            return found


def thickness(element, quantities, smallest, metres):
    """How thick a flat element is, and where that came from."""
    material = element_util.get_material(element, should_skip_usage=True)
    if material is not None and material.is_a("IfcMaterialLayerSet"):
        return sum(layer.LayerThickness for layer in material.MaterialLayers) * metres, "material layers"
    for name in ("Width", "Thickness", "Depth"):
        if quantities.get(name, (0,))[0] > 0:
            return quantities[name][0], f"stored {name}"
    return smallest, "smallest side of the shape"


def material_name(element):
    names = [m.Name for m in element_util.get_materials(element)]
    return " + ".join(dict.fromkeys(n or "unnamed" for n in names)) or "no material"


def check(quantities, volume):
    """What cannot be right about the stored numbers of one element."""
    value = lambda name: quantities.get(name, (None,))[0]
    wrong = []
    for what in ("Volume", "SideArea", "Area", "FloorArea"):
        gross, net = value("Gross" + what), value("Net" + what)
        if gross is not None and net is not None and net > gross * 1.001 + 1e-6:
            wrong.append(f"Net{what} is larger than Gross{what}")
    if volume:
        net, gross = value("NetVolume"), value("GrossVolume")
        if net is not None and abs(net - volume) > max(DISAGREE * volume, 1e-3):
            wrong.append("stored NetVolume disagrees with the shape")
        if gross is not None and gross > 3 * volume + 1e-3:
            wrong.append("stored GrossVolume is over 3 times the shape")
    for name, (amount, _, _) in quantities.items():
        if amount <= 0:
            wrong.append(f"stored {name} is zero or negative")
    return wrong


def takeoff(path, ifc_class, by="type"):
    model = ifcopenshell.open(path)
    factors = {kind: si_factor(unit_util.get_project_unit(model, kind)) for kind in UNITS}
    selected = [e for e in model.by_type(ifc_class) if not e.is_a("IfcFeatureElement")]
    ids = {e.GlobalId for e in selected}
    shapes = measure(model, selected)

    # A roof and its slabs, or a wall and its parts, must not be counted twice.
    inside, empty = set(), set()
    for element in selected:
        parent = element_util.get_aggregate(element)
        while parent is not None:
            if parent.GlobalId in ids:
                bare = parent.GlobalId not in shapes and not stored(parent, factors)
                (empty if bare else inside).add(parent.GlobalId if bare else element.GlobalId)
                break
            parent = element_util.get_aggregate(parent)
    counted = [e for e in selected if e.GlobalId not in inside | empty]

    rows, flags, sources, methods = [], collections.defaultdict(list), collections.Counter(), collections.Counter()
    for element in counted:
        quantities = stored(element, factors)
        volume, smallest = shapes.get(element.GlobalId, (None, None))
        type_, storey = element_util.get_type(element), element_util.get_container(element)
        row = {
            "GlobalId": element.GlobalId, "class": element.is_a(), "name": element.Name,
            "type": type_.Name if type_ else "no type", "storey": storey.Name if storey else "no storey",
            "material": material_name(element),
        }
        row.update({f"stored {name}": round(v[0], 6) for name, v in quantities.items()})
        if volume is not None:
            row["measured Volume"] = round(volume, 6)
            if any(element.is_a(c) for c in FLAT):
                thick, how = thickness(element, quantities, smallest, factors["LENGTHUNIT"])
                if thick > 1e-4:
                    row["measured Area"] = round(volume / thick, 6)
                    methods[f"volume / thickness, thickness from {how}"] += 1
        wrong = check(quantities, volume)
        row["flags"] = "; ".join(wrong)
        for w in wrong:
            flags[w].append(element.GlobalId)
        for name in {v[2] for v in quantities.values()}:
            sources[name] += 1
        rows.append(row)

    names = [n for n in dict.fromkeys(k for r in rows for k in r) if n.startswith(("stored ", "measured "))]
    adds = [n for n in names if n.endswith(ADDS_UP) and "CrossSection" not in n]

    def total(group):
        out = {}
        for name in adds:
            values = [r[name] for r in group if name in r]
            if values:
                out[name] = {"total": round(sum(values), 3), "from": len(values)}
        return out

    ranges = {}
    for name in [n for n in names if n not in adds]:
        values = [r[name] for r in rows if name in r]
        ranges[name] = {"min": round(min(values), 4), "max": round(max(values), 4), "from": len(values)}
    groups = collections.defaultdict(list)
    for r in rows:
        groups[r[by]].append(r)
    notes = []
    if inside:
        notes.append(f"{len(inside)} parts are left out because the element they belong to is counted")
    if empty:
        notes.append(f"{len(empty)} assemblies without a shape are left out because their parts are counted")
    if rows and not sources:
        notes.append("no stored quantities: every number here was measured from the shapes")
    without = sum("measured Volume" not in r for r in rows)
    if without:
        notes.append(f"{without} of {len(rows)} elements have no shape to measure")
    return rows, {
        "file": path, "class": ifc_class, "elements": len(rows), "units": ", ".join(UNITS.values()),
        "totals": total(rows), "ranges": ranges, "by": by,
        "groups": [{by: key, "count": len(g), **total(g)} for key, g in sorted(groups.items(), key=lambda x: -len(x[1]))],
        "stored_in": dict(sources.most_common()), "measured_area_method": dict(methods),
        "flags": {w: {"count": len(g), "sample": g[:5]} for w, g in sorted(flags.items(), key=lambda x: -len(x[1]))},
        "notes": notes,
    }


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("model")
    parser.add_argument("ifc_class")
    parser.add_argument("--by", choices=("type", "storey", "material"), default="type")
    parser.add_argument("--out", help="write one row per element to this CSV file")
    parser.add_argument("--limit", type=int, default=20, help="how many groups to print")
    args = parser.parse_args()
    table, report = takeoff(args.model, args.ifc_class, args.by)
    if args.out:
        columns = list(dict.fromkeys(k for r in table for k in r if k != "flags")) + ["flags"]
        with open(args.out, "w", newline="", encoding="utf-8-sig") as f:  # the mark makes Excel read umlauts
            writer = csv.DictWriter(f, columns)
            writer.writeheader()
            writer.writerows(table)
    report["groups_not_shown"] = max(0, len(report["groups"]) - args.limit)
    report["groups"] = report["groups"][: args.limit]
    print(json.dumps(report, indent=1, ensure_ascii=False))
