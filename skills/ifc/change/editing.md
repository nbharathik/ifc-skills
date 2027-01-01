---
name: editing
description: How to change an existing model without damaging it. Read the whole file before the first change, also when you add geometry, clean or import.
---

# Editing a model

A careless write opens cleanly in every viewer and is quietly wrong.

## Steps

1. **Copy.** Work on `model.edited.ifc`. The original stays untouched until the user
   approves.
2. **Propose.** Write one script with an `APPLY` switch. With `APPLY = False` it changes
   nothing and reports how many elements will change, how many already hold the value, and
   before and after for a sample. Show that, then wait for the user.
3. **Apply** with `APPLY = True`, through `ifcopenshell.api`, never with raw
   `create_entity`. Let the API make the GlobalIds; never copy or change one.
4. **Save** to a temporary `.ifc` in the same folder, then `os.replace` it onto the target:
   a viewer that reloads must never see half a file. Never save with
   `model.write("x.ifczip")`, which can delete a file called `x.ifc` in the same folder.
5. **Verify** the written file. Run the script again with `APPLY = False`: it must find
   nothing to change. Run the schema validation (`check/validating.md`). Then run
   `scripts/compare.py original.ifc edited.ifc` (`check/comparing.md`): it must list the
   change the user asked for and nothing else. If it lists more, stop and find out why. If
   shapes were touched, look at them with `scripts/snapshot.py`.
6. **Report the difference**, not "done": count, attributes, before and after for a sample,
   and that the original is untouched.

If an apply run fails halfway, start again from the copy on disk.

## Before you write a value

- Look up the class, the set and the property (`check/names.md`). Validation does not report
  a wrong name.
- Look where it lives. `element_util.get_pset(el, pset, should_inherit=False)` shows the
  element's own set. If the value comes from the type, propose to edit the type, which
  changes all its elements, rather than overriding it here and there.
- Look for an existing set, material, classification or type by name. Adding a material or
  classification twice makes a duplicate.
- Put values that the user did not state (derived or estimated) in a clearly named set such
  as `Pset_AgentAuthored`, with source, method and date.
- Write in the units of the file: divide SI values by `si_factor` of the unit (`SKILL.md`).
- Sort the targets by GlobalId and skip elements that already hold the value, so that the
  script can run again.

**The API** is called as `ifcopenshell.api.<module>.<action>(model, ...)`. Check the signature
first, because it can change between releases. Used most: `pset.add_pset`, `pset.edit_pset`,
`pset.remove_pset`, `pset.add_qto`, `pset.edit_qto`, `attribute.edit_attributes`,
`root.create_entity`, `root.remove_product`, `root.copy_class`, `spatial.assign_container`,
`aggregate.assign_object`, `type.assign_type`, `material.add_material`,
`material.assign_material`, `classification.add_reference` and
`geometry.edit_object_placement`. There are more modules, such as `project`, `context`,
`unit`, `group`, `system`, `document`, `sequence`, `cost`, `georeference`, `structural`,
`alignment`, `drawing` and `style`.

## Pitfalls

**Data**

- One property set can serve many elements, and editing it changes all of them.
  `pset.add_pset` does not help: it returns the shared set. List who uses it with
  `element_util.get_elements_by_pset(pset)`. If others do and should stay as they are, call
  `pset.unshare_pset(model, products=[...], pset=...)` first, then edit the element's own
  copy. The call fails if nobody else uses the set.
- `attribute.edit_attributes` and `type.assign_type` can empty `PredefinedType` and
  `ObjectType`. To change only a name or a description, write `element.Name = "..."`.
- `type.assign_type` leaves everything else as it was: the element's own values, often a
  U-value and layers of the old type and its name in `ObjectType`, the thickness of a wall,
  and for a door or window the opening and `OverallWidth`, although its shape is now that of
  the new type. List these and ask.
- In IFC2X3, `classification.add_classification` makes the file invalid. Fill in `Source` and
  `Edition`, and remove the `IfcRelAssociatesClassification` that points to the
  `IfcClassification` itself.
- The API signs every change with the first person and the first program in the file, often
  those of the original author. Ask whose name to use, and first replace the functions
  `owner.settings.get_user` and `owner.settings.get_application`.

**Shapes**

- A new element needs a placement and a container, or no viewer shows it.
- `geometry.edit_object_placement` moves a wall but not its doors and windows. With
  `should_transform_children=True` they came along in every real export we tried, but not in
  models built with IfcOpenShell, and a hole without a door may stay behind too. So look
  where each door, window and opening is afterwards, and move only those that stayed.
- Joined walls (`ConnectedTo`, `ConnectedFrom`), the rooms beside a wall and the roof never
  follow it. `compare.py` warns only about doors and windows left behind: look at a plan,
  list the gaps, ask.

**Deleting**

- Confirm every deletion, and name what it leaves behind: the contents of a storey, the parts
  of an assembly, the doors and windows of a wall.
- A deleted door or window leaves its hole. Remove the opening too, with
  `feature.remove_feature`, and look at the wall: in many Revit files the hole is also part
  of the wall's own shape.
- A deletion can take parts along. Collect GlobalIds first, and look each one up again before
  you use it: a deleted entity ends Python on 0.8 without a message, and gives stale values
  on 0.9.
