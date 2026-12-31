# Editing IFC models

Part of the `ifc` skill. Read this whole file before the first write to any
model, and follow it. A careless write opens cleanly in every viewer and is quietly
wrong.

Edit only when the user asks for a change in this conversation (`SKILL.md`, *Editing
a model*).

**The procedure:**

1. **Copy first.** Work on `model.edited.ifc`; the original stays untouched
   until the user approves.
2. **Read, then propose.** Write one script with an `APPLY` switch. With
   `APPLY = False` it changes nothing and reports how many elements will
   change, how many already hold the value, and before and after for a sample.
   Show that, then wait.
3. **Apply** with `APPLY = True`, through `ifcopenshell.api`, never raw
   `create_entity`.
4. **Save atomically**: write to a temp `.ifc` in the same folder, then
   `os.replace` it onto the target. A viewer that reloads on change must never
   see half a file.
5. **Verify** against the written file: run again with `APPLY = False`, which
   must report nothing to change, then run schema validation. Then run
   `scripts/compare.py original.ifc edited.ifc` from this skill's folder. It must
   list the change the user asked for and nothing else (`check/comparing.md`): if it lists more,
   stop and find out why. If shapes were touched, look at them with `scripts/snapshot.py`.
6. **Report a diff**, not "done": count, attributes, before and after for a
   sample, and confirmation that the original is untouched.

**Good practice:**

- Make it re-runnable: sort targets by GlobalId, and skip elements that already
  hold the value.
- Check where a value lives first. `element_util.get_pset(el, pset,
  should_inherit=False)` shows the occurrence's own set. If the value comes from
  the type, propose editing the type (it affects all its occurrences) rather
  than silently overriding occurrences.
- Look for an existing set, material, classification or type by name before
  creating one. Adding a material or classification twice creates a duplicate.
- Put values the user did not state (derived or estimated) in a clearly named
  set such as `Pset_AgentAuthored`, with source, method and date.
- Write values in the declared units: divide SI values by `si_factor` of the unit
  (`SKILL.md`, *Quantities and units*).

**The API.** Its modules mirror IFC's domains, and you call
`ifcopenshell.api.<module>.<action>(model, ...)`:

- `pset`: `add_pset`, `edit_pset`, `add_qto`, `edit_qto`, `unshare_pset`,
  `remove_pset`
- `attribute.edit_attributes`
- `root`: `create_entity`, `remove_product`, `copy_class`
- `spatial.assign_container`, `aggregate.assign_object`, `type.assign_type`
- `material`: `add_material`, `assign_material`
- `classification`: `add_classification`, `add_reference`
- `geometry`: `edit_object_placement`, `assign_representation`
- also `project`, `context`, `unit`, `group`, `system`, `document`, `sequence`,
  `cost`, `georeference`, `structural`, `alignment`, `drawing`, `style`

Check signatures before use; they change between releases.

**Things that look fine and are not:**

- A new element needs a placement and a container, or no viewer shows it:
  create, place, contain.
- `geometry.edit_object_placement` moves a wall, but not its doors and windows, and often
  not even with `should_transform_children=True`. Move each of them, and each opening that
  did not come along, by the same distance. `compare.py` warns if one was left behind. It
  does not warn about the walls joined to it (`ConnectedTo`, `ConnectedFrom`), the rooms
  beside it and the roof, which do not follow either: look at a plan, list the gaps, ask.
- One property set can serve many elements, in IFC2X3 and in IFC4 files alike, and
  editing it changes all of them. `pset.add_pset` does not help: it returns the
  shared set. If the set serves elements you do not want to change, call
  `pset.unshare_pset(model, products=[...], pset=...)` first, then edit the
  element's own copy.
- `attribute.edit_attributes` and `type.assign_type` can empty `PredefinedType` and
  `ObjectType`. To change only a name or a description, write `element.Name = "..."`.
- `type.assign_type` leaves everything else as it was: the element's own values, often a
  U-value and layers of the old type and its name in `ObjectType`, the thickness of a wall,
  and for a door or window the opening and `OverallWidth`, although its shape is now that
  of the new type. List these and ask.
- In IFC2X3, `classification.add_classification` makes the file invalid. Fill in `Source`
  and `Edition`, and remove the `IfcRelAssociatesClassification` that points to the
  `IfcClassification` itself.
- The API signs every change with the first person and the first program that it finds in
  the file, often those of the original author. Ask whose name to use, and first replace
  the functions `owner.settings.get_user` and `owner.settings.get_application`.
- Removing a storey or an aggregate parent orphans its children, and removing a wall its
  doors and windows. Confirm every deletion and name what it orphans.
- Removing a door or window leaves the hole. Remove its opening too, with
  `feature.remove_feature`, and look at the wall: in many Revit files the hole is also part
  of the wall's own shape.
- Let the API create GlobalIds; never copy one, and never change an existing
  one.
- Using an entity that is already deleted ends Python on 0.8 without any message,
  and gives stale values on 0.9. Removing something can take its parts with it, so
  collect GlobalIds first and look each one up again before using it.

If an apply run fails halfway, start again from the copy on disk.
