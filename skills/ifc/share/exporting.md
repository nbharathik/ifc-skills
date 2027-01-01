---
name: exporting
description: Lists for CSV or Excel, edited spreadsheets that go back into the model, and other file formats. Read before writing a schedule to a file, and before putting values from a spreadsheet into a model.
---

# Exporting, and importing spreadsheets

## Exporting a list

Query first, as in `SKILL.md`. For a plain CSV use Python's `csv` with
`encoding="utf-8-sig"`: without that mark Excel shows umlauts as rubbish. For Excel and
LibreOffice use IfcCSV, which also needs `pandas` with `openpyxl` or `odfpy`:

```python
import ifccsv

columns = ["class", "Name", "type.Name", "storey.Name", "Pset_WallCommon.FireRating"]
ifccsv.IfcCsv().export(model, elements, list(columns), output="walls.xlsx", format="xlsx")
```

- Other columns: `materials.Name` (`material.Name` is empty for a list of materials),
  `Qto_WallBaseQuantities.NetSideArea`, `predefined_type`, `building.Name`, `parent.Name` (for
  a room its storey; on 0.8.4 `storey.Name` is empty there), `LongName` (what a room is
  called, next to its number), `x`, `y`, `z`, `easting`, `northing`, `elevation`. Names with a
  space need double quotes: `'"GSA Space Areas"."GSA BIM Area"'`.
- Pass a copy of your column list, because `export` inserts `GlobalId` into it. Keep that
  column: it is the only link back to the model.
- Numbers are in project units. Put the unit in the heading (`headers=`, one for each of your
  columns, without `GlobalId`), or convert first.
- A missing value is written as `-`. Count them per column and tell the user. Check them with
  `element_util.get_psets`: a value in a second set of the same name also becomes `-`.
- Write one row per element. For a schedule by type, group first and say what was grouped.

**Other formats.** For glTF, OBJ, STEP and SVG plans use IfcConvert, the command-line
converter of IfcOpenShell and a separate download, or `ifcopenshell.geom`. The recipe
`ExtractPropertiesToSQLite` of IfcPatch writes all properties into a database.

## Importing an edited list

This is an edit (`change/editing.md`). Do not use `IfcCsv().Import`, which writes every cell
and not only the edited ones: it copies values of the type onto every element, renames a
storey for everyone when one cell was edited, and can stop halfway.

1. Keep the sheet you exported. If the user has only the edited one, export the same columns
   again from the model.
2. Read the returned file. German and French Excel write `;` between cells and a comma in
   decimals. The separator is `max(";,\t", key=first_line.count)`. Turn `YES` and `NO` into
   `True` and `False`, because `edit_pset` takes the text "NO" for true.
3. Compare cell by cell on `GlobalId`, in Python: ids can differ in upper and lower case only,
   which Excel's lookups ignore.
4. List only the changed cells, with old and new values. Unknown GlobalIds and duplicated rows
   go on a separate list. An emptied cell is a question: does it mean "delete the value" or "I
   did not know"?
5. Decide where each changed value lives. If it comes from the type and every element of that
   type was changed alike, change the type. If only some were, set it on those and say so.
6. Propose, then apply: `pset.edit_pset` for properties, `spatial.assign_container` to move an
   element to another storey, `type.assign_type` to give it another type.
7. Run `scripts/compare.py`. The changed cells and the reported changes must match.
