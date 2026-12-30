---
name: ifc-ids
description: Use to write, repair or review IDS files (buildingSMART Information Delivery Specification, .ids), also from requirements in plain words, a BIM execution plan, an employer's information requirement or a spreadsheet, and to prove that each rule can really pass and fail. To only run an existing IDS file against a model, the ifc skill is enough.
license: MIT
metadata:
  version: "0.2.0"
---

# Writing IDS files

The danger in an IDS file is a rule that checks nothing: with one typo in the filter
it applies to no element and reports a pass.

This skill is part of ifc-skills and works together with the `ifc` skill in the
folder next to it.

**Setup.** Python 3.10+, IfcOpenShell and the IfcTester of the same version (without
`.post1`), for example `python -m pip install "ifcopenshell==0.8.5" "ifctester==0.8.5"`. If
they are missing, ask the user to install them and stop.

## 1. From words to a table

Split the requirements into single sentences, one specification each, and show the
user this table before writing any XML:

| requirement as written | applies to | must have | value | strictness |
|---|---|---|---|---|
| External walls need a fire rating | `IFCWALL` with `Pset_WallCommon.IsExternal` = true | `Pset_WallCommon.FireRating` | any | required |

Ask about words that can mean several things: "external", "load-bearing", "all
doors", "rating according to our standard". Do not settle them silently.

**IDS cannot say everything.** It checks data on single elements: class and
predefined type, attributes, properties and quantities, classification, material,
and what the element is part of. It cannot compare two properties, count elements,
check that numbers are unique, measure geometry or look at drawings. List such
requirements separately and offer a script instead. Do not write a weaker rule and
call it done.

## 2. Look every name up

Never write a class, property set, property or data type from memory. Offline, for
the schema the models use:

```python
import ifcopenshell.util.pset

template = ifcopenshell.util.pset.get_template("IFC4").get_by_name("Pset_WallCommon")
names = {p.Name: p.PrimaryMeasureType for p in template.HasPropertyTemplates}
# names["FireRating"] == "IfcLabel", so dataType is "IFCLABEL"
```

For quantities the type follows from the template: `Q_LENGTH` is `IFCLENGTHMEASURE`,
`Q_AREA` is `IFCAREAMEASURE`, `Q_VOLUME` is `IFCVOLUMEMEASURE`. IFC2X3 has no standard
quantity sets. For quantities there, and for company properties, ask for a sample
model and read the exact names, spelling and types from it.

## 3. Write

```python
from ifctester import ids

rules = ids.Ids(title="Fire safety", author="name@example.com", version="1.0", date="2027-01-15")
spec = ids.Specification(name="External walls have a fire rating", ifcVersion=["IFC4"])
spec.set_usage("required")  # required, optional or prohibited
spec.applicability = [
    ids.Entity(name="IFCWALL"),
    ids.Property(propertySet="Pset_WallCommon", baseName="IsExternal", dataType="IFCBOOLEAN", value="true"),
]
spec.requirements = [
    ids.Property(propertySet="Pset_WallCommon", baseName="FireRating", dataType="IFCLABEL",
                 value=ids.Restriction(options={"enumeration": ["F30", "F60", "F90"]}),
                 instructions="Set it on the wall type."),
]
rules.specifications.append(spec)
rules.to_xml("fire-safety.ids")
```

Restrictions: `{"enumeration": [...]}`, `{"pattern": "F[0-9]+"}`, and
`{"minInclusive": "0.9"}` or `maxInclusive`, `minExclusive`, `maxExclusive` with
`base="double"`.

**What each choice means:**

| point | rule |
|---|---|
| `set_usage("required")` | fails when nothing applies. Use it when the element must exist, and to catch typos in the filter |
| `set_usage("optional")` | passes when nothing applies |
| `set_usage("prohibited")` | fails when anything applies; leave the requirements empty |
| A property in the filter, such as `IsExternal` | elements without it are skipped, and nothing says so. Add a rule that every wall or door has it |
| Class names | upper case, exact, no subclasses. IFC2X3 files often use `IFCWALLSTANDARDCASE`; list both with an enumeration |
| Services in IFC2X3 | `IFCDUCTSEGMENT` finds an `IfcFlowSegment` whose type is an `IfcDuctSegmentType`. Without such a type it finds nothing. Before 0.9 it also finds none inside an enumeration or pattern: write one specification per class |
| Numbers | always SI: metres, square metres, W/(m²K). A 900 mm door is `0.9` |
| Booleans | the text `"true"` or `"false"` in lower case. IfcTester takes `FALSE` and Python's `False` for true |
| Patterns | must match the whole value: `F9` does not match `F90`. Leave out `^` and `$`, which the standard takes as ordinary characters |
| `ifcVersion` | IfcTester ignores it unless you call `validate(model, should_filter_version=True)` |
| Values on the type | count for every element of that type |

**`OverallWidth` and other attributes with a length.** The standard wants metres here
too, but IfcTester compares them in the units of the file, so `0.9` accepts every door
of a millimetre file. Never write `900` instead: a checker that follows the standard
would then refuse every door. Ask for the quantity, such as
`Qto_DoorBaseQuantities.Width` with `0.9`. If the test model does not have it, say
that the exporter must write it, and prove the rule on a model that does.

## 4. Prove it

Run every new or changed file against a real model, or against a small one made with
the `ifc-create` skill:

```text
python <this folder>/scripts/prove_ids.py rules.ids model.ifc
```

It validates the XML, runs the rules, and then breaks the data behind each
requirement in memory to see whether the rule notices. Verdicts:

- **proven**: the rule applies, and was seen to pass and to fail. It can still be too
  weak: an upper limit of `500` instead of `0.5` is proven too. If any value will do,
  read `values`: some exporters write "Fire Rating" into an empty `FireRating`.
- **untested**: it applied to nothing. Fix the filter or find a better model.
  Never report this as a pass.
- **only fails**: no element meets it. Either the model really lacks the data or a
  name, type or unit is wrong. Read `reasons` and check the names again.
- **toothless**: missing data or any value at all is accepted, for example because
  of a pattern that matches everything, or nothing is required.
- **partly**: could not be broken automatically; the note says why. Test it by hand.
- **not standard**: IfcTester accepts what the standard forbids, and other checkers
  will not. The note says what to correct.
- **stopped**: IfcTester cannot read the rule, for example its pattern.

Deliver only when every rule is proven, or say which ones are not and why. The check
asks www.w3.org for three public files of the XML standard. If that is blocked, the
result is the same.

## 5. Know the checker

IfcTester is unreliable for:

- upper limits in millimetre files: a width of exactly 700 mm fails `maxInclusive`
  `0.7` because of rounding, and so does about one value in seven. Write `0.7001`.
  `minInclusive` is not affected
- weights in quantity sets, which it compares in grams if the file states a unit of
  mass, and flow rates, which it compares in the units of the file
- several patterns in one restriction: write one pattern with `|`
- optional attributes that are not set: it reports them as failed
- elements in several groups: it looks only at the first one, so a duct that is also in
  another group can fail "belongs to a system"
- material properties in IFC2X3 files: it stops with an error
- a property inherited from the type when the element has a set of the same name:
  presence and value are checked, data type and unit conversion are not

If the file goes to partners, tell them which program and version it was proven with.

## Reviewing someone else's IDS

Run `prove_ids.py` on it first. Then compare each specification with the written
requirement: does it apply to the right elements, is it stricter or weaker than the
sentence, and what was left out?

## Handing over

Give the `.ids` file, the table from step 1 with the verdicts added, and the list of
requirements that IDS cannot express. Failing elements can be passed on as BCF
issues: see `issues.md` in the `ifc` skill, one issue per rule.
