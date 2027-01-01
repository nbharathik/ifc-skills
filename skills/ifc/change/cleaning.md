---
name: cleaning
description: Cleaning, splitting, merging and shrinking models, and changing their units, schema or position. Read after change/editing.md, before running any IfcPatch recipe.
---

# Cleaning and converting models

## Steps

1. **Follow `change/editing.md`**: copy, propose, apply, verify.
2. **Let the user pick.** If the user just says "clean this up", run the health check and the
   schema validation (`check/validating.md`) and list what you found with counts. Empty
   storeys, unnamed types, proxies and elements on no storey look like rubbish and may not
   be.
3. **Do one job at a time**, so that each comparison is easy to read. The recipes in the table
   are those of IfcPatch, and their arguments are positional:

   ```python
   import contextlib, io, ifcpatch

   with contextlib.redirect_stdout(io.StringIO()):  # some recipes print one line per entity
       fixed = ifcpatch.execute({"file": model, "recipe": "MergeDuplicateTypes", "arguments": ["Name", False]})
   ifcpatch.write(fixed, "model.edited.ifc")
   ```

   Some recipes change `model` itself and some return a new file: always use what `execute`
   returns. To change the result further, open the written file, because on 0.8 deleting
   from a merged model in memory ends Python without a message.
4. **Compare after every recipe** with the original from disk (`scripts/compare.py`). Recipes
   with harmless names change shapes, types and coordinates.

## Jobs

| job | do this | watch out |
|---|---|---|
| Merge duplicate types | `MergeDuplicateTypes`, `["Name", False]` | never with its defaults, which merge all types without a Tag into one. By name it also merges types that share nothing else, such as F30 and F90: compare them first, and rename those that differ |
| Repair duplicate GlobalIds | `RegenerateGlobalIds`, `[True]` | `True` means duplicates only. Without it every id changes, and no comparison, issue or schedule fits the model any more |
| Move to a newer schema | `Migrate`, `["IFC4"]` | IFC2X3 to IFC4 kept elements, ids and shapes in tests, but space boundaries can become invalid, and stairs lose their number of risers. IFC2X3 straight to IFC4X3, and any step down to IFC2X3, can fail |
| Move a model to the origin | `OffsetObjectPlacements`, `[x, y, z]` in project units | on the map the building moves too: before the shift, `geolocation.auto_xyz2enh(model, -x, -y, -z)` gives the new `Eastings`, `Northings` and `OrthogonalHeight`. If the model stays far away, the coordinates are inside the shapes: `ResetAbsoluteCoordinates`, `["Geometry", False, limit, x, y, z]`, moves the points further out than `limit` |
| Remove unused types | `root.remove_product` where `element_util.get_types(t)` is empty | someone may keep them on purpose: ask |
| Extract, split, merge, change units or a class, make the file smaller | see below | |

**Extract or split.** On a copy, call `root.remove_product` for every `IfcElement` except the
wanted ones, their parts, their parents and the openings that cut them, and for one storey
also for the rooms (`IfcSpace`) of the others. In tests this kept every shape, GlobalId and the
georeferencing, at about 100 elements a second. In IFC2X3, validation then lists placements
that nothing uses; they do no harm. Do not use `SplitByBuildingStorey`, which loses the shape
of every wall with a door or window, or `ExtractElements`, which takes doors and windows out
of their openings.

**Merge.** `MergeProjects`, `[["other.ifc"]]`, needs the same schema in both files; migrate
first. It converts different units, on 0.8 only if the second file has no currency (see
*Change the length unit*), and on 0.8.4 it can crash. The result has two sites, two buildings
and every storey twice. An element that is in both files, often a slab or a wall, is there
twice with the same GlobalId and counts twice: delete one of each pair, do not give them new
ids. Then run `RegenerateGlobalIds`, `[True]`, for the types that are left twice.

**Change the length unit.** `ConvertLengthUnit`, `["METER"]`, converts shapes, lengths and
length properties. Areas and volumes have their own units and stay as they are.

- It keeps the georeferencing only if `IfcProjectedCRS.MapUnit` is set. Otherwise the building
  moves by a factor of 1000: check one point before and after with
  `geolocation.auto_xyz2enh` (`measure/georeferencing.md`).
- On 0.8 it fails if the project declares a currency. Take the `IfcMonetaryUnit` out of the
  project's `IfcUnitAssignment.Units` first, and add an equal one to the result.
- On 0.8 doors and other fine shapes lose parts, because the `Precision` of each
  `IfcGeometricRepresentationContext` stays as it was. From millimetres to metres, divide it
  by 1000 yourself, only on the main contexts: `by_type(..., include_subtypes=False)`.

**Change a class**, for example of a proxy:
`root.reassign_class(model, product=el, ifc_class="IfcFan")`. It keeps the GlobalId,
properties, shape and storey, but it also changes the type, and with it every other element
of that type. That is right when the whole type is wrong. For a single element, call
`type.unassign_type(model, related_objects=[el])` first, and write the values it inherited
onto the element itself. Look elements up by GlobalId again afterwards: the old entities are
gone.

**Make the file smaller.** An `.ifczip` is a zip archive with one `.ifc` in it, about a fifth
of the size:

```python
import zipfile

with zipfile.ZipFile("model.ifczip", "w", zipfile.ZIP_DEFLATED) as archive:
    archive.write("model.ifc", "model.ifc")
```

Never use `model.write("model.ifczip")`, which can delete the `model.ifc` beside it, or the
recipe `Optimise`, which turns valid files into invalid ones.
