# Spreadsheets: export, edit, import

Part of the `ifc` skill. Read this before writing a schedule to CSV or Excel, and
before putting values from a spreadsheet back into a model.

## Export

Query first, as in `SKILL.md`, then write. For a plain CSV use Python's `csv`
module with `encoding="utf-8-sig"`: without that mark Excel shows umlauts as
rubbish. IfcCSV writes Excel and LibreOffice files directly, and CSV without that
mark. Excel also needs `pandas` and `openpyxl`, and LibreOffice `pandas` and `odfpy`;
without them you get a `NameError`:

```python
import ifccsv

columns = ["class", "Name", "type.Name", "storey.Name", "Pset_WallCommon.FireRating"]
ifccsv.IfcCsv().export(model, elements, list(columns), output="walls.xlsx", format="xlsx")
```

Other column keys: `materials.Name` (`material.Name` is empty for a list of materials),
`Qto_WallBaseQuantities.NetSideArea`, `predefined_type`, `building.Name`, `parent.Name`
(for a room its storey; on 0.8.4 `storey.Name` is empty there), `LongName` (what a room is
called, next to its number), `x`, `y`, `z`, `easting`, `northing`, `elevation`. Names with
a space need double quotes, `'"GSA Space Areas"."GSA BIM Area"'`, or the export stops
with `UnexpectedCharacters`.

- Pass a copy of your column list; `export` inserts `GlobalId` into the list you
  give it.
- A missing value is written as `-`, an empty text as an empty cell. Count the `-`
  per column and tell the user. Check them with `element_util.get_psets`: a value in a
  second set of the same name also becomes `-`.
- Numbers are in project units and have no unit in the sheet. Put the unit in the
  heading (`headers=`, one for each of your columns, without `GlobalId`), or convert
  first.
- Always keep the `GlobalId` column. It is the only link back to the model.
- Hand over one row per element. For a schedule by type, group first and say what
  was grouped.

## Import

Do not feed a returned sheet to `IfcCsv().Import`. It writes every cell, not only
the edited ones:

| what is in the sheet | what the import does |
|---|---|
| nothing was edited | copies numbers that come from the type, such as a U-value, onto every element |
| a cell was emptied | hides the inherited value: a wall whose type says F90 now says nothing |
| `storey.Name` or `type.Name` was edited | renames that storey or type for everyone; the element does not move |
| `0,31` with a decimal comma | stops halfway with an error, after changing the rows before it |
| a column whose name contains "count" or "material" | skips it without a word; that includes "Country" and "AccountCode" |
| the file uses `;` between cells | changes nothing and raises no error; it only prints "not found" for every row |

**Do this instead:**

1. Keep the sheet you exported. If the user has only the edited one, export the
   same columns again from the model.
2. Read the returned file. German and French Excel write `;` between cells and a comma
   in decimals. The separator is `max(";,\t", key=first_line.count)`; the decimals are up
   to you. Turn `YES` and `NO` into `True` and `False`, because `edit_pset` takes the text
   "NO" for true.
3. Compare cell by cell on `GlobalId`. GlobalIds differ by upper and lower case,
   and Excel's own lookups ignore case, so do the matching in Python.
4. List only the changed cells, with old and new values. Unknown GlobalIds and
   duplicated rows go on a separate list.
5. For each changed column decide where the value lives. If it comes from the type
   and every element of that type was changed alike, change the type. If only some
   were, set it on those elements and say so.
6. Propose, then apply with the API as in `change/editing.md`: `pset.edit_pset` for
   properties, `spatial.assign_container` to move an element to another storey,
   `type.assign_type` to give it another type.
7. Run `scripts/compare.py`. The changed cells and the reported changes must match.

An emptied cell is a question, not an instruction. Ask whether it means "delete
the value" or "I did not know".
