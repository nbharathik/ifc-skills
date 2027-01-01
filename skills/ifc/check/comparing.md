---
name: comparing
description: What changed between two versions of a model. Read before comparing two IFC files, and after every edit to show what the edit did.
---

# Comparing two versions

## Steps

1. **Run** `compare.py`. It is read-only:

   ```text
   python <skill folder>/scripts/compare.py old.ifc new.ifc --out .ifc-skills/changes.json
   ```

   It matches elements by GlobalId, then by Tag, then by class, name and place, and compares
   their data in SI units and their shapes with the openings cut. Two large models can take
   minutes; `--no-geometry` is faster but misses changed shapes and openings. The file from
   `--out` has every change with old and new values, and for openings only those that the
   other file lacks.

2. **Read the report** in this order:
   - `warnings` change what the numbers mean, or name what an edit left behind. If the files
     cannot be matched, say so and compare totals per class: "everything deleted and added"
     is no design change.
   - `matched_by`: mostly `Tag` or `place` means that the exporter writes new GlobalIds
     every time.
   - `added`, `deleted` and `changed_by_class`, which counts what changed in each class.
     `in opening of` means that a door or window has lost its wall.
   - `most_changed`: one fact that changed on hundreds of elements is almost always an
     export setting.
   - `types` counts new, deleted and changed types. A change on a type is counted once, there,
     and `elements_affected` in `changed_types` says how many elements it reaches.
   - `not_compared`: pass this on if the user asks about those things.

3. **Report first what a person would act on**: what is gone, new, moved or resized, by
   class and storey, with GlobalIds. Then changed data, then the noise of the export. Give
   these one line each, not one per element: an export setting; a whole model that was
   shifted, with what did not move along (`warnings` has both); classes renamed because the
   schema differs (`IfcWallStandardCase` to `IfcWall`); proxies that became real classes;
   shapes that are only drawn in another way (`drawn_as`).

4. **Show it**, if that helps: highlight the elements in the IFC Viewer (`share/viewer.md`) or
   draw them with `scripts/snapshot.py --mark`. Deleted ones exist only in the old file.

## Pitfalls

- Do not use IfcDiff instead. It never reports opening sizes or materials: a door opening
  30 cm taller is "no change". With its defaults it also misses changed properties and
  storeys, and on 0.8 it can report changes between two identical files.
