# Tidy audit: pipeline architecture and the big modules (2026-12-17)

Scope: `pipeline/fuse.py`, `players.py`, `model.py`, `run.py`, `config.py`, `shots.py`, `score.py`,
`score_model.py`, `calibrate.py`, `calib_setup.py`, `activity.py`, `rallies_local.py`, `synth.py`.
The ball and Astra modules are covered only where stages wire them in. Audit only: no code was changed.
Line numbers refer to the working tree at `8ba2148`.

## Summary

1. **fuse.py is the main problem.** `class Fuser` (lines 291-2219) is a single 1,930-line class. It holds input loading, rally building, hit cleaning, hitter choice, serve geometry, winner evidence, adjudication, score-model orchestration with EM, ball events, segments, track packing, I/O and a 400-line Markdown report. It passes state through ad-hoc `self.*_stats` attributes and `_`-prefixed keys on the output rally dicts, so the order of steps in `run()` is a hidden contract.
2. **New features were bolted on as branches.** The no-Astra path (fake annotation and overview documents plus a post-hoc patch), session phases (a second copy of the set-window logic), adjudication round 2 (a parallel source with its own branch) and court7's adjudication question names all became `if` branches inside `Fuser`. None of them got its own component.
3. **Shared facts have several owners.** Stage output paths are spelled out in at least 8 places. Padel scoring rules exist in `score.py`, in `score_model.Scoring` and in `synth.Score`. "Team of a player" has 4 helpers. There are 2 to 3 different predicates and sources for set breaks and changeovers. Hit-to-flight matching uses 5 different tolerances.
4. **model.py is sound in substance but mixes 5 concerns.** It holds the schema, a dataclass layer that nothing uses, geometry, overrides and normalise, and validation. players.py has good internal stages, but they should be a package. run.py's stage table is a good single owner, but its input lists miss real dependencies, and it carries a "legacy" mode.
5. **Most fixes are mechanical moves with low behaviour risk.** The golden diff of `match.json`, `tracks.json`, `fuse_report.md` and `players.json` catches them. A few findings are real inconsistencies (P-6, P-17), and fixing those would change outputs. They are flagged so they can be kept out of the behaviour-preserving pass.

---

## Findings (ranked by value)

### P-1: `Fuser` is a 1,930-line god class: split it into a `pipeline/fuse/` package of cohesive steps
- **Where:** fuse.py:291-2219 (55 methods). The biggest are `build` 457-619, `score` 1383-1565, `choose_hitters` 1689-1788, `run` 1880-1991 and `write_report` and the other report methods 2017-2219.
- **Problem:** One class owns 8 unrelated jobs:
  - input parsing (`Tracks`, `Ball`, `load_endings`, `local_inputs`)
  - rally and shot construction with serve clean-up (`build`)
  - phantom and post-point trimming (`filter_phantoms`, `trim_tail`, `hit_time`)
  - the hitter model (`choose_hitters`, `ball_at`, `nearest_to_ball`)
  - serve geometry
  - winner evidence and adjudication
  - score-model orchestration (`set_windows`, `phase_set_windows`, `fit_match`, `calibrate`, `score`)
  - output (ball events, segments, tracks, provenance, validation, save, report)

  Every step reads and writes `self.rallies` in place. Nothing is unit-testable without building a whole `Fuser` from files: `tests/pipeline/test_run.py:79` has to monkeypatch the module-level `F.read_json` and reassign `f.data` and `f.work`.
- **Fix:** Use the module map at the end of this file. Each step becomes a function, or a small class with its own constants, that takes typed inputs and returns its results plus a `Counter` of stats. `fuse/__init__.py:run(match)` becomes a short script of explicit calls. Move the code first with no logic changes: same function bodies, `self.x` becomes a parameter. Restructure only after that.
- **Behaviour risk:** low. These are pure moves. The golden diff of match.json, tracks.json and fuse_report.md catches any slip, including the report text.
- **Effort:** L (do it in 4 to 6 commits, one step group each, each gated by the golden check).
- **Confidence:** high.

### P-2: The output rally dict doubles as working state; step order is an implicit contract
- **Where:**
  - fuse.py:600-602 sets `_hits`, `_shots`, `_events`, `_ann` and `_trimmed_end`.
  - 904 sets `r["_serve"]`, 1026-1027 sets `_src` and `_q_skip`, 1130 sets `_missed_scale`.
  - These keys are stripped at 1921 (`{k: v ... if not k.startswith("_")}`).
  - Stats are spread over `self.trim_stats`, `shot_type_stats`, `check_stats_pre`, `check_stats`, `serve_stats`, `evidence_stats`, `adj_stats`, `hitter_stats`, `phase_stats` and `report`.
  - `self.scored` is created inside `run()` (1884) and used by `phase_set_windows` (1206).
  - `score_info` is created by either `score()` or `no_astra_rallies()`.
  - `score_report` reads `getattr(self, 'adj_stats', {})` (2075).
- **Problem:** Each step relies on fields that an earlier step left on the dict:
  - `evidence()` needs `_serve` and the hitters from `choose_hitters`.
  - `apply_adjudication` needs `_src` and `_q_skip`.
  - `ball_ending` needs `_trimmed_end`.

  Reordering `run()` fails silently or raises a `KeyError` far from the cause. `summaries_and_checks` must run after `choose_hitters` because it reads the final `e["player"]`, but nothing states this.
- **Fix:** Add a `RallyWork` dataclass with fields `out` (the schema dict), `ann`, `hits`, `shots`, `events`, `trimmed_end`, `serve`, `sources`, `q_skip` and `missed_scale`, and add one `FuseStats` object (named Counters). Each step function gets the inputs it needs, which makes the dependencies visible in its signature. At the end, write only `out`.
- **Behaviour risk:** low. Watch the insertion order of keys in the rally dicts: JSON key order is part of the byte-level golden diff. Keep `out` built in the same order.
- **Effort:** M.
- **Confidence:** high.

### P-3: The no-Astra path is tacked on: fake Astra documents, then a post-hoc patch, then `self.astra` checks everywhere
- **Where:** fuse.py:345-379 (`local_inputs` builds annotation-shaped rallies with `hits: []`, `end_reason: "unknown"` and so on, plus an overview-shaped document), 381-397 (`no_astra_rallies` then overwrites provenance and pops the `astra_*` ext keys that `build` had just written), 1890-1893, 1926-1927, 1958-1960 (a ternary in the provenance list), 2199-2201 (report), and run.py:127 (the fuse input list depends on whether `annotations.json` exists).
- **Problem:** `build()` runs the full Astra logic (serve clean-up, trimming, phantoms, end reasons, `astra_*` ext fields) over empty stand-ins. Afterwards a second method undoes what does not apply. Every new Astra-only field has to be remembered in `no_astra_rallies`'s pop list, or it leaks into no-Astra output.
- **Fix:** Add a `RallySource` strategy with two implementations, `AstraRallies(ann, ov, endings, ...)` and `LocalRallies(rallies_local, players, config)`. Each yields rally skeletons together with their provenance, overview facts (players, warm-up, periods) and the list of steps that apply. `run()` selects the steps from the source (the local source has no hitters, evidence or score). This removes `self.astra` from the report, the provenance and the input filter.
- **Behaviour risk:** medium. The no-Astra output is only covered by `test_fuse_no_astra`. Build the golden check for the no-Astra variant too (run fuse with the Astra inputs hidden, as that test does) before touching this.
- **Effort:** M.
- **Confidence:** high.

### P-4: Adjudication: court7's question names are hard-coded in fuse; round 2 is a parallel source with its own branch
- **Where:** fuse.py:1032-1086 (`"q1_set1_game2_winners"`, `"q3_real_points"`, `"q2_missing_points"`, `"round2"`), 1088-1131 (separate `adjudication` and `adj_r2` branches), 1134-1144 (`ADJ_MAX_REL` cap applied only to `adjudication`), and constants 92-94. The producer, astra_adjudicate.py:130-157, uses the same names.
- **Problem:** "Set 1, game 2 winners" was a one-off question about court7. It is now part of the fuse input format, so a new match with new questions needs fuse code changes. Round 2 was added as one more branch with one more source name and its own confidence-shrink rule. The matching closures `match` and `answer` are nested inside the method.
- **Fix:** Have `astra_adjudicate.py merge` write one normalised list: `answers: [{fusion_rally, window_s, kind: "winner"|"real_point"|"no_missed_before", value, confidence, source: "r1"|"r2", calibrate: bool, meta}]`. Fuse gets an `adjudication.py` step that matches answers to rallies by window overlap and applies them by `kind`. The round-2 shrink rule (lob or glass below 0.75) moves to the producer, which owns the knowledge of what round 2 can see. Keep the current `adjudication.json` reader as an adapter until the file is regenerated, because Astra answers are cached forever.
- **Behaviour risk:** medium, because the order of sources in `r["_src"]` affects nothing numerically but appears in prov and ext. Keep the reader-adapter approach and the golden diff stays exact.
- **Effort:** M.
- **Confidence:** high.

### P-5: Score-model orchestration (about 600 lines) lives inside `Fuser`; `score()` is a 180-line function
- **Where:** fuse.py:1134-1565 (`conf_bin`, `p_a`, `set_windows`, `set_breaks_in`, `assign_phases`, `phase_set_windows`, `set_end_prior`, `observations`, `fit_match`, `assemble`, `calibrate`, `score`) and the report at 2060-2137.
- **Problem:** `score_model.py` is described as "pure functions of per-rally observations", but the EM calibration (a Dawid-Skene M-step), format choice, match-outcome conditioning and reliability priors live in fuse. They are mixed with writing rally fields: `score()` from line 1450 on mutates `winner_team`, `confidence`, `prov` and `ext.score` and builds `games` and `sets_summary` in the same loop. `calibrate(self, windows, res, goldens, rel)` documents that `rel` is unused ("kept for the call signature").
- **Fix:** Create `fuse/score_fit.py`, which takes set windows plus observations and returns a `ScoreFit` with reliabilities, goldens, the result, the alternative-format result and outcomes. Use separate functions for `apply_fit_to_rallies(...)`, `games_summary(...)` and `sets_summary(...)`. Put set-window construction (both variants, see P-6) in `fuse/sets.py`. Drop the unused `rel` parameter.
- **Behaviour risk:** low, if done as a move. Floating-point sums must keep the same iteration order, so do not reorder loops.
- **Effort:** M.
- **Confidence:** high.

### P-6: Set breaks and changeovers: 3 predicates and 2 sources
- **Where:**
  - fuse.py:355 (no-Astra path): `C.changeovers(id)` with `c.get("set_break")` truthy, so only `True`.
  - fuse.py:1152 and 1174 (score path): raw `self.cfg.get("changeovers")` with `set_break is not False`, so `True` or `None`.
  - config.py:173-189 `changeovers()`: the config record, falling back to players.json.
  - fuse.py:407-415 `overview_sides`: overview `changeovers` (`t_s`, `near_team_after`), yet another shape.
- **Problem:** Suppose match_config has no `changeovers` record (any new match before `config.py sync-changeovers` is run). The no-Astra path then sees players.json's changeovers, while the score model sees none: no set breaks, so the whole match is one set. And "unknown" (`None`) counts as a set break for scoring but not for the local set numbers. `non-phase set_windows` (1146-1170) and `phase_set_windows` (1202-1226) also duplicate the window-dict construction (11 keys) almost line for line.
- **Fix:** Add `config.set_breaks(match, unknown_is_break: bool)` as the single owner, and pass the predicate explicitly at both call sites so that today's behaviour is kept. Add a shared `_set_window(rs, t_open, t_close, last, at_break, ends_match, phase)` builder for both set-window variants. Separately, ask the user whether the score path should use `C.changeovers` (the players.json fallback). That change would alter outputs, so it does not belong in the behaviour-preserving pass.
- **Behaviour risk:** none for the extraction with explicit predicates. Unifying the sources would change outputs for matches without a config record (not court7, which has one).
- **Effort:** S.
- **Confidence:** high (read all 4 sites).

### P-7: Stage output paths are spelled out by hand in at least 8 places; no artefact registry
- **Where:**
  - run.py:75-131 (stage table), 183, 223, 226, 518, 579-596
  - fuse.py:302-314 (`self.paths`), 1924 (`proxy_rel`), 1948-1965 (provenance `outputs`)
  - config.py:107-112
  - shots.py:141-143, 464, 495, 566
  - rallies_local.py:234
  - players.py:72-84
  - ball.py:1394-1401 (`os.path.join(ROOT, "work", match, ...)`)
  - hits_audit.py:46-47, 161
- **Problem:** `config.py` claims to be the owner of "facts every stage shares", but it only offers `data_dir`, `work_dir`, `media` and `activity_paths`. Each consumer rebuilds `data/<m>/astra/annotations.json` or `work/<m>/players.json`. Renaming or moving an artefact means a grep hunt. The run.py stage table and fuse's provenance stage list are two hand-kept copies of "which stage produces which file".
- **Fix:** Add `config.artefact(match, name) -> Path` with one table: annotations, overview, chunks, endings, adjudication, calibration, players, ball, shots, rallies_local, match, tracks, fuse_report and so on. run.py's stage table and fuse's `self.paths` and provenance build from it. Keep every path string identical.
- **Behaviour risk:** none if the strings stay identical. The golden diff covers the provenance `outputs` strings in match.json.
- **Effort:** M (many files, but mechanical).
- **Confidence:** high.

### P-8: Padel scoring rules are implemented twice in Python (three times counting the synthetic generator)
- **Where:**
  - score.py:55-109 (`_tiebreak`, `point`, `games_after`, `server_index`, `label`, `POINT_NAMES`, `DONE`)
  - score_model.py:39-118 (`Scoring.tiebreak`, `_point`, `server_index`, `label`, `games_after`, `POINT_NAMES`, `DONE`)
  - synth.py:117-196 (`Score`, with the official change-of-ends rule)
- **Problem:** The `score.py` and `score_model.Scoring` bodies are the same algorithm in two copies, including the tie-break shift past 10-10 and the 3-3/4-3 encoding of deuce and advantage. `score.py` must stay identical to `web/js/score.js` (the parity test pins this). `score_model` has no such test, so the two can drift apart, and fuse's `score_before` and score.py's rescore then disagree.
- **Fix:** `score_model.Scoring` keeps its memoising wrapper and API but delegates to `score.point`, `score.label`, `score.server_index` and `score.games_after`. Both modules are stdlib-only, and model.py already imports score. Leave synth alone (see "Not worth doing").
- **Behaviour risk:** low. The functions are identical by inspection. The golden diff of `score_before` and `ext.fuse.score` catches any difference, and test_score.py already checks that score.py reproduces fuse.
- **Effort:** S.
- **Confidence:** high (compared line by line).

### P-9: 4 "team of player" helpers and 2 `lineup_at` functions; fuse's `lineup_at` crashes before the first boundary
- **Where:** fuse.py:400-405 (`Fuser.lineup_at` returns the teams dict and does `[...][-1]`, which raises an IndexError if `t < lineups[0]["from_s"]`; `Fuser.team_in`), config.py:251-256 (`lineup_at` clamps, `team_of` returns `"unknown"`), model.py:822 (`rally_team_of`), shots.py:133 (`team_of_hitter`). Also `fuse.other` and `score._other`.
- **Problem:** These are slightly different contracts (a `None` default versus `"unknown"`, the teams dict versus the line-up record) for one fact. Fuse's version only works because `C.lineups()` always starts at 0.0.
- **Fix:** Use `config.lineup_at(...)["teams"]` in fuse. Add `config.team_in(teams, pid) -> str | None`, and make `team_of` and `rally_team_of` thin callers of it, keeping each return convention.
- **Behaviour risk:** none (the line-ups start at 0.0 for every producer).
- **Effort:** S.
- **Confidence:** high.

### P-10: "The ball flight of this Astra hit" is matched 5 ways, and "the endings record of this rally" 2 ways
- **Where:** fuse.py:520 (`|f.t_astra - keep[-1].t| <= 0.3`), 649 (`round(t_astra, 2)` key equality), 681 (`<= 0.01`), 710 (`<= 0.3` against the hit list), 946-950 (nearest, then `<= 0.3`). Endings: `self.endings_by_id` (the id only) in `trim_tail`, `filter_phantoms` and `build`; `match_ending` (fuse.py:907-917, the id and then by time) in `evidence`; and `choose_hitters` rebuilds an identical `endings_by_id` (1708).
- **Problem:** The relation is the same but the tolerances differ, with no named reason. A hit 0.02 s off gets a refined time (no, 0.01) but a phantom ball-quality term (no, because of the rounding) and a trim candidate (yes). The evidence step can attach a time-matched ending that the trim step never saw.
- **Fix:** Add a `Ball.flight_for_hit(aid, t, tol)` method with named tolerances (`FLIGHT_KEY_TOL = 0.005`, `FLIGHT_NEAR_TOL = 0.3`) at the call sites, keeping each current tolerance. Add one `endings_for(rally)` accessor, and remove the duplicate dict in `choose_hitters`. Record the id-versus-time difference as a question for the user rather than changing it.
- **Behaviour risk:** none if each call site keeps its tolerance. `round(x, 2) == round(y, 2)` is not the same as `|x - y| <= 0.005`, so keep the rounding form for that one site.
- **Effort:** S.
- **Confidence:** high.

### P-11: About 400 lines of report rendering inside `Fuser`, reading scattered state
- **Where:** fuse.py:2016-2219 (`round2_report`, `phase_report`, `score_report`, `write_report`).
- **Problem:** The report reads 9 stats attributes, `self.score_info` and `self.report` directly. Its long f-strings embed counter lookups (`tsx.get('cut_by_ball_and_endings', 0)`). Output text, layout and data gathering are all mixed. run.py `report_summary` (run.py:614-629) then parses the Markdown back (`"## Counts"`), so the report format is an API.
- **Fix:** Create `fuse/report.py: render(match, stats: FuseStats, score_info, phases) -> str`, a pure function. Fuse's `main` writes the file. Longer term, write the counts as JSON (`ext.fuse` or `fuse_report.json`) for run.py instead of parsing Markdown. That changes outputs, so do it later.
- **Behaviour risk:** none for the move (the golden diff includes fuse_report.md).
- **Effort:** M.
- **Confidence:** high.

### P-12: `Fuser.run()` mixes computation with I/O and a court7-only symlink side effect
- **Where:** fuse.py:1924-1925 (`proxy_rel = f"work/{id}/proxy/{proxy_file}"` built by hand; `ensure_proxy_link`), 2003-2014 (creates a symlink in `ROOT/work/...` when `C.media(id)["p360"]` lives in the shared `work/proxy/`, which is court7's layout), 1979-1990 (validate, save, report inside `run`).
- **Problem:** The fusion stage edits the media layout. The proxy path in match.json ignores `config.media()["p720"]` and is rebuilt from the basename. `test_fuse_no_astra` redirects `f.data` and `f.work` to a temp directory, but `ensure_proxy_link` still uses `ROOT`, so the test can create a symlink in the real `work/`.
- **Fix:** Move the court7 link into run.py's `proxy` stage or `run.py new` (or give court7's config a real `video.proxy.path` and drop the link). `run()` returns `(match, report_text)`, and `main()` validates and writes. Keep the `video.proxy.path` string in match.json byte-identical.
- **Behaviour risk:** low. The match.json string must not change, and the golden diff catches it.
- **Effort:** S.
- **Confidence:** high.

### P-13: Small dead code and redundancy in fuse.py
- **Where and problem:**
  - 279-288 `load_config`: wraps `import config` in try/except ImportError plus `hasattr(config, "load")`. config is already imported at line 49, so both are dead.
  - 353, 2008 and 2228: three function-local `import config as C` statements that shadow the module import.
  - 319: `C.phases(id) if (data/"match_config.json").exists() else None`. `C.phases` already returns None without a config.
  - 1322 `calibrate(..., rel)`: the parameter is unused (documented).
  - 2075 `getattr(self, 'adj_stats', {})`: always set by `apply_adjudication`.
  - 70-71 `SHOT_TYPES`: an identity map equal to `model.SHOT_TYPES` minus `"unknown"`.
  - 538 `er_astra in ("winner",)`.
  - 104: the comment for `SHOTS_MIN_CONF` (line 95) has been pasted onto the `HIT_TIME_MIN_Q` line.
  - 1708: the duplicate `endings_by_id` (see P-10).
- **Fix:** Delete or simplify each one. For `SHOT_TYPES`, use `t if t in model.SHOT_TYPES else "unknown"`.
- **Behaviour risk:** none.
- **Effort:** S.
- **Confidence:** high (grep-verified: `load_config` has one caller, and `adj_stats` is set unconditionally in `run`).

### P-14: model.py's dataclass layer is dead (about 230 lines)
- **Where:** model.py:95-310 (`_Record` and `VideoFile`, `Video`, `Calibration`, `Player`, `Rally`, `Shot`, `Event`, `Segment`, `Match` with `shots_of`, `events_of_shot`, `hit_of`), 893-896 (`load_match`), and the `Match | dict` unions in `save_match` (899) and `validate` (927).
- **Problem:** A grep over pipeline/, scripts/ and tests/ finds no caller of `load_match`, `Match`, any record class or their methods outside model.py. Every consumer uses dicts (`load_match_dict`). The module docstring advertises a "dataclasses mirroring the schema" API, which misleads readers into thinking the classes are authoritative. A schema change requires editing them, and nothing tests them.
- **Fix:** Delete the classes, `load_match` and the `isinstance(match, Match)` branches. Docs SCHEMA.md and PIPELINE.md should stop mentioning them (check first).
- **Behaviour risk:** none.
- **Effort:** S.
- **Confidence:** high (grep-verified: `load_match(`, `Match.from_dict`, `shots_of`, `hit_of`).

### P-15: Split model.py by its 4 real concerns, matching the web ports
- **Where:** model.py:37-82 (schema constants), 312-367 (track helpers), 370-614 (lens and projection geometry), 617-835 (overrides, normalise, `rally_team_of`), 840-925 (upgrade, load and save), 927-1193 (`validate`, a single 266-line function).
- **Problem:** players.py, ball.py, calibrate.py, activity.py and astra_endings.py import model.py only for geometry. web/js already splits along these lines (`geometry.js`, `model.js`, `score.js`), and the parity tests pair the files. `validate` is one function with nested helpers and 9 sequential sections.
- **Fix:** Create `pipeline/geometry.py` (projection; it pairs with web/js/geometry.js), `pipeline/schema.py` (constants and `validate`, split into `_validate_players`, `_validate_rallies`, and so on), and `pipeline/overrides.py` (`apply_overrides`, `normalise`, `num_key`, `segment_key`; pairs with web/js/model.js). Keep `model.py` as the I/O facade that re-exports these names, so that no import breaks. Merge `PHASE_KINDS` (model.py:82 and config.py:38) into one definition.
- **Behaviour risk:** low. The order of issues returned by `validate` matters: `write_report` uses `Counter(...).most_common(10)`, where ties keep insertion order. Keep the section order exactly.
- **Effort:** M.
- **Confidence:** high.

### P-16: players.py: 6 sub-stages in one file; `Ctx()` has side effects
- **Where:** players.py:69-90 (`Ctx.__init__` creates 4 directories, reads the calibration and runs `ffprobe` for every subcommand, including `check`), detection 142-375, appearance 379-476, tracking 496-705, identity 708-1311, export, naming and metrics 1313-1704, check images 1706-1780.
- **Problem:** 1,813 lines with about 60 module-level tuning constants interleaved between sections. `fresh()` caching and `--force` semantics differ per stage: `detect` and `appearance` force only with `--force` plus the stage named, while the other stages always rerun when named. `main()` returns None, so the exit code is always 0 unless something raises.
- **Fix:** Make a package, `pipeline/players/`, with `ctx.py`, `detect.py`, `appearance.py`, `tracklets.py`, `identify.py` (periods, seeds, `Identity`, `LocalPrototypes`, assignment, line-ups), `export.py` (hidden feet, interpolation, metrics), `naming.py` (`name_players`, colour words), `check.py` and `cli.py`. Keep `pipeline/players.py` as the CLI shim (run.py and docs call it), and keep `players.segment_periods` importable (test_periods.py uses it). Make `Ctx` lazy: properties for `cal`, `duration` and the directories.
- **Behaviour risk:** low (players.json goes in the golden diff, which needs cached detections to run quickly; the `identify` and `export` stages run from the cached npz files).
- **Effort:** M.
- **Confidence:** high.

### P-17: run.py's stage inputs miss real dependencies, so outputs go silently stale (a correctness hazard, not a tidy-up)
- **Where:** run.py:97-98 (`players` lists `[src, calibration]`), 99-101 (`rallies_local`), 110-114 (`ball`).
- **Problem:**
  - `players.py export` names P1-P4 from the Astra overview (`name_players`, players.py:1569-1619, via `C.overview` and `C.warmup_end_s`) and reads match_config (`detect`, `warmup_end_s`). Neither `overview.json` nor `match_config.json` is an input. So after `all --no-astra` and then `all`, players.json keeps the conventional naming while Astra uses the overview's ids.
  - `rallies_local` also reads `warmup_end_s`.
  - `ball` reads `work/<m>/players.json` (ball.py:1431) but does not list it.
- **Fix:** Add the inputs. Do this in a separate, behaviour-changing commit, after the user agrees: it changes which stages rerun, not what a stage writes.
- **Behaviour risk:** none on outputs for a given run. It changes the decisions about which stages are stale.
- **Effort:** S.
- **Confidence:** high (read every reader).

### P-18: run.py: the "legacy" mode, a stage-name switch for estimates, and a dead condition
- **Where:** run.py:14-15 and 719-737 (the old interface without a subcommand), 511-520 (`wanted(mode)` with `'all' | 'all_no_astra' | 'legacy'`; `"match" in st` is always true because `stages()` adds `match` to every stage at line 133), 207-236 (`astra_estimate` branches on the stage name), 49-57 (`RECIPE` and per-stage constants kept apart from the table).
- **Problem:** Three run modes are encoded as strings and combined with `kind` in nested conditions. Each Astra stage's cost estimate is an `elif` in the orchestrator instead of living with the stage. docs/PIPELINE.md:48-49 still documents the legacy interface, and its only distinct behaviour from `all --no-astra` is "run needs_astra stages if annotations exist, never pay".
- **Fix:** Make stages a `Stage` dataclass with an optional `estimate(m)` and `recipe`. Replace `mode` with two booleans, `allow_paid` and `skip_needs_astra`. Make the legacy form an alias for `all --no-paid` with a deprecation note, or remove it after the user agrees. Delete the `"match" in st`.
- **Behaviour risk:** low (test_run.py `test_wanted` and `test_estimate` pin the decisions; keep them passing).
- **Effort:** M.
- **Confidence:** high.

### P-19: CLI conventions are inconsistent across stage scripts
- **Where:**
  - `a.match or C.default_match()` is repeated in 13 places; fuse.py:608-610 imports config lazily to do it.
  - `main()` returns None and `__main__` calls `main()` without `sys.exit` in players.py:1812, shots.py:737 and activity.py:236. The other scripts use `sys.exit(main())`.
  - activity prints progress to stderr, the others to stdout. fuse prints `ERROR` lines to stdout and warnings to stderr.
  - calibrate.py:559 defaults `--check-dir` to a shared `work/calib_check`, and run.py overrides it per match.
  - calibrate.py:569-574 reads the video from `guides["video"]` rather than `C.video`, and uses `assert` for user input errors.
- **Problem:** Each script has its own small conventions. Failures that do not raise still exit 0.
- **Fix:** Add `config.match_arg(ap)` and `config.resolve_match(a)`, use `sys.exit(main())` everywhere with an int return, and use stderr for diagnostics. Change calibrate's asserts to `SystemExit` messages.
- **Behaviour risk:** none on data outputs. Exit codes for odd failures could change, which only matters to run.py (it stops on a non-zero code).
- **Effort:** S.
- **Confidence:** high.

### P-20: players.json is read by at least 4 private readers with different sampling semantics
- **Where:** fuse.py:125-172 (`Tracks`: nearest sample within a tolerance, median, ys), shots.py:100-130 (`Players`: linear interpolation), ball.py:1431 (its own `Players`), rallies_local.py:54 (`player_features`), hits_audit.py:47.
- **Problem:** Indexing (`(t - t0) * rate`, rounding versus floor) is re-derived each time, which gives off-by-one risks. "Last tracked sample" logic lives only in fuse.
- **Fix:** Create `pipeline/player_tracks.py` with one `PlayerTracks(doc)` class and explicit methods: `nearest(pid, t, tol)`, `interpolated(pid, t, tol)`, `median_xy`, `ys` and `t_end`. Each consumer calls the method that matches what it does today.
- **Behaviour risk:** low if each method body is moved verbatim (index rounding differs per reader and must be kept per method).
- **Effort:** M.
- **Confidence:** medium (read fuse's and shots' readers fully; ball's and rallies_local's only at the call sites).

### P-21: Dead fallbacks around `config.lineups()` in shots.py
- **Where:** shots.py:412 (`C.lineups(match) or pdoc.get("lineups") or []`), 425 (`... if lus else None`), 133-136 (`team_of_hitter`'s `if not lus` branch).
- **Problem:** `config.lineups()` never returns an empty list: its last branch always returns a single-element list (config.py:220-223). The fallbacks suggest a second source of line-ups that is never used.
- **Fix:** Remove them.
- **Behaviour risk:** none.
- **Effort:** S.
- **Confidence:** high.

### P-22: fuse re-derives the rally summaries that `model.normalise` owns
- **Where:** fuse.py:782-792 (`serve_t` and `server` from the last serve, `serving_team`, `last_hitter`) compared with model.py:774-819 (`normalise`: the same fields, same rules, plus manual-override priority).
- **Problem:** There are two implementations of "server = the hitter of the deciding serve". Fuse adds a fallback (Astra's server when there is no serve shot) that `normalise` does not have, and the comment at 781 even says "what normalise derives".
- **Fix:** Extract `model.rally_summary(shots, hit_events) -> dict` and use it in both. Fuse applies its Astra-server fallback on top.
- **Behaviour risk:** low (the golden diff covers server, serve_t and last_hitter on every rally).
- **Effort:** S.
- **Confidence:** high.

### P-23: Unnamed magic numbers in fuse's heuristics
- **Where:**
  - fuse.py:1012-1023 (the `q_skip` priors 0.03, 0.9, 0.25, 0.1, 0.12)
  - 1745-1769 (hitter rules 2.5 m, 1.5 m, 0.85, 0.8, 0.7, 0.5, 0.3)
  - 954 (ball-ending confidence `0.5 + 0.35 * q * min(1, margin/50)`, capped at 0.85)
  - 999 and 1005 (endings 0.6 and 0.6)
  - 874 (`geo_rel` 0.95 and 0.75, 1.5 m)
  - prov confidences 0.5, 0.6, 0.8 and 0.9 scattered through `build`
  - the serve window `t - 0.8` at 855
- **Problem:** The module's top block names about 40 constants carefully, but the hitter, evidence and serve components hard-code theirs. Tuning means hunting through code.
- **Fix:** When each component moves to its module (P-1), give it a named-constant block at the top, as `PHANTOM_*` and `TRIM_*` already have.
- **Behaviour risk:** none.
- **Effort:** S (it comes with P-1).
- **Confidence:** high.

### P-24: Functions with side effects that look read-only; a god function in calibrate
- **Where:**
  - rallies_local.py:249-255: `eval` calls `run()`, which overwrites `work/<m>/rallies_local.json`, so an evaluation silently refreshes a stage output.
  - calibrate.py:553-772: `main` is a 220-line procedure covering background, lines, lens and pose iteration, masks, drift, overlays and output.
  - players.py:69-90: `Ctx()` side effects (see P-16).
- **Fix:** Make `eval` score without writing (split `run` into `compute()` and `write()`). Split calibrate's `main` along its numbered comments (`fit_camera(bg, guides)`, `make_masks`, `measure_drift`, `write_outputs`).
- **Behaviour risk:** none for the calibrate split (calibration.json goes in the golden diff). The rallies_local `eval` change alters a side effect only.
- **Effort:** S/M.
- **Confidence:** high.

### P-25: Hidden module state: `config.load` is cached with `lru_cache`, and every writer must remember to clear it
- **Where:** config.py:57-63 (`@lru_cache`), with `cache_clear()` calls at run.py:414, config.py:276 and in tests (test_run.py).
- **Problem:** Any new code that writes match_config.json in the same process (for example a future `run.py` step) reads stale config unless it knows about the cache. Callers also get the same dict object, so a mutation by one stage would leak into every other.
- **Fix:** Add a `config.save(match, cfg)` that writes and clears the cache. Return `copy.deepcopy`, or a read-only mapping, from `load`.
- **Behaviour risk:** none (deepcopy costs microseconds on a small dict).
- **Effort:** S.
- **Confidence:** high.

---

## Proposed module map

Dependencies point downwards only: `config`, `model`/`schema`/`geometry`/`score` (stdlib) ← step modules ← stage CLIs ← `run.py`.

### fuse.py → `pipeline/fuse/` (keep `pipeline/fuse.py` as a CLI shim: run.py calls it with the system Python, so stdlib only)
| module | contents (from fuse.py) | depends on |
|---|---|---|
| `fuse/inputs.py` | `Tracks`→`player_tracks.PlayerTracks` (P-20), `Ball` (+`flight_for_hit`, P-10), `load_endings`, `ENDING_HOW`, the artefact loading via `config.artefact` (P-7); `FuseInputs` dataclass (injectable, replacing the test's monkeypatch of `read_json`) | config, model |
| `fuse/sources.py` | `RallySource`: `AstraRallies` (from `build`'s skeleton part, overview sides, tracker line-up check) and `LocalRallies` (`local_inputs` + `no_astra_rallies`) (P-3) | inputs, config |
| `fuse/hits.py` | serve-sequence clean-up, `trim_tail`, `filter_phantoms` + `PHANTOM_MODEL`, `hit_time`, shot outcome/type (shots.json merge) | inputs |
| `fuse/hitters.py` | `choose_hitters`, `ball_at`, `nearest_to_ball`, `summaries_and_checks` (alternation, side of net) | inputs, model |
| `fuse/serve.py` | `serve_geometry` and its constants | inputs |
| `fuse/evidence.py` | `rule_winner`, `ball_ending`, `match_ending`, `evidence`, `FLIGHT_HITTER_WINS` | inputs |
| `fuse/adjudication.py` | the normalised-answer reader (+ the legacy q1/q2/q3/round2 adapter) and the apply step (P-4) | — |
| `fuse/sets.py` | `assign_phases`, set breaks (via `config.set_breaks`), the shared set-window builder (P-6) | config |
| `fuse/score_fit.py` | priors, `p_a`, `observations`, `fit_match`, `assemble`, EM `calibrate`, format choice → `ScoreFit`; `apply_fit`, `games_summary`, `sets_summary`, `unscored_rallies`, `phases_out` (P-5) | score_model, sets |
| `fuse/output.py` | `ball_events`, `bounce_in`, `segments`, `tracks`, ids, provenance, assembling the match dict | model, config |
| `fuse/report.py` | the `render(...)` pure function (P-11) | — |
| `fuse/__init__.py` | `run(match, inputs=None) -> (match_dict, report, stats)`: the explicit step sequence; `RallyWork`, `FuseStats` (P-2) | all of the above |

### players.py → `pipeline/players/` (keep `players.py` as the CLI shim plus re-exports for tests and ball.py)
`ctx.py` (lazy `Ctx`, `Geometry`, `derive_tiles`, `on_court`) · `detect.py` (model loading, tiles, `frames`, `detect_chunk`, `stage_detect`, `load_detections`, `DET_COLS`) · `appearance.py` (`background`, `colour_descriptor`, `stage_appearance`) · `tracklets.py` (gating, `build_tracklets`, `split_on_appearance`, `stage_tracklets`) · `identify.py` (`Tracklet`, `Identity`, `LocalPrototypes`, `segment_periods`, seeds, `assign_identities`, `lineups_and_changeovers`, `stage_identify`) · `export.py` (`refine_hidden_feet`, interpolation and smoothing, `compute_metrics`, `identity_consistency`, `stage_export`) · `naming.py` (`name_players`, colour words, `colour_name`, `lab_hex`) · `check.py` (`render_check`, `minimap`, `stage_check`) · `cache.py` (`fresh`). Direction: ctx ← detect ← appearance ← tracklets ← identify ← export/naming ← check.

### model.py → 4 files, model.py stays the facade
`schema.py` (enums, `COURT`, `ZONES`, `SCHEMA` versions, `validate` split per collection) · `geometry.py` (lens, homography, projections; pairs with web/js/geometry.js) · `overrides.py` (`apply_overrides`, `_merge_patch`, keys, `normalise`, `rally_team_of`, `rally_summary`; pairs with web/js/model.js) · `model.py` (`upgrade`, `load_match_dict`, `save_match`, track-group helpers, re-exports). The dataclasses are deleted (P-14).

### run.py
Keep it as one file. The `Stage` dataclass (P-18) and artefact names from `config.artefact` (P-7) are enough. The Astra cost bookkeeping (lines 169-277) could move to `pipeline/astra_cost.py` if run.py grows again.

---

## Not worth doing

- **synth.py's own `Score` class and court7 constants** (`REAL_ID`, `DURATION`, `SOURCE_VIDEO`, `CAL_POINTS_PX`). It is a fixture generator. Its scoring purposely simulates the official change-of-ends rule, and any edit changes the synthetic fixture that web tests rely on. Leave it unless the fixture is regenerated anyway.
- **score.py staying separate from score_model.py.** They have different jobs (a deterministic tally that mirrors score.js, and a probabilistic HMM). Share only the rule functions (P-8); do not merge the modules.
- **Long docstrings and comments in fuse.py.** They are verbose, but they carry measured rationale (audit numbers, AUCs). Keep them when moving the code.
- **The `ext` dicts in match.json.** `ext` is the schema's designated extension slot. Its use for diagnostics is intended, not overloading.
- **run.py's `status` and `coverage` code.** It is defensive (`guarded`) and unglamorous, but it serves the app's Pipeline tab. Simplifying it brings little.
- **config.py itself.** It is small, cohesive and documented. Extend it (artefacts, set breaks, match arg); do not restructure it.
- **Renaming `Fuser` methods or the short local names (`ar`, `st`, `et`, `E`, `ts`).** That is churn with no structural gain. Renaming can happen as part of the moves in P-1 if a name becomes misleading.
- **Converting the vanilla dicts to dataclasses everywhere.** Only the fuse working state (P-2) benefits. The schema stays dict-based (P-14 deletes the unused dataclass mirror).
