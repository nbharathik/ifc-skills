---
name: geometry
description: Heights and other measures from the shapes, with code of your own. Read before writing code with ifcopenshell.geom. For areas and volumes run scripts/takeoff.py instead (measure/takeoff.md).
---

# Measuring shapes

Set `use-world-coords`. Results are in metres, so do not scale them again.
`ifcopenshell.util.shape` has `get_volume`, `get_area` and `get_bbox`. For more than a few
elements use `ifcopenshell.geom.iterator(settings, model, multiprocessing.cpu_count(),
include=elements)`.

## Heights

- `get_top_elevation(shape.geometry)` and `get_bottom_elevation(shape.geometry)` give the
  highest and the lowest point. Do not use the functions of the same module that start with
  `get_element_`: they add a position in project units to a shape in metres, and put the top
  of a roof at 5,730 instead of 9.2 m.
- Roofs, stairs and curtain walls often have no shape of their own. Measure their parts, and
  the parts of those (`element_util.get_parts`). Some files have no `IfcRoof` at all, only
  slabs of type `ROOF`.
- A height counts from the zero of the project, which is often neither the ground nor sea
  level. Say so, or measure the ground too (sea level: `measure/georeferencing.md`).

## The faster engine

`geometry_library="cgal-simple"` makes the iterator up to ten times faster, and it is right
for surface models with some faces turned round, where the default engine gives a wrong
volume. But it leaves shapes out and says nothing:

- a solid that is revolved, swept along a line, curved (`IfcAdvancedBrep`) or cut by a plane;
- every element that has an opening;
- in world coordinates, a body with one face without area, as exporters leave them behind.

The mixed engine `hybrid-cgal-simple-opencascade` does not solve this. So use the faster one
only through `shapes(model, elements, settings)` in `scripts/takeoff.py`, which gives every
element to the engine that can draw it: import it, or copy it with the functions it calls.
Set `settings.set("circle-segments", 64)`, or round shapes come out up to 4 % too small.

## Pitfalls

**Errors and crashes**

- Keep the shape in a variable while you read it: `shape = create_shape(...)`, then
  `shape.geometry`. In one line it fails on 0.8, because the shape is freed too early.
- Take what you need out of each shape of the iterator before you call `next()`. On 0.8,
  reading it later crashes Python.
- Without `use-world-coords` the iterator can give an element that has an opening twice:
  store each result under `shape.id`.

**Wrong without a warning**

- `get_volume` is wrong for reinforcing bars on 0.8, by up to 13 times.
- It also gives a number for surfaces that are not closed and have no volume, such as
  terrain, and for elements that lost a face on the way, which happens with both engines.
- On 0.9 the default engine can lose whole solids of an element that has an opening, also
  ones that the opening does not touch.
- An opening larger than its wall leaves nothing of it, but the default engine shows the
  wall whole. An opening made with the wrong unit is easily overlooked.
- No engine knows the thickness of an `IfcCenterLineProfileDef`: its volume is wrong.
- A bounding box is not a dimension for anything that is not a box.

`scripts/takeoff.py` deals with the first three: it measures the bars right, and counts no
volume where a surface is open or a solid is missing.
