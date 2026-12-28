"""Find and remove personal and project data in an IFC file, then prove that it is gone.

    python anonymise.py scan  model.ifc [--out findings.json]
    python anonymise.py clean model.ifc shared.ifc [options]

scan changes nothing. It lists what clean would remove, and what only a person can judge.
clean writes a new file, opens it again and searches every string in it, and the raw text,
for each removed value. `still_present` must be empty.

Options for clean:
  --term "Lindenhof=Building A"  replace a word everywhere; repeat as needed (without = it becomes "removed")
  --property "Bearbeiter"        blank the value of every property with this name; repeat as needed
  --keep location,project        leave out groups: people, organisations, addresses, location, project, texts
  --new-ids                      give everything a new GlobalId; the old and new ids go to a file next to the output

Shapes, materials, types, quantities and all other properties are left alone.
"""

import argparse
import collections
import json
import os
import re
import sys

import ifcopenshell
import ifcopenshell.api.georeference
import ifcopenshell.api.pset
import ifcopenshell.guid
import ifcopenshell.util.element as element_util
import ifcopenshell.util.placement as placement_util
import ifcopenshell.util.unit as unit_util

GROUPS = ("people", "organisations", "addresses", "location", "project", "texts")
EMAIL = r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
PATH = r"(?:[A-Za-z]:\\|\\\\[\w.$-]+\\|/(?:Users|home|Volumes|mnt|media)/)[^'\"<>|]*"
PHONE = r"\+\d[\d ()/.-]{7,}\d"
TEXTS = {"e-mail": re.compile(EMAIL), "file path": re.compile(PATH), "phone": re.compile(PHONE)}
URL = re.compile(r"https?://[^\s'\"<>]+")
PERSONAL = re.compile(  # property names that tend to hold people, companies or places
    r"author|autor|bearbeit|gezeichnet|gepr[uü]ft|drawn|checked|approved|designer|planer|architekt|owner|"
    r"eigent[uü]mer|client|bauherr|auftraggeber|customer|kunde|tenant|mieter|contact|kontakt|phone|telefon|"
    r"mobil|mail|address|adresse|street|stra(ss|ß)e|company|firma|person|nutzer|user|login|employee", re.I)
GENERIC = {  # template text; replacing it everywhere would damage the file and protect nobody
    "default", "project", "projekt", "project name", "project number", "project status", "projektname",
    "projektnummer", "projektstatus", "projekt status", "projektadresse", "enter address here", "site", "building",
    "gebäude", "grundstück", "unknown", "undefined", "untitled", "nobody", "none", "user", "admin", "owner", "test",
    "germany", "deutschland", "usa", "united states", "the authorising person", "removed",
}


def text_slots(model):
    """Every place that holds free text: (entity, attribute index, name, value, write)."""
    for entity in model:
        for index in range(len(entity)):
            value = entity[index]
            if value is None or isinstance(value, (int, float)):
                continue
            name = entity.attribute_name(index)
            if name == "GlobalId":
                continue
            if isinstance(value, str):
                if entity.attribute_type(index) == "STRING":
                    yield entity, name, value, lambda new, e=entity, i=index: e.__setitem__(i, new)
            elif isinstance(value, ifcopenshell.entity_instance):
                if value.id() == 0 and isinstance(value.wrappedValue, str):
                    yield entity, name, value.wrappedValue, (
                        lambda new, e=entity, i=index, t=value.is_a(): e.__setitem__(i, model.create_entity(t, new)))
            elif isinstance(value, tuple) and value:
                for n, part in enumerate(value):
                    if isinstance(part, str) and "STRING" in entity.attribute_type(index):
                        yield entity, name, part, (
                            lambda new, e=entity, i=index, n=n: e.__setitem__(i, e[i][:n] + (new,) + e[i][n + 1:]))
                    elif isinstance(part, ifcopenshell.entity_instance) and part.id() == 0:
                        if isinstance(part.wrappedValue, str):
                            yield entity, name, part.wrappedValue, (
                                lambda new, e=entity, i=index, n=n, t=part.is_a(): e.__setitem__(
                                    i, e[i][:n] + (model.create_entity(t, new),) + e[i][n + 1:]))


def header_fields(model):
    h = model.header.file_name
    return {"author": list(h.author or ()), "organization": list(h.organization or ()),
            "authorization": [h.authorization or ""], "name": [h.name or ""],
            "originating_system": [h.originating_system or ""],
            "preprocessor_version": [h.preprocessor_version or ""],
            "description": list(model.header.file_description.description or ())}


def write_header(model, change):
    """Pass every text in the file header through `change`."""
    h = model.header.file_name
    for name in ("name", "authorization", "originating_system", "preprocessor_version"):
        setattr(h, name, change(getattr(h, name) or ""))
    h.author, h.organization = tuple(map(change, h.author or ())), tuple(map(change, h.organization or ()))
    description = model.header.file_description
    description.description = tuple(map(change, description.description or ()))


def by_type(model, name):
    try:
        return list(model.by_type(name))
    except RuntimeError:  # a class this schema does not have
        return []


def kept_developers(model):
    """Companies that only made the software. They identify nobody and help with bug reports."""
    people = {p.TheOrganization.id() for p in by_type(model, "IfcPersonAndOrganization")}
    makers = {a.ApplicationDeveloper.id() for a in by_type(model, "IfcApplication") if a.ApplicationDeveloper}
    return makers - people


def worth_hunting(value):
    value = (value or "").strip()
    return len(value) >= 4 and value.lower() not in GENERIC and not value.replace(" ", "").isdigit()


def collect(model):
    """What each group removes: group -> list of (where, value)."""
    found = collections.defaultdict(list)

    def note(group, entity, *names):
        for name in names:
            value = getattr(entity, name, None)
            for v in value if isinstance(value, tuple) else (value,):
                if v not in (None, "", " "):
                    found[group].append((f"{entity.is_a()}.{name}", v))

    for p in by_type(model, "IfcPerson"):
        note("people", p, "Id", "Identification", "FamilyName", "GivenName", "MiddleNames", "PrefixTitles", "SuffixTitles")
    software = kept_developers(model)
    for o in by_type(model, "IfcOrganization"):
        if o.id() not in software:
            note("organisations", o, "Id", "Identification", "Name", "Description")
    fields = header_fields(model)
    for key, group in (("author", "people"), ("organization", "organisations"), ("authorization", "people")):
        found[group] += [(f"header.{key}", v) for v in fields[key] if v.strip() and v.lower() not in GENERIC]
    if fields["name"][0].strip():
        found["project"].append(("header.name", fields["name"][0]))
    for a in by_type(model, "IfcPostalAddress"):
        note("addresses", a, "InternalLocation", "AddressLines", "PostalBox", "Town", "Region", "PostalCode", "Country")
    for a in by_type(model, "IfcTelecomAddress"):
        note("addresses", a, "TelephoneNumbers", "FacsimileNumbers", "ElectronicMailAddresses", "WWWHomePageURL",
             "PagerNumber", "MessagingIDs")
    for s in by_type(model, "IfcSite"):
        for name in ("RefLatitude", "RefLongitude", "RefElevation", "LandTitleNumber"):
            if getattr(s, name, None) is not None:
                found["location"].append((f"IfcSite.{name}", str(getattr(s, name))))
    for c in by_type(model, "IfcCoordinateOperation"):
        found["location"].append((c.is_a(), str([v for v in c if isinstance(v, (int, float))])))
    for c in by_type(model, "IfcCoordinateReferenceSystem"):
        found["location"].append((c.is_a(), c.Name))
    for s in by_type(model, "IfcPropertySet"):
        if (s.Name or "").lower() in ("epset_mapconversion", "epset_projectedcrs"):
            found["location"].append(("IfcPropertySet", s.Name))
    for cls in ("IfcProject", "IfcSite", "IfcBuilding"):
        for e in by_type(model, cls):
            note("project", e, "Name", "LongName", "Description", "Phase", "ObjectType")
    for entity, name, value, _ in text_slots(model):
        for label, pattern in TEXTS.items():
            for hit in pattern.findall(value):
                found["texts"].append((f"{entity.is_a()}.{name} ({label})", hit))
    return found


def to_decide(model):
    """Things that may identify someone. Only the user can say."""
    ask = collections.defaultdict(collections.Counter)
    for s in by_type(model, "IfcSpace"):
        for value in {s.Name, s.LongName} - {None, ""}:
            ask["room names"][value] += 1
    for p in by_type(model, "IfcPropertySingleValue"):
        if p.NominalValue is not None and isinstance(p.NominalValue.wrappedValue, str) and PERSONAL.search(p.Name or ""):
            if p.NominalValue.wrappedValue.strip():
                ask["properties that sound personal"][f"{p.Name} = {p.NominalValue.wrappedValue}"] += 1
    for cls in ("IfcActor", "IfcDocumentInformation", "IfcDocumentReference", "IfcWorkSchedule", "IfcWorkPlan",
                "IfcCostSchedule", "IfcProjectOrder", "IfcPermit"):
        for e in by_type(model, cls):
            for value in (getattr(e, "Name", None), getattr(e, "Location", None)):
                if value:
                    ask["documents, schedules, orders and actors"][f"{cls}: {value}"] += 1
    for entity, name, value, _ in text_slots(model):
        for url in URL.findall(value):
            ask["web addresses"][url] += 1
    metres = unit_util.calculate_unit_scale(model)
    far = 0.0
    for e in by_type(model, "IfcSite") + by_type(model, "IfcBuilding") + by_type(model, "IfcElement")[:200]:
        if getattr(e, "ObjectPlacement", None):
            far = max(far, abs(placement_util.get_local_placement(e.ObjectPlacement)[:3, 3] * metres).max())
    if far > 10_000:
        ask["the shapes themselves sit at map coordinates"][f"up to {far:,.0f} m from the origin"] += 1
    return {k: {"different_values": len(c), "most_common": [{"value": v, "times": n} for v, n in c.most_common(40)]}
            for k, c in ask.items()}


def scan(path):
    model = ifcopenshell.open(path)
    listed = {}
    for group, items in collect(model).items():
        counted = collections.Counter(items)
        listed[group] = [{"where": w, "value": v, "times": n} for (w, v), n in counted.most_common(40)]
    return {"file": path, "schema": model.schema, "clean_removes": listed, "you_decide": to_decide(model)}


def word(term):
    return re.compile(r"(?<!\w)" + re.escape(term.strip()) + r"(?!\w)", re.I)


def clean(path, output, terms=(), properties=(), keep=(), new_ids=False):
    if os.path.abspath(path) == os.path.abspath(output):
        raise SystemExit("Write to a new file; the original must stay as it is.")
    unknown = set(keep) - set(GROUPS)
    if unknown:
        raise SystemExit(f"Unknown group {sorted(unknown)}. Groups: {', '.join(GROUPS)}")
    model = ifcopenshell.open(path)
    before = {"elements": len(model.by_type("IfcElement")), "properties": len(model.by_type("IfcProperty"))}
    found = {group: items for group, items in collect(model).items() if group not in keep}
    removed = collections.Counter({group: len(items) for group, items in found.items()})

    if "people" not in keep:
        for n, p in enumerate(by_type(model, "IfcPerson"), start=1):
            for name in ("Id", "Identification", "GivenName", "MiddleNames", "PrefixTitles", "SuffixTitles"):
                if hasattr(p, name):
                    setattr(p, name, None)
            p.FamilyName = f"Person {n}"
        model.header.file_name.author = ("",)
        model.header.file_name.authorization = ""
    if "organisations" not in keep:
        software = kept_developers(model)
        for n, o in enumerate((o for o in by_type(model, "IfcOrganization") if o.id() not in software), start=1):
            for name in ("Id", "Identification", "Description"):
                if hasattr(o, name):
                    setattr(o, name, None)
            o.Name = f"Organisation {n}"
        model.header.file_name.organization = ("",)
    if "addresses" not in keep:
        addresses = by_type(model, "IfcAddress")
        for owner in {i.id(): i for a in addresses for i in model.get_inverse(a)}.values():
            for name in ("SiteAddress", "BuildingAddress", "Addresses"):
                if hasattr(owner, name):
                    setattr(owner, name, None)
        for a in addresses:
            if not model.get_total_inverses(a):
                model.remove(a)
    if "location" not in keep:
        for s in by_type(model, "IfcSite"):
            for name in ("RefLatitude", "RefLongitude", "RefElevation", "LandTitleNumber"):
                setattr(s, name, None)
        ifcopenshell.api.georeference.remove_georeferencing(model)
        for cls in ("IfcProject", "IfcSite", "IfcBuilding"):  # where IFC2X3 files keep it
            for e in by_type(model, cls):
                for name, values in element_util.get_psets(e, should_inherit=False).items():
                    if name.lower() in ("epset_mapconversion", "epset_projectedcrs"):
                        ifcopenshell.api.pset.remove_pset(model, product=e, pset=model.by_id(values["id"]))
    if "project" not in keep:
        for cls, label in (("IfcProject", "Project"), ("IfcSite", "Site"), ("IfcBuilding", "Building")):
            for n, e in enumerate(by_type(model, cls), start=1):
                for name in ("LongName", "Description", "Phase", "ObjectType"):
                    if hasattr(e, name):
                        setattr(e, name, None)
                e.Name = label if cls == "IfcProject" else f"{label} {n}"
        model.header.file_name.name = os.path.basename(output)
    if "texts" not in keep:  # the file name in the header is often a full path with someone's login in it
        model.header.file_name.name = re.split(r"[\\/]", model.header.file_name.name or "")[-1]

    # A removed name often appears again elsewhere, for example in a property or a room name.
    swaps = {}
    for group in ("people", "organisations", "addresses", "project"):
        for where, value in found.get(group, ()):
            if worth_hunting(value) and where != "header.name":
                swaps.setdefault(value.strip(), "removed")
    for term in terms:
        old, _, new = term.partition("=")
        swaps[old.strip()] = new.strip() or "removed"
    rules = [(word(old), new) for old, new in sorted(swaps.items(), key=lambda x: -len(x[0]))]
    if "texts" not in keep:
        rules = [(p, "removed") for p in TEXTS.values()] + rules
    wanted = {p.lower() for p in properties}

    def replace(text):
        for pattern, replacement in rules:
            text = pattern.sub(lambda _, r=replacement: r, text)
        return text

    hits = []
    for entity, name, value, write in text_slots(model):
        if wanted and name == "NominalValue" and (entity.Name or "").lower() in wanted:
            new = "removed"
            if worth_hunting(value):
                swaps.setdefault(value.strip(), "removed")
        else:
            new = replace(value)
        if new != value:
            hits.append((write, new, f"{entity.is_a()}.{name}"))
    for write, new, _ in hits:
        write(new)
    write_header(model, replace)

    ids = {}
    if new_ids:
        for root in by_type(model, "IfcRoot"):
            fresh = ifcopenshell.guid.new()
            ids[root.GlobalId], root.GlobalId = fresh, fresh
    model.write(output)
    if ids:
        with open(output + ".ids.json", "w", encoding="utf-8") as f:
            json.dump(ids, f, indent=0)

    # The proof: read the written file and look for everything that should be gone.
    gone = {v.strip() for group in found if group not in ("location", "texts") for _, v in found[group]}
    gone |= set(swaps) | {v for _, v in found.get("texts", ())}
    gone = {v for v in gone if worth_hunting(v) and v.lower() not in {s.lower() for s in swaps.values()}}
    check = ifcopenshell.open(output)
    strings = [(value, f"{entity.is_a()}.{name}") for entity, name, value, _ in text_slots(check)]
    strings += [(v, f"header.{name}") for name, values in header_fields(check).items() for v in values]
    with open(output, encoding="utf-8", errors="replace") as f:  # undo the encoding of umlauts and the like
        raw = re.sub(r"\\X2\\((?:[0-9A-F]{4})+)\\X0\\",
                     lambda m: bytes.fromhex(m.group(1)).decode("utf-16-be", "replace"), f.read())
    still, inside = {}, {}
    for value in sorted(gone):
        whole = word(value)
        places = sorted({where for text, where in strings if whole.search(text)})
        if places or whole.search(raw):
            still[value] = places[:5] or ["somewhere in the raw text"]
        elif len(value) >= 5:
            longer = sorted({where for text, where in strings if value.lower() in text.lower()})
            if longer:
                inside[value] = longer[:5]
    return {
        "written": output, "removed": dict(removed), "also_replaced_elsewhere": dict(
            collections.Counter(where for _, _, where in hits).most_common(12)),
        "still_present": still, "inside_longer_words": inside,
        "kept": sorted(keep), "ids_file": output + ".ids.json" if ids else None,
        "before": before,
        "after": {"elements": len(check.by_type("IfcElement")), "properties": len(check.by_type("IfcProperty"))},
        "you_decide": to_decide(check),
    }


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    look = commands.add_parser("scan")
    look.add_argument("model")
    look.add_argument("--out")
    wipe = commands.add_parser("clean")
    wipe.add_argument("model")
    wipe.add_argument("output")
    wipe.add_argument("--term", action="append", default=[])
    wipe.add_argument("--property", action="append", default=[])
    wipe.add_argument("--keep", default="")
    wipe.add_argument("--new-ids", action="store_true")
    args = parser.parse_args()
    if args.command == "scan":
        report = scan(args.model)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(report, f, indent=1, ensure_ascii=False)
    else:
        groups = tuple(g.strip() for g in args.keep.split(",") if g.strip())
        report = clean(args.model, args.output, args.term, args.property, groups, args.new_ids)
    print(json.dumps(report, indent=1, ensure_ascii=False))
    sys.exit(1 if report.get("still_present") else 0)
