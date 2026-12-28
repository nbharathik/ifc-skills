---
name: ifc-create
description: Use to build new IFC geometry with IfcOpenShell, such as a house, an office floor, a test model or a building from a description or floor plan, and to add new walls, slabs, roofs, stairs, doors, windows or rooms to an existing model. Covers units, placement, clean wall corners, openings, types, materials and colours, and checks the result by measuring it and looking at pictures of it. For questions about a model or changes to its data use the ifc skill.
license: MIT
metadata:
  version: "0.2.0"
---

# Creating IFC models

A generated model can open in every viewer and still be wrong: a door 24 cm wide,
walls that overlap at each corner, an opening that cuts nothing. Work from numbers,
measure what you built, and look at it before you say it is done.

This skill is part of ifc-skills and works together with the `ifc` skill in the
folder next to it. If that folder is missing, leave out the pictures and say so.

## Setup

Python 3.10+ and IfcOpenShell 0.8.4 or later, below 0.10. If
`python -c "import ifcopenshell; print(ifcopenshell.version)"` fails, ask the user
to run `python -m pip install "ifcopenshell>=0.8.4,<0.10" pytest` and stop.
(`pytest` lets the check test the schema's own rules.) Keep scripts in
`.ifc-skills/` in the project, with a `.gitignore` containing `*`.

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
4. **Check** with `scripts/check_model.py` until `problems` is empty.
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

`edit_object_placement` and `create_2pt_wall` have `is_si=False` to switch. Work in
metres throughout and multiply by one constant `K` (project units per metre) for
the right-hand column, as the example does. Areas and volumes in quantity sets
follow the project's own area and volume units.

## Placement and structure

- `project > site > building > storeys` with `aggregate.assign_object`. Rooms hang
  on their storey the same way; everything else uses `spatial.assign_container`.
  An element without a storey is invisible in many programs.
- The matrix is always in **world coordinates**, also on upper storeys: a chair on a
  floor at 3 m has `z = 3`. The API stores it relative to the storey by itself.
- Set `Elevation` on every storey as well as its placement. They are two separate
  numbers.
- Moving a storey leaves its contents where they were, unless you pass
  `should_transform_children=True`.
- One thing per element: one wall per side and storey, not one shape for the whole
  floor.

## Shapes

`ShapeBuilder` covers nearly everything with two moves, `flat` and `upright` in the
example:

- **flat:** a plan polygon pulled upwards, for walls, slabs and rooms.
- **upright:** a polygon standing in the x-z plane pulled sideways, for gables,
  sloped roofs, stairs and anything defined by its section. The position and axis
  arguments are easy to get wrong; copy them.

**Corners.** Go around the outline anticlockwise, move it inwards by the wall
thickness (`inset`), and give each wall the four corners that belong to it. The
result has no overlap and no gap at any angle, also around inner corners.
Rectangles that all run to the corner count every corner twice.

**Heights.** A wall ends at the underside of the slab above, not at the next floor
level. Decide which slab belongs to which storey and stay with it.

**Roofs.** Draw the section and pull it along the ridge. Cut gable walls to the
underside of the roof by drawing them as a polygon, not by letting them stick out.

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
  with `type.assign_type`. The file stays small and later changes are made once.
- Walls and slabs get a material layer set on the type. The layers must add up to
  the real thickness.
- A colour on a material shows only on elements made of that one material. For
  layered elements put the style on the shape:
  `style.assign_representation_styles(shape_representation=..., styles=[style])`.
- Property and quantity names: look them up, as described in the `ifc` skill.
  Do not invent fire ratings, U-values or costs. Leave out what the user did not
  give, or mark it clearly as an assumption.

## Adding to an existing model

Read `editing.md` in the `ifc` skill first: work on a copy and propose before you
write. Then:

- Use the file's units, storeys, types and materials. Look for them by name before
  creating new ones.
- `ifcopenshell.util.representation.get_context(model, "Model", "Body", "MODEL_VIEW")`
  finds the context for shapes. Older files may have only a plain `Model` context;
  use that one.
- After writing, run `compare.py` from the `ifc` skill. It must show your new
  elements and nothing else.

**IFC2X3** needs more: a user and an application before anything can be created in
an empty file (`owner.add_person_and_organisation`, `owner.add_application`, and the
two functions in `owner.settings`), a `Position` on every profile,
`InteriorOrExteriorSpace` on every room, and an `OwnerHistory` on the relationship
that `feature.add_filling` returns.

## Check and look

```text
python <this folder>/scripts/check_model.py model.ifc
python <ifc skill folder>/scripts/snapshot.py model.ifc out.png --view iso --colours model
python <ifc skill folder>/scripts/snapshot.py model.ifc plan.png --view top --storey "Ground Floor" --cut 1.2
```

The other views are `iso-back`, `north`, `south`, `east` and `west`.

`check_model.py` finds wrong sizes, missing storeys and shapes, doors outside walls,
openings that cut nothing, overlaps, duplicates, floating parts and schema errors.
Fix the cause in the script and build again; do not patch the IFC.

Then open the pictures and compare them with the design: number of doors and
windows, which side they are on, roof direction, stairs that arrive where the hole
is. A check that passes says the model is consistent. Only the picture and the
numbers say that it is what the user asked for.

Finally read a few totals back from the file (floor area, wall area with
`takeoff.py` from the `ifc` skill, number of elements per class) and compare them
with your own sums from step 1. In a script of your own, keep the shape in a variable:
`shape = create_shape(settings, element)`, then `shape.geometry`. In one line it fails
on 0.8.
