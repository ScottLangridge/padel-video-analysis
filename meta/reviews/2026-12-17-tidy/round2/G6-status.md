# G6 status: machine-checked structure (gate.sh + structural fitness tests)

Branch `worktree-agent-a1823aa3a183a56ac`. Behaviour-preserving: no pipeline or web code changed; golden,
UI and Astra snapshot identical (gate output below).

## Item 1: scripts/gate.sh (done)

`scripts/gate.sh` (`npm run gate`) runs, in order, every gate even after a failure, then prints a
summary table (gate, result, seconds) and exits 1 if any failed:

| gate | runs |
|---|---|
| clean | `git status --porcelain` must be empty; `meta/scratch/*` lines are printed as a warning only. `--allow-dirty` reports instead of failing (a trial run; says so in the result) |
| test | `scripts/test.sh` (now includes tests/structure/) |
| golden | `scripts/golden.sh check` |
| ui | `node scripts/ui-snapshots.mjs check` |
| astra | `tests/pipeline/test_astra_cache.py --check` on a copy of the snapshot (`--check` writes `<snapshot>.current.d` next to the file it checks; the copy keeps work/golden untouched) |

Refs default to the repo's `work/golden` (`GOLDEN_REF`, `UI_REF=work/golden/ui/baseline`,
`ASTRA_SNAPSHOT=work/golden/astra_snapshot.json`); in a worktree whose `work/` is a symlink that is the
main checkout's baseline. Outputs go to `GATE_OUT` (default `mktemp -d`, removed when everything passes,
kept on failure), `GOLDEN_OUT=$GATE_OUT/golden`, `UI_OUT=$GATE_OUT/ui`; all overridable. The Python is
`.venv/bin/python`, else the main checkout's (same rule as golden.sh). It never records baselines.

Docs: AGENTS.md "Regression gates" (two lines: gate.sh, and the structural tests in test.sh), README
(quick start, scripts and tests rows), meta/PLAN.md "Regression gates", docs/PIPELINE.md (golden section
note + new "Structural fitness tests" section), docs/WEB.md (UI section note + tests paragraph).

## Item 2: structural fitness tests (done)

`tests/structure/test_*.py` (standard library; picked up by test.sh as python suites; helpers in
`tests/structure/lib/fitness.py`, a `tests/*/lib/*` helper for test.sh). One allowlist:
`tests/structure/allowlist.json`, a section per check, a reason per entry. Every check also fails on an
allowlist entry that is no longer needed (or a ceiling that is now too high), so the list only shrinks.

| check | file | enforces |
|---|---|---|
| a. size | test_size.py | .py <= 800 lines, .js/.mjs/.cjs <= 500 in pipeline/, tools/, web/js/, src/, scripts/ (tracked + new untracked files; no vendored files exist). Listed files: may not exceed the ceiling; must lower it when > 20 lines under; must remove the entry when within budget |
| b. layering | test_layering.py | py-tools: pipeline/ never imports tools/. py-stage-packages: `fusion/` only by fuse.py, `player_tracking/` only by players.py, `ball_*.py` only by ball.py and ball_*.py (within pipeline/; tools/ball may). py-stage-scripts: no pipeline/ or tools/ module imports a script that run.py's stage table runs. js-analyses-pure: web/js/analyses/** uses no `document`/`window`/`localStorage`/`fetch(` (comments, strings, property names and object keys excluded) and imports nothing from views/, viewer/, ui/. js-tabs: tab modules (what views/registry.js imports) are imported only by registry.js. js-tab-helpers: a views/*.js helper is reached from one tab only; views/kit/ imports nothing from views/ outside kit/ |
| c. one writer | test_artefact_owners.py | no two stages in `run.stages(m)` (every match in data/) declare overlapping outputs (globs via fnmatch); every `artefacts.ARTEFACTS` entry is declared by exactly one stage (or allowlisted); a pipeline/ module that writes an artefact directly (`write_json`/`write_text`/`.write_text`/`open(..,"w")` on `artefacts.artefact(m, "<name>")` or a local assigned from it) is in `run.code_closure` of the scripts of the stage that declares it |
| d. tracked | test_tracked_sources.py | every in-repo Python import in pipeline/, tools/, scripts/, tests/ (resolved like the code runs: pipeline/ by bare name, `tools.x`, relative, the script's folder), every relative JS import/require/`new URL(.., import.meta.url)` in web/js/, src/, scripts/, tests/, every `/js/` `/css/` path in web/*.html, and every pipeline/ stage input in run.py resolves to a `git ls-files` file; the message names the untracked path |
| e. facts | test_shared_facts.py | schema.py COURT == web/js/config.js COURT (all keys); no numeric literal 6.95, 0.88, 0.92 in code (tokenized: comments/strings excluded) outside those two owners (tests/ exempt); no court-dimension name (COURT_W, HALF_LENGTH, NET_HEIGHT*, SERVICE_LINE, GLASS_HEIGHT, courtWidth, netHeight*, ...) assigned a numeric literal outside the owners |
| f. complexity | test_complexity.py + ruff.toml `[lint.mccabe] max-complexity = 15` | runs `ruff check . --select C901` (same file set as the lint); every function over 15 must be allowlisted per function with its exact current complexity as the ceiling; lower/remove when it improves |

### Complexity choice
Threshold 15 in ruff.toml (the single place for the limit), but C901 is NOT added to `select`: with it the
29 current offenders would need `per-file-ignores`, which exempt whole files (22 files, present and future
functions). Instead test_complexity.py runs C901 and enforces per-function ceilings from the allowlist. At
15: 29 functions (at 10 it would be 59, at 20 only 8 but a function could then grow from 10 to 20 unseen).

## Allowlist contents (tests/structure/allowlist.json)

* size (6): pipeline/ball_flight.py 1129, tools/ball/labels.py 1197, pipeline/calibrate.py 844,
  pipeline/run.py 841, web/js/model.js 612, scripts/ui-snapshots.mjs 516 (each with a split candidate).
* layering (5, genuine violations, need code changes to remove):
  * `pipeline/shots.py -> pipeline/ball_flight.py`: shots rebuilds flights with ball_flight.Chain; wants a ball.json reader module.
  * `pipeline/astra_merge.py -> pipeline/astra_annotate.py`, `pipeline/astra_endings.py -> pipeline/astra_merge.py`
    (game_ends_exactly), `pipeline/astra_adjudicate.py -> pipeline/astra_endings.py` (Match subclass): Astra stage
    scripts import each other; the shared parts belong in astra_job.py / astra_clips.py / a scoring library.
  * `web/js/analyses/client.js -> fetch`: the main-thread loader, not a plugin.
* artefacts (3): calibration_guides (calib_setup / by hand, before calibrate), calibration_points
  (web/calibrate.html via src/server.js), adjudication (astra_adjudicate.py is never automatic, not in run.py's
  stage table: a real gap if it should become a stage).
* facts (5): 6.95 in pipeline/calib_setup.py (10, LINES/LANDMARKS tables), player_tracking/check.py (4, debug
  minimap), synth.py (4, synthetic calibration points), validation.py (4, homography round-trip points) are genuine
  restatements; 0.88 in player_tracking/check.py (1) is a false positive (a duration fraction).
* complexity (29): every function over 15 today, max validation.py `validate` at 95 (264 lines; first split
  candidate), then astra_merge `merge_annotations` 30, synth `build` 27, overrides `apply_overrides` 27,
  score `tally` 24, fusion/hitters `choose_hitters` 22, ...

## Left out, and why

* Court width/length/half (10, 20, 5) and the 3.0 back glass as bare literals: they are everywhere with
  other meanings (seconds, counts, pixels); a literal scan would be mostly allowlisted noise. Covered
  only by the named-constant rule and the owners-agree check. calib_setup.py's tables restate them too.
* One writer, beyond declarations: writes through paths built another way (`data_dir / "match.json"`, a
  stage's own path helpers) are not seen, and a script shared by two stages (astra_merge.py runs in
  astra_overview's post step and in astra_merge) cannot be split by subcommand statically. That was the
  exact 2026-12-17 bug (a stage writing another stage's artefact); the test would not catch that
  re-occurring inside the shared script.
* Layering of viewer/, ui/, insights/ and of src/: no rule was stated for them and I did not invent one.
* The Astra-family cross-imports are allowlisted rather than exempted, so a fourth one fails.
* The meta/scratch warning in gate.sh was not exercised (instructed not to touch meta/scratch/).

## Gate output (from a clean tree, final commit)

`scripts/gate.sh` at commit 90d338c (tree clean), exit 0:

```
gate     result           seconds
clean    PASS                  0
test     PASS                 49      (57 suites, incl. the 6 tests/structure suites)
golden   PASS                 36      393 identical, 0 different file(s)
ui       PASS                 85      identical
astra    PASS                 11      snapshot identical (74 cached answers re-keyed, 34 commands)
all gates passed
```

This commit only fills in this section (a doc), so the result stands.

## Proof that each check bites (throwaway edits, reverted, not committed)

Each line: the violation made, then the test's failure message (shortened).

* clean tree: `echo y >> README.md; echo x > zz_dirty.txt; scripts/gate.sh` ->
  `the tree is not clean: commit or remove these, then rerun (the gates must test committed code): M README.md / ?? zz_dirty.txt`
* a. run.py +6 lines -> `pipeline/run.py: 847 lines, over its allowlisted ceiling of 841 (budget 800). It may not grow: move code out of it (split it) ...`
* a. new 801-line pipeline/zz_big.py -> `801 lines, over the 800-line budget for .py files. Split it into modules by responsibility ...; do not add it to tests/structure/allowlist.json`
* a. model.js cut to 580 lines -> `web/js/model.js: 580 lines, well under its ceiling of 612. Lower "max_lines" to 580 ...`
* b. `import tools.ball.check` in score.py -> `[py-tools] pipeline/score.py:443 imports tools/ball/check. The pipeline never imports the research tools: move what both need into a pipeline/ module ...`
* b. `from player_tracking import common` in shots.py -> `[py-stage-packages] ... pipeline/player_tracking/ is the internal code of pipeline/players.py: import the stage's output through a reader module ...`
* b. `import fuse` in hits_audit.py -> `[py-stage-scripts] pipeline/hits_audit.py:412 imports pipeline/fuse.py. ... is a stage script (run.py runs it): move what you need from it into a library module ...`
* b. `window.innerWidth` in analyses/zones.js -> `[js-analyses-pure] web/js/analyses/zones.js:49 uses the global window. Analyses are pure functions ...`
* b. analyses/zones.js imports ../views/kit/dom.js -> `[js-analyses-pure] ... imports web/js/views/kit/dom.js. Analyses may not depend on the UI layers ...`
* b. rallies.js imports ./stats.js -> `[js-tabs] web/js/views/rallies.js:198 imports web/js/views/stats.js. Tabs never import each other: move the shared code into web/js/views/kit/ ...`
* b. stats.js imports ./shotdata.js (explorer's helper) -> `[js-tab-helpers] web/js/views/explorer.js + web/js/views/stats.js imports web/js/views/shotdata.js. ... move it into web/js/views/kit/`
* b. astra_merge.py's astra_annotate import removed -> `allowlist.json "layering" lists "py-stage-scripts pipeline/astra_merge.py -> pipeline/astra_annotate.py", which no longer happens. Remove the entry`
* c. shots stage also declares ball.json -> `stages ball and shots both declare work/<m>/ball.json ... One stage owns each file ...` and `artefact 'ball' is declared by stages ['ball', 'shots']`
* c. astra_endings.py writes players.json -> `pipeline/astra_endings.py:416 writes artefact 'players', owned by stage players, but pipeline/astra_endings.py is not part of that stage's code ...`
* d. score.py imports an untracked pipeline/zz_untracked.py -> `pipeline/score.py:443 uses pipeline/zz_untracked.py, which git does not track. Commit it (git add pipeline/zz_untracked.py) ...` (plus the run.py stage inputs that now include it)
* d. score.js imports an untracked web/js/zz_untracked.js -> `web/js/score.js:408 uses web/js/zz_untracked.js, which git does not track ...`
* e. `NET_H = 0.88` in shots.py -> `the literal 0.88 (the net tape height at the centre ...) appears 1 times ... use the owner instead: ...` and `NET_H = 0.88 restates a court dimension`
* e. config.js serviceLine 6.9 -> `COURT differs between pipeline/schema.py and web/js/config.js for ['service_line']: schema [6.95] vs config.js [6.9] ...`
* e. `const halfLength = 10;` in views/stats.js -> `web/js/views/stats.js:222: halfLength = 10 restates a court dimension ...`
* f. new 16-branch function in score.py -> `` `zz_branchy` has McCabe complexity 17, over the limit of 15 ... Split it into smaller functions ...; do not raise the limit or allowlist new code ``
* f. one more branch in score.py `tally` -> `` `tally` has complexity 25, over its allowlisted ceiling of 24. It may not get more complex ... ``

## Commits
`git log --oneline main..` on this branch: gate.sh + npm script; tests/structure + ruff.toml; docs; a message
fix; this status file.
