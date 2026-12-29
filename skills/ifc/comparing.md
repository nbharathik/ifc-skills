# Comparing two versions

Part of the `ifc` skill. Read this before comparing two IFC files, and after
every edit to show what the edit did.

Run `scripts/compare.py` from this skill's folder. It is read-only:

```text
python <skill folder>/scripts/compare.py old.ifc new.ifc --out .ifc-skills/changes.json
```

It matches elements by GlobalId, then by Tag, then by class, name and place, and
compares attributes, properties, quantities, types, materials, storeys, groups,
classifications and real shapes with their openings cut. Lengths, areas, volumes and
masses are converted to SI units first. Two large models can take minutes.
`--no-geometry` is faster but misses changed shapes and openings.

**Read the report in this order:**

1. `warnings`. They change what the numbers mean, or name what an edit left behind. If
   the files cannot be matched, say so and compare totals per class; do not report
   "everything deleted and added" as a design change.
2. `matched_by`. Mostly `Tag` or `place` means the exporter writes new GlobalIds
   on every export.
3. `added`, `deleted`, and `changed_by_class`, which counts for each class what changed:
   shape, opening, position, storey, type, material, property, and `in opening of` when a
   door or window has lost its wall.
4. `most_changed`. One fact that changed on hundreds of elements is almost always
   an export setting. Give it one sentence, not hundreds of rows.
5. `types`. A change on a type or a storey is counted once, there, and not again on
   every element. For a type, `elements_affected` says how many it reaches.
6. `not_compared`. Pass this on when the user asks about those things.

The file from `--out` has every change with old and new values and GlobalIds. For
a changed shape these are its size along x, y and z, its centre, its area, and its
volume if the shape is closed. For an opening they list what only one file has.

**Report what a person would act on first**: what is gone, new, moved or resized,
by class and storey; then changed data; then export noise in one line. Give the
GlobalId with every name.

**One line each, not one per element:** a whole model that was shifted; classes that
were renamed because the schema differs (`IfcWallStandardCase` to `IfcWall`); proxies
that became real classes; and shapes that an exporter now draws in another way, such
as faces instead of solids (`warnings` says so, and these changes have `drawn_as`).

**Do not use IfcDiff instead.** It never reports opening sizes or materials: a door
opening 30 cm taller is "no change". With its defaults, 0.8 compares shapes only and
0.9 shapes and attributes, so a changed property or storey is "no change" too. On 0.8
with `container` or `aggregate`, unchanged elements are reported as changed, even
between two identical files.

**After an edit**, compare the original with the edited copy. The report must
show the change the user asked for and nothing else. If it shows more, stop and
find out why before handing the file over.

**To show the result**, send the GlobalIds of added and changed elements to the
IFC Viewer if it is connected (`viewer.md`), or draw them with
`scripts/snapshot.py --mark`. Deleted elements exist only in the old file.
