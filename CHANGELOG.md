# Changelog

## 0.2.0 (2026-12-29)

**New skills**

- `ifc-create`: build new geometry, with a tested example house and a checker for
  the mistakes viewers do not show.
- `ifc-ids`: write IDS files from requirements, with a program that proves each rule
  can pass and fail.
- `ifc-anonymise`: remove personal and project data, with a proof that it is gone and
  a list of what a person still has to look at.

**New in `ifc`**

- Guides for takeoffs, comparing versions, cleaning, spreadsheets, BCF issues,
  clashes, georeferencing, building services, and schedules and costs.
- Programs: `compare.py`; `takeoff.py`, which measures areas and volumes from the
  shapes and flags stored numbers that disagree with them; and `snapshot.py`, which
  draws a model without a viewer.
- Works with IfcOpenShell 0.8.4 to 0.9.

**Corrected**

- Weights came out 1,000 times too large in kilogram files. Areas and volumes were
  wrong in files that store mm² or mm³. Both followed from using
  `calculate_unit_scale` for more than lengths; `si_factor` replaces it.
- IfcDiff is no longer recommended for comparing versions. With its default
  settings it misses changed properties, materials and opening sizes.
- Shared property sets are not only an IFC2X3 matter. Editing one element's set can
  change others; `unshare_pset` prevents it.
- Fast mode answered from memory after an edit that failed or was never saved. It now
  reads the file again after every script that changed the model. Its token file can be
  read by the user only.
- `create_shape(...).geometry` in one line fails on IfcOpenShell 0.8; the skill now
  says how to do it.

**Repository**

- Tests for IfcOpenShell 0.8.4, 0.8.5 and 0.9.0, run on every pull request. Once a week
  the programs also run on a few public models from real software.
- Tests and evaluation cases are on the `dev` branch, so that you install only the skills.
- `CITATION.cff`.

## 0.1.0

- First version with one skill, `ifc`.
