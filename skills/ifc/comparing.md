# Comparing two versions

Part of the `ifc` skill. Read this before comparing two IFC files, and after
every edit to show what the edit did.

Run `scripts/compare.py` from this skill's folder. It is read-only:

```text
python <skill folder>/scripts/compare.py old.ifc new.ifc --out .ifc-skills/changes.json
```

It matches elements by GlobalId, then by Tag, then by class, name and place;
compares attributes, properties, quantities, types, materials, storeys, groups,
classifications and real shapes with their openings cut; and converts both files
to SI units first. `--no-geometry` is faster but misses changed shapes and
opening sizes.

**Read the report in this order:**

1. `warnings`. They change what the numbers mean. If the files cannot be matched,
   say so and compare totals per class; do not report "everything deleted and
   added" as a design change.
2. `matched_by`. Mostly `Tag` or `place` means the exporter writes new GlobalIds
   on every export.
3. `added`, `deleted`, and `changes_by_kind`: shape, position, storey, type,
   material, property.
4. `most_changed`. One fact that changed on hundreds of elements is almost always
   an export setting. Give it one sentence, not hundreds of rows.
5. `types`. A change on a type is counted once, with `elements_affected`.
6. `not_compared`. Pass this on when the user asks about those things.

The file from `--out` has every change with old and new values and GlobalIds. For
a changed shape these are its size along x, y and z, its area, and its volume if
the shape is closed.

**Report what a person would act on first**: what is gone, new, moved or resized,
by class and storey; then changed data; then export noise in one line. Give the
GlobalId with every name.

**What goes wrong without the script:**

| trap | what happens |
|---|---|
| IfcDiff with its defaults | 0.8 compares shapes only, 0.9 shapes and attributes. A changed property, storey or material comes back as "no change" |
| IfcDiff 0.8 with `container` or `aggregate` | every element is reported as changed, even between two identical files |
| Opening sizes and materials | IfcDiff never reports them. A door opening 30 cm taller is "no change" |
| Exporters that write new GlobalIds | comparing by GlobalId alone reports every element as deleted and added again, although the building is the same |
| GlobalIds used twice | a list kept by GlobalId loses one of the two elements without a message |
| Exporters that draw shapes in another way | in two versions of a public heating model 458 shapes differ, but 413 of them still fill the same box: faces instead of solids. `warnings` says so, and these changes have `drawn_as` |
| Different length units | raw numbers differ by 1000 although nothing moved |
| The whole model shifted | that is one change, not one per element |
| Different schemas | classes are renamed (`IfcWallStandardCase` to `IfcWall`) and proxies become real classes; both are worth one line each |

**After an edit**, compare the original with the edited copy. The report must
show the change the user asked for and nothing else. If it shows more, stop and
find out why before handing the file over.

**To show the result**, send the GlobalIds of added and changed elements to the
IFC Viewer if it is connected (`viewer.md`), or draw them with
`scripts/snapshot.py --mark`. Deleted elements exist only in the old file.
