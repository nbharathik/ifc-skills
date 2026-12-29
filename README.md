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

Ask a coding agent about an `.ifc` file. The skills make it query the actual file
with [IfcOpenShell](https://ifcopenshell.org/), check the official IFC schema, and
give answers based on the model.

| skill | what it does |
|---|---|
| [`ifc`](skills/ifc/SKILL.md) | answer questions, check, measure, compare, export, clean and safely edit models |
| [`ifc-create`](skills/ifc-create/SKILL.md) | build new geometry, then check it and look at it |
| [`ifc-ids`](skills/ifc-ids/SKILL.md) | turn requirements into IDS files, and prove that every rule works |
| [`ifc-anonymise`](skills/ifc-anonymise/SKILL.md) | remove names, addresses and coordinates before a model is shared |

## Requirements

- A coding agent that can run shell commands.
- Python 3.10 or newer.
- IfcOpenShell 0.8.4 to 0.9:

  ```bash
  python -m pip install "ifcopenshell>=0.8.4,<0.10"
  ```

  Use `python3` on macOS and Linux. Some jobs need one more package, such as
  `ifctester` or `ifcpatch`. The agent will tell you, and it must have the same
  version as IfcOpenShell.

## Install

### Claude Code plugin

```bash
claude plugin marketplace add nbharathik/ifc-skills
claude plugin install ifc-skills@ifc-skills
```

### Other agents

With Node.js installed:

```text
npx skills add nbharathik/ifc-skills
```

For an agent that supports skill folders, copy the folders in `skills/` into the
agent's skills folder, next to each other, and add:

```text
For anything involving IFC files, read ifc/SKILL.md and follow it.
```

`ifc` works alone. The other three use its programs, so keep `ifc` with them.

## Use it

Open a project that contains an `.ifc` file and ask:

- `Summarise model.ifc`
- `What is the net wall area?`
- `Which walls have no fire rating?`
- `Check this model against requirements.ids`
- `What does IfcCovering mean?`
- `Add fire rating F30 to the external walls`
- `What changed between v1.ifc and v2.ifc?`
- `Which ducts run through walls without an opening?`
- `Write a BCF issue for the doors without a fire rating`
- `Turn this room list into an IDS file and test it on model.ifc`
- `Build a two-storey house, 10 x 8 m, with a gable roof`
- `Make a copy of model.ifc that we can publish`

To call one explicitly in Claude Code, use `/ifc-skills:ifc`,
`/ifc-skills:ifc-create`, `/ifc-skills:ifc-ids` or `/ifc-skills:ifc-anonymise`.

The agent works in a `.ifc-skills/` folder in your project, which git ignores.
For large models it uses a fast mode that reads the file once.

## What's inside

```
skills/
├── ifc/
│   ├── SKILL.md            loaded for every IFC question
│   ├── takeoff.md          areas, volumes, lengths, weights
│   ├── comparing.md        what changed between two versions
│   ├── editing.md          read before any change
│   ├── cleaning.md         repair, split, merge, convert
│   ├── exporting.md        CSV and Excel, out and back in
│   ├── issues.md           BCF
│   ├── clashes.md          collisions and clearances
│   ├── georeferencing.md   where the building stands
│   ├── systems.md          pipes, ducts, connections
│   ├── time-and-cost.md    4D and 5D
│   ├── viewer.md           the IFC Viewer in your editor
│   └── scripts/            compare, takeoff, snapshot, and a fast mode for large models
├── ifc-create/             SKILL.md, an example house, a model checker
├── ifc-ids/                SKILL.md, a program that proves IDS rules
└── ifc-anonymise/          SKILL.md, a program that removes data and proves it
```

An agent reads a guide only when the job needs it. The programs print JSON, never
change the file you give them, and can be used without an agent, for example
`python skills/ifc/scripts/compare.py old.ifc new.ifc`.

## How it is tested

Every IFC class, property, function and argument that a guide names is checked
against IfcOpenShell. The code in the guides is run as printed, the programs are
run on models with known answers, and every trap a guide warns about has a test.
This happens for IfcOpenShell 0.8.4, 0.8.5 and 0.9.0. The tests are on the
[`dev` branch](https://github.com/nbharathik/ifc-skills/tree/dev/tests), so that you
install only the skills.

## IFC Viewer in your editor

In VS Code or a compatible editor, install the [IFC Viewer extension](https://github.com/nbharathik/vscode-ifc-viewer),
open the model, and click **Connect to agent**. You can then select an element
and ask about it.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## Citing

If you use this in your research, please cite it. GitHub shows the reference under
**Cite this repository**; it comes from [CITATION.cff](CITATION.cff).

## License

[MIT](LICENSE)
