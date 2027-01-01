# Changelog

## 0.2.0 (2027-01-01)

**New**

- Create: build new geometry, with a tested example house and a checker for the mistakes
  viewers do not show.
- IDS: write IDS files from requirements, with a program that proves each rule can pass
  and fail.
- Anonymise: remove personal and project data, with a proof that it is gone and a list of
  what a person still has to look at.
- Guides for takeoffs, comparing versions, cleaning, spreadsheets, BCF issues,
  clashes, georeferencing, building services, and schedules and costs.
- Programs: `compare.py` lists what changed between two versions. `takeoff.py`
  measures lengths, areas and volumes from the shapes and flags stored numbers that
  disagree with them. `clash.py` finds what goes through what. `snapshot.py` draws a
  model without a viewer.
- Every program refuses a model that was cut off or in which IfcOpenShell reports lines
  that it cannot read, and never writes over the model it reads.
- It is still one skill, `ifc`. Its guides are sorted into `measure/`, `check/`,
  `change/` and `share/`, and all files follow the
  [Agent Skills format](https://agentskills.io/specification). `SKILL.md`, which an agent
  reads for every question, is 40 % shorter than before.
- `essentials.md` explains IFC itself. It now also says which names differ between the
  schemas, where each link between objects is read, and how each kind of value comes back.
- `INSTALL.md`: a guide with which an agent can set up everything by itself.
- Works with IfcOpenShell 0.8.4 to 0.9, and is tested with 0.8.4, 0.8.5 and 0.9.0.

**Corrected**

- Weights came out 1,000 times too large in kilogram files. Areas and volumes were
  wrong in files that store mm² or mm³.
- IfcDiff is no longer recommended for comparing versions. With its default
  settings it misses changed properties, materials and opening sizes.
- IfcClash is no longer recommended for clashes. The function behind its intersection
  mode missed 31 of 112 clashes between two public models; `clash.py` finds them all.
- For furniture and other things in a room, the skill named the room as the storey.
- Editing one element's property set can change other elements that share it, not
  only in IFC2X3 files. The skill now prevents this with `unshare_pset`.
- Fast mode answered from memory after an edit that failed or was never saved. It now
  reads the file again after every script that changed the model. It also skipped
  everything under `if __name__ == "__main__":` and went on with a script that was
  stopped. Its token file can now be read by the user only.
- `create_shape(...).geometry` in one line fails on IfcOpenShell 0.8; the skill now
  says how to do it.

## 0.1.0

- First version with one skill, `ifc`.
