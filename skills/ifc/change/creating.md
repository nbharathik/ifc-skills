---
name: creating
description: New models and new geometry, built with the IfcOpenShell API. Read before building a model from a description or a floor plan, and before adding walls, slabs, roofs, stairs, doors, windows or rooms to an existing one.
---

# Creating models

A generated model can open in every viewer and still be wrong: a door 24 cm wide, walls that
overlap at each corner, an opening that cuts nothing. Write IFC4 unless the user needs
something else.

Contents: steps, metres or project units, placement, shapes, openings, types and materials,
adding to an existing model, IFC2X3.

## Steps

1. **Settle the design in numbers.** Outline coordinates, floor-to-floor heights, thicknesses,
   roof pitch, and a table of openings: wall, distance from its start, sill, width, height.
   Take what the user gave, choose sensible values for the rest, and list your assumptions.
   Add the numbers up first: do the rooms fit, is the stair long enough, is there wall left
   between two windows?
2. **Copy `scripts/example_house.py`** to `.ifc-skills/` and change it. It is a complete,
   tested building with every technique below. Keep the design at the top as named numbers,
   and keep the script: the next change is made there, not in the IFC file.
3. **Build one storey, check it, then the next.** Repeat this until `problems` is empty, and
   fix each cause in the script:

   ```text
   python <skill folder>/scripts/check_model.py model.ifc
   ```

   If its `schema_check` says `attributes only`, `pytest` is missing: ask the user to install
   it.
4. **Look at it** with `scripts/snapshot.py`, from two sides (`--view iso --colours model`,
   `--view iso-back`) and at a plan of every storey (`--view top --storey "Ground Floor"
   --cut 1.2`). Compare the pictures with the design: number of doors and windows, the side
   they are on, the direction of the roof, stairs that arrive where the hole is. The check
   does not see gaps, such as a roof above its walls, or a wall that ends short of the slab
   or of its neighbour.
5. **Read a few totals back** from the file (floor area, wall area with `scripts/takeoff.py`,
   elements per class), and compare them with your own sums from step 1.
6. **Report** what was built, your assumptions, the result of the check, and what is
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
| `geometry.create_2pt_wall`, but not with `is_si=False`, which turns the wall | lengths in property and quantity sets; areas and volumes there have units of their own |

Work in metres, and multiply by one constant `K` (project units per metre) for the right-hand
column, as the example does.

## Placement and structure

- `project > site > building > storeys` with `aggregate.assign_object`. Rooms hang on their
  storey the same way; everything else uses `spatial.assign_container`.
- The matrix is always in **world coordinates**, also on upper storeys: a chair on a floor at
  3 m has `z = 3`. The API stores it relative to the storey by itself.
- Set `Elevation` on every storey as well as its placement. It counts from the zero level of
  the building, also when the building stands 12 m above the sea.
- Moving a storey leaves its contents where they were, unless you pass
  `should_transform_children=True`.
- Make one wall per side and storey, not one shape for the whole floor.

## Shapes

`ShapeBuilder` covers nearly everything with three moves. Copy them from the example, because
the position and axis arguments are easy to get wrong:

- **`flat`:** a plan polygon pulled upwards, for walls, slabs and rooms.
- **`upright`:** a polygon in the x-z plane pulled along y, for gables and stairs.
- **`profile`:** a section in the y-z plane pulled along x, for roofs and for walls with a
  sloping top.

**Corners.** Go around the outline anticlockwise, move it inwards by the wall thickness
(`inset`), and give each wall the four corners that belong to it. That leaves no overlap and
no gap at any angle. Rectangles that all run to the corner count every corner twice.

**Heights.** A wall ends at the underside of the slab above, not at the next floor level.
Decide which slab belongs to which storey and stay with it.

**Roofs.** Draw the section of each half, pull it along the ridge and place it on its slope
(`pitch` in the example), so that its layers follow the slope. Cut gable walls to the
underside of the roof by drawing them as a polygon.

## Openings, doors and windows

1. Create an `IfcOpeningElement`, a little deeper than the wall on both sides, and derive its
   placement from the wall's: `wall_matrix @ offset`.
2. Cut it with `feature.add_feature(feature=opening, element=wall)`.
3. Create the door or window, place it inside the opening, and call
   `feature.add_filling(opening=opening, element=door)`.
4. Set `OverallWidth` and `OverallHeight` on the element, and `OperationType` or
   `PartitioningType` on the type. They are not filled in from the shape.

Slabs need openings too, for stairs and shafts.

## Types, materials, colours

- Make a type for everything that repeats, give the type the shape, and assign it with
  `type.assign_type`.
- Walls and slabs get a material layer set on the type, whose layers add up to the real
  thickness. In a wall they count from its origin along local y. So let x run along the outer
  face and y point inwards, and list the outermost layer first. In a slab they count upwards:
  list the lowest layer first.
- A colour on a material shows only on elements made of that one material. For layered
  elements put the style on the shape:
  `style.assign_representation_styles(shape_representation=..., styles=[style])`.
- Look up property and quantity names (`check/names.md`). Do not invent fire ratings, U-values
  or costs: leave out what the user did not give, or mark it clearly as an assumption.

## Adding to an existing model

This is an edit: `change/editing.md` applies, and `scripts/compare.py` must show your new
elements and nothing else.

- Use the file's units, storeys, types and materials. A door type has its own zero point:
  measure how an existing door of that type sits in its wall, and place yours the same way.
- A new wall through a room makes that room smaller. Change its shape too, or its floor counts
  twice.
- `ifcopenshell.util.representation.get_context(model, "Model", "Body", "MODEL_VIEW")` finds
  the context for shapes. Older files may have only a plain `Model` context: use that one, and
  set `RepresentationIdentifier` to `Body` on every new shape.
- Run `check_model.py --limit 1000` on the original as well, and act only on what is new.
  Files from other programs often show dozens of problems, above all `overlap`,
  `wrong opening` and `wrong layers`.

## IFC2X3

It needs more: a user and an application before anything can be created in an empty file
(`owner.add_person_and_organisation`, `owner.add_application`, and the two functions in
`owner.settings`), a `Position` on every profile, `InteriorOrExteriorSpace` on every room, and
an `OwnerHistory` on the relationship that `feature.add_filling` returns. Door and window types
are `IfcDoorStyle` and `IfcWindowStyle`, both with an `OperationType`. A stair needs a
`ShapeType`, its flight has `NumberOfRiser`, and a style has no `Transparency`.
