# Review: tidy-fixes
Head: 81006dc65f3452346af5326d8a0cece52231c26c
Range: 1bb71c63e4a1b6123cdaac9a4bad38578a6343b9..81006dc65f3452346af5326d8a0cece52231c26c
Reviewer: Claude subagent (fresh-eyes reviewer, not the author)
Verdict: approve

## Checked
- `media.PROXY_ARGS` equals the old `make_proxies` literal exactly (compared in Python: `True`, all three keys);
  `run.py make_proxies` builds the same argv. `ball_verify.score_all` -> `_score_job((match, f))` ->
  `score_window(match, f, None)` -> `BallCache(match, root=None)`: the pipeline path is identical.
- Astra: `astra.py`, `pipeline/prompts/`, `KEY_FLAGS` untouched; `tests/pipeline/test_astra_cache.py --check
  work/golden/astra_snapshot.json`: snapshot identical (74 answers, 34 commands).
- `docker compose -f <worktree>/compose.yaml config` (with and without `--profile tools`): `web` keeps
  `network_mode: host`, `HOST=0.0.0.0`, the repo bind at its host path, `PYTHON=/opt/venv/bin/python`,
  `HOME=/home/scott`; uid 1000 comes from the Dockerfile `USER`. `pipeline` alone gets `~/.codex` and
  `~/.config/Ultralytics`. `run.py status --json` with an empty `HOME` touches neither (strace), so `web` needs neither.
  The live container was not touched.
- `scripts/test.sh` (with `.venv`, `work/`, `data/court7_*`, `assets/` symlinked from the main checkout, then
  removed): all 58 suites pass (node via mise shims). `tests/hooks/test_git_hooks.py`: ok. On this machine node is
  not on the bare PATH, so both the refusal and the shim case really run.
- test.sh falling back to the main checkout's `.venv` from a worktree: not a hazard. The venv has no editable
  installs (only `distutils-precedence.pth`), code is read from the worktree's cwd, and gate.sh/golden.sh already did this.
  Only caveat: a branch that changes requirements is tested against main's venv until it gets its own.
- `scripts/gate.sh` not run: the code changes are proven output-identical above, and gate.sh runs at the push to main.
  The UI gate's 403 on court7 through symlinks in a worktree does not matter for that push (it runs in the main checkout).

## Findings
- pipeline/run.py:49-51: the comment says the stage Python is chosen "as scripts/lib/python.sh", but run.py has no
  main-checkout `.venv` step (python.sh, golden.py and test_complexity.py do). There are now three copies of the
  lookup with different fallbacks (TIDY_CHECKLIST §3). Fix: correct the comment, or add the step. Better still,
  have python.sh `export PYTHON="$PY"` so golden.py/run.py launched from the shell scripts inherit it, and drop
  golden.py `_venv_python` -> fixed in 81006dc
- meta/ENVIRONMENT.md:29: lists `npm run lint` as host-only "(Playwright, npm)", but the image has npm (Dockerfile
  symlinks npm-cli.js), and this branch made `npm run lint` honour `$PYTHON` for the container. Line 46 of the same
  file lists it among the lookups that honour `PYTHON`. Fix: drop `npm run lint` from the host-only list -> fixed in 81006dc
- compose.yaml:17,21,24,48-49: paths and the container `HOME` now come from `${HOME}`. If compose ever runs under
  `sudo` (HOME=/root), working_dir and the bind point at `/root/repositories/...`, Docker creates that root-owned and
  empty, and the app silently serves nothing. Before this branch the default was the fixed `/home/scott/...`. Fix: log in
  TASKS (e.g. "run compose as scott, never sudo" in ENVIRONMENT, or set `PADEL_REPO` in the include stack) -> fixed in 81006dc ("never sudo" in compose.yaml and ENVIRONMENT)
- scripts/bench_machine.py:65: the benchmark proxies now also get `-movflags +faststart` (an extra mux pass), so
  its `proxy` time is no longer comparable with the LOGBOOK 2026-12-19 figures (42.5 / 40.8 s). Fix: one LOGBOOK
  line saying so -> fixed in 81006dc (LOGBOOK)
- pipeline/media.py, pipeline/ball_verify.py: these edits change no output, but staleness is by mtime, so after the merge
  `astra_merge`, `ball`, `shots` and `fuse` on court7 read as stale and `run.py all --no-astra` would rerun the
  multi-hour ball stage for identical output. This is already TASKS "Staleness is by mtime"; nothing new to log. Worth
  telling Scott at merge (`touch` the outputs if a rerun is not wanted) -> covered by TASKS

## Round 2 (4d588f1..81006dc)
- python.sh now exports an absolute `PYTHON` (`$PWD/.venv/...` or the main checkout's). golden.py reads only
  `GOLDEN_PY`/`PYTHON` (it is only ever started via golden.sh, as `"$PY" golden.py`, so its `sys.executable` fallback is
  the same interpreter). run.py keeps its own lookup for direct use, and its comment is now accurate. One shell owner;
  run.py and test_complexity's ruff lookup are narrow and documented.
- The export's side effects are harmless. In Docker `PYTHON` is already set, and python.sh re-exports the same value.
  On the host it reaches only children of test/gate/golden.sh (node suites -> server `/api/status`, run.py stages),
  which then use the venv instead of `python3`, as intended. The path is absolute, so a child's `cd` cannot break it. The
  last-resort value `python3` is a PATH name, as before.
- scripts/test.sh with symlinks: 58/58 pass (symlinks removed). Nothing new found.
