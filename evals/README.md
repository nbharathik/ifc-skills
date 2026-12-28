# Does an agent do better with the skills?

The tests in `tests/` check the skills themselves. These cases check the effect: an
agent gets a question about a model with a known answer, once with the plugin and
once without it, and the final message or the written file is graded.

There are 12 tasks and 2 requests that have nothing to do with IFC, where no skill
may start. Most tasks hide a trap: quantities on only some of the walls, areas in
mm², new GlobalIds in the second version, a fire rating that sits on the type.

**What you need**

- Claude Code 2.1.269 or newer, signed in. Every run is a real model call on your plan
  or API account.
- Linux, macOS, or WSL2 on Windows. On Linux also `bubblewrap` and `socat`, because the
  agent's shell commands run in a sandbox.
- A Python with IfcOpenShell first in your `PATH`, plus `ifcpatch`, `ifccsv`,
  `ifctester` and `bcf-client` in the same version, and `pytest`. The sandbox
  can read neither your home folder nor `/tmp`, so put that Python somewhere else, such
  as `/opt/ifc-evals`. If the agent cannot open the skill files either, clone the
  repository outside your home folder as well.
- On Linux, a `TMPDIR` outside `/tmp`. Otherwise the agent cannot write into its own
  folder (seen with version 2.1.358).

```bash
sudo mkdir /opt/ifc-evals && sudo chown "$USER" /opt/ifc-evals
python3 -m venv /opt/ifc-evals && mkdir /opt/ifc-evals/tmp
/opt/ifc-evals/bin/python -m pip install ifcopenshell==0.8.5 ifcpatch==0.8.5 \
  ifccsv==0.8.5 ifctester==0.8.5 bcf-client==0.8.5 pytest
export PATH=/opt/ifc-evals/bin:$PATH TMPDIR=/opt/ifc-evals/tmp
```

**Run it** from the root of the repository. Start with one case:

```bash
claude plugin eval . --scaffold --allow-tools Bash Write Edit --case net-wall-area --runs 1
```

Then one skill, or everything. The full suite is 14 cases, 3 runs each, with and
without the plugin, so 84 runs:

```bash
claude plugin eval . --scaffold --allow-tools Bash Write Edit --tag ifc-ids
claude plugin eval . --scaffold --allow-tools Bash Write Edit --max-cost-usd 20
```

One run of all 14 cases with the plugin cost about 2 US dollars in December 2026.

`--scaffold` lets each case build its model with `make_model.py`. The report shows the
score with the plugin, without it, and the difference. `skill-fired` tells you whether
the right skill started; it is shown but not counted.

The report goes to `evals/results/`, which git ignores. Some accounts also upload it;
add `--no-publish` to keep it on your computer.

**Add a case** when an agent gets something wrong: a folder with `prompt.md`, worded
the way a user would ask, and at least one grader for the result. Add a right and a
wrong answer to `tests/test_evals.py`, so the grader is tested too. The format is
described at https://code.claude.com/docs/en/plugin-evals.
