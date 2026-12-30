---
name: ifc-create
description: Use to create new IFC models or geometry, such as a house, an office floor, a test model or a building from a description or floor plan, and to add new walls, slabs, roofs, stairs, doors, windows or rooms to an existing IFC model. For questions about a model and all other changes to it use the ifc skill.
license: MIT
metadata:
  version: "0.2.0"
---

# Creating IFC models

A generated model can open in every viewer and still be wrong: a door 24 cm wide,
walls that overlap at each corner, an opening that cuts nothing.

This skill is part of ifc-skills and works together with the `ifc` skill in the
folder next to it. If that folder is missing, leave out the pictures and say so.

## Setup

Python 3.10+ and IfcOpenShell 0.8.4 or later, below 0.10. If
`python -c "import ifcopenshell; print(ifcopenshell.version)"` fails, ask the user
to run `python -m pip install "ifcopenshell>=0.8.4,<0.10" pytest` and stop. Keep
scripts in `.ifc-skills/` in the project, with a `.gitignore` containing `*`.

Write IFC4 unless the user needs something else.

## Work in this order

1. **Settle the design in numbers.** Outline coordinates, floor-to-floor heights,
   thicknesses, roof pitch, and a table of openings: wall, distance from its
   start, sill, width, height. Take what the user gave, choose sensible values for
   the rest, and list your assumptions. Add the numbers up before writing code:
   do the rooms fit, is the stair long enough, is there wall left between two
   windows?
2. **Copy `scripts/example_house.py`** into `.ifc-skills/` and change it. It is a
   complete, tested building with every technique below. Keep the design at the top
   as named numbers, and keep the script: the next change is made there, not in the
   IFC file.
3. **Build one storey, check it, then the next.**
4. **Check** with `scripts/check_model.py` until `problems` is empty. If its
   `schema_check` says `attributes only`, `pytest` is missing: ask the user to install it.
5. **Look** at pictures from at least two sides and one floor plan per storey.
6. **Report** what was built, your assumptions, the check result and what is
   simplified.

## Metres or project units

This is what goes wrong most, and nothing warns you. In a millimetre project:

| takes metres | takes project units |
|---|---|
| `geometry.edit_object_placement(matrix=...)` | `geometry.add_door_representation`, `add_window_representation` |
| `geometry.add_wall_representation` | everything from `ShapeBuilder` |
| `geometry.add_slab_representation` | profile sizes (`XDim`, `Radius` and so on) |
| `geometry.add_profile_representation(depth=...)` | `LayerThickness` of material layers |
| `geometry.add_mesh_representation` | attributes: `Elevation`, `OverallWidth`, `OverallHeight`, `RiserHeight` |
| `geometry.create_2pt_wall` | lengths in property and quantity sets |

Work in metres throughout and multiply by one constant `K` (project units per metre)
for the right-hand column, as the example does. Do not use `is_si=False` in
`create_2pt_wall`: it turns the wall into a wrong direction. Areas and volumes in
quantity sets follow the project's own area and volume units.

## Placement and structure

- `project > site > building > storeys` with `aggregate.assign_object`. Rooms hang
  on their storey the same way; everything else uses `spatial.assign_container`.
- The matrix is always in **world coordinates**, also on upper storeys: a chair on a
  floor at 3 m has `z = 3`. The API stores it relative to the storey by itself.
- Set `Elevation` on every storey as well as its placement. It counts from the zero
  level of the building, also when the building stands 12 m above the sea.
- Moving a storey leaves its contents where they were, unless you pass
  `should_transform_children=True`.
- One thing per element: one wall per side and storey, not one shape for the whole
  floor.

## Shapes

`ShapeBuilder` covers nearly everything with three moves. Copy them from the example,
because the position and axis arguments are easy to get wrong:

- **`flat`:** a plan polygon pulled upwards, for walls, slabs and rooms.
- **`upright`:** a polygon in the x-z plane pulled along y, for gables and stairs.
- **`profile`:** a section in the y-z plane pulled along x, for roofs and for walls
  with a sloping top.

**Corners.** Go around the outline anticlockwise, move it inwards by the wall
thickness (`inset`), and give each wall the four corners that belong to it. The
result has no overlap and no gap at any angle, also around inner corners.
Rectangles that all run to the corner count every corner twice.

**Heights.** A wall ends at the underside of the slab above, not at the next floor
level. Decide which slab belongs to which storey and stay with it.

**Roofs.** Draw the section of each half, pull it along the ridge and place it on its
slope (`pitch` in the example), so that its layers follow the slope. Cut gable walls to
the underside of the roof by drawing them as a polygon, not by letting them stick out.

## Openings, doors and windows

1. Create an `IfcOpeningElement`, a little deeper than the wall on both sides, with
   its placement derived from the wall's: `wall_matrix @ offset`.
2. `feature.add_feature(feature=opening, element=wall)` cuts it.
3. Create the door or window, place it inside the opening, and
   `feature.add_filling(opening=opening, element=door)`.
4. Set `OverallWidth` and `OverallHeight` on the element, and `OperationType` or
   `PartitioningType` on the type. They are not filled in from the shape.

Slabs need openings too, for stairs and shafts.

## Types, materials, colours

- Make a type for everything that repeats, give the type the shape, and assign it
  with `type.assign_type`.
- Walls and slabs get a material layer set on the type. The layers must add up to
  the real thickness. In a wall they count from its origin along local y. So let x run
  along the outer face and y point inwards, and list the outermost layer first. In a
  slab they count upwards from its origin: list the lowest layer first.
- A colour on a material shows only on elements made of that one material. For
  layered elements put the style on the shape:
  `style.assign_representation_styles(shape_representation=..., styles=[style])`.
- Property and quantity names: look them up, as described in the `ifc` skill.
  Do not invent fire ratings, U-values or costs. Leave out what the user did not
  give, or mark it clearly as an assumption.

## Adding to an existing model

Read `editing.md` in the `ifc` skill first: work on a copy, propose before you
write, and run `compare.py` afterwards. It must show your new elements and nothing
else.

- Use the file's units, storeys, types and materials. A door type has its own zero
  point: measure how an existing door of that type sits in its wall, and place yours
  the same way.
- A new wall through a room makes that room smaller. Change its shape too, or its floor
  counts twice.
- `ifcopenshell.util.representation.get_context(model, "Model", "Body", "MODEL_VIEW")`
  finds the context for shapes. Older files may have only a plain `Model` context: use
  that one, and set `RepresentationIdentifier` to `Body` on every new shape.
- Run `check_model.py --limit 1000` on the original as well, and act only on what is
  new. Files from other programs often show dozens of problems, above all `overlap`,
  `wrong opening` and `wrong layers`.

**IFC2X3** needs more: a user and an application before anything can be created in
an empty file (`owner.add_person_and_organisation`, `owner.add_application`, and the
two functions in `owner.settings`), a `Position` on every profile,
`InteriorOrExteriorSpace` on every room, and an `OwnerHistory` on the relationship
that `feature.add_filling` returns. Door and window types are called `IfcDoorStyle` and
`IfcWindowStyle`, both with an `OperationType`, a stair needs a `ShapeType` and its flight
has `NumberOfRiser`, and a style has no `Transparency`.

## Check and look

```text
python <this folder>/scripts/check_model.py model.ifc
python <ifc skill folder>/scripts/snapshot.py model.ifc out.png --view iso --colours model
python <ifc skill folder>/scripts/snapshot.py model.ifc plan.png --view top --storey "Ground Floor" --cut 1.2
```

The other views are `iso-back`, `north`, `south`, `east` and `west`.

Fix the cause of a problem in the script and build again; do not patch the IFC.

Then open the pictures and compare them with the design: number of doors and
windows, which side they are on, roof direction, stairs that arrive where the hole
is. The check does not see gaps: a roof above its walls, or a wall that ends short of
the slab or of its neighbour. And only the picture and the numbers say that the model
is what the user asked for.

Finally read a few totals back from the file (floor area, wall area with
`takeoff.py` from the `ifc` skill, number of elements per class) and compare them
with your own sums from step 1.

In a script of your own, keep the shape in a variable:
`shape = create_shape(settings, element)`, then `shape.geometry`. In one line it fails
on 0.8.
