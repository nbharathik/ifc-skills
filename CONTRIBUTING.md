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

## Where things belong

| file | loaded |
|---|---|
| `skills/ifc/SKILL.md` | for every IFC question; keep it under 400 lines |
| `skills/ifc/measure/` | for one job each: quantities, geometry, location, services, costs |
| `skills/ifc/check/` | for one job each: versions, clashes, IDS, BCF |
| `skills/ifc/change/` | for one job each: create, clean; `editing.md` before any change |
| `skills/ifc/share/` | for one job each: anonymise, export, viewer |
| `skills/ifc/scripts/ifcs.py` | copied into the user's project for fast mode |

Put material in `SKILL.md` only if most conversations need it; otherwise it belongs in a
guide that `SKILL.md` points to. A new job becomes a guide in one of the four folders. Keep
guides under 100 lines; only `creating.md`, `ids.md` and `anonymise.md` may be longer.
In a guide, write names of other guides with their folder, such as `change/editing.md`.

## Rules for the skill

- Explain what to do and name the IfcOpenShell functions; agents write routine
  code themselves. Add code only where it is hard to get right, and a program only
  where a mistake would go unnoticed.
- The safety rules for editing stay in `skills/ifc/SKILL.md` too, so they apply
  even if the agent never opens `change/editing.md`.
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
