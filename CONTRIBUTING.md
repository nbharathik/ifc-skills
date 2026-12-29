# Contributing

Thanks for contributing. If an agent got something wrong, open an issue: what you asked,
what it answered, and what would have been right. Attach a model only if everyone may
see it.

## Two branches

| branch | what it holds |
|---|---|
| `main` | the skills, as people install them |
| `dev` | the same, plus `tests/` and `evals/` |

Work on `dev`, and open pull requests against `dev`.

## Where things belong

| file | loaded |
|---|---|
| `skills/ifc/SKILL.md` | for every IFC question; keep it under 500 lines |
| `skills/ifc/editing.md` | before any change |
| `skills/ifc/viewer.md` | only when the IFC Viewer is connected |
| the other guides in `skills/ifc/` | for one job each; keep them under 100 lines |
| `skills/ifc/scripts/ifcs.py` | copied into the user's project for fast mode |
| `skills/ifc-create/`, `ifc-ids/`, `ifc-anonymise/` | on their own, for bigger jobs |

Put material in `SKILL.md` only if most conversations need it; otherwise it belongs in a
guide that `SKILL.md` points to. A new job becomes a guide. It becomes a skill of its own
only when someone would ask for it without thinking of the `ifc` skill.

## Rules for the skills

- Explain what to do and name the IfcOpenShell functions; agents write routine
  code themselves. Add code only where it is hard to get right, and a program only
  where a mistake would go unnoticed.
- The safety rules for editing stay in `skills/ifc/SKILL.md` too, so they apply
  even if the agent never opens `editing.md`.
- Prefer general IFC knowledge that stays true across IfcOpenShell releases. If
  something depends on the version, say which.
- Every rule must keep answers honest: say where a number came from and out of
  how many.
- **Write down only what you have seen.** A warning about a library needs a test
  that shows the problem.

## Before you open a pull request

1. Run the tests, as described in
   [`tests/README.md`](https://github.com/nbharathik/ifc-skills/blob/dev/tests/README.md).
2. Try the skills next to an `.ifc` file and ask a few real questions. For Claude Code,
   run `claude --plugin-dir path/to/ifc-skills` in the folder with the model;
   `/reload-plugins` picks up your edits. Check that the answers name their method and
   denominator.

Never commit IFC models. Git ignores them; keep private ones in `dev/`.
