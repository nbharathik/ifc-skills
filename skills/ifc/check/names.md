---
name: names
description: Classes, property sets and properties of the IFC standard, and terms of bSDD. Read to explain one, to find the real name behind building words such as "fire rating", when a query finds nothing, and before an edit that uses a name you are not sure of.
---

# Looking up IFC names

## Steps

1. **Ask IfcOpenShell.** It ships the documentation of IFC2X3, IFC4 and IFC4X3, so pass the
   schema of the model. In `ifcopenshell.util.doc`:
   - `get_entity_doc(schema, "IfcCovering")`: description, attributes, predefined types and
     `spec_url`. An unknown class raises an error.
   - `get_property_set_doc(schema, "Pset_WallCommon")` lists the properties of a set,
     `get_property_doc(schema, pset, prop)` explains one, and
     `get_predefined_type_doc(schema, cls, value)` explains a predefined type. They return
     `None` for an unknown name, and for every `Qto_*` name in IFC2X3, which has no standard
     quantity sets.

2. **If the name is unknown, search.** Read the other properties of the same set first:
   `Pset_WallCommon` has no `ThermalRating`, but `ThermalTransmittance`. Then go through each
   file in `ifcopenshell.util.pset.get_template(schema).templates`, its
   `by_type("IfcPropertySetTemplate")` and their `HasPropertyTemplates`. Compare letters and
   digits only, ignore case, and rank close names with `difflib`, those that share a word
   first.

3. **Report** the meaning in prose with its `spec_url`, which is the full page of the
   standard. If the exact name does not exist, say so and list the closest real names. Never
   silently pick one.

**Which sets may a class have?**
`ifcopenshell.util.pset.get_template(schema).get_applicable_names(cls)`. That is what the
standard allows, not what the file contains.

**Where does a class stand in the hierarchy?** Take
`ifcopenshell.ifcopenshell_wrapper.schema_by_name(model.schema_identifier)`, then
`declaration_by_name(cls)` with `supertype()`, `subtypes()` and `all_attributes()`.

## Terms outside IFC

bSDD, the buildingSMART Data Dictionary, has classifications and properties of many
publishers. Ask the user before going online, and send only the search words, never model
data. It needs no login, and its
[documentation](https://app.swaggerhub.com/apis-docs/buildingSMART/Dictionaries/v1) has more
calls than these two:

- `GET https://api.bsdd.buildingsmart.org/api/TextSearch/v1?SearchText=<words>` returns
  `classes`, `properties` and `dictionaries`, each with `name`, `uri` and `dictionaryName`.
- `GET https://api.bsdd.buildingsmart.org/api/Class/v1?Uri=<uri>` returns `name`, `code`,
  `definition`, `dictionaryUri` and `status`.
