# G5 status: Python lint (ruff), round 2

Done. Branch `worktree-agent-aecb3c3fbf028052c`, on top of bf945a6. No behaviour change.

## Item: add ruff as the Python linter

- **Install.** `ruff==0.17.8` (the current release) is installed into the shared `.venv` with uv (the venv has
  no pip). It is pinned in the new `requirements-dev.txt`. `requirements.txt` stays runtime only.
  meta/ENVIRONMENT.md "Python CV env" has the install line and one paragraph about it.
- **Config: `ruff.toml`.** Not pyproject.toml, because the repo is not a Python package. Settings:
  `target-version = "py312"`; `line-length = 120` (measured: median 49 characters, 99th percentile 116;
  E501 is not enabled, so no reflow); `extend-exclude` work, assets, .venv, meta/scratch.
  Rules: `E4, E7, E9, F` (ruff's defaults) plus `B`, with these ignored, each with a reason in the file:
  - E702 (28 `a = 1; b = 2`), E731 (25 lambdas assigned to a name), E741 (33 variables named `l`): these
    are house style, not bugs. Fixing them would mean about 90 hand edits that change nothing.
  - B007 (unused loop variable): style.
  - B905 (zip without `strict=`): adding `strict=True` changes behaviour (it raises on a length mismatch).
  - B023 (closure over a loop variable): I read all 26 findings (8 sites: astra_adjudicate, astra_endings,
    ball_rally `fit`, fusion/hitters `team_in`, overrides `manual`, synth `sh`, tools/ball/diag `T`,
    tools/ball/labels `at`). Every closure is called inside the same loop iteration, so none is a bug.
    Suppressing them one by one would need about 12 noqa lines, so the rule is ignored in the config.
  - No other B rule has a finding. B006, B008, B904 and the rest stay on to catch new code.
  - Import sorting (I) is **not** enabled. Its auto-fix is not safe here. It moved `import astra` above
    `from _lib import ROOT` in a test, but `_lib` is the import that puts pipeline/ on sys.path. It also
    sorts the sibling pipeline modules in with the third-party ones.
  - E402: no findings. The sys.path imports already have `# noqa: E402` (222 of them), so no per-file
    ignore was needed and I added no noqa.
- **Fixes** (aa53ded, 6 findings):
  - Unused imports `os`, `sys` in tests/pipeline/test_stage_inputs.py.
  - Unused `ROOT` in tests/pipeline/test_astra_ask.py. The auto-fix deleted the whole `from _lib import ROOT`
    line, and that line has a side effect (it puts pipeline/ on sys.path). I restored it as
    `import _lib  # noqa: F401  (puts pipeline/ on sys.path)`, the form the other tests use.
  - Dead store `hitter_team` in pipeline/synth.py:360. The tuple assignment became `prev_type, t = "serve", tb`.
    No RNG draw changed. The variable is never read: the rally loop takes the team from the shot parity.
  - Dead `pw` in tests/pipeline/test_ball_labels.py.
  - `import json, sys` split into two lines in meta/reviews/2026-12-17-astra-visual-qa/run.py.
  - No `--unsafe-fixes`, no `ruff format`.
- **Wiring** (3d639ac): scripts/test.sh has a new "lint" suite, `ruff check .`, which fails on any finding.
  It uses .venv/bin/ruff, or ruff on PATH. When ruff is missing it is skipped (exit 77), with a hint to
  install requirements-dev.txt. package.json has `"lint": ".venv/bin/ruff check ."`. AGENTS.md "Commands"
  has a Lint line. meta/TASKS.md Repo line: "ruff: done round 2" appended.

## Findings for the orchestrator
None. No real bug was found: every B023 site was checked by hand, and the two F841 cases are dead stores.

## Gates (final tree, `git status` clean)
1. scripts/test.sh: all 51 suites passed, including the new `ruff check .` suite.
2. test_astra_cache --check: 74 differences, all `/items/N/dry_run_stdout_sha` (the accepted G3 difference).
   Checked by recording to scratch and diffing every field: nothing else differs, and no calls were made.
3. golden: the script exited with code 3, because its guard saw `work/court7_2026-12-16/ball/rallies/r*.json`
   change during the run. That was the long ball-tracking run in the main checkout, not this run. The
   golden run reads only its input snapshot, so the recomputed outputs are valid. I diffed them against the
   baseline with golden.py's own `diff_trees`: 393 identical, 0 different (model 24/24, pipeline 25/25,
   pipeline-raw 15/15, web 328/328).
4. UI snapshots: OK, 160 files match the baseline.

Intended golden/UI differences: none.

## Stages to rerun on the real match
None. synth.py's change does not alter the synthetic match. The other changes are tests, config and docs.
