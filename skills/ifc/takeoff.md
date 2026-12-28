# Quantity takeoff

Part of the `ifc` skill. Read this before reporting areas, volumes or lengths for
more than a handful of elements, and before writing quantities into a model.

Run `scripts/takeoff.py` from this skill's folder. It is read-only:

```text
python <skill folder>/scripts/takeoff.py model.ifc IfcWall --by type --out walls.csv
```

It reads the stored quantities and measures the shapes with their openings cut:
the volume of everything, and the area of walls, slabs, coverings, plates and
roofs. It converts everything to metres, leaves out parts whose parent is already
counted, and flags stored numbers that cannot be right. `--by` takes `type`,
`storey` or `material`.

**Read the report in this order:**

1. `flags`. Exporters do write nonsense. In public Revit exports the stored
   `NetArea` of a slab is its whole surface, front, back and edges, so about twice
   the real area. The `GrossVolume` of columns is 10 to several thousand times the
   volume of the shape. Never quote a total with `flagged` next to it; use the
   measured one and say why.
2. `from` next to every total. A total from 5 of 9 walls is not the wall area.
3. Stored against measured. If they agree, quote the stored value and say it was
   checked. If they differ, give both.
4. `notes`: elements without a shape, volume or area, and parts left out. A total
   does not contain them, so say how many are missing.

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
- Programs measure walls with slanted ends or recesses in different ways. The script
  accepts every stored area between the smallest and the largest reading.
- Walls, slabs and coverings overlap in meaning. Do not add classes together
  without saying so: a roof and its slabs, a curtain wall and its panels, or a
  wall and its cladding would be counted twice. The same goes for elements that
  appear in two discipline models.
- Material volumes come from layers: area times `LayerThickness`. An element with
  one material name and no layers cannot be split.
- Rooms: use `Qto_SpaceBaseQuantities.NetFloorArea`. If it is missing, measure
  with `ifcopenshell.util.shape.get_footprint_area(shape.geometry)`. Neither
  follows a national rule such as DIN 277 by itself; say that when it matters.
- Reinforcement: a weight that is not stored is the measured volume times 7,850 kg/m³.
  Say that the density is an assumption. Use the script for the volume, because on
  IfcOpenShell 0.8 `ifcopenshell.util.shape.get_volume` is wrong for bars.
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
