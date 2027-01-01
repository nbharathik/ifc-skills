---
name: validating
description: Whether a model is usable, valid IFC, and holds what an IDS file asks for. Read before saying that a file is complete, valid or as required.
---

# Validating a model

These are three different checks. Always say which of them you ran.

| check | question | how |
|---|---|---|
| Health | is it usable? | a script of your own that counts elements without a shape (except assemblies whose parts carry it), elements on no storey, unnamed elements, duplicate GlobalIds and empty storeys |
| Schema | is it valid IFC? | `ifcopenshell.validate` |
| IDS | does it hold what was agreed? | IfcTester, if the user has an `.ids` file |

**Schema.** Call `ifcopenshell.validate.validate(model, logger)` with
`logger = ifcopenshell.validate.json_logger()`; the issues are in `logger.statements`.
`express_rules=True` also checks the rules inside the schema. That takes about three times as
long and needs `pytest` installed.

**IDS.** Call `ifctester.ids.open(path)`, then `.validate(model)`, then
`ifctester.reporter.Json(specs).report()`. Report the `name` and `status` of each
specification, and `total_applicable_pass` of `total_applicable`. The failing elements are in
`requirements[].failed_entities` with their `global_id` and `reason`.

Group what you found by cause and storey, with counts. Offer to hand it over as BCF issues
(`check/issues.md`) or to fix it as an edit (`change/editing.md`).

## Pitfalls

- A specification that applied to 0 elements has checked nothing, even when its status is a
  pass. Say so.
- IfcTester is wrong about some lengths, weights and groups: see the end of `check/ids.md`
  before you report a surprising failure.
- `Pset_Revit*` and the property sets of companies are not in the standard, but they are not
  invalid either.
- `scripts/check_model.py` is for models that you build yourself. In files from other programs
  it reports dozens of things that are no mistakes.
