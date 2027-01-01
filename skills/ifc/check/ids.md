---
name: ids
description: IDS files (.ids), written from requirements in plain words, repaired or reviewed, and proven against a model. Read before writing or judging one. To only run one, check/validating.md is enough.
---

# IDS files

The danger in an IDS file is a rule that checks nothing: with one typo in the filter it
applies to no element and reports a pass. So prove every rule before you hand it over.

Contents: 1 table, 2 names, 3 write, 4 prove, 5 hand over, pitfalls of IfcTester.

## 1. Turn the words into a table

Make one specification of each sentence, and show the user this table before writing any
XML:

| requirement as written | applies to | must have | value | strictness |
|---|---|---|---|---|
| External walls need a fire rating | `IFCWALL` with `Pset_WallCommon.IsExternal` = true | `Pset_WallCommon.FireRating` | any | required |

Ask about words that can mean several things: "external", "load-bearing", "all doors",
"rating according to our standard".

IDS checks data on single elements: class and predefined type, attributes, properties and
quantities, classification, material, and what the element is part of. It cannot compare two
properties, count elements, check that numbers are unique, measure shapes or look at
drawings. List such requirements separately and offer a script. Do not write a weaker rule
and call it done.

## 2. Look every name up

Never write a class, property set, property or data type from memory. Names are in
`check/names.md`, and data types in the template, for the schema that the models use:

```python
import ifcopenshell.util.pset

template = ifcopenshell.util.pset.get_template("IFC4").get_by_name("Pset_WallCommon")
names = {p.Name: p.PrimaryMeasureType for p in template.HasPropertyTemplates}
# names["FireRating"] == "IfcLabel", so dataType is "IFCLABEL"
```

For quantities read `TemplateType` instead: `Q_LENGTH` means `IFCLENGTHMEASURE`, `Q_AREA`
`IFCAREAMEASURE` and `Q_VOLUME` `IFCVOLUMEMEASURE`. IFC2X3 has no standard quantity sets. For
quantities there, and for company properties, ask for a sample model and read the exact names
and types from it.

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

Other restrictions are `{"pattern": "F[0-9]+"}`, and `{"minInclusive": "0.9"}`,
`maxInclusive`, `minExclusive` or `maxExclusive` with `base="double"`.

| point | rule |
|---|---|
| `set_usage` | `"required"` fails when nothing applies: use it when the element must exist, and to catch typos in the filter. `"optional"` passes then. `"prohibited"` fails when anything applies: leave the requirements empty |
| A property in the filter, such as `IsExternal` | elements without it are skipped, and nothing says so. Add a rule that every wall or door has it |
| Class names | upper case, exact, no subclasses. IFC2X3 files often use `IFCWALLSTANDARDCASE`: list both with an enumeration |
| Services in IFC2X3 | `IFCDUCTSEGMENT` finds an `IfcFlowSegment` only if its type is an `IfcDuctSegmentType`. Before 0.9 it finds none inside an enumeration or pattern: write one specification per class |
| Numbers | always SI: metres, square metres, W/(m²K). A 900 mm door is `0.9` |
| Attributes with a length, such as `OverallWidth` | the standard wants metres, but IfcTester compares them in the units of the file, so `0.9` accepts every door of a millimetre file. Never write `900`: checkers that follow the standard would refuse every door. Ask for `Qto_DoorBaseQuantities.Width` with `0.9`. If the test model does not have it, say that the exporter must write it, and prove the rule on a model that does |
| Booleans | the text `"true"` or `"false"` in lower case. IfcTester takes `FALSE` and Python's `False` for true |
| Patterns | must match the whole value: `F9` does not match `F90`. Leave out `^` and `$`, which the standard takes as ordinary characters |
| Values on the type | count for every element of that type |
| `ifcVersion` | IfcTester ignores it unless you call `validate(model, should_filter_version=True)` |

## 4. Prove

Run every new or changed file against a real model, or a small one made with
`change/creating.md`:

```text
python <skill folder>/scripts/prove_ids.py rules.ids model.ifc
```

It validates the XML, runs the rules, and then breaks the data behind each requirement in
memory to see whether the rule notices. Without access to www.w3.org the result is the same.

| verdict | what to do |
|---|---|
| proven | it was seen to pass and to fail. It can still be too weak: an upper limit of `500` instead of `0.5` is proven too. If any value will do, read `values`: some exporters write "Fire Rating" into an empty `FireRating` |
| untested | it applied to nothing. Never report this as a pass: fix the filter, or find a better model |
| only fails | no element meets it. Read `reasons`: the model lacks the data, or a name, type or unit is wrong |
| toothless | it accepts missing data or any value, for example because its pattern matches everything |
| partly | it could not be broken automatically. Test it by hand, as the note says |
| not standard | IfcTester accepts what other checkers will refuse. Correct it as the note says |
| stopped | IfcTester cannot read the rule, for example its pattern |

## 5. Hand over

Every rule is proven, or you say which ones are not and why. Give the `.ids` file, the table
from step 1 with the verdicts, the requirements that IDS cannot express, and the program and
version it was proven with. Failing elements can go out as BCF (`check/issues.md`), one
issue per rule.

**Reviewing someone else's file:** run `prove_ids.py` first. Then compare each specification
with the written requirement. Does it apply to the right elements? Is it stricter or weaker
than the sentence? What was left out?

## Pitfalls

IfcTester is wrong about:

- upper limits in millimetre files: a width of exactly 700 mm fails `maxInclusive` `0.7`
  because of rounding, and so does about one value in seven. Write `0.7001`
- weights in quantity sets, which it compares in grams if the file states a unit of mass,
  and flow rates, which it compares in the units of the file
- several patterns in one restriction: write one pattern with `|`
- optional attributes that are not set: it reports them as failed
- elements in several groups: it looks only at the first, so a duct that is also in another
  group can fail "belongs to a system"
- material properties in IFC2X3 files: it stops with an error
- a property inherited from the type when the element has a set of the same name: it checks
  presence and value, but not the data type, and it does not convert units
