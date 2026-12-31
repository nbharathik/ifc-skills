"""Find and remove personal and project data in an IFC file, then prove that it is gone.

    python anonymise.py scan  model.ifc [--out findings.json]
    python anonymise.py clean model.ifc shared.ifc [options]

scan changes nothing. It lists what clean would remove, and what would be left for a person
to judge. clean writes a new file, opens it again and searches every string in it, and the
raw text, for each removed name. `still_present` must be empty. What else may identify
someone and is still in the file is listed in `you_decide`, also short names, postal codes
and single words of a removed name, which are too risky to replace everywhere.

Options for clean:
  --term "Lindenhof=Building A"  replace a word everywhere; repeat as needed (without = it becomes "removed")
  --property "Bearbeiter"        blank the value of every property with this name; repeat as needed
  --keep location,project        leave out groups: people, organisations, addresses, location, project, texts
  --new-ids                      give everything a new GlobalId; the old and new ids go to a file next to the output
  --replace                      write over an earlier clean copy
  --out report.json              write the whole report to a file; the printed one shows 40 values per list

Shapes, materials, types, quantities and all other properties are left alone.
"""

import argparse
import collections
import functools
import json
import os
import re
import sys
import unicodedata
import uuid

import ifcopenshell
import ifcopenshell.api.georeference
import ifcopenshell.api.pset
import ifcopenshell.guid
import ifcopenshell.util.element as element_util
import ifcopenshell.util.unit as unit_util

GROUPS = ("people", "organisations", "addresses", "location", "project", "texts")
PLACE = {"IfcSite": ("RefLatitude", "RefLongitude", "RefElevation", "LandTitleNumber"),
         "IfcBuilding": ("ElevationOfRefHeight", "ElevationOfTerrain")}
TEXTS = (  # removed from any text; with a group, only the group is
    ("e-mail", re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[^\W\d_]{2,}")),  # not 12@12.5, as of bars
    ("file path", re.compile(r"(?:\b(?i:file|smb):/{2,}[^\s'\"<>|/]*/|(?<!\w)[A-Za-z]:[\\/](?!/)|\\\\[\w.$-]+\\|"
                             r"(?<!\w)/(?:Users|home|Volumes|mnt|media)/)[^'\"<>|]*")),
    ("phone", re.compile(  # not a level, +3.50 (115.20), and not layers, 240+115 (0.24)
        r"(?<!\d)\+(?!\d{1,3}\.\d{1,3}(?![\d.]| ?\d{4}))\d[\d ()/.-]{7,}\d")),
    ("phone", re.compile(r"\b(?:tel|fon|phone|telefon|telefax|fax|handy|mobile?(?=[ .:]*\(?0))\b[ .:]*"
                         r"(\(?\d[\d ()/.-]{4,}\d)", re.I)),
)
LOCAL_PHONE = re.compile(r"(?<![\w.,+/-])\(?0\d{1,5}\)?[ /-]{1,3}\d[\d /-]{4,}\d(?!\w)|"
                         r"(?<![\w-])\(?\d{3}\)?[ -]\d{3}-\d{4}(?![\w-])")
DATE = re.compile(r"\d{1,4}[-/ ]\d{1,2}[-/ ]\d{1,4}")
GUID = re.compile(r"(?<![\w$])[0-3][\w$]{21}(?![\w$])|"  # an element id as IFC writes it, or as a UUID
                  r"(?<!\w)[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}(?!\w)", re.I | re.A)
SHAPE_NAMES = ("ContextIdentifier", "ContextType", "RepresentationIdentifier", "RepresentationType")  # fixed words
URL = re.compile(r"(?:https?|s?ftp)://[^\s'\"<>]+|\bwww\.[\w-]+\.[^\s'\"<>]+")
VALUES = ("NominalValue", "EnumerationValues", "ListValues", "DefiningValues", "DefinedValues",
          "UpperBoundValue", "LowerBoundValue", "SetPointValue")
PERSONAL = re.compile(  # property names that tend to hold people, companies, places or the project
    r"author|autor|verfasser|ersteller|(erstellt|ge[aä]ndert|freigegeben) von|(^|ed |en |wn )by\b|bearbeit(er|et)|"
    r"gezeichnet|gepr[uü]ft|drawn|checked|approved|designer|planer|archite[ck]t(?!ur)|engineer(?!ed)|ingenieur|owner|"
    r"eigent[uü]mer|client|bauherr|auftraggeber|auftragnehmer|contractor|customer|\bkunde|tenant|mieter|contact|"
    r"kontakt|ansprech|zust[aä]ndig|verantwortlich|responsible|(?<!per )(?<!pro )\bperson\b|personal ?n|nutzer|\buser|"
    r"login|employee|mitarbeiter|initials|k[uü]rzel|phone|telefon|telefax|\bfax\b|\bmobil(?!iar)|mail|"
    r"address|adresse|anschrift|street|strasse(\b|nn)|\bplz\b|postleitzahl|post ?code|postal|\bzip\b|\bcity\b|"
    r"\btown\b|\bort\b|gemeinde|baustelle|site name|company|(?<!con)firm(a|en)|unternehmen|organi[sz]ation|"
    r"b[uü]ro\b|proje[ck]t(?!io|ie|ed|s\b)|bauvorhaben|building name|geb[aä]ude ?(name|bezeichnung)|"
    r"latitude|longitude|breitengrad|l[aä]ngengrad|rechtswert|hochwert|easting|northing|ostwert|nordwert|"
    r"[ck]oordinate|\bgps\b|gemarkung|flurst|parcel|grundbuch|grundst[uü]ck|katast|cadast|land ?title")
GENERIC = set(  # template text; replacing it everywhere would damage the file and protect nobody
    "|default|project|projekt|project name|project number|project status|projektname|projektnummer|projektstatus|"
    "projekt status|projektadresse|project information|projektinformationen|issue date|enter address here|"
    "geben sie die adresse hier ein|address|adresse|street|strasse|city|town|stadt|ort|phone|telefon|telefax|"
    "fax|e mail|email|company|firma|name|site|building|house|home|gebäude|haus|grundstück|unknown|undefined|"
    "untitled|nobody|none|user|admin|owner|client|author|autor|verfasser|bauherr|auftraggeber|test|template|"
    "germany|deutschland|usa|united states|the authorising person|removed|"
    "yes|no|true|false|ja|nein|wahr|falsch|open|closed|offen|geschlossen|pending|ausstehend|approved|freigegeben|"
    "checked|geprüft|draft|entwurf|kein|keine|keiner|n a|not applicable|nicht relevant|nicht zutreffend".split("|"))
COMMON = set(  # words of a name that say nothing on their own
    "gmbh|ggmbh|mbh|inc|ltd|llc|limited|company|corporation|group|gruppe|partner|partners|und|and|the|for|für|von|"
    "der|die|das|architekt|architekten|architekturbüro|architect|architects|architecture|architektur|ingenieur|"
    "ingenieure|ingenieurbüro|engineer|engineers|engineering|planung|planungsbüro|design|consulting|bau|büro|office|"
    "bim|road|weg|platz|neubau|umbau|anbau|apartment|apartments|school|schule|halle|hall|main|new|model|"
    "modell".split("|"))
ORDINARY = GENERIC | COMMON
Slot = collections.namedtuple("Slot", "entity index part value attribute property")
CENTRAL = ("IfcProject", "IfcSite", "IfcBuilding", "IfcFacility")  # from IFC4X3 on also bridges, roads and railways
FREE_TEXT = ("Description", ".Purpose", ".IntendedUse", ".Scope", ".WorkMethod", ".Specification", ".UserDefinedRole",
             ".Literal")
NOT_LISTED = ("All other text is searched for the removed names, but not listed: names of storeys, elements, types, "
              "materials, layers, systems, tasks and classifications, tags, the file header and so on. Not looked at: "
              "numbers in quantities and in properties with a neutral name, dates, pictures, linked files and the "
              "shapes themselves.")


def plain(text):
    """'ClientName', 'client_name' and 'Client  name' all read as 'client name'."""
    return re.sub(r"[\W_]+", " ", re.sub(r"(?<=[a-zäöüß])(?=[A-ZÄÖÜ])", " ", text or "")).strip().casefold()


def composed(text):
    """macOS writes an umlaut as two characters."""
    return unicodedata.normalize("NFC", text)


def fold(text):
    """'Müller', 'Mueller' and 'MÜLLER' are one name, and so are 'Groß' and 'GROSS'."""
    return composed(text).casefold().translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue"}))


def spelled(term):
    """A pattern that finds a name in every spelling."""
    pattern = re.escape(fold(term.strip()))
    for two, one in (("ae", "ä"), ("oe", "ö"), ("ue", "ü"), ("ss", "ß")):
        pattern = pattern.replace(two, f"(?:{two}|{one})")
    return f"(?i:{pattern})"


def words(*patterns):
    """Whole words only. An underscore ends a word, as in 'Mueller_Wand_24'."""
    return re.compile(rf"(?<![^\W_])(?:{'|'.join(patterns)})(?![^\W_])")


def generic(value):
    """Template text such as "Project Name" or "Building 2", or an answer such as "Yes"."""
    return re.sub(r"(?<=\D) ?\d+$", "", plain(str(value))) in GENERIC


@functools.lru_cache(maxsize=None)
def placeholder(name, value):
    """A property nobody filled in: a template word, zero, or "Firma 1" in "Verfasser Firma 1"."""
    return not value or generic(value) or f" {plain(str(value))} " in f" {plain(name)} "


@functools.lru_cache(maxsize=None)
def personal(name):
    """Does a property with this name tend to hold people, companies, places or the project?"""
    return bool(PERSONAL.search(plain(name)))


def slots(model):
    """Every place that holds free text, and every value of a property, also when it is a number. `part` is the
    position in a list, `attribute` reads "IfcWall.Name", `property` is the name of the property for its values."""
    schema = ifcopenshell.ifcopenshell_wrapper.schema_by_name(model.schema_identifier)
    for cls in model.types():
        free = [(index, attribute.name())
                for index, attribute in enumerate(schema.declaration_by_name(cls).all_attributes())
                if attribute.name() not in ("GlobalId", *SHAPE_NAMES)
                and any(kind in str(attribute.type_of_attribute()) for kind in ("<string", "<select"))]
        entities = model.by_type(cls, include_subtypes=False) if free else ()
        has_values = bool(entities) and entities[0].is_a("IfcProperty")
        for entity in entities:
            for index, name in free:
                is_value = has_values and name in VALUES
                value = entity[index]
                for part, each in enumerate(value) if isinstance(value, tuple) else ((None, value),):
                    if isinstance(each, ifcopenshell.entity_instance):
                        each = each.wrappedValue if each.id() == 0 else None
                    number = is_value and isinstance(each, (int, float)) and not isinstance(each, bool)
                    if isinstance(each, str) or number:
                        prop = composed(entity.Name or "") if is_value else None
                        yield Slot(entity, index, part, each if number else composed(each), f"{cls}.{name}", prop)


def put(model, slot, text):
    """Write a text to a place that slots found. A number becomes a label."""
    old = slot.entity[slot.index]
    new, before = text, old if slot.part is None else old[slot.part]
    if isinstance(before, ifcopenshell.entity_instance):
        new = model.create_entity(before.is_a() if isinstance(before.wrappedValue, str) else "IfcLabel", text)
    slot.entity[slot.index] = new if slot.part is None else old[:slot.part] + (new,) + old[slot.part + 1:]


def header_fields(model):
    h = model.header.file_name
    fields = {"author": h.author, "organization": h.organization, "authorization": [h.authorization], "name": [h.name],
              "originating_system": [h.originating_system], "preprocessor_version": [h.preprocessor_version],
              "description": model.header.file_description.description}
    return {name: [composed(text or "") for text in texts or ()] for name, texts in fields.items()}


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


def central(model):
    """The project, its sites, and what is built there."""
    return list(dict.fromkeys(e for cls in CENTRAL for e in by_type(model, cls)))  # a building is also a facility


def kept_developers(model):
    """Companies that only made the software. They identify nobody and help with bug reports."""
    people = {p.TheOrganization.id() for p in by_type(model, "IfcPersonAndOrganization")}
    makers = {a.ApplicationDeveloper.id() for a in by_type(model, "IfcApplication") if a.ApplicationDeveloper}
    return makers - people


def programs(model):
    """Names of the software and of the companies that only made it."""
    names = {a.ApplicationFullName for a in by_type(model, "IfcApplication")}
    return {composed(name) for name in names | {model.by_id(i).Name for i in kept_developers(model)} if name}


def central_properties(model):
    """Property id -> class, for every property on the project, the site and the building."""
    found = {}

    def walk(cls, properties):
        for p in properties or ():
            found[p.id()] = cls
            walk(cls, getattr(p, "HasProperties", None))

    for e in central(model):
        for relation in getattr(e, "IsDefinedBy", ()):
            if relation.is_a("IfcRelDefinesByProperties"):
                definition = relation.RelatingPropertyDefinition
                for each in definition if isinstance(definition, tuple) else (definition,):
                    walk(e.is_a(), getattr(each, "HasProperties", None))
    return found


def hits(pattern, text):
    return [m[1 if pattern.groups else 0] for m in pattern.finditer(text)]


def local_phones(text):
    return [n for n in (m[0] for m in LOCAL_PHONE.finditer(text))
            if 7 <= sum(c.isdigit() for c in n) <= 15 and not DATE.fullmatch(n)]


def long_number(value):
    """A postal code, a coordinate or a project number, but not a count."""
    return sum(c.isdigit() for c in str(value)) >= 4


def tells(where):
    """Phase, type, status, date and country go from their own field; elsewhere they are ordinary words."""
    return not where.endswith((".Phase", ".ObjectType", ".Country", "Titles", "header.name")) and not re.search(
        r"status|date|datum|phase|description|beschreibung$|typ$|type$|art$", plain(where.split(".")[-1]))


def hunt(values, software, kept=()):
    """Removed values that can be replaced wherever they appear, and those that can only be looked for: short names,
    plain numbers, ordinary words, names of the software or in a kept group, and the single words of a longer name."""
    replace, look = set(), set()
    for value in {composed(str(v)).strip() for v in values if not generic(v)}:
        single = {w for w in plain(value).split() if len(w) > 1 and not w.isdigit()}
        number = re.fullmatch(r"[+-]?[\d ]+(?:[.,]\d+)?", value)
        if (len(value) >= 4 and not number and not (single and single <= ORDINARY) and fold(value) not in kept
                and not any(words(spelled(value)).search(name) for name in software)):
            replace.add(value)
        elif long_number(value) if number else re.search(r"[^\W\d_]{2}", value):
            look.add(value)
        parts = re.findall(r"[^\W\d_]{3,}", TEXTS[0][1].sub("", URL.sub("", value)))
        look |= {w for w in parts if (w[0].isupper() or value.islower()) and w.casefold() not in ORDINARY}
    return replace, sorted(look - replace)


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
        note("people", p, "Id", "Identification", "FamilyName", "GivenName", "MiddleNames", "PrefixTitles",
             "SuffixTitles")
    software = kept_developers(model)
    for o in by_type(model, "IfcOrganization"):
        if o.id() not in software:
            note("organisations", o, "Id", "Identification", "Name", "Description")
    fields = header_fields(model)
    for key, group in (("author", "people"), ("organization", "organisations"), ("authorization", "people")):
        found[group] += [(f"header.{key}", v) for v in fields[key] if not generic(v)]
    if fields["name"][0].strip():
        found["project"].append(("header.name", fields["name"][0]))
    for a in by_type(model, "IfcPostalAddress"):
        note("addresses", a, "InternalLocation", "AddressLines", "PostalBox", "Town", "Region", "PostalCode", "Country")
    for a in by_type(model, "IfcTelecomAddress"):
        note("addresses", a, "TelephoneNumbers", "FacsimileNumbers", "ElectronicMailAddresses", "WWWHomePageURL",
             "PagerNumber", "MessagingIDs")
    for cls, names in PLACE.items():
        for e in by_type(model, cls):
            for name in names:
                if getattr(e, name) is not None:
                    found["location"].append((f"{cls}.{name}", str(getattr(e, name))))
    for c in by_type(model, "IfcCoordinateOperation"):
        found["location"].append((c.is_a(), str([v for v in c if isinstance(v, (int, float))])))
    for c in by_type(model, "IfcCoordinateReferenceSystem"):
        found["location"].append((c.is_a(), c.Name))
    for c in by_type(model, "IfcWellKnownText"):  # IFC4X3: the same as a text
        note("location", c, "WellKnownText")
    for s in by_type(model, "IfcPropertySet"):
        if (s.Name or "").lower() in ("epset_mapconversion", "epset_projectedcrs"):
            found["location"].append(("IfcPropertySet", s.Name))
    for e in central(model):
        note("project", e, "Name", "LongName", "Description", "Phase", "ObjectType")
    properties = central_properties(model)
    for slot in slots(model):
        if slot.property is not None and slot.entity.id() in properties:
            if personal(slot.property) and not placeholder(slot.property, slot.value):
                found["project"].append((f"{properties[slot.entity.id()]} property.{slot.property}", slot.value))
        for label, pattern in TEXTS if isinstance(slot.value, str) else ():
            for hit in hits(pattern, slot.value):
                found["texts"].append((f"{slot.attribute} ({label})", hit))
    return found


def counted(values):
    return {"different_values": len(values), "most_common": [{"value": v, "times": n} for v, n in values.most_common()]}


def to_decide(model, look=()):
    """What may identify someone and is still in the file, and the names of all other properties that hold text."""
    ask = collections.defaultdict(collections.Counter)
    texts, others, properties = collections.Counter(), set(), central_properties(model)
    for slot in slots(model):
        value, name = slot.value, slot.property
        if isinstance(value, str):
            texts[value] += 1
        if name is not None:
            if placeholder(name, value):
                continue
            if personal(name):
                ask["properties that sound personal"][f"{name} = {value}"] += 1
            elif slot.entity.id() in properties and (isinstance(value, str) or long_number(value)):
                ask["other values on the project, site and building"][f"{name} = {value}"] += 1
            elif isinstance(value, str) and (re.search(r"[^\W\d_]{2}", value) or long_number(value)):
                others.add(name or "(no name)")
        elif value.strip() and slot.attribute.endswith(FREE_TEXT):
            if slot.attribute.endswith(".Literal"):
                ask["texts drawn in the model"][value] += 1
            elif not slot.attribute.startswith(("IfcRel", "IfcQuantity", "IfcPhysical", "IfcDistributionPort")):
                ask["descriptions"][value] += 1
    for header in header_fields(model).values():
        texts.update(header)
    for name in programs(model):
        del texts[name]
    named = collections.defaultdict(collections.Counter)
    clue = words(*(re.escape(w) if len(w) < 4 else spelled(w) for w in look))
    for text, times in texts.items():
        for hit in {fold(m[0]) for m in clue.finditer(text)} if look else ():
            named[hit][text] += times
        for number in local_phones(text):
            ask["numbers that look like a local phone number"][number] += times
        for url in URL.findall(text):
            if "//removed" not in url:
                ask["web addresses"][url] += times
    for cls, label in (("IfcSpace", "room names"), ("IfcZone", "zone names")):
        for s in by_type(model, cls):
            for value in {s.Name, getattr(s, "LongName", None)} - {None, ""}:
                ask[label][value] += 1
    for cls in ("IfcActor", "IfcDocumentInformation", "IfcDocumentReference", "IfcWorkSchedule", "IfcWorkPlan",
                "IfcCostSchedule", "IfcProjectOrder", "IfcPermit"):
        for e in by_type(model, cls):
            for value in (getattr(e, "Name", None), getattr(e, "Location", None)):
                if value:
                    ask["documents, schedules, orders and actors"][f"{cls}: {value}"] += 1
    far = farthest_point(model)
    if far > 10_000:
        ask["the shapes themselves sit at map coordinates"][f"up to {far:,.0f} m from the origin"] += 1
    result = {label: counted(values) for label, values in ask.items()}
    if named:
        often = sorted(named, key=lambda w: -sum(named[w].values()))
        result["parts of removed names in other texts"] = {"different_values": len(named), "most_common": [
            {"value": w, "times": sum(named[w].values()), "for_example": [t[:120] for t, _ in named[w].most_common(3)]}
            for w in often]}
    return result, sorted(others)


def farthest_point(model):
    """The largest coordinate in the file in metres, be it in a placement, a shape or a grid."""
    def points():
        for point in by_type(model, "IfcCartesianPoint"):
            yield point.Coordinates
        for name in ("IfcCartesianPointList2D", "IfcCartesianPointList3D"):
            for each in by_type(model, name):
                yield from each.CoordList

    return max((abs(c) for p in points() for c in p), default=0.0) * unit_util.calculate_unit_scale(model)


def exchanged(text, ids):
    """A text with the new ids in place of the old ones. ArchiCAD writes them as a UUID into the tag and a property,
    Revit writes two at a time into the name of a connection."""
    def new(match):
        old = match[0]
        if len(old) == 22:
            return ids.get(old, old)
        short = ifcopenshell.guid.compress(old.replace("-", "").lower())
        fresh = str(uuid.UUID(ifcopenshell.guid.expand(ids[short]))) if short in ids else old
        return fresh.upper() if old.isupper() else fresh

    return GUID.sub(new, text) if len(text) >= 22 else text


def wash(model, terms=(), properties=(), keep=()):
    """Remove everything that can be removed without asking, in memory. Returns what was found and replaced."""
    found = collect(model)
    kept = {fold(str(value)) for group in ("people", "organisations", "addresses") if group in keep
            for _, value in found[group]}  # stays where it is, also if the building has it in a property
    found["texts"] = [(where, value) for where, value in found["texts"] if fold(value) not in kept]
    found = {group: items for group, items in found.items() if items and group not in keep}
    cleared = central_properties(model) if "project" not in keep else {}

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
        for cls, names in PLACE.items():
            for e in by_type(model, cls):
                for name in names:
                    setattr(e, name, None)
        ifcopenshell.api.georeference.remove_georeferencing(model)
        for cls in ("IfcWellKnownText", "IfcCoordinateOperation", "IfcCoordinateReferenceSystem"):
            for left in by_type(model, cls):  # such as degrees of latitude in IFC4X3
                model.remove(left)
        # A model that was moved to the origin can still hold its old place, in a placement that nothing uses any more.
        for unused in [e for cls in ("IfcObjectPlacement", "IfcPlacement", "IfcPoint", "IfcCartesianPointList")
                       for e in by_type(model, cls) if not model.get_total_inverses(e)]:
            element_util.remove_deep2(model, unused)
        for e in central(model):  # where IFC2X3 files keep it
            for name, values in element_util.get_psets(e, should_inherit=False).items():
                if name.lower() in ("epset_mapconversion", "epset_projectedcrs"):
                    ifcopenshell.api.pset.remove_pset(model, product=e, pset=model.by_id(values["id"]))
    if "project" not in keep:
        numbers = collections.Counter()
        for e in central(model):
            for name in ("LongName", "Description", "Phase", "ObjectType"):
                if hasattr(e, name):
                    setattr(e, name, None)
            label = e.is_a().removeprefix("Ifc")
            numbers[label] += 1
            e.Name = label if label == "Project" else f"{label} {numbers[label]}"
        model.header.file_name.name = ""
    if "texts" not in keep:  # the file name in the header is often a full path with someone's login in it
        model.header.file_name.name = re.split(r"[\\/]", model.header.file_name.name or "")[-1]

    # A removed name often appears again elsewhere, for example in a property or a room name.
    wanted = {composed(name).casefold(): f"--property {name}" for name in properties}
    values = [v for group in ("people", "organisations", "addresses", "project")
              for where, v in found.get(group, ()) if tells(where)]
    if wanted:
        values += [s.value for s in slots(model) if s.property is not None and s.property.casefold() in wanted]
    replace, look = hunt(values, programs(model), kept)
    swaps, asked, term_of = dict.fromkeys(replace, "removed"), dict.fromkeys(wanted.values(), 0), {}
    for term in terms:
        old, _, new = (part.strip() for part in term.partition("="))
        gone_with_field = [v for items in found.values() for _, v in items if words(spelled(old)).search(str(v))]
        asked[f"--term {old}"] = len(gone_with_field)
        term_of[fold(old)] = f"--term {old}"
        swaps = {name: text for name, text in swaps.items() if fold(name) != fold(old)}
        if new != old:  # the same word on both sides leaves it alone
            swaps[old] = new or "removed"
    news = {fold(old): new for old, new in swaps.items()}
    names = words(*map(spelled, sorted(swaps, key=len, reverse=True)))
    elsewhere = collections.Counter()

    @functools.lru_cache(maxsize=None)
    def washed(text):
        """The text without everything that has to go, and what was replaced in it."""
        for _, pattern in TEXTS if "texts" not in keep else ():
            text = pattern.sub(lambda m, g=1 if pattern.groups else 0: (
                m[0] if fold(m[g]) in kept else m[0].replace(m[g], "removed")), text)
        replaced = [m[0] for m in names.finditer(text)] if swaps else []
        return names.sub(lambda m: news.get(fold(m[0]), "removed"), text) if replaced else text, replaced

    def change(text):
        text, replaced = washed(composed(text))
        for name in replaced:
            elsewhere[name] += 1
            if fold(name) in term_of:
                asked[term_of[fold(name)]] += 1
        return text

    writes = []
    for slot in slots(model):
        name, value = slot.property, slot.value
        option = wanted.get(name.casefold()) if wanted and name is not None else None
        if option:
            asked[option] += 1
        if option or (name is not None and slot.entity.id() in cleared
                      and personal(name) and not placeholder(name, value)):
            new = "removed"
        else:
            new = change(value) if isinstance(value, str) else value
        if new != value:
            writes.append((slot, new))
    for slot, new in writes:
        put(model, slot, new)
    write_header(model, change)
    return found, swaps, look, elsewhere, asked


def scan(path):
    model = load(path)
    schema = model.schema
    found, _, look, _, _ = wash(model)  # in memory only, to see what would be left
    decide, others = to_decide(model, look)
    listed = {}
    for group, items in found.items():
        items = collections.Counter(items).most_common()
        listed[group] = [{"where": where, "value": value, "times": n} for (where, value), n in items]
    return {"file": path, "schema": schema, "clean_removes": listed, "you_decide": decide,
            "names_of_other_text_properties": others, "software_stays": sorted(programs(model)),
            "not_listed": NOT_LISTED}


def clean(path, output, terms=(), properties=(), keep=(), new_ids=False, replace=True):
    if not output.lower().endswith(".ifc") or os.path.exists(output) and os.path.samefile(path, output):
        raise SystemExit("Write the clean model to a new .ifc file; the original must stay as it is.")
    if os.path.exists(output) and not replace:
        raise SystemExit(f"{output} exists. Choose another name, or add --replace if it is an earlier clean copy.")
    unknown = set(keep) - set(GROUPS)
    if unknown:
        raise SystemExit(f"Unknown group {sorted(unknown)}. Groups: {', '.join(GROUPS)}")
    if any(not term.partition("=")[0].strip() for term in terms):
        raise SystemExit('A --term starts with the word to replace: --term "old=new"')
    model = load(path)
    before = {"elements": len(model.by_type("IfcElement")), "properties": len(model.by_type("IfcProperty"))}
    found, swaps, look, elsewhere, asked = wash(model, terms, properties, keep)
    if "project" not in keep:
        model.header.file_name.name = os.path.basename(output)

    ids = {}
    if new_ids:
        for root in by_type(model, "IfcRoot"):
            fresh = ifcopenshell.guid.new()
            ids[root.GlobalId], root.GlobalId = fresh, fresh
        for slot in [s for s in slots(model) if isinstance(s.value, str) and exchanged(s.value, ids) != s.value]:
            put(model, slot, exchanged(slot.value, ids))
    model.write(output)
    if ids:
        with open(output + ".ids.json", "w", encoding="utf-8") as f:
            json.dump(ids, f, indent=0)

    # The proof: read the written file and look for everything that should be gone.
    stays = {fold(new) for new in swaps.values()}
    gone = {v for v in {*swaps, *(v for _, v in found.get("texts", ()))} if v.strip() and fold(v) not in stays}
    check = ifcopenshell.open(output)
    strings = collections.defaultdict(set)
    for slot in slots(check):
        strings[str(slot.value)].add(slot.attribute)
    for name, values in header_fields(check).items():
        for value in values:
            strings[value].add(f"header.{name}")
    with open(output, encoding="utf-8", errors="replace") as f:  # undo the encoding of umlauts and the like
        raw = composed(re.sub(r"\\X2\\((?:[0-9A-F]{4})+)\\X0\\",
                              lambda m: bytes.fromhex(m.group(1)).decode("utf-16-be", "replace"), f.read()))
    # Not a name: part of an id, or a fixed word such as "Axis" that says what a shape is for.
    raw = re.sub(r"IFC\w*REPRESENTATION\w*\([^;]*;", "", GUID.sub("", raw))
    everything, folded = fold("\n".join([raw, *strings])), {text: fold(text) for text in strings}
    still, inside = {t: sorted(where)[:5] for t, where in strings.items() if ids and exchanged(t, ids) != t}, {}
    for value in sorted(v for v in {*gone, *look} if fold(v) in everything):
        whole, spots, longer = words(spelled(value)), set(), set()
        around = re.compile(rf"(?<![^\W_])[^\W_]*{spelled(value)}[^\W_]*")  # only from the start of a word
        for text, where in strings.items():
            if fold(value) in folded[text]:
                if whole.search(text):
                    spots |= where
                else:
                    longer.update(around.findall(text))
        if value in gone and (spots or not longer and whole.search(raw)):
            still[value] = sorted(spots)[:5] or ["somewhere in the raw text"]
        elif longer and re.search(r"[^\W\d_]", value) and len(value) >= 4:
            inside[value] = sorted(longer)
    decide, others = to_decide(check, look)
    result = f"{'NOT CLEAN: ' if still else ''}{len(still)} of {len(gone)} removed values are still in the new file."
    unused = [option for option, times in asked.items() if not times]
    if unused:
        result += f" Nothing matched {', '.join(unused)}: check the spelling."
    if decide or inside:
        left = [*decide, *(["inside_longer_words"] if inside else [])]
        result += f" A person still has to look at: {', '.join(left)}."
    return {
        "written": output, "result": result,
        "removed": {group: len(items) for group, items in found.items()},
        "also_replaced_elsewhere": dict(elsewhere.most_common()), "your_options": asked,
        "still_present": still, "inside_longer_words": inside,
        "kept": sorted(keep), "ids_file": output + ".ids.json" if ids else None,
        "before": before,
        "after": {"elements": len(check.by_type("IfcElement")), "properties": len(check.by_type("IfcProperty"))},
        "you_decide": decide, "names_of_other_text_properties": others,
        "software_stays": sorted(programs(check)), "not_listed": NOT_LISTED,
    }


def shortened(report, limit=40, names=150):
    """The report without the long tails, for printing. `different_values` still says how many there are."""
    short = dict(report)
    short["you_decide"] = {k: {**v, "most_common": v["most_common"][:limit]} for k, v in report["you_decide"].items()}
    if "clean_removes" in report:
        short["clean_removes"] = {k: v[:limit] for k, v in report["clean_removes"].items()}
    others = report["names_of_other_text_properties"]
    if len(others) > names:
        short["names_of_other_text_properties"] = [*others[:names], f"and {len(others) - names} more, see --out"]
    return short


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
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    look = commands.add_parser("scan")
    look.add_argument("model")
    wipe = commands.add_parser("clean")
    wipe.add_argument("model")
    wipe.add_argument("output")
    wipe.add_argument("--term", action="append", default=[])
    wipe.add_argument("--property", action="append", default=[])
    wipe.add_argument("--keep", default="")
    wipe.add_argument("--new-ids", action="store_true")
    wipe.add_argument("--replace", action="store_true")
    for each in (look, wipe):
        each.add_argument("--out", type=results)
    args = parser.parse_args()
    if args.command == "scan":
        report = scan(args.model)
    else:
        groups = tuple(g.strip() for g in args.keep.split(",") if g.strip())
        report = clean(args.model, args.output, args.term, args.property, groups, args.new_ids, args.replace)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1, ensure_ascii=False)
    print(json.dumps(shortened(report), indent=1, ensure_ascii=False))
    sys.exit(1 if report.get("still_present") else 0)
