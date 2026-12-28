# Contributing

Thanks for contributing.

There are four skills in [`skills/`](skills/). Each has a `SKILL.md`, which an agent
loads when the skill applies, and may have guides and programs that it reads or
runs only when needed.

| file | loaded |
|---|---|
| `skills/ifc/SKILL.md` | for every IFC question; keep it under 500 lines |
| `skills/ifc/editing.md` | before any change |
| `skills/ifc/viewer.md` | only when the IFC Viewer is connected |
| the other guides in `skills/ifc/` | for one job each; keep them under 100 lines |
| `skills/ifc/scripts/ifcs.py` | copied into the user's project for fast mode |
| `skills/ifc-create/`, `ifc-ids/`, `ifc-anonymise/` | on their own, for bigger jobs |

Put material in `SKILL.md` only if most conversations need it; otherwise it
belongs in a guide that `SKILL.md` points to. A new job becomes a guide. It becomes
a skill of its own only when someone would ask for it without thinking of the
`ifc` skill.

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

## Tests

The tools must have the same version as IfcOpenShell:

```bash
python -m pip install -r tests/requirements.txt ifcopenshell==0.8.5 \
    ifcpatch==0.8.5 ifccsv==0.8.5 ifcdiff==0.8.5 ifc5d==0.8.5 ifctester==0.8.5 bcf-client==0.8.5
python -m pytest tests
```

| file | checks |
|---|---|
| `test_repo.py` | versions, links, sizes and manifests fit together |
| `test_names.py` | every class, property, function and argument in the guides exists |
| `test_guides.py` | the code in the guides runs as printed and gives the right result |
| `test_facts_*.py` | what the guides say about IfcOpenShell is true |
| `test_compare_takeoff.py`, `test_other_programs.py` | the programs give known answers and find planted mistakes |
| `test_evals.py` | the questions in `evals/` have true answers and fair graders |
| `test_real_models.py` | the programs survive files from real software; see the top of the file |

The models come from `tests/models.py`, which builds a small house whose numbers
are known. **When a `test_facts` test fails after an IfcOpenShell release, the library
has changed:** correct the sentence in the guide first, then the test.

GitHub runs all of this on every pull request. Every Monday it also uses the newest
release, and tries the programs on a few public models from real software. Whether an
agent gives better answers with the skills is a separate question;
[`evals/`](evals/README.md) measures it.

## Try it in dev mode

Run Claude Code from a folder that holds an `.ifc` file (for example `dev/`),
pointing at this repository:

```
claude --plugin-dir "C:\path\to\ifc-skills"
```

Inside the session:

- `/reload-plugins` picks up edits to the skills without restarting.
- `/help` or `/skills` should list `ifc-skills:ifc` and the other three.
- Ask an IFC question, or call a skill directly with `/ifc-skills:ifc`.
- `claude plugin validate .` checks the manifests.

To keep it always on, install it from GitHub:

```
/plugin marketplace add nbharathik/ifc-skills
/plugin install ifc-skills@ifc-skills
```

Or from a local clone: `/plugin marketplace add C:\path\to\ifc-skills`.

## Before you open a pull request

1. Run the tests.
2. Load the skills in a test project next to an `.ifc` model and ask an agent a few
   real questions. Check that the answers name their method and denominator.
3. If you changed a description, run the evaluation cases for that skill.

Never commit IFC models. They are ignored by git; keep private ones in `dev/`.

## Publishing a release

1. Set the same version in every `SKILL.md` (`metadata.version`),
   `.claude-plugin/plugin.json`, `CITATION.cff` and `CHANGELOG.md`, and the date in
   the last two. A test checks that the versions match.
2. Run `claude plugin validate .` and the tests.
3. Push to GitHub. `npx skills add` and the Claude Code plugin marketplace both
   install straight from the repository, so there is nothing else to upload.
4. Tag it: `git tag v0.2.0 && git push --tags`.
