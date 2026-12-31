# Tests

These files are only on the `dev` branch. GitHub runs the tests for every push to `dev`
and for every pull request, also into `main`.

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
| `test_compare_takeoff.py`, `test_clash.py`, `test_other_programs.py` | the programs give known answers and find planted mistakes |
| `test_evals.py` | the questions in `evals/` have true answers and fair graders |
| `test_real_models.py` | the programs survive files from real software; see the top of the file |

The models come from `tests/models.py`, which builds a small house whose numbers
are known. **When a `test_facts` test fails after an IfcOpenShell release, the library
has changed:** correct the sentence in the guide first, then the test.

Every run also tries the newest IfcOpenShell. If only that fails, the run still passes,
except on Mondays: the weekly run is there to notice a change in the library, and it also
tries the programs on a few public models from real software. GitHub switches it off after
60 days without a commit; the *Actions* page has a button to switch it on again.

Whether an agent gives better answers with the skill is a separate question;
[`evals/`](../evals/README.md) measures it.

## Publishing a release

`main` is what people install: `npx skills add` and the Claude Code plugin marketplace
take the files straight from it.

1. On `dev`, set the same version in `skills/ifc/SKILL.md` (`metadata.version`),
   `.claude-plugin/plugin.json`, `CITATION.cff` and `CHANGELOG.md`, and the date in the
   last two. A test checks that the versions match.
2. Look for changes that were made on `main` and never came to `dev`, because the next
   step undoes them. With the tag of the last release, this must print nothing:

   ```bash
   git fetch origin && git log --oneline v0.2.0..origin/main
   ```

3. Copy everything except `tests/` and `evals/` onto a branch that starts at `main`:

   ```bash
   git switch -c release-0.3.0 origin/main
   git rm -rq .
   git checkout origin/dev -- . ':!tests' ':!evals'
   git commit -m "release 0.3.0"
   git push -u origin release-0.3.0
   ```

4. Open a pull request into `main`, wait for the tests, and squash and merge it.
5. Tag it: `git fetch origin && git tag v0.3.0 origin/main && git push origin v0.3.0`.
