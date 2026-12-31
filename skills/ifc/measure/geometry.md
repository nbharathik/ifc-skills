# Measuring shapes with your own code

Part of the `ifc` skill. Read this before writing code with `ifcopenshell.geom`. For
areas and volumes, run `scripts/takeoff.py` instead (`measure/takeoff.md`).

Set `use-world-coords`. Output is in metres, so do not scale it again.
`ifcopenshell.util.shape` has `get_volume`, `get_area` and `get_bbox`.

**Calls that fail or crash:**

- Keep the shape in a variable while you read it: `shape = create_shape(...)`,
  then `shape.geometry`. `create_shape(...).geometry` in one line fails on 0.8,
  because the shape is freed too early.
- For more than a few elements use `ifcopenshell.geom.iterator(settings, model,
  multiprocessing.cpu_count(), include=elements)`. Take what you need out of each
  shape before you call `next()`: on 0.8, reading a shape later crashes Python.
- Without `use-world-coords` the iterator can give an element that has an opening
  twice, so store each result under `shape.id`.

**Volumes that are wrong without a warning:**

- On 0.8, `get_volume` is wrong for reinforcing bars. In a public Revit file it gave 0.1
  to 13 times the true volume, because one end of every bar faces the wrong way.
- `get_volume` also gives a number for terrain and other surfaces that are not closed
  and have no volume. `scripts/takeoff.py` handles both cases.
- The default engine and the faster one below can both lose single faces of an element.
  The surface then has a hole, and `scripts/takeoff.py` counts no volume for it.
- On 0.9 the default engine can lose whole solids of an element that has an opening, also
  ones that the opening does not touch: 12 washbasins in a public file come without 4 or
  10 of their 29 parts. `scripts/takeoff.py` counts no volume for them.
- An opening larger than its wall leaves nothing of it, but the default engine then
  shows the wall whole. An opening made with the wrong unit is easily overlooked.
- No engine knows the thickness of an `IfcCenterLineProfileDef`: its volume is wrong.

**The faster engine.** `geometry_library="cgal-simple"` makes the iterator up to ten
times faster. It is also right for surface models with some faces turned round, where
the default engine gives a wrong volume. But it leaves shapes out and says nothing:

- a solid that is revolved, swept along a line, curved (`IfcAdvancedBrep`) or cut by a
  plane is missing;
- an element that has an opening comes back empty;
- in world coordinates, one face without area, as exporters leave them behind, drops
  the whole body.

The mixed engine `hybrid-cgal-simple-opencascade` does not solve this: next to a plain
solid such a solid is still missing, or the plain one is there twice.

So use the faster engine only through `shapes(model, elements, settings)` in
`scripts/takeoff.py`, which gives every element to the engine that can draw it.
Import it, or copy it with the functions it calls. Set
`settings.set("circle-segments", 64)`, or round shapes come out up to 4 % too small.
