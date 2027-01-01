# Contributing

Thanks for contributing. If an agent got something wrong, open an issue: what you asked,
what it answered, and what would have been right. Attach a model only if everyone may
see it.

## Two branches

| branch | what it holds |
|---|---|
| `main` | the skill, as people install it |
| `dev` | the same, plus `tests/` and `evals/` |

Work on `dev`, and open pull requests against `dev`. `main` changes only with a release.

## The files of the skill

| in `skills/ifc/` | what belongs there |
|---|---|
| `SKILL.md` | what most questions need. An agent loads it every time, so it stays under 5,000 tokens |
| `essentials.md` | how IFC itself works, to explain a model or to find where it stores something |
| `measure/`, `check/`, `change/`, `share/` | one guide for each job. An agent reads it only when it needs it |
| `scripts/` | tested programs, where a mistake would go unnoticed |

`SKILL.md` follows the [Agent Skills format](https://agentskills.io/specification). The
guides have the same header, and all use one order:

```markdown
---
name: takeoff
description: What the guide is about. Read before ...
---

# Quantity takeoff

## Steps

## Pitfalls
```

- `name` is the name of the file. `description` says what the guide is about and when to
  read it.
- A job with a fixed order starts with its steps and the program to run. Topics such as
  *Reading* and *Writing* follow, and pitfalls are always the last section.
- `SKILL.md` links every guide, and `README.md` lists it as a sub-skill with an example. A
  guide names another one with its folder, such as `change/editing.md`.
- Keep a guide under 100 lines. A longer one needs a line with its contents.

## Rules for the text

- **Say everything once**, and leave out what an agent knows anyway. Only the safety rules
  for editing are in `SKILL.md` too, so that they apply even if the agent never opens
  `change/editing.md`.
- **Write down only what you have seen.** A warning about a library needs a test that shows
  the problem.
- Explain what to do and name the IfcOpenShell functions. Add code only where it is hard to
  get right. If something depends on the version, say which.
- Every rule must keep answers honest: say where a number came from and out of how many.

## Before you open a pull request

1. Run the tests, as described in
   [`tests/README.md`](https://github.com/nbharathik/ifc-skills/blob/dev/tests/README.md).
   They also check the format.
2. Ask a few real questions about an `.ifc` file, and check that the answers say where
   each number came from and out of how many. For Claude Code, run
   `claude --plugin-dir path/to/ifc-skills` in the folder with the model;
   `/reload-plugins` picks up your edits.

Never commit IFC models. Git ignores them, and also a folder named `dev/`, where you can
keep private ones.
