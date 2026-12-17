# Equivalence check: 8ba2148 (old) vs 7d48c80 (new), stages the golden check does not cover

Date 2026-12-17. Each version ran in its own detached worktree under `/tmp/claude-1000/s/369534157311/scratchpad/eq/{old,new}`, used as a shadow root.
- `data/` is the tracked copy. It is identical at both commits (`git diff 8ba2148 7d48c80 -- data` is empty). The untracked `overrides.json` was copied in.
- `work/` was a real directory. Inputs were copied in (players det/app caches, ball cands/verif/proxy/rallies_v2, ball.json, players.json, calibration.json). Only the read-only media were symlinked (`work/proxy/*`, `work/models`, `assets/`, `.venv`).
- Python came from the main `.venv`. A fake `codex` was put first on PATH; it was never called.
- Same-name inputs were byte-identical in both shadows.

**Result: no regression found.** Every stage output compared is byte-identical or differs only in wall-clock fields (`ran_at`, `made`, `timing_s`, `detect_s`, provenance `code` = commit id) and in the absolute shadow path printed in log lines.

## 1. calibrate: IDENTICAL
Full `calibrate.py --match court7_2026-12-16` run from the committed `calibration_guides.json`. There is no `calibration_points.json` for court7. Took 115 s per version.
- `data/<m>/calibration.json` and `work/<m>/calibration.json`: the only diff is `"ran_at": "...20:17:32"` vs `"...20:17:33"`.
- `work/calib_check/*.jpg` (background_median, masks, overlay_background, overlay_t*): byte-identical (`diff -r`).
- stdout (camera, fit and drift lines): identical.
- Side note, not a refactor issue: both versions produce K/dist values that differ in the last digit from the committed calibration.json (for example 590.509 → 590.51). That file was made earlier on another run, and old and new agree with each other.

## 2. calib_setup: IDENTICAL
I made a second match `court7copy` in each shadow: court7's match_config with only the match_id changed, and no guides.
- `reuse --match court7copy --from court7_2026-12-16`. This ran `stills` implicitly. Output: "reuse court7_2026-12-16: OK (same camera position: landmarks 1.12 px RMS (max 2.74)...)", exit 0. Byte-identical files: `background.jpg`, 4 `still_*.jpg`, `stills.json`, `reuse.json`, `calibration_guides.json`. Stdout identical.
- `guides --match court7copy` from a synthetic `calibration_points.json`: 10 landmarks projected through the committed H_court_to_px, then offset by (+0.7, −0.4) px. There are no committed clicked points. Output `calibration_guides.json` (8 lines, 10 landmarks) is byte-identical. Stdout identical.
- The derived activity court region (`activity.court_region` with no `activity` block in match_config) is identical in both: `[[255,86],[379,88],[907,591],[-292,566]]`, net 133.

## 3. players: IDENTICAL
Ran `tracklets`, `identify`, `export`, `check` in order, starting from the real `det/` and `app/` caches (90 chunks) plus `background.png`.
- `players/tracklets.npz`: byte-identical. Arrays det/desc/lab/keep/tid/clean (114460 rows) have equal md5.
- `players/identities.json`: byte-identical.
- `players.json`: only `provenance.code` ('8ba2148' vs '7d48c80') and `provenance.ran_at` differ. New vs the real work/players.json differs in the same two fields only.
- `players/check/*.jpg` (7 images): byte-identical.
- stdout: identical apart from the shadow path in "export:"/"check:" lines. Timing: 16/13/15/3 s.
- Fresh `detect --start 600 --dur 20` (1 worker, 3 threads, 23 s) followed by `appearance`. Every array in det npz (det 395×9, start, dur, frames, tiles, crop_y0) and app npz (desc, lab, fg) is equal, NaN-aware. stdout identical apart from timing and paths. The slice files were removed afterwards so later stages saw only the real 90 chunks.
  - On the first attempt, plain `array_equal` reported `app/lab` as different. The cause is NaNs that `app/lab` legitimately contains; with `equal_nan` it is equal.

## 4. activity: IDENTICAL
Full run, about 230 s per version. There is no slice option. `work/activity.csv` (5353 rows) and `work/rallies_candidates.csv` are byte-identical, and also byte-identical to the real `work/activity.csv`. stdout/stderr identical apart from the paths in the "Wrote" lines.

## 5. shots pose: IDENTICAL
Ran `shots.py pose --rallies r002,r017 --workers 2` with an empty pose cache in the shadow. Inputs were real ball.json and players.json. Took 50 s.
- `shots/pose/r002.json` (9 hits) and `r017.json` (7 hits): byte-identical old vs new.
- Both differ from the real cache, which was made earlier against other hit times. This does not bear on equivalence.

## 6. ball: IDENTICAL
- `ball.py track` on r031, r047, r122 and r184 from the cached cands and verif. Each rally ran in a fresh process with `--workers 1`, old and new side by side. Each rally record JSON differs only in `timing_s`; there are 0 other differences in a deep diff. Flights, quality and fit counts in stdout are identical: r031 14 flights/0.89/2775 fits, r047 7/0.79/1754, r122 2/0.30/515, r184 2/0.61/467.
- Fresh candidate detection and verifier scoring: I removed `cands_05026.10_05031.20.npz` and its `verif` file, then ran track r184 again.
  - The new cands npz (`cands` 15501×11, `fields`) is equal old vs new, and equal to the real cache. Only `detect_s` (timing) differs.
  - The verif npy is equal.
  - Re-tracking r184 from those fresh candidates gives a record identical old vs new.
- `ball_verify.py score` on one window (`05002.30_05010.18`, 23043 cands, score file removed first): output is equal old vs new and equal to the real cache.
- `ball.py hits --rallies r031 r047 r122 r184` on copies of the real rally records: the records are byte-identical old vs new (and unchanged from the inputs), and stdout is identical.
- Old `ball.py check --rallies r031` vs new `python -m tools.ball.check --rallies r031`: `check_r031_s.jpg` and `check_r031_e.jpg` are byte-identical.

## 7. CLI surface
I ran `--help`, `<sub> --help` for each subcommand, and a no-argument run (30 s timeout) in clean worktrees that had no work/ or assets/. Exit codes are the same for every entry point present in both versions.

| entry point | no-arg exit (old = new) | difference | class |
|---|---|---|---|
| activity, calibrate, shots, astra_merge | 1 (missing inputs) | traceback line numbers/frames only, same final exception | expected |
| astra, astra_annotate, astra_endings, astra_adjudicate, calib_setup, config, hits_audit, players, ball, ball_verify, model | 2 (argparse) | none, apart from the help text below | – |
| fuse, synth | 0 | none. Both wrote match.json in the clean worktree: court7 byte-identical; synthetic differs only in `generated_at`/`ran_at` | – |
| rallies_local, run | 1 | none | – |
| astra_annotate, astra_endings, astra_merge, calib_setup, calibrate, rallies_local, run, shots, synth, activity, astra | help identical | – | – |
| astra_adjudicate | help | +2 docstring lines (Round 2) | text change |
| config | help | docstring rewritten (module split; drops `C.lineups/lineup_at/team_of` usage lines, which moved to lineup_rules) | text change |
| fuse, players | help | +1 sentence naming the `fusion/` and `player_tracking/` packages | text change |
| model | help | "Contents" section rewritten as a facade description | text change |
| hits_audit | help | documents the existing `collect` and `fit` (choices unchanged) | text change |
| ball | help | `check` subcommand and its `--out`/`--rec-dir` removed (moved to `tools.ball.check`, same options, same output); docstring rewritten; `--match` gained help text | moved command, expected |
| ball_verify | help | `dataset`, `train`, `sheet` and `--epochs` removed (moved to `tools.ball.verifier_train`, same options); `--rallies` gained help text | moved command, expected |
| ball_labels → `-m tools.ball.labels` | 2 = 2 | same subcommands and options; new docstring; prog name `labels.py` | moved, expected |
| ball_diag → `-m tools.ball.diag` | 2 = 2 | same options; usage examples say `-m tools.ball.diag`; prog name `diag.py` | moved, expected |
| `-m tools.ball.check` (new) | 0 (no rallies → nothing to do) | old `ball.py check` with no rallies also exits 0 silently | moved, expected |
| `-m tools.ball.verifier_train` (new) | 2 | old `ball_verify.py` with no command also exited 2 | moved, expected |

Behaviour change worth knowing (expected for a move): old invocations `ball.py check`, `ball_verify.py dataset|train|sheet`, `pipeline/ball_labels.py` and `pipeline/ball_diag.py` now fail (argparse exit 2, or file not found). Docs and scripts must use the `tools.ball.*` forms.

## 8. run.py status / dry-run: same states, expected "why" differences
Ran from extra worktrees `rs_old`/`rs_new` whose data/, work/ and assets/ are symlinks to the REAL ones.
- Every tracked code file was given the mtime of the same path in the real checkout (`touch -r`). Without this, checkout times would make every stage stale. The old-only `ball_diag.py`/`ball_labels.py` were set to the 8ba2148 commit time.
- This isolates the effect of the input lists. As a consequence, old code is judged with new-file mtimes.
- `status --match court7_2026-12-16 --json`: the stage states are identical in both. Fresh: proxy, calibrate, astra_overview, players, astra_endings. Stale: activity, rallies_local, astra_annotate, astra_merge, ball, shots, fuse.
- The only JSON differences are `generated` and three "why" strings. They name a different newest input because new run.py counts moved code (MOVED_CODE, `fusion/*.py`) as stage inputs:
  - astra_merge: old `pipeline/astra_merge.py` / new `pipeline/jsonio.py`
  - ball: `pipeline/ball.py` / `pipeline/court.py`
  - fuse: `pipeline/model.py` / `pipeline/fusion/output.py`

  This is expected (moved code added as inputs).
- `all --no-astra --dry-run`: the output is identical apart from the same fuse "why" line.
- A pre/post mtime snapshot of real data/ and work/ around these two commands showed no change (read-only confirmed).

## Real repo untouched
I compared a before/after listing (path, size, mtime) of the real `data/` and `work/` (excluding work/golden), 17231 entries.
- No file was added, removed or changed.
- The only change: the mtimes of the two top-level directories `data/` and `work/` themselves moved to 20:15:19.98, the same instant for both. That is about 25 s after my baseline and before any stage run of mine.
- All my writes went to shadow paths, and the snapshot around my only real-tree commands (item 8, 20:23) shows no change. So this was most likely another session creating and removing a temporary match (for example a test or golden run; work/golden changed at 20:15:43).
- `git status` of the real repo is as at the start. No codex calls (fake-codex log is empty).

## Not covered / limits
- Full `players detect` and `appearance`: only a 20 s slice was run.
- `ball.py track` and `export` on all rallies: 4 rallies sampled. Export is covered by the golden check.
- `ball_verify` training (`tools.ball.verifier_train`) and the label tools (`tools.ball.labels`): help and no-argument runs only.
- `calib_setup reuse` without `--from` was not run. It goes through the same `try_reuse`; only the candidate listing differs, and that was refactored to `artefacts.artefact`.
