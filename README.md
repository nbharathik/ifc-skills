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

## What you can ask

It is one skill, `ifc`, with guides and programs for four kinds of jobs. The agent reads
only the guide it needs.

| | jobs | for example |
|---|---|---|
| **[Measure](skills/ifc/measure)** | counts and properties, quantity takeoff, building services, location, schedules and costs | `Summarise model.ifc` <br> `What is the net wall area per storey?` |
| **[Check](skills/ifc/check)** | missing data, validation, two versions, clashes, IDS rules, BCF issues | `Which walls have no fire rating?` <br> `What changed between v1.ifc and v2.ifc?` <br> `Which ducts run through walls without an opening?` <br> `Turn this room list into an IDS file and test it on model.ifc` |
| **[Change](skills/ifc/change)** | edit data, build new models, clean, split and merge | `Add fire rating F30 to the external walls` <br> `Build a two-storey house, 10 x 8 m, with a gable roof` |
| **[Share](skills/ifc/share)** | anonymise, export to Excel, show elements in the editor | `Make a copy of model.ifc that we can publish` <br> `Export a door schedule to Excel` |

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

## Your model stays safe

- A model is changed only when you ask for it: in a copy, and after you have approved the
  change.
- The model stays on your computer. What the agent reads from it goes to the provider of
  the agent, like everything else in the conversation.
- The agent works in a `.ifc-skills/` folder in your project, which git ignores.

The programs also run without an agent. They print JSON and never change the model they
read:

```bash
python skills/ifc/scripts/compare.py old.ifc new.ifc
```

## IFC Viewer in your editor

In VS Code or a compatible editor, install the [IFC Viewer extension](https://github.com/nbharathik/vscode-ifc-viewer),
open the model, click **Agent** in the status bar, then **Connect to agent**. You can
then select an element and ask about it.

## Contributing and license

To report a wrong answer or change something, see [CONTRIBUTING.md](CONTRIBUTING.md).

The license is [MIT](LICENSE).
