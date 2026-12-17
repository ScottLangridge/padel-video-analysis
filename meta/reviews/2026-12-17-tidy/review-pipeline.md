# Fresh-eyes review: pipeline refactor 8ba2148..db7b264 (pipeline/, tools/, scripts/golden.py)

Method: read the diffs; compared old and new top-level functions with an AST and text diff (old tree
extracted from `git archive 8ba2148`); loaded the old and new `ball.P` / `ball_flight.P2` side by side;
grepped callers. I focused on the areas golden does not cover.

## (a) Behaviour changes

1. **Logo masks no longer apply to new matches.** In the old code, `ball.py:153-156` (`search_region`)
   always blanked three corner boxes ("overlays burnt into this video (logos); harmless elsewhere").
   `ball_labels.logo_mask` (old :120-125) did the same. The boxes now come from match_config
   `ball.burned_in_masks` (`config.py:353`, `ball_camera.py:62-81`, `ball_rally.py:417`,
   `tools/ball/labels.py:126,308`). Only court7's config has them, and `run.py cmd_new` does not
   write the key. So any new match, including one from the same camera feed, now searches the logo
   areas for ball candidates. court7 is unchanged (the boxes are the same and `int(h*1)` = open slice).
   Medium severity, because new matches are the next use case.

2. **Moved logic is outside the staleness inputs.**
   - The masks now live in `match_config.json`, which is not an input of the `ball` stage. Before,
     you changed them by editing `ball.py`, which made the stage stale.
   - Fuse rules moved into `config.py`: `set_break_changeovers` came from old fuse.py:355/1152/1174,
     and `team_in` is used by fusion/sets.py:13, sources.py:52, evidence.py:42, rallies.py:367,
     score_fit.py:378 and output.py:39. `config.py` is not in `MOVED_CODE["fuse"]` (run.py:69-78).
   - Result: an edit to either one leaves `ball` / `fuse` reported "fresh".

3. **Stages with new inputs show as stale after the merge.** run.py:69-78 and :138-150 add
   `MOVED_CODE`, plus `pipeline/fusion/*.py` and `pipeline/score.py` for fuse. `score.py` was always a
   transitive dependency through model.py, so it is a real new dependency, not moved code. After the
   merge, rallies_local, ball, shots and fuse all show "stale", and `run.py all` reruns them. The
   reruns are cheap: ball track resumes from checkpoints and the pose step is cached. This is
   expected and the same as the old "script changed" rule. Say so in the merge note so nobody reads
   it as a regression.

4. **`--match` default changed in three CLIs.** `ball.py` (old :1715), `ball_verify.py` (old :477) and
   `ball_labels.py` (old :1162) defaulted to `court7_2026-12-16`. They now use `config.match_arg` →
   `default_match()`, which honours `$PADEL_MATCH` and exits when more than one match config exists.
   run.py always passes `--match`, so the pipeline itself is unaffected.

5. **Subcommands were removed from pipeline CLIs.**
   - `ball.py check` (with `--out`, `--rec-dir`) is now `python -m tools.ball.check`.
   - `ball_verify.py dataset|train|sheet` (with `--epochs`) is now `tools.ball.verifier_train`. The
     pipeline CLI only offers `score`.
   - `ball_labels.py` and `ball_diag.py` are now `tools/ball/`.
   - The docs are updated (no stale references found), but the old commands now fail with argparse
     exit 2.

6. **calibrate size check changed type.** Old `assert frames[0].shape[1::-1] == size`. New
   `raise SystemExit(...)` (calibrate.py `median_background`). Exit code 1 with a message instead of
   an AssertionError traceback, and the check now also runs under `python -O`. A deliberate
   improvement, but visible to users.

7. **players.json `code_version` changed.** `player_tracking/export.py code_version` now also checks
   `pipeline/player_tracking` for `+dirty`. The same code state can now write a different
   `code_version` into players.json.

8. **The video probe in `Ctx` is now lazy.** `Ctx.duration` is a `cached_property`
   (player_tracking/common.py). Old `Ctx.__init__` ran ffprobe up front. A missing or unreadable video
   now fails inside detect/appearance instead of at startup, and `players.py check` no longer probes.
   Benign.

9. **`load_window_cands` lost its covering-cache fallback.** Old ball.py: if there was no exact window
   cache, it used any `cands_*.npz` (cands/ or the v1 top level) that covered the window. New
   ball_detect.py returns None, which becomes a "no candidates" record. The commit message calls it
   unreachable, which is true for `track_all` → `track_rally` with equal `pad` (both 1.0). But v1 files
   still exist in `work/court7_2026-12-16/ball/cands_*.npz`, and a caller with a different `pad` (or
   ids) now gets no candidates instead of a slice. Low.

10. **`ball_params.P` is now a read-only `MappingProxyType`.** Values are identical to old `ball.P`
    (verified by loading both); six dead keys are dropped (net_y, hit_max_z, wall_margin, hit_reach,
    bounce_z, wall_horizon). Ad-hoc tuning with `P[k] = v`, or pickling P into a Pool, now raises.
    Low.

## (b) Structural defects

11. **`config.py` is becoming a grab-bag.** It now holds:
    - CLI helpers (`add_match_arg` / `match_arg`)
    - the artefact path registry (`ARTEFACTS`)
    - the config writer (`save`)
    - line-up logic, plus the new `team_in`
    - a fuse rule with a mode flag, `set_break_changeovers(unknown_is_break)`, which encodes two
      inconsistent behaviours (deferred P-6)
    - ball-stage facts (`burned_in_masks`, `ball_verifier_holdout`)

    Combined with item 2, this makes config.py a hidden dependency of every stage.

12. **`MOVED_CODE` is a hand-kept dependency list and is already incomplete.** It misses config.py
    for fuse and ball, and model.py for shots and rallies_local. Its own comment says it is "not a
    full dependency list". Either derive it from imports or document a single rule for it.

13. **The team-lookup helper is only half adopted.** `config.team_in` (config.py:297) was added, but
    the same `next((tm for tm, ps in ...teams.items() if x in ps), None)` is still inline at
    shots.py:394, hits_audit.py:166 and in `shots.team_of_hitter`.

14. **There are three "other team" helpers with different results.**
    - `fusion/common.py:21 other` returns None for unknown.
    - `astra_job.py:55 other` returns "unknown".
    - `astra_job.py:60 opposite` defaults to "A".

    They are documented as deliberately preserved, but it is easy to import the wrong one
    (astra_merge now imports `astra_job.other`).

15. **Facade re-exports are dead, and there are now two ways to import.** `model.py` `__all__`
    re-exports about 21 names that nothing reads as `model.<name>`: UNDISTORT_ITERS, court_half,
    hitter_left_right, out_side, REQUIRED_TO_CREATE, num_key, segment_key, is_serve_fault,
    rally_team_of, OLD_SCHEMAS, OVERRIDES_SCHEMA, SOURCES, SHOT_OUTCOMES, FAULT_REASONS,
    SUMMARY_FIELDS, ERROR_TYPES, POINT_LABELS, EVENT_TYPES, SEGMENT_KINDS, PHASE_KINDS, TEAMS. Newer
    code imports `schema` directly.
    - Court constants now have four homes: `schema.COURT`, `model.COURT` (calibrate.py:52-53,
      fusion/output.py:60), `court.HW/HL` and `calibrate.HW/HL/SL`.
    - `players.py` keeps `RATE` and `segment_periods` re-exports only for
      tests/pipeline/test_periods.py. Point the test at `player_tracking` and drop them.

16. **`PlayerTracks` is a documented grab-bag.** It has nine sampling methods with deliberately
    different index rounding (`interpolated`, `nearest`, `median_xy`, `ys`, `interpolated_box`,
    `box_near`, ...), and a numpy import inside `interpolated_box` (player_tracks.py:129). It is
    acceptable as a behaviour-preserving step, but it is a "which one do I call" trap. Name each
    method after its rounding rule, or mark the legacy ones.

17. **Package and path conventions are inconsistent.**
    - `tools/ball/__init__.py` changes `sys.path` as an import side effect.
    - `ROOT` is defined in 10+ modules in two types: str in ball_verify.py:30 and calibrate.py:48,
      Path elsewhere.
    - `shots.py` uses `ROOT = C.ROOT`.

18. **No tests cover the new seams in the uncovered track path.**
    - `ball_rally.flight_specs`, `assign_seeds`, `start_bounds`, `end_bounds`, `restart_bounds`,
      `_chained_end` and `ball_seeds.seed_segments` were extracted from `track_rally`, which golden
      does not cover.
    - I checked them by hand against old ball.py and they match: constants 0.02/0.4/0.8/0.25, clip
      order, `prev` handling, and the `fit()` closure used within the same iteration.
    - There is no unit test, and no fixture-based `track_rally` test that would catch a future slip
      (the shared `contact_grid` RNG makes whole-match comparison flaky, but a single-rally,
      single-process run is deterministic).
    - The fusion submodules have no direct tests either; only golden covers them.

## (c) Polish

19. **jsonio caveats.**
    - The temp name is `.{name}.{pid}.tmp` (jsonio.py:18): not safe across threads (none found today).
    - `os.replace` resets the file mode and replaces symlinks or hardlinks (none found today).
    - The module is named `jsonio` but also writes plain text (`events.jsonl`, `stderr.txt`). Consider
      `atomic.py`.

20. **Latent crash in `AstraJob.run`.** astra_job.py:213 does `if fails >= self.max_fails` in the
    exception branch. A subclass with `max_fails=None` and `catch_errors=True` raises TypeError.
    Only adjudication uses None, and it sets `catch_errors=False`. Guard it like the unusable branch
    (`self.max_fails is not None and ...`).

21. **`media` helpers have inconsistent defaults.** `ffmpeg_argv` defaults to `-loglevel`, while
    `grab_frame_raw` and `window_argv` default to `-v`. That was done to keep argv byte-identical,
    and test_media pins it, but a new caller picks a flag by accident. Consider requiring `log_flag`
    explicitly.

22. **Small style issues.**
    - calibrate `fit_camera` returns a 21-field `SimpleNamespace`; a dataclass would document the
      fields.
    - run.py `stages()` binds `a = lambda ...` (E731).
    - `astra._call` still changes `c.cmd[-1]` in place (preserved, but the dataclass makes it look
      immutable).
    - `rallies_local eval` still rewrites the stage output (commented "kept as before").

## Checked and fine (no action)

- ffmpeg/ffprobe argv for proxy, silent wav, build_clip, calibrate grab/probe, the players detect
  pipe and background, ball `iter_frames`, pose and sheet reads, and the hits_audit pipe all match
  the old argv, flag order and kill/wait behaviour.
- The global `CAMERA_C` in ball.py and ball_flight.py was replaced by an explicit `cam_c` / `cam.C`.
  This is equivalent: every `refine` / `contact_evidence` call happens after a `Fitter` exists, and
  there is one camera per match.
- `ball.P` values and `ball_flight.P2` are identical. `PlayerTracks.interpolated_box` matches the old
  `ball.Players.at`, and `PlayerTracks.interpolated` matches the old `shots.Players.at`.
- shots dropped the `pdoc.get("lineups")` fallback. That is safe: `config.lineups` is never empty,
  and the old fallback would have raised a KeyError in `lineup_at`.
- Astra paths:
  - `AstraConfigError` (formerly SystemExit) is re-raised by `AstraJob.run` and turned back into
    SystemExit by `cli_errors` / `astra.main`.
  - Exit codes 3/4 and the STATUS messages are preserved.
  - The `clip_desc` values come from `view` and match the old arguments.
  - Cache keys and prompts are protected by tests/pipeline/test_astra_cache.py (record/check
    snapshot).
- jsonio output bytes: indent, separators and trailing newline match each old writer. mtime
  semantics for run.py are unchanged, because `os.replace` keeps the temp file's write time.
- `cmd_new` → `C.save` writes the same bytes and clears the cache. `wanted()` dropping the
  `"match" in st` guard is safe because every stage dict has `match`.
