---
name: takeoff
description: Totals of areas, volumes, lengths and weights, checked against the shapes. Read before reporting a total over more than a few elements, and before writing quantities into a model.
---

# Quantity takeoff

## Steps

1. **Run** `takeoff.py`. It is read-only, and everything it prints is in metres and
   kilograms:

   ```text
   python <skill folder>/scripts/takeoff.py model.ifc IfcWall --by type --out walls.csv
   ```

   It reads the stored quantities and measures the shapes with their openings cut. `--by`
   takes `type`, `storey`, `material`, `name` or a property such as
   `Pset_WallCommon.FireRating`. If `groups_not_shown` is not 0, repeat with a larger
   `--limit`. In IFC2X3 only the type says what is a pipe and what a duct: ask for
   `IfcPipeSegment` all the same, the program looks at the type.

2. **Read the report** in this order:
   - `flags`. Exporters do write nonsense, such as a slab area that counts front, back and
     edges. Never quote a total with `flagged` next to it; use the measured one and say why.
   - `from`, next to every total. A total from 5 of 9 walls is not the wall area.
   - Stored against measured. If they agree, quote the stored value and say it was checked.
     If they differ, give both.
   - `notes`: elements without a shape, volume, area or length are in no total, so say how
     many are missing. Parts that are left out are not missing: their whole is counted.

3. **Report** value, unit, net or gross, source and coverage: "5,499 m² net wall area, from
   `Qto_WallBaseQuantities.NetSideArea` on 178 of 178 walls; measuring the shapes gives
   5,505 m²." If the user does not say net or gross, give net and name it.

## Writing quantities into a model

This is an edit (`change/editing.md`). The `ifc5d` package calculates the standard sets, in
project units:

```python
import ifc5d.qto

rules = ifc5d.qto.rules["IFC4QtoBaseQuantities"]  # works for IFC2X3 models too
results = ifc5d.qto.quantify(model, set(elements), rules)
ifc5d.qto.edit_qtos(model, results)
```

Elements that it has no rule for are missing from `results`, among them many doors and
proxies: report `len(results)` of `len(elements)`. Its side areas count every layer, and some
of its volumes are wrong: check both against `takeoff.py` before writing, and leave them out
if they disagree.

## Pitfalls

- **Areas.** The area of a wall or slab is what you see when you look straight at its large
  face, without the openings. Do not work it out yourself: adding up faces counts every
  layer, and the stored `Width` of many slabs is not their thickness.
- **Counting twice.** Do not add classes together without saying so: a roof and its slabs, a
  curtain wall and its panels, a wall and its cladding, or one element in two discipline
  models would count twice. The other way round, `IfcWall` does not contain
  `IfcCurtainWall`: for the walls of a building, give both numbers. Bodies of one element
  that run into each other also count in full, such as the flanges of a bend.
- **Materials.** Volumes per material come from layers: area times `LayerThickness`. An
  element with one material name and no layers cannot be split.
- **Rooms.** Use `Qto_SpaceBaseQuantities.NetFloorArea`, or the measured area if it is
  missing. Read the names first, with `--by name`: roofs and voids ("open to below") are
  often exported as rooms. Leave them out and say so. No number follows a rule such as DIN
  277 by itself.
- **Steel.** A weight that is not stored is the measured volume times 7,850 kg/m³. Say that
  the density is an assumption, and take the volume from the program: your own code gets
  reinforcing bars wrong.
- **Doors and windows.** Count them by type. `OverallWidth` and `OverallHeight` are in
  project units, and some exporters swap the two or write a wrong size: check their product
  against the measured area.
- **Waste, laps and formwork** are not in the model. Add them only if asked, on a line of
  their own.
