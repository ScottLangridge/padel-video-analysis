# Tidy audit: ball subsystem (2026-12-17)

Scope: pipeline/ball.py, ball_flight.py, ball_image.py, ball_sync.py, ball_verify.py, ball_labels.py,
ball_diag.py, pipeline/models/, scripts/ball-bench.mjs, ballbench-lib.mjs, ball-marker.mjs,
web/js/ballpath.js, web/js/viewer/balltrack.js, web/js/viewer/overlay.js (ball parts), tests.
This is an audit only. No code was changed.

## Summary

1. The shipped path works: track, then export (the v4 image track plus the v3 flights), and then the viewer trail. The overlay benchmark runs the real `overlay.js` trail layer, not a copy (B-9).
2. Little real dead code remains. The v1 "segments" are still live as flight seeds. What is left: v2 record branches in export, a v1 cache fallback, six unused `P` keys and a handful of unused helpers (B-5, B-6, B-3, B-20).
3. The main mess is structural. `ball.py` (1735 lines) mixes camera, detection, seeding, flight orchestration, export and eye-check sheets. Research and labelling tools (`ball_labels`, `ball_diag`, `check`, verifier training) sit in `pipeline/` next to the stage code (B-1, B-18).
4. Configuration and conventions are scattered. The `P` dict is mutated in 6 places, plus `P2`, inline decoder weights and 3 net heights. Cache paths are built in 9 places, and proxy/source scale and fps are hard-coded in the tools (B-3, B-4, B-8, B-10, B-16).
5. Two hidden hazards matter for the golden gate: (a) a shared RNG (a default argument) makes `track` depend on call order (B-2), and (b) `export` silently skips proxy sync when the proxy is missing (B-12). Gate on `export` output, not on `track`.

Golden-gate advice for this area: regenerate `work/<m>/ball.json` with `ball.py export` from the existing
`rallies/`, `cands/`, `verif/` and `ball/proxy/` caches (deterministic). Byte-diff ball.json, then fuse
and diff match.json/tracks.json. Run `node scripts/ball-bench.mjs data/<m>` (stills, `--validation`,
`--random`, `--random --split test`) and diff the text output. Do not use `ball.py track` as a golden
(B-2). `export` has no `--out`, so back up the file first.

---

### B-1: Research, labelling and benchmark tools live in `pipeline/` beside the stage code
- Where: pipeline/ball_labels.py (1184 lines), pipeline/ball_diag.py (458); ball.py `check_rally`/`crop_sheet`/`window_frames`/`rally_contacts` (ball.py:1345-1395, 1665-1710) and the `check` subcommand; ball_verify.py `dataset`/`train`/`sheet` (ball_verify.py:147-350, 440-472).
- Problem: about 2,000 of the ~5,400 Python lines in the area are tools, not stage code. Nothing in the `ball` stage (run.py:110-114) imports `ball_labels` or `ball_diag` (verified with grep). The tools import the pipeline: `ball_diag` uses `ball._paths`, `ball.Cands`, `ball.Camera` and `ball.window_tag`. So the dependency direction is already right, but the folder layout hides it. `ball.py check` and `ball_verify sheet/dataset/train` are one-off evaluation and training tools bolted onto production modules as subcommands. `ball_labels.py` alone has six responsibilities: sampling, proposal CV, five sheet renderers, frame reading, the tracker-marker subprocess, and merge/adjudication logic with a 25-line METHOD string.
- Fix: create `tools/ball/` (see the layout at the end) and move `ball_labels` (split into sample/proposals/sheets/merge), `ball_diag`, the eye-check sheets (`check_rally`, `crop_sheet`, `window_frames`, `rally_contacts`) and the verifier `dataset`/`train`/`sheet`. Rule: tools may import pipeline, pipeline never imports tools. Add a one-line grep test in scripts/test.sh that fails on `import tools` or `from tools` under pipeline/. Update docs/BALL.md, docs/BALL_BENCH.md and the AGENTS.md lesson that names `pipeline/hits_audit.py` style paths, if any are moved.
- Behaviour risk: none for ball.json. The only risk is import paths: `ball_diag` and `ball_labels` use `sys.path.insert(pipeline)`, and the tests import them by module name.
- Effort: M
- Confidence: high (usages grepped across pipeline, tests and scripts)

### B-2: The shared default-argument RNG makes flight fits depend on call order
- Where: pipeline/ball_flight.py:706 `def contact_grid(kinds, t_start, t_end, cands, max_combos=30, rng=np.random.default_rng(0))`, called from `Fitter.fit_flight` (ball_flight.py:656) without `rng`.
- Problem: the generator is created once at import time and shared by every call in the process. `track_all` runs rallies through `imap_unordered` in forked workers, so the contact-time subsample for a rally depends on which rallies that worker fitted before it. Re-tracking one rally (`track --rallies r031`) can give a different flight than the full run. This is hidden global state in a function that looks pure.
- Fix: do not fix it in the tidy-up, because any fix changes outputs. Record it as a deliberate behaviour change for later: create `np.random.default_rng(seed)` per `fit_flight` call (for example a seed from the rally id and the flight index) and pass it down. For the tidy-up, leave the line byte-identical, add a comment, and keep `track` out of the golden gate.
- Behaviour risk: high if changed (all checkpoints differ). None if left alone.
- Effort: S (later, as a behaviour change)
- Confidence: high (read the code; one call site)

### B-3: Tracker parameters are spread over a mutated `P` dict, `P2`, and 6 dead keys
- Where: ball.py:53-87 (`P = dict(...)`), then module-level mutations at ball.py:717-718, 840-842, 1166-1170, 1227-1228. ball_flight.py:376-390 `P2`. ball.py:934 reads `bf.P2["hit_dt_max"]`.
- Problem: the effective parameter set exists only after the whole module is imported. A reader of the `P = dict(...)` block misses half the keys. Six keys have zero readers: `bounce_z`, `wall_margin`, `net_y`, `hit_reach`, `hit_max_z`, `wall_horizon` (v1 event detection; grep of every `["key"]` read across ball*.py). `wall_horizon` also carries a garbled merged comment (`... past the data             # inferred hits: ball within this of a player (m), below this height`). `HS_MODEL` (ball.py:1311) is defined after the function that uses it.
- Fix: put each set in one literal block at the top of its module, or in a `ball_params.py`: `DETECT`, `SEED` (tracklets and segments), `FLIGHT` (today's `P2` plus `flight_max_s`, `flight_gap_terminal`, `lam_error`), `EXPORT` (`dead_pad`, `dead_tail`, `wall_ev0`, `max_energy_gain`, `ray_max_s`), `HIT_SUPPORT`. Delete the six dead keys. Keep `prm=P` signatures, or pass the sub-dicts.
- Behaviour risk: none if the values are copied exactly. Check with a one-off assert that the merged dict equals `ball.P` minus the dead keys. The ball.json golden covers the export keys.
- Effort: S
- Confidence: high

### B-4: Physics constants are duplicated and disagree (net height) and the camera centre is a global
- Where: ball.py:46-51 (`G`, `K_DRAG`, `HW`, `HL`, `NET_H = 0.92`, `CAMERA_C`) and ball_flight.py:35-40 (`G`, `K_DRAG`, `HW`, `HL`, `NET_H = 0.90`, `SERVICE`). pipeline/model.py:49-53 `COURT` (net 0.88 at the centre, 0.92 at the post, service line 6.95). The `CAMERA_C` global is set as a constructor side effect: `ball.Camera.__init__` (ball.py:111) and `bf.Fitter.__init__` (ball_flight.py:441-446).
- Problem: `ball.NET_H` has zero readers (dead), but it looks authoritative and disagrees with the 0.90 that is actually used. `K_DRAG`, `G`, `HW` and `HL` are copied. `basis()` exists twice with different small-drag handling: ball.py:457 switches to the no-drag formula below 1e-6, while ball_flight.py:63 clamps c to 1e-6. Constructing any `Camera` changes `plausible()` in all later code. `ball_diag` constructs one too.
- Fix: delete `ball.NET_H`. Have ball.py import `G`, `K_DRAG`, `HW` and `HL` from ball_flight (identical expressions, so identical bits). Keep both `basis` variants (merging them changes floats) but rename ball.py's to `_linear_drag_basis` with a comment on why it differs. Give `ball_flight.NET_H` a comment ("fitter's net tape, deliberately not model.COURT"), or define it as a named constant in model.COURT with the same 0.90 value. Replace the `CAMERA_C` globals with an explicit `cam_c` argument: `plausible(tr, prm, cam_c=...)` and `violations(..., cam_c)`. Fitter already holds `self.cam`.
- Behaviour risk: none for the constants. Low for `CAMERA_C`: the same value is passed explicitly, and only `track` is affected. Check `plausible` and `violations` on one rally with a fresh process.
- Effort: S (constants), M (`CAMERA_C` threading)
- Confidence: high

### B-5: The v2 rally-record compatibility branches in export are unreachable for production
- Where: ball.py:1599-1609 (`v3 = "inlier_vs" in f` ... `else:` the v2 outcome path), ball.py:1326 (`if f["terminal"] and "inlier_vs" in f` in `rally_samples`), ball.py:1667-1673 (`rally_contacts` v2 branch), ball.py:1622-1625 and 1646-1647 (`if "hit_support" in f`).
- Problem: all 195 checkpoints in work/court7_2026-12-16/ball/rallies have 1358 flights, every one with `inlier_vs` and `hit_support` (verified by script). `track_rally` always writes both. The v2 branches only matter for `ball.py check --rec-dir work/<m>/ball/rallies_v2`, a one-off v2/v3 comparison. Also, `_flight_record` stores `contacts` and `outcome` in the checkpoint (serve x from the player position, ball.py:1079-1084). Export overwrites both from the chain with `ch.p0[0]` (ball.py:1601, 1609), so the stored copies are read only by the v2 `rally_contacts` branch. Two readings of "the serve x" coexist.
- Fix: remove the v2 branches from `export` and `rally_samples` (always call `flight_events`). If the v2 comparison is still wanted, keep `rally_contacts` with its v2 branch in the tools check module (B-1). Treat the checkpoint's `contacts`/`outcome` as legacy fields. Do not change the checkpoint format in the tidy-up, but stop export from writing back into the loaded records (B-7).
- Behaviour risk: none on current data. Golden ball.json byte diff.
- Effort: S
- Confidence: high (checked every checkpoint)

### B-6: The v1 window-cache fallback and the 10-column cache check are unreachable
- Where: ball.py:867-889 `load_window_cands` ("or a slice of a covering v1 window cache": globs `cands/cands_*.npz` and the top-level `work/<m>/ball/cands_*.npz`). ball.py:285 `crowd = self.a[:, 10] if self.a.shape[1] > 10 else ...`.
- Problem: every rally window has its exact `cands/cands_<tag>.npz` and `verif/verif_<tag>.npy` (195/195, checked). `track_all` always runs `detect_all` first. All caches, including the three v1 top-level files `cands_00913...`, `_01138...` and `_01251...`, have 11 columns. The fallback also opens a second filename parser (`basename[6:-4].split("_")`).
- Fix: reduce `load_window_cands` to the exact-tag path. Return None when it is missing, as now. Drop the column check. Delete the v1 leftovers in work/ (`cands_*.npz`, `track_*.json` at the top of work/<m>/ball/) after the user confirms.
- Behaviour risk: none for ball.json (export does not call `load_window_cands`). `hits` and `track` behave the same on current data.
- Effort: S
- Confidence: high

### B-7: `export()` is a god function that also mutates its inputs
- Where: ball.py:1563-1663 (100 lines).
- Problem: one loop builds the track spans (with the overlap trim against `last_t1`), the hit events, the contact events, the flight summaries, the rally rows and the error rows. It quantises with an inner closure `q`. It assigns `f["outcome"]`, `f["first_bounce_in"]` and `f["contacts"]` on the loaded checkpoint dicts and reads them back a few lines later, so data flows through mutation. Event dict construction repeats the court/px/z rounding twice.
- Fix: split into pure helpers: `rally_span(sm, last_t1, cols) -> (span, new_last_t1)`, `flight_contacts(f, rec) -> (contacts, t_dead, outcome, first_in)`, `hit_event(f, rec, cam)`, `contact_event(c, f, rec, cam)`, `flight_row(f, contacts, t_dead, outcome, first_in)`, and `rally_row(rec)`. Keep the key order of every dict exactly as it is (the json output is order-sensitive).
- Behaviour risk: low. A golden byte diff of ball.json catches any change in key order, rounding or event order.
- Effort: M
- Confidence: high

### B-8: Ball cache paths are built in 9 places, with a private `_paths` used across modules
- Where: ball.py:1396-1403 `_paths` (and the unused `"video": None` key), ball.py:754-757 `detect_window`, ball.py:781-782 `detect_all`, ball.py:870-876 `load_window_cands`, ball.py:1534-1538 `overlay_samples`, ball.py:736 person boxes; ball_verify.py:143-144 `cands_file`, ball_verify.py:352-353 `score_path` (string replace on the cands path), ball_verify.py:369 (`basename[6:-4]` parse), ball_verify.py:253-255 and 416; ball_diag.py:154-171 `Window`; ball_sync.py:34 (uses `config.work_dir`). tests/pipeline/test_ball_image.py:55 patches `ball._paths`.
- Problem: the cache layout (`cands/cands_<tag>.npz`, `verif/verif_<tag>.npy`, `rallies/<id>.json`, `proxy/`, `rallies_v2/`, `verif_train/`) is restated everywhere. Most of it is built from `ROOT/"work"` rather than `config.work_dir(match)`, the project's own abstraction, which can relocate work dirs. Other modules use a private `_`-prefixed function.
- Fix: add a small `BallCache(match)` (in `ball_io.py` or `config.py`) with `cands(t0, t1)`, `verif(t0, t1)`, `verif_for(cands_path)`, `window_of(path) -> (t0, t1)`, `rally(rid)`, `rallies()`, `proxy_dir`, `out`. Base it on `config.work_dir`. Replace all call sites and update the test patch.
- Behaviour risk: none, as long as `config.work_dir(m)` equals `ROOT/work/m` for court7. Assert this once.
- Effort: M
- Confidence: high

### B-9: The bench runs the shipped trail layer through a canvas-stub hack, and the marker logic is buried in `draw`
- Where: scripts/ballbench-lib.mjs:45-55 `markerAt` (captures the last `arc()` call on a no-op context); web/js/viewer/overlay.js:111-149 (the marker decision `Math.abs(f.t - cur.t) < 1e-7`, seen versus ring, inside `draw`); scripts/ball-marker.mjs:20-28 (calls `ballTrail` a second time to recover conf/run); duplicated loader at ball-bench.mjs:12-17 and ball-marker.mjs:10-15; duplicated Python subprocess wrappers at ball_diag.py:194-197 `markers` and ball_labels.py:611-620 `tracker_markers`.
- Problem: there is no Python/JS duplication (the bench imports `LAYERS` from overlay.js, so it scores shipped code). But "where is the marker at t" is not a function. It is a side effect of drawing, recovered by spying on canvas calls. If the layer ever calls `arc()` for something else, or calls a context method the stub lacks, the bench breaks or silently measures the wrong point.
- Fix: extract a pure `ballMarker(match, t) -> {u, v, conf, run, seen} | null` next to `ballTrail`. The trail layer draws from it. `markerAt` and `ball-marker.mjs` call it directly (no stub, no second `ballTrail`). Add `loadBenchMatch(dir, sidecar)` to ballbench-lib. In Python, keep one `viewer_markers(match_dir, times, tracks=None)` helper in tools that both `ball_diag` and `ball_labels` use.
- Behaviour risk: low. Golden: bench text output for all four label modes, plus `ball-marker.mjs` JSON for every label time, must be byte-identical. Viewer pixels are unchanged if `draw` keeps the same calls.
- Effort: S/M
- Confidence: high

### B-10: The image decoder's weights and thresholds are anonymous literals, and the verifier cut is copied
- Where: ball_image.py:14-75 `_decode` (3.4, 1.65, 4.8, 16, 140, 1.65/.12/.04, .7, 4.0, 1.4, 45, 20, .19, 8), ball_image.py:221 `rows[:, 3] >= .44`, ball_image.py:224 (`20 * scale`, `.97`), `.45` hold confidence at ball_image.py:94/121/210, `.8**near` at 236. ball_diag.py:50 `VERIFIER_CUT = 0.44  # ball_image.image_samples` (a copy). Other verifier thresholds with other meanings: ball.py `verif_seed_min` 0.2, `verif_any_min` 0.03, `verif_support` 0.25, and `0.5` at ball.py:688; ball_verify `WEAK` 0.15.
- Problem: the v4 overlay was tuned on these numbers, but they have no names, so tuning history and docs (BALL.md "Video overlay (v4)") cannot point at them. The 0.44 cut is duplicated in a tool that claims to mirror it.
- Fix: a named constants block at the top of ball_image.py (`VERIFIER_CUT`, `RESTART_COST`, `REWARD_GAIN`/`REWARD_BIAS`, `MAX_GAP_FRAMES`, `MAX_SPEED`, `KEEP_PATHS`, `MIN_RUN_PTP`, `STRONG_RUN`, `HOLD_CONF`, `NEAR_DECAY`, ...), each with a one-line meaning. `ball_diag` imports `ball_image.VERIFIER_CUT`. Copy literal values exactly: `.44` as written, no recomputation.
- Behaviour risk: none if the literals are unchanged. Golden ball.json and the bench catch any slip.
- Effort: S
- Confidence: high

### B-11: `image_samples` takes tri-state tuning kwargs, and the side-court rule is split across two modules
- Where: ball_image.py:164-169 (`hold is False` / `hold or {}`), 201, 214-243 (`hold=None|False|dict`, `join=None|False|dict`, `side=callable`). The side rule is split: `SIDE_RUN` at ball_image.py:126, while `SIDE_X` and the `side()` closure are at ball.py:1522-1554.
- Problem: production passes neither `hold` nor `join` (only tests use `hold=False`). The None/False/dict convention is a leftover tuning hook. The neighbour-court rule ("short run whose floor projection is > 20 m out") is half in each module, and each points to the other in a comment.
- Fix: replace with an `ImageTrackParams` dataclass (defaults equal to today's values: hold frames 3 / reach 12, join gap 6 / tol 4, side run 12, verifier cut). Keep the `side` predicate injected (it needs the camera), but move `SIDE_X` into ball_image next to `SIDE_RUN`. Tests construct `ImageTrackParams(hold=None)`.
- Behaviour risk: none. The synthetic tests and the golden ball.json cover it.
- Effort: S
- Confidence: high (callers grepped)

### B-12: `overlay_samples` hides several fallbacks, and the proxy sync can silently not happen
- Where: ball.py:1525-1560; ball_sync.py:102-110 (`align` returns without a word if the proxy is missing, if `video.proxy` is absent, if fewer than 5 samples exist, or if `fps != 2 * rate`); ball_sync.py:43-44 (`_peaks` returns None on a frame-size mismatch).
- Problem: one function does a "legacy" fallback (projection as image track), cache loading, decoding, proxy sync and resampling. The fallback is not legacy: it is the live path for `track --skip-verifier`, but the comment says "Legacy checkpoints". If the 720p proxy is moved or missing, export writes a different (unsynced, uncentred) ball.json with exit 0. That is a silent output change, and exactly what a golden run on a clean checkout could hit.
- Fix: rename the fallback comment ("no verifier cache: keep the 3D projection"). Have `align` return a reason string or None. Have export count and print per-reason totals (for example `[ball] proxy sync skipped for 195 windows: no proxy`). Split `overlay_samples` into `load_scored_candidates(match, rec)` and `image_track(rows, rec, cam)`, then sync, then resample.
- Behaviour risk: none (logging and splitting only). The golden harness should also assert that sync ran.
- Effort: S
- Confidence: high

### B-13: Exceptions are swallowed in the fitter and the loaders
- Where: ball_flight.py:941 (`refine`: any exception, then `x0` with cost NaN), ball_flight.py:964 (`contact_evidence`), ball.py:1289 (`hit_support`: `except Exception: pass`), ball.py:741 (`load_person_boxes`: `except Exception: continue`; a corrupt det file silently means no person boxes).
- Problem: real bugs (a shape error, a KeyError after a refactor) become "no evidence" or "no boxes" with no trace, and the outputs degrade quietly. That is dangerous during a refactor, where a typo would pass as data.
- Fix: keep the broad catch (it defines behaviour today), but log once per rally with the exception type, or count it and report it in the rally record's timing line. Narrow it only after the logs show which exceptions really occur. Note that `track` is not golden-gated (B-2).
- Behaviour risk: none if only logging is added.
- Effort: S
- Confidence: high

### B-14: The `ball` stage declares too few inputs in run.py
- Where: pipeline/run.py:110-114.
- Problem: the inputs list has ball.py, ball_image.py and ball_sync.py, but not `pipeline/ball_flight.py`, `pipeline/ball_verify.py`, `pipeline/models/ball_verifier.pt`, `work/<m>/players.json`, `players/det/*.npz` or `match_config.json`. All of them are read by `track` or `export`. Separately, `track` never refits existing checkpoints, so a ball_flight change does not take effect even when the stage reruns. The staleness model ("is the stage stale?" versus "will rerunning change anything?") is unclear.
- Fix: add the missing inputs, and document in a comment that `track` is resumable per rally (delete `rallies/` to refit). Coordinate with the run.py auditor.
- Behaviour risk: none for outputs. It changes only when `run.py all` decides to rerun.
- Effort: S
- Confidence: high

### B-15: Match and video specifics are hard-coded in stage code
- Where: `--match default="court7_2026-12-16"` at ball.py:1715, ball_verify.py:477, ball_labels.py:1162. `EVAL_RALLIES` (court7 raw ids) at ball_verify.py:46. The burned-in logo boxes are duplicated at ball.py:156-159 (`search_region`) and ball_labels.py:120-125 (`logo_mask`). Fixed 1920/1080 at ball.py:110, ball.py:1687 (`check_rally`) and ball_verify.py:88. ball.py:1720 default `--out work/ball_check/v3`.
- Problem: this breaks the AGENTS.md rule ("do not hard-code times, ids or camera pixel boxes in stage code"). Running `ball.py export` without `--match` on a new match silently processes court7. The logo masks are this video's overlays.
- Fix: make `--match` required, or default it from config. Move `EVAL_RALLIES` to `data/<m>/labels/verifier_split.json` or match_config. Define the logo boxes once (`LOGO_BOXES` relative-coordinate tuples) and use them in both places, or move them to match_config `video.burned_in_masks` with today's values as the court7 entry. Name the 1920/1080 in `cand_features` `FEATURE_NORM_W/H`: they are part of the trained model's input contract and must stay constant.
- Behaviour risk: none if the values are identical (the mask is built from the same ratios).
- Effort: S
- Confidence: high

### B-16: Proxy/source pixel and frame conversions are hard-coded per tool
- Where: ball_labels.py:744 `SRC = 1.5`, ball_labels.py:115 `/ 1.5`, ball_labels.py:60/292/713 `rate=25`; ball_diag.py:49 `PROXY_FPS = 25.0` (while it reads the pixel scale from match.json at :427); ball_sync.py:105-108 (derives both from config; assumes source fps = 2 × proxy fps); ball.py:1555 `cam.size[1]/1080.` (the decoder's 1080p normalisation); docs/BALL_BENCH.md also states 1.5 and "source frame 2k".
- Problem: there are three conventions (source px at 50 fps, proxy px at 25 fps, and 1080p-normalised decoder px) and each module encodes the conversion its own way. ball_sync does it properly from config. The tools hard-code court7's numbers.
- Fix: add `config.media_geometry(match) -> {src_size, src_fps, proxy_size, proxy_fps, px_scale, frame_ratio}` and use it in ball_sync, ball_labels and ball_diag. Keep `scale = height/1080` in ball.py but name it `DECODER_REF_HEIGHT = 1080` in ball_image.
- Behaviour risk: low. 1920/1280 = 1.5 exactly and 50/25 = 2, so the court7 outputs are unchanged. Byte-compare ball_random.json from `ball_labels merge` and the ball_diag summary.json.
- Effort: S/M
- Confidence: high

### B-17: `track_rally` is a 150-line orchestrator with a copy-pasted refit call
- Where: ball.py:931-1075. The duplicated 10-argument `fitter.fit_flight(...)` is at 1027-1030 and 1038-1041, the `seed_points(sp["segs"])` recomputation at both, and the hit-time bound arithmetic at 979-1001 and 1036-1037.
- Problem: it builds flight specs, assigns seed segments, computes hit-time bounds against neighbours, chains the previous flight's end, refits from the hitter on failure, refines twice, then computes evidence and hit support. Rules added during v3 (restart from the hitter, `good_end`) are bolted inline.
- Fix: extract `flight_specs(hits, rally, t1)`, `assign_seeds(segs, specs, W)`, `start_bounds(...)`/`end_bounds(...)`, and a local `fit(T0, b0, prior)` closure for the duplicated call. Keep the statement order (B-2: the RNG draw order must not change).
- Behaviour risk: medium. This is not covered by the export golden. It needs a checkpoint golden: re-track 3 rallies, each in a fresh process (so the RNG state is fixed), before and after, and diff the JSON.
- Effort: M
- Confidence: medium (the control flow is intricate; the RNG-order coupling is the trap)

### B-18: `ball.py` holds five modules' worth of responsibilities
- Where: pipeline/ball.py (1735 lines). Camera (92-141), search region and detection plus the cache (143-266, 750-795), the `Cands` container (268-355), seed segments (Traj, tracklets, segments: 358-720, still live: `proposals()` seeds every flight), `Players` and hit priors (798-865), rally tracking (931-1310), samples and export (1314-1663), eye-check sheets (1345-1395, 1665-1710).
- Problem: the version history (v1 seeds, then v2 flights, then v3 verifier, then v4 image track) is layered into one file, with headers like "v2: rally tracking with hit anchors" (ball.py:793). `ball_verify` imports `ball` at the top, and `ball` imports `ball_verify` lazily: a hidden cycle.
- Fix: split along the existing seams (see the layout). It is pure moves, with `ball.py` kept as a thin CLI facade that re-exports `Camera`, `window_tag`, `overlay_samples` and the rest, so the tests and tools keep working during the transition. Break the cycle: `ball_verify` needs only `iter_frames`, `window_tag`, `load_person_boxes`, `Camera` and paths, so after the split it imports `ball_detect`/`ball_io`, not `ball`.
- Behaviour risk: none (moves only). The golden ball.json plus the unit tests guard it.
- Effort: L
- Confidence: high

### B-19: `merge_labels` stacks four override layers in one loop, and the merge depends on file mtimes
- Where: ball_labels.py:941-1024 (first pass, then zoom override, then adjudication, then human, each with its own change dict and bookkeeping). ball_labels.py:370, 392, 413: answer, human and adjudication files are sorted by `st_mtime` ("newest wins").
- Problem: each layer was added during the benchmark session as another `if s["id"] in X:` block, with a return dict of 6 differently-shaped stats. The ordering by mtime means that copying or restoring `work/<m>/balllab/answers/` (gitignored, so it is never in git) can silently change which answer wins in `data/<m>/labels/ball_random.json`, the frozen benchmark truth.
- Fix: model the layers as a list of `(name, answers_by_id, apply(row) -> change)` and loop over them. Keep the pure function and the synthetic tests. For ordering, keep mtime for now, but record the resolved file order in the output (`files_in_order`) so that a re-merge can be checked. Switching to explicit ordering (name suffix or a `seq` field) is a separate, behaviour-visible change.
- Behaviour risk: low for the restructure (tests/pipeline/test_ball_labels.py plus a byte-compare of a re-merged ball_random.json, which needs the cached answers, node and `git show` of the two pinned tracks revs). Medium for the ordering change, so do it separately.
- Effort: M
- Confidence: high

### B-20: Small dead helpers
- Where: ball.py:721-729 `_r`, `_nan_list` (0 callers); ball.py:808 and 828-832 `Players.lineups` / `near_team_players` (0 callers); ball_flight.py:154 `pos_priors` (0 callers); ball.py:1397 `_paths()["video"]: None` (never read); ball.py:869 `import glob` repeated inside functions (also 466, 735) although it is imported at the top.
- Problem: leftovers from v1/v2 iterations.
- Fix: delete them.
- Behaviour risk: none.
- Effort: S
- Confidence: high (grep across pipeline, tests and scripts showed only the definition)

### B-21: Names and comments still talk in version numbers rather than roles
- Where: ball.py:793 "v2: rally tracking...", ball.py:893 `proposals()` "v1 ballistic segments" (a vague name that clashes with `ball_labels.proposals`), ball.py:1326 "# v3:", ball.py:1720 default `work/ball_check/v3`, ball_verify docstring "v3", web/js/ballpath.js:4 "from the v2 tracker", docs/BALL.md §1 (the "Person boxes" paragraph is duplicated at the end of the candidates section).
- Problem: a reader needs the history to understand the structure. `proposals()` is really `seed_segments()`.
- Fix: rename by role (`seed_segments`, "flight fit", "image track"), and keep version history only in BALL.md's history section. Remove the duplicated doc paragraph.
- Behaviour risk: none.
- Effort: S
- Confidence: high

### B-22: `ballTrail` lives in the overlay layer module but is a shared image-track helper
- Where: web/js/viewer/overlay.js:27-50 (exported `ballTrail`, imported by scripts/ball-marker.mjs and tests/viewer/ball.mjs). web/js/ballpath.js is the court-space counterpart ("the one rule for when a ball is drawn"). tests/viewer/ball.mjs:1-17 tests `MediaClock` too.
- Problem: the image-space trail logic (run breaks, the gap rule, interpolation at t) is a model-level helper buried in the canvas layer file. Scripts import a UI module to reach it. The `?? s.flight` / `?? s.conf` fallbacks serve only pre-v4 tracks: on current tracks.json, 55,342 drawn samples all have `image_conf`/`image_run`, but the fallback is unit-tested, so it is cheap to keep.
- Fix: move `ballTrail` (and `ballMarker` from B-9) to `web/js/balltrail.js` (or into ballpath.js), and re-export it from overlay.js for compatibility. Move the MediaClock assertions to `tests/viewer/clock.mjs`.
- Behaviour risk: none (moves). The bench golden covers it.
- Effort: S
- Confidence: high

### B-23: Export, samples and contact logic have no direct tests
- Where: no tests for `rally_samples`, `flight_events`, `live_contacts`, `export`, `flight_quality` or any of ball_flight.py. tests/pipeline/test_ball_image.py covers `image_samples` and one `overlay_samples` path.
- Problem: B-5, B-7 and B-18 rely on the golden diff alone. The golden needs the full court7 caches (GBs in work/), so it is slow and not portable.
- Fix: before refactoring export, add a synthetic fixture test: two hand-made checkpoint records (one terminal flight with a bounce in and then a wall, one non-terminal), with a stub camera, asserting the exported events, flights and spans. Pin the values on the synthetic data only, as AGENTS.md requires.
- Behaviour risk: none (tests only).
- Effort: M
- Confidence: high

### B-24: The verifier retraining depends on frozen v2 records and hard-coded splits
- Where: ball_verify.py:251-262 (`build_dataset` globs `work/<m>/ball/rallies_v2/r*.json`), ball_verify.py:46 `EVAL_RALLIES`, docs/BALL.md "To retrain ... weak labels from a v2-style run".
- Problem: the v2 tracker that produced `rallies_v2/` no longer exists as a mode. Retraining therefore depends on an untracked, unreproducible snapshot in work/. The doc's "rallies_v2: kept for comparison (not read by the stage)" is true for the stage but hides that training reads it.
- Fix: no code change in the tidy-up. Document the dependency in the training tool's docstring, and add a `--records` argument (default `rallies_v2`). Move training to tools (B-1).
- Behaviour risk: none.
- Effort: S
- Confidence: high

---

## Proposed layout

```
pipeline/                         # stage code only; never imports tools/
  ball.py                         # CLI facade: track | hits | export (thin; re-exports for compatibility)
  ball/ (or flat ball_*.py)
    camera.py                     # Camera (vectorised model.py lens), search_region, LOGO_BOXES
    io.py                         # BallCache paths (config.work_dir), window_tag, load_person_boxes, Players
    detect.py                     # iter_frames, detect_candidates, detect_window/all, Cands (+mark_static/people)
    seeds.py                      # Traj, linear-drag basis, tracklets, segments, seed_segments (ex-"v1")
    flight.py                     # = ball_flight.py (Path, Fitter, Chain, refine, outcome_of) + FLIGHT params
    rally.py                      # track_rally (split), hit priors, hit_support, no_contact_score
    image.py                      # = ball_image.py (decoder, ImageTrackParams, VERIFIER_CUT, SIDE_RUN/SIDE_X)
    sync.py                       # = ball_sync.py (returns a skip reason)
    export.py                     # rally_samples, flight_events/live_contacts, overlay_samples, export (split)
    verify.py                     # verifier net, load_model, predict, score_all (inference only)
    params.py                     # DETECT / SEED / FLIGHT / EXPORT / HIT_SUPPORT, one literal block each
  models/ball_verifier.pt
tools/ball/                       # research, labelling, evaluation; may import pipeline
  labels/{sample,proposals,sheets,merge}.py   # ex ball_labels.py
  diag.py                         # ex ball_diag.py
  check.py                        # ex ball.py check + crop_sheet/window_frames/rally_contacts (v2 compat here)
  verifier_train.py               # ex ball_verify dataset/train/sheet
  viewer_markers.py               # one node ball-marker.mjs subprocess wrapper
scripts/ball-bench.mjs, ball-marker.mjs, ballbench-lib.mjs   # keep; use ballMarker() + loadBenchMatch()
web/js/balltrail.js               # ballTrail + ballMarker (image space); ballpath.js stays court space
```

A flat layout (`pipeline/ball_camera.py`, `ball_detect.py`, and so on) avoids package import churn with the
current `sys.path.insert` style and is probably the cheaper first step.

## Not worth doing

- Merging the two `basis()` implementations, or the two trajectory classes (`Traj` linear drag for seeds, `Chain` quadratic drag for flights): they differ numerically and serve different stages, so merging changes `track` outputs for no gain.
- Removing the v1 seed segments: they are not dead. Every flight fit is seeded from `proposals()`.
- Removing the `image_conf ?? conf` / `image_run ?? flight` fallbacks in `ballTrail`: they are a few characters, they are unit-tested, and they keep old ball.json sidecars viewable.
- Replacing the Python reimplementation of track decoding in `ball_diag.load_tracks` with `model.track_sample`: it is research code, and it is fine once moved to tools.
- Making `ball_labels.PlayerBoxes` share `ball.Players`: the independence from the tracker is intentional (blind labelling) and documented.
- Fixing the RNG (B-2), the mtime ordering (B-19) or the 0.90/0.88/0.92 net heights as part of the tidy-up: each is a real behaviour change and should go in as a separate, measured change.
- Renaming the `padel-ball/2` schema or the `VERSION = "4.0"` string: both are output content.
