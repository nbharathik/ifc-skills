# Quantity takeoff

Part of the `ifc` skill. Read this before reporting areas, volumes or lengths for
more than a handful of elements, and before writing quantities into a model.

Run `scripts/takeoff.py` from this skill's folder. It is read-only:

```text
python <skill folder>/scripts/takeoff.py model.ifc IfcWall --by type --out walls.csv
```

It reads the stored quantities and measures the shapes with their openings cut:
the volume of everything, the area of walls, slabs, coverings, plates and roofs,
the floor of rooms, the opening of doors and windows, and the length of pipes,
ducts, beams, columns and members. It converts everything to metres, leaves out parts
whose parent is already counted, and flags stored numbers that cannot be right. `--by`
takes `type`, `storey`, `material`, `name` or a property such as
`Pset_WallCommon.FireRating`. The largest groups come first; if `groups_not_shown` is not
0, repeat with a larger `--limit`. In IFC2X3 only the type says what is a pipe and what a
duct: ask for `IfcPipeSegment` all the same, the script looks at the type.

**Read the report in this order:**

1. `flags`. Exporters do write nonsense. In public Revit exports the stored
   `NetArea` of a slab is its whole surface, front, back and edges, so about twice
   the real area, and its `GrossVolume` 1,000 times the real volume. The `Area` of a
   window can be twice its width by its height. Never quote a total with
   `flagged` next to it; use the measured one and say why.
2. `from` next to every total. A total from 5 of 9 walls is not the wall area.
3. Stored against measured. If they agree, quote the stored value and say it was
   checked. If they differ, give both.
4. `notes`: elements without a shape, volume, area or length, and parts left out.
   A total does not contain them, so say how many are missing. Not noted: bodies of
   one element that run into each other count in full, such as the flanges of a bend.

**How to say it:** value, unit, net or gross, source, coverage. "5,499 m² net
wall area, from `Qto_WallBaseQuantities.NetSideArea` on 178 of 178 walls;
measuring the shapes gives 5,505 m²."

**Rules:**

- If the user does not say net or gross, give net and name it.
- The area of a wall or slab is what you see when you look straight at its large
  face, without the openings. Do not add up faces yourself: when an exporter writes
  one solid per layer, that multiplies the area by the number of layers. Do not
  divide the volume by the stored `Width` either: in public Revit files that is not
  the thickness of many slabs.
- Curved walls, folded roofs and elements that go round a corner have no such face.
  The script divides their volume by the thickness in the file if that fits the
  shape, and says so in `measured_area_method`. Otherwise it gives no area.
- Walls, slabs and coverings overlap in meaning. Do not add classes together
  without saying so: a roof and its slabs, a curtain wall and its panels, or a
  wall and its cladding would be counted twice. The same goes for elements that
  appear in two discipline models. The other way round, `IfcWall` does not contain
  `IfcCurtainWall`: for the walls of a building, give both numbers.
- Material volumes come from layers: area times `LayerThickness`. An element with
  one material name and no layers cannot be split.
- Rooms: use `Qto_SpaceBaseQuantities.NetFloorArea`, or the measured area if it is
  missing. Read the names first, with `--by name`: roofs and voids ("open to below")
  are often exported as rooms, in one public file 2,517 of 6,646 m². Leave them out
  and say so. No number follows a rule such as DIN 277 by itself.
- Reinforcement: a weight that is not stored is the measured volume times 7,850 kg/m³.
  Say that the density is an assumption, and take the volume from the script: your own
  code gets bars wrong (`measure/geometry.md`).
- Doors and windows: count by type. `OverallWidth` and `OverallHeight` of the element
  are in project units. Some exporters swap the two, and one public file says 2.35 m
  for windows of 1.5 m: check their product against the measured area.
- Waste, laps, formwork and reinforcement are not in the model. Do not add them
  unless asked, and then as a separate line.

**Writing quantities into a model** that has none is an edit: read `change/editing.md`
first. The `ifc5d` package calculates standard quantity sets:

```python
import ifc5d.qto

rules = ifc5d.qto.rules["IFC4QtoBaseQuantities"]  # works for IFC2X3 models too
results = ifc5d.qto.quantify(model, set(elements), rules)
ifc5d.qto.edit_qtos(model, results)
```

- Values are in the project's own units.
- Elements it has no rule for are missing from `results`, among them many doors
  and proxies. Report `len(results)` of `len(elements)`.
- Its side areas have the layer problem described above, and some of its volumes are
  wrong too. Check both against `takeoff.py` before writing, and leave them out if
  they disagree.
