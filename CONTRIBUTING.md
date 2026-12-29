# Contributing

Thanks for contributing. If an agent got something wrong, open an issue: what you asked,
what it answered, and what would have been right. Attach a model only if everyone may
see it.

## Two branches

| branch | what it holds |
|---|---|
| `main` | the skills, as people install them |
| `dev` | the same, plus `tests/` and `evals/` |

Work on `dev`, and open pull requests against `dev`. `main` changes only with a release.

## Where things belong

| file | loaded |
|---|---|
| `skills/ifc/SKILL.md` | for every IFC question; keep it under 400 lines |
| `skills/ifc/editing.md` | before any change |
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
2. Ask a few real questions about an `.ifc` file, and check that the answers say where
   each number came from and out of how many. For Claude Code, run
   `claude --plugin-dir path/to/ifc-skills` in the folder with the model;
   `/reload-plugins` picks up your edits.

Never commit IFC models. Git ignores them, and also a folder named `dev/`, where you can
keep private ones.
