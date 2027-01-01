<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
    <img src="docs/assets/banner-light.svg" width="100%" alt="IFC Skills: teach any coding agent to query, check and safely edit IFC models.">
  </picture>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2F6BFF" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/IfcOpenShell-0.8%20%7C%200.9-2F6BFF" alt="IfcOpenShell 0.8 and 0.9">
</p>

Ask a coding agent about an `.ifc` file. This skill is a set of instructions and small
programs that make it query the actual file with
[IfcOpenShell](https://ifcopenshell.org/), check the official IFC schema, and say
where each number comes from. For example:

> **What is the net wall area?**
>
> 5,499 m², from `Qto_WallBaseQuantities.NetSideArea` on 178 of 178 walls.
> Measuring the shapes gives 5,505 m².

The numbers are real. The model is the architecture of the public
[DigitalHub](https://github.com/RWTH-E3D/DigitalHub) project of RWTH Aachen, version 2.

## Install

**The easy way.** Copy this into your coding agent:

```text
Install IFC Skills for me by following this guide:
https://raw.githubusercontent.com/nbharathik/ifc-skills/main/INSTALL.md
Then tell me what I can ask about my IFC models.
```

**By hand.** First IfcOpenShell, with Python 3.10 or newer:

```bash
python -m pip install "ifcopenshell>=0.8.4,<0.10"
```

Then the skill, in Claude Code:

```bash
claude plugin marketplace add nbharathik/ifc-skills
claude plugin install ifc-skills@ifc-skills
```

Or in Codex, Cursor and other agents:

```bash
npx skills add nbharathik/ifc-skills
```

Then open a project with an `.ifc` file and ask. Updates and help with problems are in
[INSTALL.md](INSTALL.md).

## What is inside

It is one skill, `ifc`, with a general part and 17 sub-skills. The agent reads the general
part first, then the one sub-skill that your question needs, and then runs scripts on your
file.

### The general skill

[`SKILL.md`](skills/ifc/SKILL.md) holds what every job needs:

- **Rules:** every number comes from a script that ran on your file. The answer says where it
  came from, in which unit, and how many elements it covers. What the file does not hold is
  reported as missing, never guessed.
- **Safety:** when a model may be changed, and what may leave your computer.
- **Choice:** which sub-skill to read for which job.
- **Setup:** how to find IfcOpenShell, run scripts, and hold a large model open between two
  questions.
- **Querying:** storeys, types, properties, quantities, units, materials, classification
  codes, positions and pictures, in IFC2X3, IFC4 and IFC4X3.
- **Pitfalls:** what looks right and is not, such as a fire rating that only says
  "Fire Rating".

[`essentials.md`](skills/ifc/essentials.md) explains IFC itself, and is read when that helps:

- **Schemas and files:** IFC2X3, IFC4 and IFC4X3, and the names that differ between them.
- **Structure:** how project, storeys, rooms, elements and types are linked.
- **Content:** properties, quantities, units, materials, classification codes and shapes.
- **Standards around it:** bSDD, IDS, BCF, MVD and COBie.

For many questions this is enough:

```text
Summarise model.ifc
Explain how model.ifc is built up
How many doors are on each storey?
Which walls have no fire rating?
```

### The sub-skills

Each one is a guide for one kind of job:

| sub-skill | what it does | ask, for example |
|---|---|---|
| **[Measure](skills/ifc/measure)** | | |
| [takeoff](skills/ifc/measure/takeoff.md) | adds up areas, volumes, lengths and weights, checked against the shapes | What is the net wall area per storey? |
| [geometry](skills/ifc/measure/geometry.md) | measures heights and sizes that the file does not store | How high is the top of the roof? |
| [systems](skills/ifc/measure/systems.md) | follows ducts, pipes and cables through their systems and connections | Which pipes have an open end? |
| [georeferencing](skills/ifc/measure/georeferencing.md) | reads and sets map coordinates, rotation and north | Where on the map is this model? |
| [time-and-cost](skills/ifc/measure/time-and-cost.md) | reads and writes construction schedules (4D) and costs (5D) | Which elements are built in week 26? |
| **[Check](skills/ifc/check)** | | |
| [validating](skills/ifc/check/validating.md) | tells if a file is usable, is valid IFC, and meets the rules of an IDS file | Is model.ifc complete and valid? |
| [ids](skills/ifc/check/ids.md) | writes IDS files from plain words, and proves that every rule works | Turn this room list into an IDS file |
| [comparing](skills/ifc/check/comparing.md) | lists what changed between two versions | What changed between v1.ifc and v2.ifc? |
| [clashes](skills/ifc/check/clashes.md) | finds collisions and distances between elements | Which ducts run through walls without an opening? |
| [issues](skills/ifc/check/issues.md) | reads and writes BCF issues | Which issues in review.bcfzip are still open? |
| [names](skills/ifc/check/names.md) | explains IFC classes and properties, and searches bSDD | What does Pset_WallCommon.LoadBearing mean? |
| **[Change](skills/ifc/change)** | | |
| [editing](skills/ifc/change/editing.md) | changes data in a copy, and lists exactly what changed | Add fire rating F30 to the external walls |
| [creating](skills/ifc/change/creating.md) | builds new models, and adds walls, doors or rooms to existing ones | Build a two-storey house, 10 x 8 m, with a gable roof |
| [cleaning](skills/ifc/change/cleaning.md) | cleans, splits, merges and shrinks models, and changes units or schema | Split model.ifc into one file per storey |
| **[Share](skills/ifc/share)** | | |
| [anonymise](skills/ifc/share/anonymise.md) | removes names, addresses, coordinates and project data, with a proof | Make a copy of model.ifc that we can publish |
| [exporting](skills/ifc/share/exporting.md) | writes lists to CSV and Excel, and puts edited lists back into the model | Export a door schedule to Excel |
| [viewer](skills/ifc/share/viewer.md) | shows elements in the IFC Viewer of your editor, and knows what you selected | Highlight the external walls |

### The programs

Tested programs in [`scripts/`](skills/ifc/scripts) do the parts where a mistake would go
unnoticed, such as comparing two versions. They also run without an agent, print JSON, and
never change the model they read:

```bash
python skills/ifc/scripts/compare.py old.ifc new.ifc
```

## Your model stays safe

- A model is changed only when you ask for it: in a copy, and after you have approved the
  change.
- The model stays on your computer. What the agent reads from it goes to the provider of
  the agent, like everything else in the conversation.
- The agent works in a `.ifc-skills/` folder in your project, which git ignores. You can
  delete it afterwards.
- A large model stays in memory between two questions. Only your own computer can reach that
  program, and it ends after 30 minutes without a question.

## IFC Viewer in your editor

In VS Code or a compatible editor, install the [IFC Viewer extension](https://github.com/nbharathik/vscode-ifc-viewer),
open the model, click **Agent** in the status bar, then **Connect to agent**. You can
then select an element and ask about it.

## Contributing and license

To report a wrong answer or change something, see [CONTRIBUTING.md](CONTRIBUTING.md).

The license is [MIT](LICENSE).
