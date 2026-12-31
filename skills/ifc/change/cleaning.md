# Fixing and cleaning models

Part of the `ifc` skill. Read `change/editing.md` first: work on a copy, propose, apply,
verify.

IfcPatch has ready-made recipes. Arguments are positional:

```python
import contextlib, io, ifcpatch

with contextlib.redirect_stdout(io.StringIO()):  # some recipes print one line per entity
    fixed = ifcpatch.execute({"file": model, "recipe": "MergeDuplicateTypes", "arguments": ["Name", False]})
ifcpatch.write(fixed, "model.edited.ifc")
```

Some recipes change `model` itself and some return a new file. Always use what
`execute` returns, and reopen the original from disk before comparing. To change the
result further, open the written file: on 0.8, a merged model in memory lists its
relationships twice, and deleting an element ends Python without a message.

**After every recipe, run `scripts/compare.py` on the original and the result.**
Recipes with harmless names change shapes, types and coordinates.

| job | do this | watch out |
|---|---|---|
| Change the length unit | `ConvertLengthUnit`, `["METER"]` | see *Units* below |
| Merge duplicate types | `MergeDuplicateTypes`, `["Name", False]` | never with its defaults: it merges all types that have no Tag into one, and a partition ends up as a fire-rated external wall. By name it also merges types that share nothing else, such as left and right doors in Revit files, or F30 and F90. Compare them first and rename those that differ |
| Repair duplicate GlobalIds | `RegenerateGlobalIds`, `[True]` | `True` means duplicates only. Without it every id changes, and no comparison, issue or schedule fits the model any more |
| Extract or split | delete the rest from a copy, see below | not `SplitByBuildingStorey` and not `ExtractElements` |
| Combine models | `MergeProjects`, `[["other.ifc"]]` | same schema only; migrate first. Different units are converted, on 0.8 only if the second file has no currency (see *Units*). The result has two sites, two buildings and every storey twice. An element that is in both files, often a slab or a wall, is there twice with the same GlobalId and counts twice: delete one of each pair, do not give them new ids. Then run `RegenerateGlobalIds`, `[True]`, for the types that are left twice. On 0.8.4 it can crash Python; use 0.8.5 or later |
| Move to a newer schema | `Migrate`, `["IFC4"]` | IFC2X3 to IFC4 kept elements, ids and shapes in tests, but space boundaries can become invalid and stairs lose their number of risers. IFC2X3 straight to IFC4X3, and any step down to IFC2X3, can fail |
| Smaller file | zip it with Python's `zipfile`, see below | not `Optimise`: it turns valid files into invalid ones |
| A model far from the origin | `OffsetObjectPlacements`, `[x, y, z]` in project units | in a georeferenced model the building moves on the map. Before the shift, `geolocation.auto_xyz2enh(model, -x, -y, -z)` gives the new `Eastings`, `Northings` and `OrthogonalHeight`. If the model stays far away, the coordinates are inside the shapes: `ResetAbsoluteCoordinates`, `["Geometry", False, limit, x, y, z]`, moves the points that are further out than `limit` |
| Properties as a database | `ExtractPropertiesToSQLite`, `[]` | an export for queries, not a model |
| Unused types | `root.remove_product` for types where `element_util.get_types(t)` is empty | they may be a library someone keeps on purpose; ask |
| Proxies that are really something | `root.reassign_class(model, product=el, ifc_class="IfcFan")` | keeps the GlobalId, properties, shape and storey, but see *Changing a class* below |
| Remove personal data | `share/anonymise.md` | not `PurgeData` |

**Extract or split by deleting.** On a copy, keep the wanted elements together
with their parts, their parents and the openings that cut them, and call
`root.remove_product` for every other `IfcElement`, and for one storey also for the rooms
(`IfcSpace`) of the others. This kept every shape, GlobalId and the georeferencing in
tests on real models, at about 100 elements a second. In IFC2X3, validation then lists
placements that nothing uses; they do no harm. `SplitByBuildingStorey` loses the shape of
every wall that has a door or window and fails when a storey name contains a slash.
`ExtractElements` takes doors and windows out of their openings and can empty
`PredefinedType` and `ObjectType`. On 0.8 it also mixes up profiles that share a name and
writes map coordinates into the placements.

**Changing a class.** `reassign_class` also changes the element's type and with it
every other element of that type: turning one wall into a covering can turn 50
walls into coverings. That is right when the whole type is wrong. For a single
element, call `type.unassign_type(model, related_objects=[el])` first and write
the values it inherited from the type onto the element itself. The old entities
are gone afterwards, so look elements up by GlobalId again.

**Smaller files.** An `.ifczip` is a zip archive with one `.ifc` in it, about a
fifth of the size.

```python
import zipfile

with zipfile.ZipFile("model.ifczip", "w", zipfile.ZIP_DEFLATED) as archive:
    archive.write("model.ifc", "model.ifc")
```

Never use `model.write("model.ifczip")`. It writes a temporary `model.ifc` next to
the archive and deletes it afterwards. On macOS and Linux a `model.ifc` that was
already there is lost, and that can be the user's only copy.

**Units.** `ConvertLengthUnit` converts shapes, lengths and length properties.
Areas and volumes have their own units and stay as they are.

- On 0.8 it fails when the project declares a currency. Take the
  `IfcMonetaryUnit` out of the project's `IfcUnitAssignment.Units` first and add
  an equal one to the result.
- On 0.8 it does not convert the `Precision` of each `IfcGeometricRepresentationContext`,
  and doors and other fine shapes lose parts. From millimetres to metres, divide it by
  1000 yourself, only on the main contexts: `by_type(..., include_subtypes=False)`.
- It keeps the georeferencing only when `IfcProjectedCRS.MapUnit` is set. If it is
  not, the building moves by a factor of 1000. Check one point before and after
  with `geolocation.auto_xyz2enh` (see `measure/georeferencing.md`).

**What to clean, if the user just says "clean this up".** Ask nothing yet: run the
health check and schema validation from `SKILL.md`, list what you found with
counts, and let the user pick. Fix one kind of problem at a time, so that each
comparison is easy to read. Things that look like rubbish and may not be: empty
storeys, unnamed types, proxies, elements on no storey.
