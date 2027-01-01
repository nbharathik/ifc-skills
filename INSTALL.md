# Install IFC Skills

This guide is for coding agents, and for people who want to do it by hand. You need
Python 3.10 or newer, and for some agents Node.js.

**If you are an agent:** do the three steps in order. Show the user each command before you
install something. If one fails, say what failed and stop; do not force it, for example with
`--break-system-packages`. Change nothing else on the computer.

## 1. IfcOpenShell

See whether it is there already. Any version from 0.8.4 up to 0.9 is fine:

```bash
python -c "import ifcopenshell; print(ifcopenshell.version)"
```

On macOS and Linux the command may be `python3`. If it is missing or older:

```bash
python -m pip install "ifcopenshell>=0.8.4,<0.10"
```

If pip answers `externally-managed-environment`, make an environment in the project:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install "ifcopenshell>=0.8.4,<0.10"
```

## 2. The skill

**Claude Code:**

```bash
claude plugin marketplace add nbharathik/ifc-skills
claude plugin install ifc-skills@ifc-skills
```

**Codex, Cursor, Gemini CLI and most other agents**, from the project folder. Add
`--global` to have it in every project:

```bash
npx -y skills add nbharathik/ifc-skills --skill ifc --yes
```

**Any other agent that can run commands:** copy the folder `skills/ifc` of this repository
into the project, and add this line to the agent's instruction file, such as `AGENTS.md`,
with the real path: "For anything about IFC files, read `skills/ifc/SKILL.md` and follow it."

## 3. Check

1. Run the first command of step 1 again. It must print a version.
2. Find `SKILL.md` of the skill `ifc` where it was installed.
3. Tell the user what was installed and where, and that the skill is there after a restart
   of the agent. In Claude Code, `/reload-plugins` is enough. Then suggest a first question,
   such as "Summarise model.ifc".

## Update

Nothing updates by itself. Use the way you installed it:

- Claude Code needs both commands. The second one alone finds nothing new:

  ```bash
  claude plugin marketplace update ifc-skills
  claude plugin update ifc-skills@ifc-skills
  ```

- other agents: `npx skills update`
- a copy: copy the folder again

Please update version 0.1.0: it could give wrong weights, areas and volumes.
