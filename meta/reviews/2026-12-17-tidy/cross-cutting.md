# Cross-cutting audit: dead code, duplicates, error handling, magic numbers, conventions, deps

Auditor scope: smells that cut across areas (pipeline/, web/js/, src/, scripts/, tests/). Audit only, no code changed.
Hard constraint of the tidy-up: no change to behaviour or outputs. Every fix below says what it must keep.

**Summary**
1. Dead code is small and well contained: 16 Python module-level symbols, 3 methods and about 20 JS exports have no caller (table at the end). There are no dead files. Every CLI subcommand is either used by `run.py` or documented in its module docstring.
2. The most valuable duplicates are camera- and court-specific constants. The logo-overlay mask is copied in `ball.py` and `ball_labels.py` (match-specific pixel boxes in stage code, which AGENTS.md forbids). Court/physics constants are spread over 7 modules, and the net height has already drifted (0.90 / 0.92 / 0.9). ffprobe/ffmpeg frame grabbing exists in 6 modules, `h()`/`svg()` DOM helpers in 2 files, `isNum` in 13 files, and the padel point rules in both `score.py` and `score_model.py`.
3. Error handling is mostly deliberate. Three cases are dangerous: `ball.py:1289` (`except Exception: pass` silently drops the hit-evidence score), `corrections.js:153` (every exception is reported as "server not reachable"), and `review.js:146` (an undo that fails is swallowed while the status line says "undone"). The paid Astra cache (`result.json`) is written without an atomic write.
4. Config and conventions: `--match` resolution has 4 styles, and 3 ball tools hard-code `court7_2026-12-16`. `hits_audit.py` evaluates `default_match()` eagerly, so it exits once a second match exists, even when `--match` is passed. The source fps of 50 is a hidden default in ball signatures. JSON field casing is consistent (no camelCase keys in any data file).
5. Dependencies: `librosa` is in requirements.txt but never imported. However, it is the only thing that pulls in `scikit-learn`, which `rallies_local.py train/eval` imports and which is NOT listed. Removing librosa would break training. "Standard library only" for `run.py` / `fuse.py` / `model.py` / `score*.py` is verified true.

Method / evidence tooling (scripts in the session scratchpad, not in the repo):
- `pyreach.py`: per-module AST reachability. Roots are module-level statements, `main`, names imported or attribute-accessed from other files (import-alias aware), and same-named string constants (for `getattr` / dict dispatch). Unreached top-level defs are reported. `pymeth.py` does the same for class methods (`.name` / `"name"` anywhere in the repo).
- `jsdead.mjs`: ES-module import graph over web/js, scripts, src, tests. It handles static, dynamic `import()` with destructuring / `.then(({..}))`, `new URL(..)` workers and `export … from`. Entries are app.js and calibrate.js (from the two HTML files). It reports unused and test-only exports. Namespace imports (`import * as`) were then checked by `git grep -w`.
- `clones.py`: token-normalised clone detector (identifiers → ID, literals → N/S, 70-token windows) over pipeline/*.py, web/js, scripts, src.
- `imports.py`: third-party imports per module (top-level vs lazy) against `sys.stdlib_module_names`.
- Every candidate was then verified by `git grep` across pipeline/, web/, src/, scripts/, tests/, docs/, meta/*.md, AGENTS.md, and against the run.py stage table and the module docstrings (CLI).

---

## 1. Dead code

### X-1: Unused Python helpers and constants (no caller anywhere)
- Where: `pipeline/ball.py:721` `_r`, `:728` `_nan_list`, `:50` `NET_H`; `pipeline/ball.py:828` `Players.near_team_players`; `pipeline/ball_flight.py:154` `pos_priors`; `pipeline/model.py:38` `OLD_SCHEMAS`, `:40` `OVERRIDES_SCHEMA`, `:64` `SIDES`, `:84` `Vec2`, `:302` `Match.shots_of`, `:308` `Match.hit_of`, `:597` `court_half`, `:601` `hitter_left_right` (only called by `out_side`), `:607` `out_side`, `:893` `load_match`; `pipeline/players.py:299` `DET_COLS`; `pipeline/shots.py:84` `OVERHEAD`; `pipeline/astra_adjudicate.py:31` `ROOT`, `pipeline/astra_annotate.py:47` `ROOT`.
- Evidence: `pyreach.py` and `pymeth.py`, then `git grep -w` (no reference outside the definition, except in review notes). Exceptions: `load_match` is named in docs/SCHEMA.md:12 as part of the model API, and `out_side` is described in meta/reviews/2026-12-17-web-model.md. `ball.py NET_H = 0.92` is shadowed in practice: ball_flight.py has its own `NET_H = 0.90` (see X-14).
- Fix: delete `_r`, `_nan_list`, `ball.NET_H`, `near_team_players`, `pos_priors`, `OLD_SCHEMAS`, `SIDES`, `Vec2`, `DET_COLS` (or keep it as a docstring note: it documents the npz column order, `players.py:276` refers to it by name), `OVERHEAD`, and the two unused `ROOT`s. For `model.py` `load_match`, `shots_of`, `hit_of`, `court_half`, `out_side`, `hitter_left_right`: they are a documented API surface that mirrors web/js/model.js. Either delete them and update SCHEMA.md:12, or keep them with a "public API, no internal caller" comment. Decision for the model owner. `OVERRIDES_SCHEMA`: use it instead of deleting it (see X-17).
- Behaviour risk: none
- Effort: S
- Confidence: high

### X-2: Unused JS exports (no importer and no internal use)
- Where: `web/js/analyses/client.js:42` `clientOf`; `web/js/analyses/common/teams.js:33` `rallyPairId`; `web/js/analyses/uncertainty.js:43` `BASIS_LABELS` (duplicated, with different wording, as `views/common.js:373 BASIS_TEXT`, see X-12); `web/js/analyses/util.js:243` `addCounts`; `web/js/insights/engine.js:36` `LOW_CONFIDENCE`; `web/js/insights/rules/index.js:16` `rulesById`; `web/js/insights/util.js:38-39` `fracOf`, `plural`; `web/js/viewer/balltrack.js:24` `ballCoverage`; `web/js/views/common.js:348` `needsOf`; `web/js/views/framegrab.js:27` `cachedFrames`; `web/js/config.js:50` `FAULT_REASON_LABELS`, `:94` `inCourt`, `:99` `serviceBox`; `web/js/model.js:326` `isPractice`, `:572` `nearestEvent`, `:600` `segmentAt`, `:631` `toDisplay`, `PHASE_KINDS`; `web/js/corrections.js:16` `TEAM_RESULTS`.
- Evidence: `jsdead.mjs` (internal-refs = 0), plus `git grep -w <name> -- web src tests scripts docs` returns only the definition. `config.js` and `model.js` are also imported as namespaces (`import * as config|CFG|model`), and `git grep -w` confirms no `ns.name` use.
- Fix: delete. `registerLayer` (overlay.js:193) is ALSO unused, but docs/WEB.md:365 documents it as the extension point, so keep it. About 40 further exports are used only inside their own file (e.g. `analyses/util.js` `num`, `stat`, `clips`, `playWindows`; `pressure.js SITUATIONS`; `serves.js BOXES`, `DIRECTIONS`, `ellipse`). Dropping their `export` keyword is optional, with low value.
- Behaviour risk: none (verify `node tests/**` and a browser smoke: views are loaded from `views/registry.js`, which has static imports)
- Effort: S
- Confidence: high

### X-3: Test-only code paths
- Where: JS exports used only by tests (`jsdead.mjs` TEST-ONLY list, e.g. `analyses/client.js connect`, `insights/engine.js generate`/`score`/`pValue`, `score.js tally`/`buildPlan`, `views/videoinset.js syncStep`, `ui/csv.js toCSV`). Most of them are internal steps exported for unit tests. That is fine and should stay.
- Python: none. Every symbol a test imports is also used by the pipeline.
- Fix: none needed. Optionally mark them with a `/** exported for tests */` comment.
- Behaviour risk: none · Effort: S · Confidence: high

### X-4: CLI subcommands: none dead. Classification below
- run.py stage table (`pipeline/run.py:69-131`) uses: activity; astra_annotate `overview|plan|todo|run`; astra_merge `overview|all`; players `all`; rallies_local (default `run`); ball `track|export`; shots `pose|run`; astra_endings `plan|build|todo|run|merge`; fuse. `run_calibrate` uses calib_setup `reuse|guides|stills` and calibrate.
- CLI-only, documented in the module docstring and/or docs: astra_endings `estimate|status|stills|plan-redo`; astra_annotate `status`; astra_merge `annotations`; astra_adjudicate `plan|run|merge` (not in run.py at all, see note); ball `hits|check`; ball_labels `sample|sheets|refine|zoom|merge|strips`; ball_verify `dataset|train|score|sheet`; hits_audit `sample|sheets|collect|fit|eval`; players `detect|appearance|tracklets|identify|export|check`; rallies_local `train|eval`; shots `eval|sheet`; config `show|sync-changeovers`.
- Weakly documented: hits_audit `collect` appears only in meta/LOGBOOK.md:312, and `fit` only in docs/PIPELINE.md:252. Neither is in the module docstring (`pipeline/hits_audit.py:2-18` lists sample/sheets/eval). Add them there.
- Note: `ball_verify dataset/sheet` read `work/<m>/ball/rallies_v2/` (ball_verify.py:232, 255, 448), while docs/BALL.md:105 says rallies_v2 is "not read by the stage". Correct for the stage, but retraining depends on that backup folder. Add one line to BALL.md.
- Note: `astra_adjudicate.py` produces a fuse input (`data/<m>/astra/adjudication.json`), but it is not a run.py stage. Leave it to the Astra auditor.
- Behaviour risk: none · Effort: S · Confidence: high

### X-5: `fuse.load_config` has an unreachable fallback
- Where: `pipeline/fuse.py:279-288`
- Problem: `try: import config … if hasattr(config, "load") … except ImportError: …` followed by its own `read_json(match_config.json)`. `config` is a sibling stdlib-only module that fuse already imports at top level (`imports.py`: fuse local=['config', …]), and it always has `load`. So the fallback never runs. If it ever did, it would differ from `config.load` (no `match_id` check, no injected `match_id`).
- Fix: `return C.load(data_dir.name) or {}`.
- Behaviour risk: none (identical on every reachable path)
- Effort: S · Confidence: high

---

## 2. Duplicated helpers

### X-6: Logo / overlay mask: a camera-specific pixel box copied in two stages
- Where: `pipeline/ball.py:153-156` (inside `search_region`) and `pipeline/ball_labels.py:120-125` (`logo_mask`). The same three rectangles: `h*0.86: , :w*0.14`, `h*0.925: , w*0.77:`, `:h*0.085, w*0.875:`.
- Problem: these are broadcaster overlays "burnt into this video" (ball.py:153 comment). It is match/camera-specific pixel geometry in stage code, which AGENTS.md forbids. With two copies, one will drift when a second camera arrives.
- Fix: one `overlay_boxes` list in `data/<m>/match_config.json` (fractions of w/h), read via a `config.overlay_boxes(match)` helper that defaults to today's three boxes. Both call sites build their mask from it. Keep the exact `int(h * f)` rounding so the masks stay bit-identical.
- Behaviour risk: low (pin with a test that the mask equals today's for court7)
- Effort: S · Confidence: high

### X-7: ffprobe / ffmpeg frame-grab and duration helpers in 6 modules
- Where:
  - duration: `calibrate.py:73 video_duration` (`-of csv=p=0`), `players.py:92 video_duration` (`-of default=nw=1:nk=1`), `run.py:357 probe`.
  - single raw frame: `calibrate.py:61 grab_frame` (probes the size), `players.py:1709 grab` (size passed in), `players.py:399` (inline, with crop), `astra_endings.py:331` (generic ffmpeg).
  - raw stream of a window: `ball.py:169 iter_frames` (Popen + probe), `hits_audit.py:130` (Popen), `shots.py:582` and `shots.py:645` (two near-identical blocks, clone detector: 104 tokens).
  - stream info: `astra.py:92` (aspect), `astra_endings.py:382` (`-count_frames`).
  - OpenCV readers: `activity.py:130`, `ball_diag.py:427`, `ball_labels.py:324, 638`, `ball_sync.py:38`.
- Problem: about 12 hand-built ffmpeg command lines. The flags differ (`-loglevel error` vs `-v error`, `-nostdin` sometimes, `-threads` sometimes), and so does the size handling. AGENTS.md has a hard-won lesson about where `-ss` goes and about frame timing, and the copies are where such a fix would get missed.
- Fix: new `pipeline/video.py` with `probe(path) -> {w, h, fps, duration}`, `grab(path, t, *, vf=None, size=None)` and `stream(path, t0, dur, *, threads=None, vf=None)`. Each function takes the existing flag set as parameters, so every caller keeps its exact argv (byte-identical frames). Migrate one caller at a time. `shots.py:582/645` first (same file, clone).
- Behaviour risk: low if argv is preserved exactly; medium if flags are "harmonised" (do not harmonise in this refactor)
- Effort: M · Confidence: high

### X-8: Two `h()` / `svg()` DOM builders with different semantics
- Where: `web/js/ui/dom.js:4-45` (`h`, `svg`) and `web/js/views/common.js:18-56` (`h`, `s`). Clone detector: 130 tokens.
- Problem: they differ in edge cases. dom.js treats `false` as a first child and sets `style` with `setProperty` for custom properties. It assigns non-string attrs as properties (`k in el`), and its `svg` has no `on:`. common.js uses `Object.assign(el.style, v)`, always `setAttribute`, and its `s()` supports `on:` and skips `false`. Views and the shell therefore build DOM with subtly different rules.
- Fix: keep both behaviours. Make `views/common.js` re-export dom.js's helpers only after a characterisation test proves the cases views actually use (style objects with `--var`, boolean attrs, `value`/`checked` props) give the same DOM. Otherwise leave a comment in each file pointing at the other and listing the differences. Do not merge blindly.
- Behaviour risk: medium (property vs attribute: `value`, `checked`, `disabled`)
- Effort: M · Confidence: high

### X-9: `isNum` defined 13 times; `mean` 4 times; Wilson interval 4 times
- Where: `isNum`: analyses/util.js:13 (exported), insights/util.js:5 (exported), plus private copies in confidence.js:7, insights/descriptive.js:9, insights/stats.js:11, score.js:320, ui/csv.js:8, views/common.js:65, views/highlights.js:14, views/insights.js:14, views/playercard.js:16, views/serves.js:16, views/stats.js:13. `mean`: analyses/util.js:17 (skips non-numbers, null on empty), insights/rules/reaction.js:9 (NaN on empty), insights/stats.js:98 (local), views/shotdata.js:113 (null on empty). Wilson: web/js/insights/util.js:11 (`{p, lo, hi}`, n=0 → [0,1]), scripts/ballbench-lib.mjs:4 (`[lo, hi]`, n=0 → [0,1]), pipeline/hits_audit.py:345 (`(lo, hi)`, n=0 → **(0, 0)**), and uncertainty.js `wilson90` wraps insights' Wilson.
- Fix: `isNum` lives in one place (a tiny `web/js/num.js` imported by analyses/util and insights/util). The `mean` copies differ on empty / NaN input, so unify only the ones with identical semantics (analyses/util + shotdata). `scripts/ballbench-lib.mjs` may import insights/util `wilson` and map to `[lo, hi]`. Leave the Python copy alone (separate language, and its n=0 result differs on purpose or by accident: note it).
- Behaviour risk: none for isNum; low for mean/wilson if semantics are kept
- Effort: S · Confidence: high

### X-10: Padel point rules implemented twice in Python
- Where: `pipeline/score.py:70-90` (`point`) and `pipeline/score_model.py:84-100` (`Scoring._point`). Same tie-break / golden-point / deuce logic (clone detector: 88 tokens). Also `DONE` and `POINT_NAMES` are in both (score.py:25-26, score_model.py:39-40). The JS port web/js/score.js is a deliberate parity copy (tests/model/score.mjs, score_parity.py).
- Problem: score.py's docstring says "Padel scoring like score_model.Scoring". A rule fix in one module would silently diverge from the other; fuse uses score_model, while model.py/UI rescoring uses score.
- Fix: score_model `Scoring._point` delegates to a shared pure function in `score.py` (both are stdlib-only, and model.py already imports score), with `golden` / `tiebreak` passed in. Both files take `DONE`/`POINT_NAMES` from score.py.
- Behaviour risk: low (tests/pipeline/test_score*.py and the parity tests cover it)
- Effort: S · Confidence: high

### X-11: JSON writes: 39 ad-hoc `write_text(json.dumps(…))`, only 6 atomic; the paid Astra cache is not atomic
- Where: atomic: `model.py:915 _write_json`, `ball.py:1440, 1492`, `shots.py:690`, plus the npz caches in `players.py:293, 455`, `ball.py:763`, `ball_verify.py:403`. Non-atomic, high value: `astra.py:304, 457, 460` (attempts.json, **result.json**, `<tag>.json`), `astra_annotate.py:214` (chunks.json), `astra_endings.py:563` (endings.json), `astra_merge.py:117, 708` (overview.json, annotations.json), `astra_adjudicate.py:174, 326`, `config.py:275` (match_config.json), `run.py:413`, `calib_setup.py:208`, `players.py:1532` (players.json), `rallies_local.py:236`, `shots.py:465`.
- Problem: an interrupted `result.json` write leaves a truncated paid answer. `run.py:_answers` (run.py:170-177) silently skips unreadable answers, so `todo` reports that chunk as unanswered and offers to pay again. AGENTS.md: "never re-request a cached answer". Reads of a truncated `match_config.json` raise in every stage.
- Fix: one `pipeline/jsonio.py` (or extend `model._write_json`) with `write_json(path, obj, indent=…, separators=…, trailing_newline=…)` = tmp + `os.replace`. Every call site passes its current formatting so the bytes are identical (several add `"\n"`, some use compact separators, `indent` is 1 or 2). Readers: keep as is.
- Behaviour risk: none (same bytes; only the crash window changes)
- Effort: M · Confidence: high

### X-12: User-facing threshold text duplicated from code constants
- Where: `web/js/analyses/uncertainty.js:22` (`LOW_SHOT_CONF = 0.6, PHANTOM = 0.5, LOW_BOUNCE_CONF = 0.6`); the text "confidence < 0.6" is hard-coded in `uncertainty.js:44-47` (unused `BASIS_LABELS`) and again in `views/common.js:373-379` (`BASIS_TEXT`, which is the copy actually shown).
- Problem: change the constant and the tooltip still says 0.6.
- Fix: delete `BASIS_LABELS` (X-2). Build `BASIS_TEXT` from exported constants (`` `confidence < ${LOW_SHOT_CONF}` ``), producing the same string.
- Behaviour risk: none · Effort: S · Confidence: high

### X-13: Other duplicates worth one line each
- `ROOT` + `sys.path.insert` boilerplate in all 26 pipeline modules (62 lines), in 4 spellings: `Path(...).parents[1]`, `os.path.dirname(os.path.dirname(...))` (a **str** in ball.py:43 and calibrate.py:46; `ball_verify.ROOT = ball.ROOT` inherits the str), `config.ROOT`, `C.ROOT`. Hand-built `ROOT/"data"|"work"/<m>` paths bypass `config.data_dir`/`work_dir` in 12 modules (ball.py 9×, ball_verify.py 7×, ball_labels.py 6×, hits_audit.py 5×, …). Fix: `from config import ROOT` everywhere and replace the path joins with `C.data_dir`/`C.work_dir`. Keep str vs Path at the call sites that format or concatenate strings (ball.py uses `os.path.join` and `+ ".tmp"`). Risk low, effort M.
- `astra_annotate.status_line` (astra_annotate.py:350) vs `astra_endings.status_line` (astra_endings.py:455), and the run loop with quota/refused/fail counting (astra_annotate.py:398-414 vs astra_endings.py:672-697). Same `MAX_FAILS_IN_A_ROW = 2` (astra_annotate.py:55, astra_endings.py:86). astra_endings hard-codes "2" in its STOP messages (astra_endings.py:687, 696). Fix: one `astra.run_batches(items, call, status_line, max_fails)` helper. Keep the exact STATUS.md lines (the endings prefix `"endings: "` and the different STOP wording). Risk low.
- `Match` classes: astra_annotate.py:74 and astra_endings.py:103 (adjudicate subclasses endings). **Do not merge `descriptor()`**. annotate falls back to the overview descriptor and endings to the bare pid. Different prompt text changes the Astra cache key, so a "harmless" unification would re-pay calls.
- Default teams `{"A": ["P1","P2"], "B": ["P3","P4"]}` in `config.py:221` and `astra_annotate.py:92`. The `("P1","P2","P3","P4")` tuple is in astra_adjudicate.py:101, 252, astra_endings.py:407, fuse.py:791, model.py:991, 1064, players.py:1596. Fix: `model.PLAYER_IDS`.
- `PHASE_KINDS` in config.py:37 and model.py:82 (same value). Fix: config imports it from model (both stdlib).
- Physics/court constants in ball.py:46-51 and ball_flight.py:35-40 (`G`, `K_DRAG` identical; `HW, HL`; `NET_H` differs, see X-14). The mutable global `CAMERA_C` is set as a side effect of `ball.Camera.__init__` (ball.py:111) and `ball_flight.Fitter` (ball_flight.py:441) in both modules. ball.py should import G/K_DRAG/HW/HL from ball_flight (or model.COURT). Leave `CAMERA_C` to the ball auditor.
- Weighted least squares solve copied: `ball.py:540 _wls` and `ball_flight.py:233-242` (inline). Fix: ball_flight uses one `_wls`.
- Landmark name list in three languages: `pipeline/calib_setup.py:64 LANDMARKS`, `src/server.js:281 LANDMARKS` (comment says "names pipeline/calib_setup.py knows"), `web/js/calibrate.js:11 LANDMARKS`. `MATCH_ID` regex in run.py:45 and server.js:41. Fix: a test that asserts the three lists are equal (cheaper than sharing code across languages).
- `positionAt` (analyses/common/formation.js:33) re-implements `model.sampleTrack` (model.js:478) as a documented hot-path specialisation. Fine; optionally share the span lookup / index part.
- Python `fuse.median` (fuse.py:245) = `statistics.median` except it returns None on empty input. Keep it, or wrap statistics.median.
- Clone detector, within single files (for the area owners): `astra_adjudicate.py` round 1 vs round 2 (117-130 vs 269-282, 95-102 vs 246-253, 353-364 vs 383-394), `insights/rules/coordination.js:13-37` vs `37-61`, `insights/rules/shots.js:39-61` vs `53-75`, `views/heatmaps.js:24-33` vs `views/serves.js:25-34`, `views/insights.js:211-224` vs `views/playercard.js:231-242`, `src/server.js:243-252` vs `301-309` (the two locked tmp+rename writers).

---

## 3. Error handling

### X-14 (dangerous): `ball.py:1289` swallows every exception in the hit-evidence fit
- Where: `pipeline/ball.py:1277-1290` (`try: … bf.refine … except Exception: pass`)
- Problem: on any exception, including a programming error, `r["evidence"]` stays `None`. Downstream, `None` means "no evidence" (ball.py:1302, 1221 → 0.0), so the phantom-hit signal silently disappears for that hit, and ball.json looks valid.
- Fix (output-preserving): keep the fallback but `print(f"[ball] hit evidence failed at {h:.2f}: {type(e).__name__}: {e}", file=sys.stderr)` and count failures in the run summary. Narrow to `(np.linalg.LinAlgError, ValueError, FloatingPointError)` only after a full court7 run shows no other exception class occurs; narrowing changes behaviour if one does.
- Behaviour risk: none (stderr only) · Effort: S · Confidence: high

### X-15: Other Python swallows: classification
- Dangerous-ish:
  - `ball.py:741` `except Exception: continue` while loading `work/<m>/players/det/*.npz`. A corrupt detection chunk silently drops person boxes from ball tracking. The glob (ball.py:736) also does not exclude `*.tmp.npz`, which `players.py:339` explicitly excludes: the two readers of one cache disagree. Fix: reuse a single `players.det_files()` that excludes `.tmp.npz` (same result today, since no tmp files are left behind), and warn on stderr for unreadable files.
  - `ball_flight.py:941` / `:964`: a `least_squares` failure becomes `(x0, nan)` / `nan`. Legitimate numerically, but silent: add a stderr counter like X-14.
  - `run.py:170-177` `_answers`: unreadable answers are skipped, which feeds the "re-pay" risk in X-11. Fix: report unreadable answer files in `status` instead of treating them as missing.
- Legitimate: `astra_annotate.py:410`, `astra_endings.py:683` (logged, counted, stop after 2), `ball.py:1435` (error recorded in the rally record), `calib_setup.py:152` (the failure is the answer: "not this camera", reason kept), `model.py:880` (warning appended), `players.py:184` and `fuse.py:286` (optional-import probes; fuse's is dead, X-5), `run.py:266, 586, 609, 636` (status page, the error is shown), `astra.py:100` (documented default aspect).
- Behaviour risk: none for logging additions · Effort: S · Confidence: high

### X-16 (dangerous): JS catches that mislabel or hide failures
- Where:
  - `web/js/corrections.js:153`: `catch { return failed("server not reachable"); }` wraps fetch **and** `mergePatch`/`stripPending`/`JSON.stringify`. A TypeError in the merge is reported as a network problem, and the correction is kept "local" only.
  - `web/js/views/review.js:144-146`: `undoRallyFields(...).then(...).catch(() => {})`, then `setStatus("… undone …")` runs synchronously anyway. A rejected undo looks successful.
  - `src/server.js:167`: a broken match.json is silently left out of `/api/matches` (the user just does not see the match).
- Legitimate: localStorage in private mode (app.js:62, 82, store.js:29, 33, review-data.js:224, 229), `video.play()` autoplay rejections (clock.js:46, 121, videoinset.js:103), fullscreen (controls.js:115), worker terminate (client.js:228, 237), `withLock` tail chains (server.js:236, corrections.js:117: the error still reaches the caller through `run`/`next`), static hosting without the API (app.js:32), first-time missing files (server.js:155, 257; calibrate.js:59).
- Fix: corrections.js: catch around `fetchImpl` only, or `catch (e) { console.error(e); return failed(e instanceof TypeError && /fetch/i.test(e.message) ? "server not reachable" : String(e)); }` (keep the message for the network case). review.js: `.catch((e) => setStatus(\`Undo failed: ${e.message}\`, "warn"))`. server.js: `console.warn` the skipped id.
- Behaviour risk: low (UI messages only on failure paths) · Effort: S · Confidence: high

---

## 4. Magic numbers & configuration

### X-17: Court geometry and net height spread over 7 modules, already drifted
- Where: canonical `pipeline/model.py:46-58 COURT` and `web/js/config.js:5 COURT` (a documented parity pair). Copies: `ball.py:49-50` (`HW, HL`, `NET_H = 0.92`, unused), `ball_flight.py:38-40` (`HW, HL`, `NET_H = 0.90`, `SERVICE = 6.95`), `calibrate.py:50-51` (`HW, HL, SL`, `NET_H_CENTRE, NET_H_POST = 0.88, 0.92`), `players.py:1355` (`NET_TAPE_Z = 0.9`), `calib_setup.py:55-74` (6.95 in 9 places), `players.py:1721-1723`, `model.py:1003, 1014`, `synth.py:66`, `web/js/calibrate.js:14-27` (6.95 in 10 places, not using config.js `COURT.serviceLine`). Also the schema id `"padel-overrides/1"`: `model.py:40` (unused constant) and literals in `src/server.js:270`, `web/js/corrections.js:126, 142`, `web/js/model.js:180`.
- Problem: three different net heights (0.88-0.92 profile in calibrate, 0.90 in the flight priors, 0.9 in players) are probably intentional approximations, but they are not named as such. A court-size change would need edits in 7 files.
- Fix (value-preserving): import `HW = COURT["half_width"]`, `HL`, `SL = COURT["service_line"]` from model.py in ball_flight, calibrate and calib_setup. Name the approximations explicitly (`NET_H_FLAT = 0.90  # mean of COURT net heights, used by flight priors`). Keep players' 0.9 as `NET_TAPE_Z` with a reference. web/js/calibrate.js should use `COURT.serviceLine`. Every value stays the same.
- Behaviour risk: none if values are kept (float `0.5*(0.88+0.92)` is 0.9000000000000000222; keep the literal 0.90 to be safe)
- Effort: S · Confidence: high

### X-18: Match-specific defaults hard-coded in stage CLIs
- Where: `pipeline/ball.py:1715`, `pipeline/ball_labels.py:1162`, `pipeline/ball_verify.py:477` (`--match default="court7_2026-12-16"`); `ball.py:1720` (`--out work/ball_check/v3`); `synth.py:46` (`REAL_ID = "court7_2026-12-16"`, a synthetic fixture, acceptable).
- Problem: AGENTS.md: no hard-coded ids in stage code. Every other stage uses `config.default_match()`.
- Fix: `--match` with no default + `a.match or C.default_match()`. run.py always passes `--match`, and with one configured match `default_match()` returns the same id.
- Behaviour risk: none for run.py; manual runs with ≥2 configs would then need `--match` (intended)
- Effort: S · Confidence: high

### X-19: `hits_audit.py` evaluates `default_match()` eagerly, a latent crash
- Where: `pipeline/hits_audit.py:397` (`ap.add_argument("--match", default=C.default_match())`)
- Problem: the default is evaluated while the parser is built. With two `data/*/match_config.json`, `default_match()` raises SystemExit **before** `--match` is parsed, so `hits_audit.py … --match X` dies. Today there is one config, so it works.
- Fix: `default=None` + `a.match = a.match or C.default_match()`.
- Behaviour risk: none today · Effort: S · Confidence: high

### X-20: Source fps 50 and frame size 1920×1080 as hidden defaults
- Where: `ball.py:867 load_window_cands(fps=50.0)` (both callers, ball.py:936 and 1485, rely on the default, while the candidates were cut with the ffprobe fps in `iter_frames`, ball.py:176), `ball.py:1359 crop_sheet(fps=50.0)`, `ball_flight.py:1044`, `ball_image.py:14, 214`, `ball_verify.py:147`; 1920/1080: `ball.py:110` (default image_size), `ball.py:1687` (hard bounds), `ball_verify.py:88` (feature normalisation baked into the trained verifier, must stay), `hits_audit.py:157`, `shots.py:621` (`or 1920 / or 1080 / or 50`), `fuse.py:61 PROXY = {1280, 720, 25}`.
- Problem: a 25/30/60 fps source would silently mis-time every candidate (a one-frame error matters, per AGENTS.md).
- Fix (value-preserving for court7): one `SOURCE_FPS_DEFAULT = 50.0` in config, and pass the probed fps explicitly from the window loader (`C.load(m)["video"]["source"]["fps"]`, already written by `run.py new`). Name the verifier normalisation (`FEATURE_W, FEATURE_H = 1920, 1080  # model input scale, not the video size`).
- Behaviour risk: none for court7 (fps is 50); fixes non-50 fps sources
- Effort: S · Confidence: high

### X-21: Camera-specific pixel boxes in labelling tools
- Where: `pipeline/ball_labels.py:509-511` (`FAR = (300, 0, 980, 330)`, `NEAR = (0, 320, 1280, 720)`: proxy px chosen from court7's label positions, comment at 505-508); the logo mask (X-6); `players.py:1706 PCOL` (display colours only, fine).
- Fix: derive FAR/NEAR from the calibration (project the far half volume, as `search_region` does) or move them to match_config with today's values as the default.
- Behaviour risk: none if defaults are kept · Effort: S · Confidence: medium

---

## 5. Naming & conventions

### X-22: Four `--match` conventions and two test-runner styles
- `--match`: (a) `help="default: the only …"` + `a.match or C.default_match()` (activity, astra_annotate, astra_merge, calib_setup, calibrate, fuse, players, rallies_local, run); (b) bare `--match` with the same resolution (astra_adjudicate, astra_endings, config, shots `default=None`); (c) `required=True` (astra.py:470); (d) hard-coded court7 (X-18) or eager (X-19). Fix: one `config.add_match_arg(ap)` + `config.match_arg(a)`.
- Subcommand arg names: most use `cmd`, but `players.py:1784` uses `stage` and `astra_merge.py:737` uses `what`. Fine for users (positional), but worth noting if a shared helper is written.
- Python tests: half use a custom `globals()` loop that catches only AssertionError (test_score.py, test_score_model.py, test_review_fields.py, …). The rest are unittest or plain scripts. `scripts/test.sh` treats any non-zero exit as a failure, so both styles work. Optional: one `tests/pipeline/_run.py` helper.
- Behaviour risk: none · Effort: S · Confidence: high

### X-23: Output and logging conventions
- No `logging` anywhere. Progress goes to stdout in most stages and to stderr in ball*, activity, astra, fuse (`file=sys.stderr` 38×). `status_line` writes STATUS.md for Astra. `run.py` captures stage output, so moving prints between streams could change what the Pipeline tab shows. Leave it as is and document the rule (stdout = result/JSON, stderr = progress) instead of converting.
- JSON fields: verified consistent snake_case (a script over data/*/*.json, data/*/astra/*.json and work/*/{players,ball,shots}.json found **zero** camelCase keys). JS code is camelCase and reads snake_case fields directly. No issue.
- File naming: pipeline modules snake_case, web modules lowercase with hyphens only in `views/review-data.js`, `review-deck.js`, `analyses/worker-core.js`, and `scripts/ball-bench.mjs`, `ballbench-lib.mjs` (inconsistent: `ball-bench` vs `ballbench`). Cosmetic. Renaming breaks docs/BALL_BENCH.md references and test imports, so only do it together with those.
- `json.load(open(p))` without a context manager: 19× (ball.py 10, ball_diag.py 5, ball_verify.py 3, calibrate.py 1), and `ball_diag.py:454` dumps into an unclosed `open(…, "w")`. Harmless in CPython. Change it if the files are touched anyway.
- Behaviour risk: none · Effort: S · Confidence: high

---

## 6. Dependencies

### X-24: requirements.txt vs actual imports
- Imported third-party modules (`imports.py`): cv2, numpy, pandas, scipy, soundfile, torch, ultralytics, openvino, **sklearn** (lazy, `rallies_local.py:188-189`, `train`/`eval` only).
- `librosa==1.0.1` (requirements.txt:13): **never imported** (only meta/ENVIRONMENT.md:17 mentions it). But `librosa` requires `scikit-learn>=1.6.0` (checked with `importlib.metadata`), and it is the only reason `.venv` has `scikit-learn 1.10.0`. Removing librosa as "unused" would break `rallies_local.py train|eval`.
- `torchvision`: not imported directly. It is required by ultralytics (`torchvision>=0.9.0`) and pinned for the CPU wheel index. Keep it, with a comment.
- `pandas`: imported at top level by `astra_annotate.py`, so `astra_merge.py` (which imports astra_annotate) needs pandas too. It runs in .venv, so fine, but the Astra merge stage is heavier than it looks.
- Fix: add `scikit-learn==1.10.0` explicitly (the version already installed, so nothing changes). Then either drop librosa or keep it with a comment. Annotate `torchvision` as "ultralytics dependency, CPU wheel".
- Behaviour risk: none (same installed set) · Effort: S · Confidence: high

### X-25: "Standard library only" claims: verified
- `pipeline/run.py:22` claims stdlib only. True: its only local import is `config`, which is stdlib-only. Same for `fuse.py` (run with the system `python3`, `SYS`, run.py:43, 128) → config, model, score_model, score: all stdlib-only. `model.py` (run by `scripts/test.sh` with the system python3 for `validate`) → score: stdlib. `score.py:17` claim true.
- Guard: a test that imports run, fuse, model, score, score_model and config in a subprocess with `-S -I` (no site-packages) would keep this true. Today nothing enforces it.
- Python versions: system python 3.14 (run.py, fuse, validate), .venv 3.12 (stages and tests). All modules use `from __future__ import annotations`, and no 3.13+-only syntax was found, so both work.
- Node: no package.json; Playwright is loaded from the project or `~/browser-tools` by scripts/browser.cjs (documented in AGENTS.md).
- Behaviour risk: none · Effort: S · Confidence: high

---

## Dead code candidates (full table)

| Symbol | Where | Verdict | Evidence |
|---|---|---|---|
| `_r` | pipeline/ball.py:721 | dead | no reference besides the def (`git grep -w`), pyreach unreached |
| `_nan_list` | pipeline/ball.py:728 | dead | same |
| `NET_H` (0.92) | pipeline/ball.py:50 | dead | only the def; ball_flight has its own 0.90 |
| `Players.near_team_players` | pipeline/ball.py:828 | dead | no `.near_team_players` anywhere |
| `pos_priors` | pipeline/ball_flight.py:154 | dead | no reference |
| `OLD_SCHEMAS` | pipeline/model.py:38 | dead | `upgrade()` uses literals (model.py:842-850) |
| `OVERRIDES_SCHEMA` | pipeline/model.py:40 | dead (but should be used, X-17) | literal repeated in server.js/corrections.js/model.js |
| `SIDES` | pipeline/model.py:64 | dead | no Python reference (JS `SIDES` is unrelated) |
| `Vec2` | pipeline/model.py:84 | dead | type alias, never used |
| `Match.shots_of` | pipeline/model.py:302 | dead (API) | no caller; mirrors JS model |
| `Match.hit_of` | pipeline/model.py:308 | dead (API) | no caller |
| `court_half` | pipeline/model.py:597 | dead (API) | no caller |
| `hitter_left_right` | pipeline/model.py:601 | dead (transitively) | only called by `out_side` |
| `out_side` | pipeline/model.py:607 | dead (API) | no caller; SCHEMA semantics noted in web-model review |
| `load_match` | pipeline/model.py:893 | dead, documented | listed in docs/SCHEMA.md:12; every caller uses `load_match_dict` |
| `DET_COLS` | pipeline/players.py:299 | dead (doc value) | referenced only by a docstring (players.py:276) |
| `OVERHEAD` | pipeline/shots.py:84 | dead | no reference |
| `ROOT` | pipeline/astra_adjudicate.py:31 | dead | unused in that module |
| `ROOT` | pipeline/astra_annotate.py:47 | dead | unused in that module |
| fallback in `load_config` | pipeline/fuse.py:283-288 | unreachable | `config` always importable with `.load` |
| `clientOf` | web/js/analyses/client.js:42 | dead | jsdead: no importer, 0 internal refs |
| `rallyPairId` | web/js/analyses/common/teams.js:33 | dead | same |
| `BASIS_LABELS` | web/js/analyses/uncertainty.js:43 | dead (duplicate of views/common.js BASIS_TEXT) | same |
| `addCounts` | web/js/analyses/util.js:243 | dead | same |
| `LOW_CONFIDENCE` | web/js/insights/engine.js:36 | dead | same (engine reads `E.lowConfidence`) |
| `rulesById` | web/js/insights/rules/index.js:16 | dead | same |
| `fracOf`, `plural` | web/js/insights/util.js:38-39 | dead | same |
| `ballCoverage` | web/js/viewer/balltrack.js:24 | dead | same |
| `needsOf` | web/js/views/common.js:348 | dead | same |
| `cachedFrames` | web/js/views/framegrab.js:27 | dead | same |
| `FAULT_REASON_LABELS` | web/js/config.js:50 | dead | `git grep -w` only the def (namespace imports checked) |
| `inCourt` | web/js/config.js:94 | dead | same |
| `serviceBox` | web/js/config.js:99 | dead | same |
| `isPractice` | web/js/model.js:326 | dead | same |
| `nearestEvent` | web/js/model.js:572 | dead | same |
| `segmentAt` | web/js/model.js:600 | dead | same |
| `toDisplay` | web/js/model.js:631 | dead | same (overlay.js `model.*` namespace checked) |
| `PHASE_KINDS` (JS) | web/js/model.js | dead | same |
| `TEAM_RESULTS` | web/js/corrections.js:16 | dead | no reference in web or tests |
| `registerLayer` | web/js/viewer/overlay.js:193 | unused but documented (keep) | docs/WEB.md:365 extension point |
| `wilson` (ballbench-lib) | scripts/ballbench-lib.mjs:4 | test + internal | used by ball-bench via the lib and tests/viewer/ball-random.mjs |
| ~40 exports used only in their own file | analyses/util.js `num`, `stat`, `clips`, `playWindows`, `allShots`, `manualLastHitter`; pressure.js `SITUATIONS`; serves.js `BOXES`, `DIRECTIONS`, `ellipse`; returns.js `SIDES`, `RETURN_DEPTHS`; settings.js `DEFAULTS` (×2); chains.js `CHAIN_TYPES`, `chainOf`; errors.js `ERROR_KINDS`; prewarm.js `prewarmTasks`; insights `rng`, `validSet`, `finalScore`, `Z`; ui `SHORTCUTS`, `rename`, `copyText`, `icon`; views `playerOf`, `initials`, `TRAIL_S`, `wallPanels`, `MIN_PITCH`, `LANES`; worker-core `MODEL_PARTS` | over-exported, not dead | internal refs > 0, no importer |
| whole files | none | – | every web/js file is reachable from app.js/calibrate.js or a worker URL; every pipeline module is run by run.py or documented as a CLI (synth.py: docs/SCHEMA.md; ball_diag/ball_labels: docs/BALL_BENCH.md) |
| CLI subcommands | none dead | – | see X-4 |

Suggested order for the implementer (value / risk): X-11 (atomic Astra cache), X-14 + X-16 (silent failures), X-19 + X-18 (CLI defaults), X-24 (scikit-learn pin), X-6 + X-21 (camera boxes to config), X-1 + X-2 (deletions), X-17 + X-20 (constants), X-10, X-9, X-12, X-7, X-13, X-8 last (medium risk).
