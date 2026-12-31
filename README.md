<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
    <img src="docs/assets/banner-light.svg" width="100%" alt="IFC Skills: teach any coding agent to query, check and safely edit IFC models.">
  </picture>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2F6BFF" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/IfcOpenShell-0.8%20%7C%200.9-2F6BFF" alt="IfcOpenShell 0.8 and 0.9">
  <a href="https://github.com/nbharathik/ifc-skills/actions/workflows/test.yml"><img src="https://github.com/nbharathik/ifc-skills/actions/workflows/test.yml/badge.svg?branch=dev" alt="Tests"></a>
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

**1. IfcOpenShell.** You need Python 3.10 or newer. In a terminal, run this, with
`python3` instead of `python` on macOS and Linux:

```bash
python -m pip install "ifcopenshell>=0.8.4,<0.10"
```

If pip answers `externally-managed-environment`, run `python3 -m venv .venv` and
`source .venv/bin/activate` first, and start the agent from the same terminal. The
agent will tell you when a job needs one more package.

**2. The skill.** In Claude Code, it is a plugin:

```bash
claude plugin marketplace add nbharathik/ifc-skills
claude plugin install ifc-skills@ifc-skills
```

For other agents that can run shell commands, with Node.js installed:

```bash
npx skills add nbharathik/ifc-skills
```

Or copy the folder `skills/ifc` into the agent's skills folder. An agent that does not
know skills needs a line in its instruction file, such as `AGENTS.md`, with the path to
the copy: "For anything involving IFC files, read `skills/ifc/SKILL.md` and follow it."

Then open a project that contains an `.ifc` file and ask. In Claude Code you can also call
the skill by name: `/ifc-skills:ifc` if you installed the plugin, `/ifc` if you copied it.

**To update**, run `claude plugin update ifc-skills@ifc-skills`, or `npx skills update`,
or copy the folder again. Nothing updates by itself. Please update version 0.1.0: it
could give wrong weights, areas and volumes.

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

## How it is tested

Every IFC class, attribute, property, function and argument that a guide names is
checked against IfcOpenShell. The code in the guides is run as printed, the programs are
run on models with known answers, and most traps that a guide warns about have a test.
This happens for IfcOpenShell 0.8.4, 0.8.5 and 0.9.0. The tests are on the
[`dev` branch](https://github.com/nbharathik/ifc-skills/tree/dev/tests), so that you
install only the skill.

The tests check the skill, not what an agent makes of it. An agent can still be
wrong, so look at the source it names.

## IFC Viewer in your editor

In VS Code or a compatible editor, install the [IFC Viewer extension](https://github.com/nbharathik/vscode-ifc-viewer),
open the model, click **Agent** in the status bar, then **Connect to agent**. You can
then select an element and ask about it.

## Contributing, citing, license

To report a wrong answer or change something, see [CONTRIBUTING.md](CONTRIBUTING.md).

If you use this in your research, please cite it. GitHub shows the reference under
**Cite this repository**; it comes from [CITATION.cff](CITATION.cff).

The license is [MIT](LICENSE).
