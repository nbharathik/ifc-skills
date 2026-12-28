# Quantity takeoff

Part of the `ifc` skill. Read this before reporting areas, volumes or lengths for
more than a handful of elements, and before writing quantities into a model.

Run `scripts/takeoff.py` from this skill's folder. It is read-only:

```text
python <skill folder>/scripts/takeoff.py model.ifc IfcWall --by type --out walls.csv
```

It reads the stored quantities, measures the volume of every shape with its
openings cut, converts everything to metres, leaves out parts whose parent is
already counted, and flags stored numbers that cannot be right. `--by` takes
`type`, `storey` or `material`.

**Read the report in this order:**

1. `flags`. Exporters do write nonsense. In public Revit exports the stored
   `GrossVolume` of columns is 10 to several thousand times the volume of the
   shape. Never quote a flagged total; use the measured one and say why.
2. `from` next to every total. A total from 5 of 9 walls is not the wall area.
3. Stored against measured. If they agree, quote the stored value and say it was
   checked. If they differ, give both.
4. `notes`: elements without a shape, parts left out.

**How to say it:** value, unit, net or gross, source, coverage. "5,499 m² net
wall area, from `Qto_WallBaseQuantities.NetSideArea` on 178 of 178 walls;
measuring the shapes gives 5,503 m²."

**Rules:**

- If the user does not say net or gross, give net and name it.
- Wall area is net volume divided by thickness. Do not add up side faces: when an
  exporter writes one solid per layer, that multiplies the area by the number of
  layers. The script does this and says where the thickness came from.
- Walls, slabs and coverings overlap in meaning. Do not add classes together
  without saying so: a roof and its slabs, a curtain wall and its panels, or a
  wall and its cladding would be counted twice. The same goes for elements that
  appear in two discipline models.
- Material volumes come from layers: area times `LayerThickness`. An element with
  one material name and no layers cannot be split.
- Rooms: use `Qto_SpaceBaseQuantities.NetFloorArea`. If it is missing, measure
  with `ifcopenshell.util.shape.get_footprint_area(shape.geometry)`. Neither
  follows a national rule such as DIN 277 by itself; say that when it matters.
- Doors and windows: count by type, and take `OverallWidth` and `OverallHeight`
  from the element. They are in project units.
- Waste, laps, formwork and reinforcement are not in the model. Do not add them
  unless asked, and then as a separate line.

**Writing quantities into a model** that has none is an edit: read `editing.md`
first. The `ifc5d` package calculates standard quantity sets:

```python
import ifc5d.qto

rules = ifc5d.qto.rules["IFC4QtoBaseQuantities"]  # works for IFC2X3 models too
results = ifc5d.qto.quantify(model, set(elements), rules)
ifc5d.qto.edit_qtos(model, results)
```

- Values are in the project's own units, so lengths are in millimetres in a
  millimetre file.
- Elements it has no rule for are missing from `results`, among them many doors
  and proxies. Report `len(results)` of `len(elements)`.
- Its `NetSideArea` and `GrossSideArea` have the layer problem described above.
  Check them against `takeoff.py` before writing, and leave them out if they
  disagree.
