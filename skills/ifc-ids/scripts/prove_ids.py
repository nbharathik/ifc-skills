"""Check an IDS file, and prove that every rule in it can pass and can fail.

    python prove_ids.py rules.ids model.ifc [--limit 5]

A rule with a misspelt property set applies to nothing and still reports "pass".
This script runs the file against a model and then, for one element that passes, breaks
the data behind each requirement in memory (takes the property away, puts a wrong value
in, removes the material) and looks whether the rule notices. Nothing is written.

Verdict per specification:
  proven        applies to elements, and every requirement was seen to pass and to fail
  untested      applies to no element of this model, so its result says nothing
  only fails    no element meets a requirement: a real gap in the model, or a wrong name, type or unit
  toothless     nothing can fail, or a requirement still passes after its data was broken
  partly        some requirement could not be broken automatically; see its note
  not standard  IfcTester accepts what the standard forbids, and other checkers do not; see `notes`
  stopped       IfcTester cannot read the rule; see `notes`

Where a rule accepts any value, `values` shows what the model holds there. A note says when that is
only the name of the property, which some programs write into fields that nobody filled in.
"""

import argparse
import collections
import contextlib
import json
import os
import re
import sys

import ifcopenshell
import ifcopenshell.guid
import ifcopenshell.util.element as element_util
import ifcopenshell.util.unit as unit_util
import ifctester.facet
import ifctester.ids

BROKEN = "__broken by prove_ids__ /\\|:;,*?<>#%" * 30  # a rule may only limit the length or forbid some characters


def matches(value, wanted):
    return wanted is None or value == wanted  # a restriction compares equal to what it allows


def holds(facet, element):
    ifctester.facet.get_pset.cache_clear()  # IfcTester remembers property sets between calls
    ifctester.facet.get_psets.cache_clear()
    with contextlib.redirect_stdout(None):
        return bool(facet(element))


@contextlib.contextmanager
def changed(entity, name, value):
    before = getattr(entity, name)
    setattr(entity, name, value)
    try:
        yield
    finally:
        setattr(entity, name, before)


def owners(element):
    """The element and its type: IfcTester accepts data from either."""
    type_ = element_util.get_type(element)
    return [element] + ([type_] if type_ is not None and type_ != element else [])


def properties(element, facet):
    for owner in owners(element):
        sets = list(getattr(owner, "HasPropertySets", None) or ())
        for relation in getattr(owner, "IsDefinedBy", ()):
            if relation.is_a("IfcRelDefinesByProperties"):
                definition = relation.RelatingPropertyDefinition
                sets += definition if isinstance(definition, tuple) else (definition,)
        for each in sets:
            if matches(each.Name, facet.propertySet):
                for prop in getattr(each, "HasProperties", None) or getattr(each, "Quantities", None) or ():
                    if matches(prop.Name, facet.baseName):
                        yield prop


def relations(model, element, facet):
    """Relationship objects a classification, material or part-of requirement rests on."""
    if isinstance(facet, ifctester.ids.PartOf):
        wanted = {"IFCRELAGGREGATES": "IfcRelAggregates", "IFCRELASSIGNSTOGROUP": "IfcRelAssignsToGroup",
                  "IFCRELCONTAINEDINSPATIALSTRUCTURE": "IfcRelContainedInSpatialStructure",
                  "IFCRELNESTS": "IfcRelNests"}
        classes = [cls for name, cls in wanted.items() if facet.relation in (name, None)]
        candidates = [element]
        parent = element
        while (parent := element_util.get_aggregate(parent) or element_util.get_nest(parent)) is not None:
            candidates.append(parent)
    else:
        kind = "Material" if isinstance(facet, ifctester.ids.Material) else "Classification"
        classes, candidates = [f"IfcRelAssociates{kind}"], owners(element)
    ids = {c.id() for c in candidates}
    for cls in classes:
        for relation in model.by_type(cls):
            field = "RelatedElements" if hasattr(relation, "RelatedElements") else "RelatedObjects"
            if any(o.id() in ids for o in getattr(relation, field)):
                yield relation, field, ids


def value(prop):
    """What a property holds: None if it is empty, the property itself if that is not a single value or a quantity."""
    if prop.is_a("IfcPropertySingleValue"):
        return prop.NominalValue and prop.NominalValue.wrappedValue
    return prop[3] if prop.is_a("IfcPhysicalSimpleQuantity") else prop


def has_value(element, facet):
    """Is there a value that can be replaced by a wrong one? An optional one may be missing."""
    if isinstance(facet, ifctester.ids.Property):
        return any(value(prop) is not None for prop in properties(element, facet))
    if isinstance(facet, ifctester.ids.Attribute) and isinstance(facet.name, str):
        return getattr(element, facet.name, None) is not None
    return True


def accepted(elements, facet):
    """What the elements hold where a rule accepts any value of a property: (name, value) -> times."""
    found = collections.Counter()
    if isinstance(facet, ifctester.ids.Property) and facet.value is None and facet.cardinality != "prohibited":
        for element in elements:
            first = {}  # the element comes before its type
            for prop in properties(element, facet):
                if isinstance(held := value(prop), (str, int, float)):
                    first.setdefault(prop.Name, held)
            found.update(first.items())
    return found


def empty(name, held):
    """`FireRating` = "Fire Rating": the program wrote the name of the property into a field that nobody filled in."""
    plain = lambda words: re.sub(r"[\W_]+", "", str(words)).casefold()
    return isinstance(held, str) and plain(held) == plain(name)


def wrong_value(old, how):
    """Something of the same kind that a sensible rule rejects."""
    if isinstance(old, bool):
        return not old
    if isinstance(old, str):  # two, because a rule may allow all plain letters, or forbid only short texts
        return "\u00e4" if how == "too low" else BROKEN
    return -987654321 if how == "too low" else 987654321


def noticed(model, element, facet, stand_in, how):
    """Break the data in one way. True if the rule notices, or a note if it could not be broken."""
    if how != "missing" and not has_value(element, facet):
        return "no element has a value here, so a wrong one was not tried"
    with contextlib.ExitStack() as undo:
        if isinstance(facet, ifctester.ids.Property):
            found = list(properties(element, facet))
            if not found:
                return "the property was not found where it was expected"
            for prop in found:
                if how == "missing":
                    undo.enter_context(changed(prop, "Name", BROKEN))
                elif prop.is_a("IfcPropertySingleValue"):
                    if prop.NominalValue is None:
                        continue  # the value that counts is elsewhere, such as at the element when the type has none
                    old = prop.NominalValue
                    new = model.create_entity(old.is_a(), wrong_value(old.wrappedValue, how))
                    undo.enter_context(changed(prop, "NominalValue", new))
                elif prop.is_a("IfcPhysicalSimpleQuantity"):
                    undo.enter_context(changed(prop, prop.attribute_name(3), wrong_value(prop[3], how)))
                else:
                    return "neither a single value nor a quantity, so a wrong value was not tried"
        elif isinstance(facet, ifctester.ids.Attribute):
            if not isinstance(facet.name, str) or not hasattr(element, facet.name):
                return "the attribute name is a pattern"
            if facet.name == "GlobalId":
                return "a GlobalId cannot be changed safely"
            if how != "missing" and isinstance(getattr(element, facet.name), float):
                if unit_util.calculate_unit_scale(model) != 1:
                    return "the standard wants metres here, but IfcTester compares in the units of the file"
            try:
                new = None if how == "missing" else wrong_value(getattr(element, facet.name), how)
                undo.enter_context(changed(element, facet.name, new))
            except (TypeError, ValueError, RuntimeError):
                return "this attribute cannot hold a missing or wrong value"
        elif isinstance(facet, (ifctester.ids.Material, ifctester.ids.Classification, ifctester.ids.PartOf)):
            found = list(relations(model, element, facet))
            if not found:
                return "the relationship was not found where it was expected"
            for relation, field, ids in found:
                others = tuple(stand_in if o.id() in ids else o for o in getattr(relation, field))
                undo.enter_context(changed(relation, field, others))
        else:
            return "about the class itself, which cannot be changed in place"
        return not holds(facet, element)


def fails_when_broken(model, element, facet, stand_in):
    """(True, False or None when not testable, note)."""
    has_value = isinstance(facet, (ifctester.ids.Property, ifctester.ids.Attribute)) and facet.value is not None
    if facet.cardinality == "prohibited":
        return None, "forbids something; test it on a model that has the forbidden data"
    if facet.cardinality == "optional" and not has_value:
        return None, "optional and without a value, so nothing can fail"
    outcomes = []
    if facet.cardinality != "optional":
        outcomes.append(noticed(model, element, facet, stand_in, "missing"))
        if outcomes[0] is False:
            return False, "missing data is not noticed"
    if has_value:  # a rule may bound a number on one side only, so either extreme will do
        extremes = [noticed(model, element, facet, stand_in, how) for how in ("too low", "too high")]
        outcomes.append(True if True in extremes else extremes[0])
        if outcomes[-1] is False:
            return False, "any other value is accepted too"
    notes = [o for o in outcomes if isinstance(o, str)]
    return (True, None) if not notes else (None, notes[0])


def slips(spec):
    """What IfcTester accepts although the standard forbids it, so that the rule means something else there."""
    def texts(value, kind="enumeration"):
        if isinstance(value, ifctester.ids.Restriction):
            value = value.options.get(kind, [])
        elif kind != "enumeration":
            return []
        return [str(v) for v in (value if isinstance(value, list) else [value]) if v is not None]

    found = set()
    if spec.maxOccurs == 0 and spec.requirements:
        found.add("a prohibited rule must have no requirements: IfcTester ignores them")
    for facet in spec.applicability + spec.requirements:
        if isinstance(facet, (ifctester.ids.Entity, ifctester.ids.PartOf)):
            if any(name != name.upper() for name in texts(facet.name)):
                found.add("class names must be in upper case")
        boolean = "BOOL" in str(getattr(facet, "dataType", None)).upper()
        if boolean and set(texts(facet.value)) - {"true", "false", "1", "0"}:
            found.add('a boolean must be "true" or "false" in lower case: IfcTester takes "FALSE" for true')
        patterns = [t for value in vars(facet).values() for t in texts(value, "pattern")]
        if any(p.startswith("^") or p.endswith("$") and not p.endswith("\\$") for p in patterns):
            found.add("^ and $ are ordinary characters in a pattern, which always has to match the whole value")
    return sorted(found)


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


def prove(ids_path, model_path, limit=5):
    try:
        rules = ifctester.ids.open(ids_path, validate=True)
    except Exception as error:
        return {"ids": ids_path, "valid_file": False, "error": str(error)[:1500]}
    model = load(model_path)
    every, results, stopped = rules.specifications, [], {}
    for spec in every:  # one by one, so that a rule that IfcTester cannot read does not hide the others
        rules.specifications = [spec]
        try:
            with contextlib.redirect_stdout(None):
                rules.validate(model)
        except Exception as error:
            stopped[id(spec)] = f"{type(error).__name__}: {error}"[:500]
    stand_in = model.create_entity("IfcBuildingElementProxy", GlobalId=ifcopenshell.guid.new())
    for spec in every:
        if id(spec) in stopped:
            results.append({"specification": spec.name, "verdict": "stopped", "notes": [stopped[id(spec)]]})
            continue
        applicable = [e for e in spec.applicable_entities if e != stand_in]
        requirements, doubts = [], []
        for facet in spec.requirements:
            failures = [f for f in facet.failures]
            passed = [e for e in applicable if e in facet.passed_entities]
            entry = {
                "requirement": facet.to_string("requirement", spec, facet),
                "passes": len(passed), "fails": len(failures),
                "reasons": sorted({str(f["reason"]) for f in failures})[:limit],
                "failing_sample": [getattr(f["element"], "GlobalId", None) for f in failures[:limit]],
            }
            if passed:
                first = next((e for e in passed if has_value(e, facet)), passed[0])
                entry["fails_when_broken"], entry["note"] = fails_when_broken(model, first, facet, stand_in)
            any_value = accepted(passed, facet)
            if any_value:
                entry["values"] = {str(held)[:80]: n for (_, held), n in any_value.most_common(limit)}
                blank = sum(n for each, n in any_value.items() if empty(*each))
                if blank:
                    doubts.append(f"{blank} of {any_value.total()} values are only the name of the property, so nobody "
                                  "filled them in: demand a list or a pattern")
            requirements.append(entry)
        notes = slips(spec)
        if notes:
            verdict = "not standard"
        elif not requirements and spec.get_usage() == "optional":
            verdict = "toothless"
            notes = ['optional and without requirements, so nothing can fail. Is "prohibited" meant?']
        elif spec.maxOccurs == 0:
            verdict = "proven" if applicable else "untested"
        elif not applicable:
            verdict = "untested"
        elif any(r.get("fails_when_broken") is False for r in requirements):
            verdict = "toothless"
        elif any(not r["passes"] for r in requirements):
            verdict = "only fails"
        elif any(r.get("fails_when_broken") is None for r in requirements):
            verdict = "partly"
        else:
            verdict = "proven"
        results.append({
            "specification": spec.name, "usage": spec.get_usage(), "result": "pass" if spec.status else "fail",
            "applies_to": len(applicable), "verdict": verdict, "notes": notes + doubts,
            "schema_matches": spec.is_ifc_version, "requirements": requirements,
        })
    counts = {}
    for r in results:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    return {"ids": ids_path, "valid_file": True, "model": model_path, "schema": model.schema_identifier,
            "verdicts": counts, "specifications": results}


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("ids")
    parser.add_argument("model")
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    report = prove(args.ids, args.model, args.limit)
    print(json.dumps(report, indent=1, ensure_ascii=False))
    sys.exit(0 if report["valid_file"] else 1)
