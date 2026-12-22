# Logbook

## 2026-12-17 (overnight build, orchestrated by Claude Opus 5.5)

- 00:30 Kickoff. Decisions from the user Q&A: footage is `assets/Court7_*.mp4` (90 min, 1080p50, fixed court camera, gitignored). Stats for all 4 players plus comparison tables, no special "me". Hybrid pipeline: local CPU CV (no GPU) for dense tracking, Astra (via `codex exec`) used sparingly for what only video understanding can do. Test small, then scale; use low res/fps where possible.
- 00:45 User note: the prototype is reference-only. Nothing from it (code, data, decisions) is taken for granted; designing from scratch.
- 00:45 Data model: docs/SCHEMA.md (events canonical, child->parent refs, columnar span tracks sidecar, id-keyed merge-patch overrides), pipeline/model.py, web/js/model.js + config.js, pipeline/synth.py -> data/synthetic (40 rallies, ~0.8 MB).
- 01:03 Analysis layer: 13 pure plugins in web/js/analyses (comparison table, serves incl. T/body/wide + spread ellipses, zones/movement/partner formations from tracks, placement, rallies, momentum), 6 views (Stats, Serves, Heatmaps, Shots, Rallies, Momentum) with click-to-play clips, tests/analyses/run.mjs (synthetic + degraded, 167 checks), docs/ANALYSES.md.
- 01:09 Web core (Claude subagent): src/server.js (Range, /api/matches, PUT overrides), shell + Player (one rAF loop, MediaClock with simulated fallback when the proxy 404s, condensed/filtered/custom playlists), overlay layers on the letterboxed rect, SVG minimap, rally ribbon + filters, scoreboard, renameable players. Docs: docs/WEB.md. QA by Playwright screenshots (headless Chromium has no H.264: test with a WebM).
- 00:55 User: refactors and rewrites are encouraged when a better approach appears; use adversarial reviewers to keep rewrite scope limited.
- 01:27 Calibration (Claude subagent): pipeline/calibrate.py (semi-automatic: hand-placed line guides refined on a median background, line intersections -> H; plumb-line lens model + pinhole/pose fitted with the net tape -> 3x4 P; court masks; drift check). court7: H RMS 1.0 px over 10 landmarks, camera static (median drift 0.1 px), camera ~3.9 m high at y=-9.7, tilt 40 deg. The frame bottom is at y~-9.0 (near 1 m invisible). Plain H off by up to ~50 px / 0.17 m in the bottom corners, so use court_from_px_precise there. docs/CALIBRATION.md.
- 01:30 Env/proxies: work/proxy/match_360p10.mp4 + audio_16k.wav done (720p25 encoding); .venv CPU torch+YOLO (yolo11n 4 threads: 5.8 fps @640 misses far players, 3.5 fps @960 gets all 4; never use 8 threads); pipeline/activity.py -> work/activity.csv; source audio is 8 kHz and hall-wide (onsets ~uncorrelated with motion); lulls 30:20, 37:38, 64:09. See meta/ENVIRONMENT.md.
- 01:50 Astra experiments (Claude subagent, 6 codex calls, 256k input / 5k output tokens): found the three silent exec caps (10k output tokens, 30 s yield, 64 MiB), fixed them with a verbatim script plus an exec pragma in `pipeline/astra.py` (cached by content hash, logs to the ledger, refuses over-cap plans). Fixed overhead is ~23k tokens per call; ~120 tokens per frame at res 240. A 3-min chunk at fps 1, res 240, + audio = 51k tokens: 7 rallies / 52 hits, hit times ±0.1–0.25 s (from the audio), near hitters 7/7 correct, shot types weak. Recipe + full-match estimate (~1.5M input tokens, ~30 calls): meta/ASTRA.md "Empirical findings". Results: data/court7_2026-12-16/astra_experiments/.
- 03:30 Review fixes (meta/reviews/2026-12-17-web-model.md, all H/M fixed, Low mostly): schema is now `padel-match/2`. Padel rules written down (SCHEMA §2.1): service lets are serve shots inside the point with the same `attempt`; serve `fault` + `fault_reason`; out = first contact after the net is a wall/glass/fence; bounce-in-then-out is a winner; pre-serve bounce never becomes the serve's bounce. Rally summaries derived from shots in both languages (`normalise`; manual > derived > stored). Overrides: matching segment keys, no ghost records, problems reported as warnings instead of failing the load, tracks not copied. One lens-aware projection per language: `pipeline/model.py` (calibrate.py imports it) and its port `web/js/geometry.js`; `calibration.distortion`/`camera` in the schema. Server binds 127.0.0.1 with Host/Origin checks, ETag + merge PATCH; empty playlists and the skip loop fixed (subagent). New tests: tests/model (Python/JS parity), tests/geometry, tests/server, tests/viewer. Open: pipeline/players.py should use the model.py projection (it reads deprecated ext.lens copies).
- 05:30 Ball tracker (Claude subagent): pipeline/ball.py + docs/BALL.md. Per-frame 3-frame-difference candidates at full resolution (coarse-grid blobs, "crowd" feature against clutter), 2D tracklets, then 3D projectile segments with gravity and linear drag fitted to the 2D detections through the calibrated camera. The fit is linear in (p0, v0), so it is fast and needs no initial guess; one camera is enough because gravity fixes the scale. Joint refits at junctions with the contact pinned to the floor or a wall give bounce/wall points; open ends are extrapolated to the floor (bounce) or a player's feet (hit). Audio onsets (A/V offset estimated per window, sound delay modelled) snap event times. Person boxes come from the players stage detection cache. Checked by eye on 3 rally windows: 29–32 of 36 confident samples on the ball, ball found in 7 of 9 frames where it was visible, junction bounces 7/7, inferred bounces 6/8. Lobs leave the top of the frame often, and far-court flights are tracked in part. Full match (218 rally windows, 3238 s) ~3.7 h at 2 threads under the current load, ~1.5–2 h idle. TrackNet-style detectors rejected (too slow on CPU, wrong domain). Check images in work/ball_check/.
- 02:33 work/proxy/match_720p25.mp4 finished (1280x720 25 fps, 794 MB); all proxies ready.
- 03:25 Astra full-match annotation (Claude subagent, 36 codex calls, 1.76M input (0.50M cached) / 91k output, credits not exhausted). Overview (2 calls, fps 0.08): warmup to 537 s, match 550–5342 s, ends swap only at set breaks (1837, 3905 s; confirmed with an orange-pixel mask), player ids P1–P4. 30 chunks ≤180 s with 8 s overlap (`pipeline/astra_annotate.py`, resumable, prompt versions). Pilot (3 chunks): far hitters 10/12 right on source crops, but half the winners were unknown → prompt v2. Merge (`pipeline/astra_merge.py`) → data/court7_2026-12-16/astra/annotations.json: 200 rallies, 1361 hits, 98% of the match covered. Found by stills: partners rotate for set 3 (P1+P4 vs P2+P3), fixed in the merge by relabelling. Winners are weak: only 4/30 games fit padel scoring. Details: meta/ASTRA.md "Full-match run".
- 03:50 Player tracking (Claude subagent): pipeline/players.py + docs/PLAYERS.md. 5 Hz ffmpeg decode, yolo11n via OpenVINO on 2 tiles (far tile at full resolution, near tile at 0.4x), foot points through model.py, court and person-height filters. Conservative court-metre tracker (ends tracklets on ambiguity, occlusion and colour change), background-subtracted torso/legs colour histograms (chroma + brightness bins, because of the blue cast). Identity by appearance only: end periods (both halves change colour) → per-half clustering → 4 identities linked by Hungarian on same-half prototypes, then refinement with per-period partners (partners rotate for set 3), elimination and motion continuity. P1–P4 named like the Astra overview. Full match: detection 97 min wall under load. All 4 players with a value in 89.2% of on-court samples (≥3 in 99.0%), changeovers 1822–1857 s and 3872–3917 s, line-ups P1+P2 vs P3+P4 then P1+P4 vs P2+P3 from 3930 s. 96 crops at random times all correct by eye. Weak spot: black vs dark-olive tops at the far end (P4 86% appearance-consistent windows). Output work/court7_2026-12-16/players.json.
- 04:10 Fusion (Claude subagent): `pipeline/fuse.py` -> data/court7_2026-12-16/match.json (1.1 MB) + tracks.json (3.0 MB), validates clean; `pipeline/run.py` orchestrator (mtime caching, Astra opt-in); docs/PIPELINE.md. 200 rallies, 1359 shots (232 serves, 39 faults), 1380 events (21 ball bounces from the 3 test windows). Schema: optional `rally.teams` line-up per rally (set 3 rotates partners), used by `normalise`/hydration in both languages (+ parity case). Hitter: Astra's team is trusted, the player within the team comes from serve depth / ball contact / return diagonal (5 changed), else Astra. Winner = (last hitter, end reason) rule; Astra's winner and game-fit kept as candidates. Score: Viterbi over padel states per set; advantage fits far better than golden point (cost 30 vs 61), sets 3-6, 7-5, 3-6, but only 5/30 games fit unchanged and one hitter change can flip set 1, so score_before is low confidence. Tracks vs Astra: 0 wrong-side hitters, 0 alternation breaks, line-ups 200/200. All 13 analyses run on the real match without errors. Report: work/court7_2026-12-16/fuse_report.md. Re-run fuse after the annotations re-merge.
- 04:10 Review fixes for players/astra/calibrate (meta/reviews/2026-12-17-players-astra.md, Claude subagent; all H/M fixed, every finding marked). **Merge:** rallies around a chunk overlap paired within 4 s, one owner per rally, hits matched by time (order-preserving DP), disagreeing hitters kept as alternatives at lower confidence, fragments dropped when the neighbour saw that time; the 5 junk rallies (r040, r066, r067, r150, r192) are gone, 195 rallies, the other ids unchanged (ids now reused from the previous annotations.json); regression test tests/pipeline/test_merge.py (Astra calls forbidden, zero credits). Overlap self-agreement: same hitter 17/24, same team 21/24. **Cost safety:** delivery verified from the event log plus input tokens (catches exp 4, exp 2, c16; all other cached answers pass), every paid answer cached with a status, ≤2 attempts per key, ≤1 re-ask per window, breaker after 2 failures, lock, `run` fills gaps only unless `--upgrade`, source in clip name and key (legacy keys still hit). **Generalisation:** `data/<m>/match_config.json` + `pipeline/config.py`; line-ups/changeovers from players.json (canonical set-3 change 3872.2–3917.2 s, line-up boundary 3917.2), set-3 relabel derived per chunk, prompt v3 renders players from the line-up. players.py: end periods without the 3-min assumption (swap test, adaptive windows; synthetic odd-game test finds 9/9 changes, old code 2/9), line-ups at changeover ends, naming from the overview's start positions + appearance check, tiles derived from the calibration (pinned here to the cached values). Tracks unchanged. calibrate.py: mask geometry/not_visible derived (-9.33/-7.15 vs -9.3/-7).
- 04:40 Web QA on real data (Claude subagent): Playwright screenshots of every view at 1440x900 and 1920x1080, overlays checked on WebM excerpts (`?video_offset=` dev aid): boxes and foot dots sit on the players in sets 1 and 3. Fixed: team totals mixed partners (set 3 rotates) -> `analyses/lineups.js` slices per line-up, Stats/Serves team columns per partnership, new Partnerships table (points won per pairing: P2+P3 won 68% of set 3); unsure winners (< 0.5 confidence, ~50 rallies) hatched on the ribbon with the methods' answers in the tooltip; result editor in the rally card + A/B keys + Undo, saved to overrides.json (removals via GET+PUT If-Match, pending removals kept locally); "Result: Unsure only" review playlist; scoreboard with pair names and a "?" for the low-confidence score; "No ball track" chip; overlapping game labels; `h()` dropped a 0 child (scoreboard showed blanks); "null" texts; shot list scrolled the page. Load: parallel fetches + modulepreload, ribbon at ~0.5 s (was ~3 s); frame handlers p95 1.1 ms. Adversarial review: no High; 3 Medium (unsaved revert lost on reload, overlapping saves, held A/B) fixed. Still weak: winners themselves (only correctable by hand), score not recomputed after corrections, time at net looks low (2-7%) in the tracks.
- 05:50 Net-zone time (Claude subagent). "2-7 % at the net" came from the zone cut, not the tracking: on 12 source frames with projected court lines (serves at both ends, net exchanges, far play) visible feet sit on the painted lines within ~0.2 m; counting from the serve instead of the play-segment start changes shares by < 1 point. The tracked net players stand 2.5-4.5 m from the net (|y| histogram: net mode 3-4 m, valley 4.5-5.5 m; server's partner at the serve: median 4.0 m), so the 3 m cut put most net play in no-man's land. ZONES now net < 4.5, mid 4.5-7, back >= 7 (config.js + model.py, rationale in docs/ANALYSES.md). Net share (play segments) P1/P2/P3/P4: 2.3/5.0/3.8/7.2 % -> 8.0/16.7/19.2/18.6 %; back 81/52/53/52 %. These players really do stay back a lot. Two systematic position biases found and fixed in the players export (`refine_hidden_feet`, docs/PLAYERS.md "Hidden feet"): near players behind the frame edge (feet not visible) were placed from the box top at 1.75 m, median |y| 8.78 m, i.e. in front of the edge where their feet would be visible -> box top at a match-calibrated 2.32 m, clamped behind the edge: 9.03 m (3075 boxes; the truncation test also widened from 4 to 10 px); far players closer than ~2.8 m had their feet hidden by the net tape and were all placed on the tape's ground line (pile-up at 2.8-3.0 m) -> box top at a calibrated 1.73 m, clamped to 0.3 m..tape line: median 2.51 m (2189 boxes). Neither moves zone shares at the new cuts. Residual: far back players read ~0.5 m closer to the net than near ones (servers 7.7 vs 8.25 m), partly the nearest-foot box bottom; not corrected.
- 07:30 Insights view (Claude subagent). New analyses: `formations` (pair formation per sample with the partners of the moment, time share per pair / line-up, points won by formation at the last shot), `net-gaining` (after each lob, or a ball-track flight > 4 m: did the pair get both players up within 2.5 s, did the lobber follow it in), `chains` (per player and shot type: point won, winner / error, opponents' reply), `pressure` (game / break / deuce points; score below 60 % confidence skipped and counted: 172 of 194 here, so no pressure finding), `error-map` (contact positions of point-ending errors, rate per zone); `movement` gained top speed (p95 of smoothed speed), sprints and per-set values. Insights engine (`web/js/insights/`): 19 rules in 8 files; findings ranked by magnitude × data confidence × n/(n+10), dropped below the rule's minimum N (floor 8) or when 80 % Wilson intervals overlap; deduped; top 3 strengths / work-ons per player. Insights tab is first after the Viewer: score by set with each set's pairs, points per pair, duration, longest rally, data-confidence notes, key takeaways, player cards, filterable list, ▶ on every finding. On the real match: 24 findings, e.g. nobody follows their lob to the net (P1 0/14, P2 3/28), every pair has someone in no-man's land 31–51 % of the time, P4 runs 31 % less per point in set 3, 81 % of P4's errors go into the net. Shot-type findings carry a ⚠ (types ~50 % confidence). Tests: `node tests/analyses/insights.mjs` (326 checks).
- 06:20 Fuse v2 score model (Claude subagent; `pipeline/score_model.py`, fuse.py 0.2.0, tests/pipeline/test_score_model.py incl. an exact brute-force check of the forward-backward). An HMM per set over padel score states x service order (8 orders; prior that the rotation continues across sets), up to 2 missed points per gap, rallies that are "not a point". Evidence per rally: winner sources (chunk answer rule, endings.json, ball-track ending; log-odds), the observed server (deeper teammate at the serve) and the **serve side** (server x vs partner x per end, Bayes-combined with Astra's serve_side_camera: they agree 189/191), whose parity gives the points played in the game; the dead time between rallies is a likelihood too (pause median 8 s, game break +12 s, a missed point +11 s +pause, measured here). Source/server/side accuracies calibrated by 2 EM rounds. Format fitted **per set**: sets 1-2 golden point (+9.6/+9.3 nats: eight 7-point games, none longer), set 3 advantage (+20 nats: 8-10-point games with alternating sides). Output: winner = posterior argmax, confidence = posterior (all candidates in prov), score_before from the Viterbi path with confidence = posterior of that exact score, flags for suspected missing points / non-points. Before (fuse v1 on the re-merged annotations): 7/30 games fit with Astra's winners unchanged, 36 winner flips, advantage only. After (no endings): 21/30 games fully accounted for by the observed rallies, servers+sides consistent in 24/30, v1 measure 3/30 (stricter path); posterior winner confidence median 0.61 (>= 0.8 for 19 rallies): the chunk answers' winners are near coin flips and the confidences now say so. 4 suspected missing points (set 3), 7 suspected non-points (incl. R001, a P3 serve before the first game). Hitter: `hits[].alternatives` + the endings pass's last hitter as candidates, the ball (hit event or track) decides cross-team, else alternation. ~5 s per run, byte-identical reruns. Note for web: `format.ext.golden_point_by_set`; new candidate ids `endings`, `score_model`, `map`, `alt_format_map`, `ball` (numbers `evidence_p_a`/`posterior_p_a` sit in the same dict); `prov.winner_team.rule` is `score_model`.
- 07:10 Fuse v2 adversarial review (Claude subagent, 11 findings) fixed: a rally after a set's end got emission 1 instead of the normalised 1/2 x 1/4 (it pushed R051 past the set end; set 1 is now 6-3, P(won) 0.65); golden-point 40-40 side carries no parity; confidence = P(point won by that team) and suspected non-points get no winner; posterior P(set won) per set in the report; endings let/not-a-point override gated by usability; duplicate hitter candidates; the other format refitted with the final reliabilities. Rejected: leave-one-out EM (it pulls every accuracy to 0.5 where the structure cannot predict a rally; Astra winners 0.66 -> 0.52, posteriors flattened); the ML M-step stays. Low items documented (tie-break label past 10-10, game-crossing after a skip at 0-0).
- 05:20 Ball tracker v2 (Claude subagent; pipeline/ball.py + new pipeline/ball_flight.py, docs/BALL.md rewritten). The Astra hits split each rally into flights (hitter to next hitter). Each flight is a piecewise 3D ballistic path fitted to the 2D candidates:
  - floor bounces and back/side glass/fence/net contacts are soft planes with restitution priors; the hitter's position at racket height (players.json, height by shot type) is the start, the next hitter the end, and hit times are refined within ±0.5 s;
  - model selection runs over 12–22 contact sequences, first on trusted v1 segments, then on free association with progressive gates;
  - a final scipy least_squares (soft-L1) refines the selected path with quadratic drag, in true reprojection error;
  - lobs out of frame and occlusions are bridged by physics (low conf).
  - Removed: the v1 junction/audio code, and a bogus "frame offset" correction (crops were decoded differently from the candidates; check crops now reuse the detector's decode).
  - Eval vs v1 on the same 5 rallies (3 test windows), by eye:
    - positions: 27/36 clear+plausible (v1 29/36), but 23 clear vs 16;
    - conf≥0.5 coverage: 56 % of play vs 48 %;
    - contacts: 29/48 right (28/35 at conf ≥ 0.5) vs v1 11–12/16 (bounces only); v2 also has walls (3/9 right).
  - Kept v2.
  - Full run: 195 rallies, 0 failures, 24.6 min wall at 6 processes (candidates ~30 min earlier). Rally quality ≥ 0.5 in 176. 681 bounces, 127 walls, 24 net at conf ≥ 0.5.
  - Spot checks of 5 random rallies: 47/60 samples and 35/63 contacts right.
  - Output work/court7_2026-12-16/ball.json (padel-ball/2: 25 Hz group per rally, events, flights with outcome, per-rally quality). Fusion reads it unchanged. 120 own-side bounces are flagged `ext.before_hit` (early Astra hit times).
- 05:15 Rally-endings pass (Claude subagent, 20 codex calls, 1.235M input (0.27M cached) / 28k output, credits not exhausted): `pipeline/astra_endings.py` cuts each rally's ending ([last hit − 1, end + 1.5] ≤ 5.5 s) from the source at 4 fps into 838x240 two-panel frames (whole view + far-half zoom from the camera, neighbouring courts matted out, "R123" label), ~10 endings per call (limit: the 64 MiB exec cap). Validation on e01 against source stills: winners plausible on 7/7, but one window began after the point ended and v1 made up an ending, so v2 adds `already_over_at_start`. Result data/court7_2026-12-16/astra/endings.json: 195/195 answered, winners agree with annotations.json on 139/175 (83 % at conf ≥ 0.7), games fitting padel scoring 3/29 → 11/29; end types net 60, unclear 34, double bounce 29, out back 24, winner 19, out side 19, forced 9. 33 windows started after the point (phantom late hits in the 1 fps pass): re-plan those with earlier windows (~4 calls). `astra.ask` gained `clip=` / `payload_est=`. Details: meta/ASTRA.md "Rally-endings pass". fuse.py not touched: it should take winners from endings.json.
- 09:30 Coaching extras (Claude subagent). Top speed validated: the 3-sample smoothing cost only 5-10 %; the low 1.5-2.3 m/s came from the statistic (p95 of all play, mostly standing). Now median of the 5 fastest per-rally peaks of the 0.4 s speed from raw 5 Hz positions (median-of-3 filter, gap / jump / isolated-jump-step rejection; jitter adds ~0.15 m/s at 0.4 s): P1-P4 4.7 / 5.7 / 3.9 / 4.2 m/s; sprints >= 3 m/s for >= 0.6 s (docs/ANALYSES.md "Top speed"). `returns` per serve side (deuce/ad) with errors, depth (bounce, else the serving pair's next contact) and points won by depth; new `coordination` (lateral spacing, moving together: corrX/corrY ~0 and depth sync 12-20 %, middle gap >= 6 m, points with the gap open, winners through the middle); `highlights` reels (longest, most hits, best points = length x winner confidence x variety, winners per player, comebacks). 7 new Insights rules. Views: Highlights (one-click condensed reel, reel links) and a printable Player card (stats vs match average, strengths / work on, heatmap, serve map, error map on a court). Deep links `?match=&view=&t=&rally=&playlist=` (ui/urlstate.js) restored on load, "Copy link to this moment" in the Viewer; CSV of rallies, shots and per-player stats from Stats / Rallies. Tests: insights.mjs (455), tests/viewer/share.mjs (URL round trip, CSV). Playwright screenshots on real data checked. Adversarial review: no High; fixed comebacks counting the winning point / inconsistent games and golden point per set, depth-sync double counting joint moves, player-card colour (custom property), short-return wording, reel no longer flips the condensed setting.

## 2026-12-17 08:30 fuse v2: ball padel-ball/2, full endings.json, post-point trimming

- Ball: conf >= 0.5 events only, matched by `ext.rally_id`; `ext.before_hit` bounces moved to the
  previous shot; new winner source from the last flight's outcome (EM fits ball hi 0.69 once
  endings is in; ball-only run flipped set 1 to 3-6).
- endings.json (195 answered) integrated. Post-point hits (coordinator: Astra runs on past the
  point in ~17 % of rallies): `trim_tail` cuts 62 hits in 36 rallies (19 "already over at start",
  17 ball net/out flight pinned by endings' last hit); 35 rally ends earlier, 74 s; play segments
  2723 -> 2653 s. Ball mid-rally net/out alone is not trusted: 41 contradicted by endings.
- Result: sets 6-3, 7-5, 4-5 (set 3 unfinished by the evidence); median winner confidence 0.96
  (125/189 >= 0.9); games fully accounted for 22/30 (v1 raw fit 7/30); suspected missing before
  R126, R132, R140; non-points R001, R121, R134, R141, R153, R176. validate 0/0, suites green.
- Waiting on the endings re-do of 33 rallies (better windows) to re-run.
- 05:45 Endings redo (Claude subagent, 5 codex calls, 277k input / 6k output): the 33 rallies whose first window began after the point ended were re-asked with the 5 s before that window (`astra_endings.py plan-redo`, prompt v3; the ball track's point-ending flights would move a window earlier, but never had to). First answers kept in `superseded`. 27/33 now have a winner (agree with annotations.json 13/27), 5 still look already over, 3 unfinished at the window end. endings.json totals: winners agree with annotations.json 144/188 (126/159 at conf ≥ 0.7), games fitting scoring 10/29 (annotations.json: 3/29). Whole pass: 25 calls, 1.51M input.

## 2026-12-17 09:10 fuse re-run on the endings redo (4db5fa2)

- With real last-hit times for the redone rallies, trimming is now mostly endings-driven: 34 hits
  cut in 18 rallies, 21 ends earlier (43 s); play segments 2723 -> 2684 s.
- Sets 3-6, 7-5, 4-5 (set 3 unfinished); set 1 P(won) A/B 0.30/0.25: it hinges on game 2 and
  flips with each evidence change. Median winner confidence 0.96 (130/190 >= 0.9); games fully
  accounted for 23/30; suspected missing before R126, R132, R140, R178; non-points R001, R121,
  R134, R141, R153.

## 2026-12-17 Rally Replay, Shot Explorer, honest ball trail (Claude subagent)

- **Rally replay** tab (`views/replay.js`, `replayscene.js`, `camera3d.js`): hand-rolled canvas 3D
  of the rally at the playhead: court, translucent glass and mesh, net, player capsules with
  names, ball tube with a fading trail, shadow and drop line, bounce / glass / net markers.
  Presets: the calibrated video camera's own view, broadcast (default), side, top-down; orbit,
  pan, zoom. No clock of its own: it draws the Player's frame time, so play / pause / speed are
  the video's and its scrubber seeks the video. Physics-filled samples (conf < 0.5) are dashed
  and paler, the ball is ringed and a chip says "inferred"; on the real match 48 % of track
  samples are seen, so this matters.
- **Shot explorer** tab (`views/explorer.js`, `shotdata.js`, `ballpath.js`): filters (hitter,
  phase, contact zone, type, outcome), every matching flight top-down (hitter or height colour)
  with bounces, hover details, click to play hit − 1 s .. bounce + 1 s, play all. Real match:
  1323 shots, all with a flight; 90 % in among known outcomes; mean crossing height 2.1 m
  (+1.2 m over the tape, lobs included).
- Viewer overlay: the real track's u, v agree with pxFromCourt3d(x, y, z) (median 0.5 px), so
  the trail was already placed right; it now dashes physics fill, rings an inferred ball, stops
  joining flights at hits, and no longer beads (butt caps).
- Tests: `tests/views/camera.mjs` (25: orbit basis, clipping, a roll-free pinhole calibration
  round trip equal to geometry.js to 1e-6 px), `tests/views/run.mjs` (every preset on synthetic,
  degraded and real data into a recording 2D context; shot records). Playwright QA on real data:
  scrub seeks, drag, N / P, Space, speed, rally picker, explorer row plays in the Viewer;
  synthetic, no-tracks and empty matches mount without errors.
- 05:49 Astra adjudication for fuse v2 (Claude subagent, 3 calls, 177k input): pipeline/astra_adjudicate.py -> data/court7_2026-12-16/astra/adjudication.json. Set 1, game 2: R009 A, R010 A, R011 B, R012 A. No missing points before R126/R132/R140/R178 (all gaps show ball collecting). R121, R134, R141, R153 are not points; R001 is a real point, but its winner conflicts with the endings pass (B 0.68 vs A 0.96).

## 2026-12-17 Score follows corrected winners (Claude subagent)

- `web/js/score.js` (port `pipeline/score.py`): deterministic padel tally (deuce / golden point per
  set, tie-break at 6-6, set end). fuse's games stay fixed boundaries (server changes) and the
  points inside each game are recounted, so one corrected point never shifts the rest of the set;
  a game the corrected points leave unfinished goes to the pair ahead, else to fuse's winner
  (marked reconciled, confidence <= 0.4); a game with a manual winner gets >= 0.9. fuse's 4
  phantom points (R126, R132, R140, R178) are replayed from the jumps between its consecutive
  scores (same A-before-B choice as score_model); an unexplained jump re-anchors to fuse. Counted
  winner = manual, else fuse's path winner (`ext.score.map_winner`, which differs from
  `winner_team` on R051 / R146). Without corrections it reproduces all 195 score_before and the
  set results 3-6 7-5 4-5 exactly.
- Hooked into `buildModel` and `model.py load_match_dict` (after normalise) and into the UI's
  in-place correction (`ui/results.js commit`), so scoreboard, momentum, pressure and Insights
  update live; revert restores fuse's values. Pressure, Insights final score and comebacks now use
  the per-set format (`goldenForSet`).
- Schema: `format.golden_point_by_set` promoted from `format.ext` (readers accept both); fuse
  re-run (only `format` and `generated_at` changed). Rules in SCHEMA §5 "Recomputed score".
- Tests: `tests/model/score.mjs` (62: rules, fuse reproduction, corrections, Python/JS parity on
  14 cases incl. seeded random flips), `tests/pipeline/test_score.py`.

## 2026-12-17 10:00 fuse: adjudication.json, winner = MAP path

- adjudication.json integrated as the highest-weight source (winners at their stated
  confidence, not-a-point / real-point q_skip, "no missed point" gap priors via
  score_model.Obs.missed_scale). winner_team now = MAP path winner, so score.py's tally of fuse's
  own winners reproduces score_before exactly (0 mismatches; R051/R146 disagreement gone).
- Sets 3-6, 7-5, 4-5; no suspected missing points; non-points R121, R134, R141, R153 (adjudicated)
  plus R126, R138, R176 (inferred); R001 adjudicated real but unplaceable (rotation + sides),
  flagged. games fully accounted for 23/30.
- tests/model/score.mjs (score agent's) has 2 data-snapshot checks that assumed fuse's previous
  output (4 phantom points; R135 label after a manual R134 winner): now fail by design.
- Adversarial review (subagent): fixed the Explorer taking the incoming flight for ~11 % of
  shots (now the flight starting nearest the hit that runs past it; test: none of 1323 real
  shots gets an incoming flight), replay rally flip-back on short gaps (N / P / picker now step
  rallies and the shown rally sticks through its pre/post-roll), shots without a contact
  position unreachable ("No position" zone chip), out bounces in the depth tile, one rule for a
  missing conf in overlay and replay, `phaseOf` on null shots.

## 2026-12-17 06:30 Visual QA by Astra (screen recordings)

- 2 Astra calls (105k input / 3.4k output) on Playwright recordings of the app with the real
  H.264 proxy: Playwright's Chromium-1259 plays H.264, so docs/WEB.md's QA note was corrected.
  Astra saw: the video plays; condensed mode cuts 19:40.0 → 19:50.7 (expected 1180.2 → 1190.8)
  with no leftovers; player labels track; the 3D replay of R029 matches the video (sides,
  server, hitters).
- Fixed: the far pair's name labels overlapped (Viewer and replay). `ui/dom.js stackLabels`
  lifts the covered label; tests in tests/viewer/run.mjs.
- For the ball owners: the overlay ball marker is off the visible ball where the track is physics
  fill (9–10 s post-roll, ~1199.5 s). The replay's inferred ball in R029 ~1199–1214 s hangs
  still while its height changes, and a lob fill goes outside the court volume.
- For astra.py: `ask()` should pass the clip aspect to `verify_delivery` (false
  incomplete_delivery on 16:10 frames). Details: meta/reviews/2026-12-17-astra-visual-qa.md.

## 2026-12-17 06:45 One command per new match (`run.py new` / `all`), calibration page, Pipeline tab

- `pipeline/run.py` rewritten: `new --video` (ffprobe, match_config.json, prompt templates from
  `pipeline/prompts/`, proxies under `work/<m>/proxy/` (yuv420p: the camera writes yuvj420p), a
  silent wav when the video has no audio, calibration stills, same-camera reuse), `calibrate`,
  `all [--no-astra | --yes-astra] [--dry-run]`, `status [--json]`. mtime caching; Astra stages run
  only when missing/incomplete; each runs its free planning first, then asks its own runner
  (`astra_annotate.py todo`, `astra_endings.py todo`, new) for the exact paid calls and confirms
  them (`--yes-astra` or a terminal "y"; no terminal = exit 2 before anything runs). The whole
  run's recipe estimate is printed first (meta/ASTRA.md numbers: ~52 calls / 2.9M in for 90 min).
- `pipeline/calib_setup.py`: reuse = refine an earlier match's guides on the new median background
  and compare with its homography (court7 excerpt: 0.99 px RMS; 4 px shift accepted as nudged,
  8 px+, rotation, mirror refused). Clicked landmarks (`web/calibrate.html`, `PUT
  /data/<m>/calibration_points.json`) -> homography -> projected court lines as guides; 8 noisy
  clicks gave 1.00 px RMS after calibrate.py. Needs 4 points in general position (no 3 collinear).
- `pipeline/rallies_local.py` + model: Astra-free rally windows from players + activity (court7 CV
  over 5 time blocks: AUC 0.94, windows P 0.95 / R 0.92). On the 3-min excerpt (1140-1320 s) its 7
  windows match fuse's 7 Astra rallies one to one. fuse.py: no-Astra mode (rallies from those
  windows, no shots/winners/scores, flag `no_astra`); court7 output byte-identical except
  `provenance.generated_at` (fuse.py and match_config.json are inputs of that time).
- activity.py per match (court region from the calibration unless match_config overrides it;
  court7 keeps its hand values). fuse no longer symlinks a new match's proxy to court7's.
- `GET /api/status` (one python run per match at a time, 3 s cache, cross-site fetches refused) and
  the Pipeline tab (stage states, coverage, Astra usage, calibration, fuse counts).
- Adversarial review (subagent) fixed: zero/stale estimates could skip confirmation (now exact count
  after planning), degenerate 4-point homographies, legacy runner starting needs-Astra stages
  without annotations, reuse crashing on ValueError, status 500 on one bad file, audio-less
  videos. Left: `ball.py find_video` falls back to the first `assets/*.mp4` for a match without
  `video.source.path` (ball owners); adjudication is not part of `all` (per match, by hand); the
  overview runner has never made a real call.

## 2026-12-17 06:50 Polish: test entrypoint, Shots merged into the explorer, slow motion, tabs (Claude subagent)

- `scripts/test.sh` runs every suite (node .mjs, python tests with .venv, `model.py validate` on
  each match with and without overrides): 22 suites, ~2.5 min, non-zero exit on a failure. Suites
  get no stdin (an ffmpeg call in a test swallowed the file list).
- Shot explorer absorbed the Shots tab: Colour by hitter / outcome / height (outcome = landing
  markers with the outcome's shape; direct outs at their first wall contact) and a Breakdown
  (outcome counts, depth, lane, per-hitter depth). `shotdata.js breakdown` is tested equal to the
  `placement` analysis on synthetic and real data (428 rally shots). `?view=shots` -> explorer.
- 0.25× speed and S (slow motion on/off) in the Viewer and the replay; shared `stepSpeed`.
- Ball visibility: one rule for the overlay trail, the minimap and the replay ball
  (`ballpath.js ballWindow`: rally `[start_t, end_t + 1 s]`). The minimap hid the ball at end_t
  while the overlay drew it between rallies.
- astra.py: expected tokens per frame from the clip's real aspect (`clip_aspect`, ffprobe incl.
  SAR); a 16:10 clip had been flagged incomplete_delivery. Test with lavfi clips.
- Tabs regrouped (Viewer | Insights, Stats, Player card | Rally replay, Shot explorer, Serves,
  Heatmaps | Rallies, Momentum, Highlights | Pipeline) with dividers; `ui/tabs.js` moves tabs that
  do not fit into "More ▾" (all 12 fit at 1280 px; below ~1150 px the menu appears). Playwright
  screenshots at 1000/1280/1440/1920 checked; the breakdown cards first overflowed at 1280 (fixed).

## 2026-12-17 Review queue (Claude subagent)

- New Review tab (after Insights): pick a queue (Points I lost / My errors for a player, Unsure
  winners lowest first, All rallies, Flagged by the pipeline: non-points, already over at clip
  start, contradictions), each item loops the last 6 s + 1.5 s (or the whole rally, R) next to
  what the data says. One key per answer, saved at once to overrides.json; the score, Stats,
  Insights, ribbon and Rallies table update through the existing "results" path.
- Schema (additive, SCHEMA.md §5 "Hand-checked results"): `verified`, `not_a_point` (always with
  `winner_team: null`), `error_type` (forced / unforced); `last_hitter` overrides as before.
  `model.py validate` checks the types; parity case in tests/model/cases.json;
  tests/pipeline/test_review_fields.py. `confidence.js`: a verified rally counts as confidence 1
  (not its derived score) and is never tentative.
- `corrections.js` snapshot / restore take a field list (`REVIEW_FIELDS`), `removeFields`;
  `ui/results.js writeRallyFields` / `undoRallyFields` (no toast; the queue has a status line).
- Speed: two `<video>` elements, each on its own MediaClock; the hidden one waits at the start of
  the clip an answer goes to. Key -> moving picture 20-200 ms on the real match (answer work ~20 ms)
  in headless Chromium on a loaded machine.
- Session (queue ids, position, skips, per queue) in localStorage `padel.review.v1.<match>`.
- Badges: green foot under verified rallies on the ribbon, "Verified by you" tooltip; "✓ verified" /
  "not a point" in the Rallies table.
- tests/review/run.mjs (49 checks). Playwright on the real match with overrides stubbed: queues,
  H mode, X, undo (PUT), reload resumes the item, badges. The headless browser was OOM-killed
  twice by the loaded machine (not the page); one early QA run without the route stub wrote a new
  data/court7_2026-12-16/overrides.json, which was deleted (the file did not exist before).


## 2026-12-17 Review 2 fixes: points only, honest Insights, faster tabs (Claude subagent)

- H1: `model.js isPoint(r)`; `analyses/util.js` `rallies()` / `shots()` / `playWindows()` give points
  only (8 non-points on court7), `allRallies()` for the Viewer and the Rallies table (non-points
  dimmed, "not a point"). `endingShot` skips serves: a lone serve fault is a serve fault only.
  `tests/analyses/points.mjs`: every analysis and the Insights carry no trace of a non-point
  (synthetic fixture with an adjudicated non-point, and the real match); one definition of points
  on serve / return across the two Stats tables; a no-Astra copy of court7 gives n/a, not 0.
- H2/H3: Insights rules return candidates with a real comparison (Fisher exact for counts,
  sign-flip / permutation tests over rallies for shares and per-second rates, `insights/stats.js`);
  the engine applies Benjamini–Hochberg at q = 0.1 over all candidates and the page says so.
  A finding for every player becomes one match observation; pair findings go to "With your
  partner". Thresholds in `insights/settings.js`. Court7: 123 tested, 6 kept (net presence x2,
  middle gap P2+P3, transition zone P2+P3, volley winners P2 and P4), 117 rejected, 2 too small,
  plus 1 labelled descriptive observation (lobbers moved up after 13% of lobs). Before: 25
  findings, every rule firing for every player.
- H4/H5/M8: `common/teams.js servingTeam / receivingTeam` everywhere; Stats ▲/▼ only on directed
  rates with n >= 15 and Fisher p < 0.05 against the pooled others; team distance = per player.
- M1: momentum per line-up segment (differential restarts, tiles named by pair); Rallies
  histograms one win strip per line-up. M4/M5: `anyNet` from the samples, formation one shot
  before the end, descriptive. M9: incomplete sets flagged; header shows position / count.
- M3: "Computing …" placeholder and mount on the next frame; analyses faster (slices reuse parent
  samples and partner rows, `common/formation.js pairRows`, per-window caches, memoised per-rally
  line-ups, sequential stopping in permutation tests); `analyses/prewarm.js` computes in idle
  time while paused. Browser (Playwright, load average ~24): first open 2-4 s before and after;
  after 12 s on the Viewer, Insights 5.2 s -> 0.35 s, Stats 2.9 s -> 0.9 s, Player card
  12.5 s -> 0.9 s.
- Architecture: `analyses/common/{formation,clips,teams}.js`; `moments.js` reduced to
  `nextShot` / `typeConfidence`; `partners` reads `formations`. Docs: ANALYSES.md, WEB.md.
- Deferred: L7 (hide rows with < 5 events in Shot explorer / Serves), rule confidences are
  still constants (L5).

## 2026-12-17 Ball tracker v3: candidate verifier, dead ball, honest walls (Claude subagent)

- `pipeline/ball_verify.py`: a 44 k-parameter CNN (32×32 crop + frame differences + 64×64 context,
  8 blob features) scores every cached candidate. Weak labels come from v2 inliers of good flights
  (positives) and other candidates in the same frames (negatives). 185 rallies; the 10 evaluation
  rallies are never used. Held-out rallies: P 0.96 / R 0.98. A by-eye check of 40 decisions: ~75 %
  of the high scores are on the ball (shoes fool it), and 19/20 low scores are right. Weights:
  `pipeline/models/ball_verifier.pt` (180 KB).
- Tracker: verifier-gated seeds, a verifier term in the association cost, a strict final refit,
  static-blob marking, and a restart from the hitter for lost flights. Two constraints: a net
  contact stays below the tape, and a non-terminal flight stays inside the court. Two sanity flags
  (`ray_s`, `energy_gain`). Wall and net contacts get evidence (the cost of the path without the
  contact). Dead ball: nothing after the deciding contact or after rally end + 0.3 s.
- Same protocol, same 10 rallies, by eye. Wrong confident samples: v2 28/120, v3 15/120 (on the
  ball 68 → 82). Contacts at conf ≥ 0.5: v2 62/77 (81 %), v3 58/61 (95 %). Walls: 2 right in both,
  but only 1 wall (right) at conf ≥ 0.5 in v3, against 7 (2 right) in v2. Coverage at conf ≥ 0.5:
  54 % → 47 %. v3 kept. The R029 QA items: the out-of-court lob is fixed, the post-bounce climb is
  flagged, and the vertical fill has 0 inliers (conf 0).
- `find_video` reads match_config.json (config.py) and fails when the video is missing.
- Review-queue fields in the analyses: `rally.error_type` replaces the forced / unforced estimate
  where given (outcomes `errorsChecked`, error-map `errorType`); a hand-set `last_hitter` moves
  the error / winner to that player (`util.js pointEnder`, also chains), with a rally clip when
  their shot is not in the data. Verified rallies have confidence 1 (confidence.js). Player card:
  when no personal finding survives (P1, P3 on court7), a labelled descriptive list of the rates
  furthest from the match average (n >= 15). Tests in tests/analyses/points.mjs.

## 2026-12-17 08:40 Local shot-type classifier: shots.py (Claude subagent)

- `pipeline/shots.py` writes `work/<m>/shots.json`: per-hit features from ball.json, players.json
  and yolo11n-pose (OpenVINO, cached per rally, redone only for hits the ball stage moved). The
  features are contact height and gap, bounce or wall before the hit, early bounce, return,
  outgoing speed/vz/apex, hitter depth, ball side and wrist side, and wrist above the head.
  Log-odds rules with thresholds in `CFG`. New `shots` stage before fuse.
- fuse takes shots.py's type at confidence >= 0.3, else Astra's, with `prov.type`
  (source cv/astra) and `ext.astra_type`.
- 78 hand labels in `data/court7_2026-12-16/labels/shot_types.json` (39 tuning, 16 random
  validation, 23 unclear). On the labels: tuning 33/39 vs Astra 23/39; validation 13/16 vs 5/16;
  all 46/55 vs 28/55 (coarse 50 vs 31).
- Findings:
  - About a third of randomly sampled Astra hits show no hit in the window.
  - Incoming and outgoing contact points agree within 0.5 m on only 21 % of hits.
  - Hitter depth is the strongest single cue.
  - Far-half pose (players 50-90 px tall) hurt the labelled results, so it is not used.
- Adversarial review (subagent) fixes:
  - Early-bounce flights were measured at the floor bounce.
  - Pose cache entries without `_t` counted as fresh.
  - The hitter was re-assigned from a meaningless contact point.
  - Crashes without line-ups or boxes.
  - Hard-coded 1080p/50 fps in the frame reader.
- Left:
  - Non-hits are not detected.
  - The far half has no pose.
  - The validation set is small (16).
- 08:55 Astra adjudication round 2 (Claude subagent, 8 calls, 516k input): 64 rallies (39 with fusion winner confidence < 0.85 + 25 in uncertain set-1 games), whole-rally clips at 2.5 fps -> adjudication.json round2. 19 winners flip (10 at conf >= 0.7), R031 unclear, no non-points. R004/R006 flips (lob vs out) contradict source stills: at 2.5 fps a bounce-then-glass looks like glass-first.

## 2026-12-17 10:30 Hit audit, phantom hits, refined hit times, adjudication round 2 in fuse (Claude subagent)

- Hit audit (`pipeline/hits_audit.py`: sample / sheets / collect / fit / eval; labels
  `data/court7_2026-12-16/labels/hits_audit.json`, 109 hits): contact sheets -0.8..+0.8 s around
  Astra's time (claimed hitter, partner, full frames), labelled blind by independent passes.
  - Uniform 60: 6 phantoms (10 %, 95 % 5-20 %), hitter right 53/54. The "a third are phantoms"
    alarm came from a short window around the ball time on a biased sample: of its 23 "no hit
    visible", 12 are phantoms, 7 real hits 0.3-0.55 s off, 2 by the partner.
  - Timing (71 real hits): Astra median 0.20 s (24/71 within 0.1 s); ball refined 0.07 s (42/71).
  - Phantoms: 21/32 dead ball (post-point, pre-serve), none a near-duplicate. Astra confidence
    separates best (AUC 0.86); ball.json flight features barely (gap, turn, contact distance,
    speed, support: AUC 0.55-0.7).
- fuse: `shot.prov.phantom_score` (logistic, LOO AUC 0.82, calibrated to the 10 % rate) on every
  non-serve hit; drops hits >= 1.3 s after the endings pass's last hit (endings >= 0.6) into
  `rally.ext.dropped_hits`: 17 dropped, 1323 -> 1306 hits; on the labels precision 0.81, recall
  0.41 (with the existing trim). The score alone drops nothing (no threshold beats 50 % precision).
  `event.t` = ball-refined time where the flight quality >= 0.3 (1212/1306), `prov.time.astra_t`.
- fuse: adjudication round 2 as source `adj_r2`, EM-calibrated per bin (hi 0.94, mid 0.61, lo
  0.52); lob/glass answers < 0.75 shrunk halfway to 0.5. 7 of 19 flips accepted; R004, R006
  rejected. Set 1 is 4-4 unfinished on the Viterbi path. Score tests re-pinned (R008 now A).
- shots: pose cache complete (109/109); re-run: 43/55 (validation 11/16) vs 46/55 with a third of
  the cache: the wrist side hurts the forehand/backhand call. Pose cache is now a declared input.
- Left: a detection-level hit test in ball.py (one ballistic path across the claimed hit?) to catch
  in-play phantoms; ball v3 re-track still running at the time of the last fuse run.

## 2026-12-17 09:20 Analyses in a Web Worker (Claude subagent)

- `analyses/client.js` + `worker.js` / `worker-core.js` + `jobs.js`: a module worker parses and
  prepares the match (the page fetches the three files and transfers the bytes) and computes
  every analysis key and the Insights report. The page assembles the model from six part
  messages (`model.js prepareModel` / `finishModel`, equal to `loadMatch`). Views declare
  `needs`. The shell waits for `analyses.ready(needs)`, which asks the worker for those keys
  only and seeds `run()` / `report()`. Corrections send the rally state; the worker re-tallies
  the score and recomputes, with generations so stale answers are dropped. Fallback: page-side
  load and computation (no module workers, a dead worker, `?worker=0`).
- Viewer start-up: no forced layouts (Overlay, ribbon game labels and tabs are sized by their
  ResizeObservers); the ribbon's shot ticks are background images, one element per rally
  instead of 1,323 nodes; `app.js` yields between stages and opens the match before importing
  the views. `worker.js` imports its load path one level deep: worker start-up went from 0.3-0.9 s
  to 0.13 s after the page starts it.
- Measured with Playwright (headless Chromium, real match, no video, before = HEAD copy,
  after = this change, interleaved, 4 runs each, load average 2-6 on 8 cores):
  - Cold `?view=insights`, longest main-thread task: before 341-621 ms (1-2 above 200 ms per
    run, 0.55-1.08 s of long tasks in total); after 93-118 ms (none above 200 ms). Insights on
    screen: median 1.05 s before, 0.89 s after.
  - Viewer, then Insights clicked as soon as the tabs show: longest task after the click
    723-987 ms before, 131-183 ms after. Insights shown 0.94-1.29 s after the click before,
    0.77-0.97 s after.
  - Click 2.5 s after load: before, prewarm tasks during load reach 178-524 ms; after, 95-119 ms.
  - Left: the page's first style + layout + paint is 100-290 ms depending on machine load
    (above 200 ms at load average 6). At load average ~25-30 everything stretches: before had
    1.8-3.0 s tasks; after, 290-460 ms first paints.
- `tests/analyses/worker.mjs` drives worker-core directly (messages structured-cloned). It
  checks that the model, all 40 keys, the results after a correction and after `verified`
  verdicts equal the main-thread path. A tampered result makes it fail.
- Adversarial review (subagent) fixes:
  - A `verified`-only "no recompute" shortcut was wrong: `confidence.js` reads `verified`.
  - Serves `needs` missed the whole-match key when partners rotate.
  - `ready()` could hang on an unknown analysis id, or when the worker failed to apply a
    correction.
- `tests/model/score.mjs` and `tests/pipeline/test_score.py` fail on the current
  `data/court7_2026-12-16/match.json`, and they also fail without this change. That file is
  being rewritten by the pipeline agents; with the 08:47 copy of the match, both versions pass.

## 2026-12-17 set 1 completeness, shots side-call variants, score tests as invariants

- **Set 1 was "4-4, unfinished".** The game count is sound: 9 server changes; every set-1 game's
  observed server (deeper teammate at the serve, Astra agrees) follows P2 P3 P1 P4, and set 2
  opens with P3 (that rotation continued after 9 games). No missed or merged boundary. A finished
  9-game set is 6-3 or 3-6; the evidence alone preferred unfinished by ~5 nats, over the 0.02
  prior.
- New match_config flag `set_breaks_complete: true` (court7 sets it): a set that closes at a set
  break must be complete (P(unfinished) 1e-6), and its closing dead time (last rally ->
  changeover) becomes an informative gap (`score_model.SetModel(close_informative=...)`).
  Without the informative gap the forced finish was 3-6, via an unseen golden point in the 11 s
  before the changeover. With it the result is **6-3** (P(won) 0.79 / 0.20), with an unseen point
  before R051.
- Stills confirm the unseen point: P2 serves from the ad side at ~1791 s (no Astra rally between
  R050 and R051). R051 is served from the deuce side, so it is the 40-40 golden point, and endings
  sees the near pair celebrate. The weak game is game 8 (R040, R045 given to A at 0.31 / 0.40).
  Sets: 6-3, 7-5, 4-5 (set 3 unfinished).
- **Shots side calls:** pose is not what cost the 3 labels. On the current inputs: ball + wrist
  side 43/55 (24/33 fh/bh), wrist gated at keypoint conf 0.5/0.7 43, ball offset only 41, no pose
  40, wrist replaces the ball 39; `pose_lat_soft` 0.2-1.6 gives 42-43. Leave-one-out over the
  variant choice picks the current rule in 54-55/55 folds (LOO 42-43/55). Kept; documented in
  PIPELINE.md.
- `tests/model/score.mjs` and `tests/pipeline/test_score.py` no longer pin real-match values.
  - Exact values are checked only on synthetic fixtures: the synthetic match (advantage) and a
    golden-point fixture re-tallied from it.
  - The real match gets invariants with rallies picked from the data. No overrides: fuse is
    reproduced. Flipping any of the 187 points leaves earlier scores, later points and later sets
    alone, and keeps games and servers when the game is not reconciled. buildModel agrees with
    the tally and the corrected game is recomputed. Non-points leave the score unchanged, and
    deleting them changes nothing.
  - Both suites pass on the HEAD and the new match.json.
- Full v3 run and export (`work/<m>/ball.json`, still padel-ball/2):
  - 195/195 rallies, 0 errors; rally quality median 0.71.
  - Positions with conf ≥ 0.5 drop from 69 % to 57 % of samples (the price of precision).
  - Walls at conf ≥ 0.5 drop from 127 to 49.
  - Verifier scoring took 2.6 h wall at load ~27. Six windows hung in forked torch workers;
    scoring now uses spawn. Tracking took ~85 min.
- Hit-support test for phantom hits (coordinator request): per hit between two flights, ONE
  continuous flight against the two fitted flights on the detections within 0.8 s. Fields:
  `hit_support`, `no_contact_score`. On hits_audit.json (103 decided labels):
  - 43 hits are testable; evidence < 10 catches 3 of them, 3 phantoms and 1 real (2 of the 3
    tested in-play phantoms);
  - AUC 0.75 on the tested hits;
  - as a fifth feature in fuse's phantom model it moves the LOO AUC from 0.827 to 0.829, so there
    is no fuse hook.
  Fuse was re-run on the v3 ball.json; scripts/test.sh passes (24 suites).
- 09:28 User correction: warm-up → set 1 → ends swap → set 2 → match end (same team won both) → unscored practice with swapped partners. 'Set 3' is practice. Match-phases work started (schema phases, practice not points, Include-practice toggle).
- Match phases done (pipeline + model + tally; web toggle and phase bands left as TODOs in TASKS.md):
  - match_config `phases` (warm-up 0-537.5, match 537.5-3872.2 = start of the second changeover,
    complete, best-of-3, result A 2-0 from the user; practice to the end). match.json padel-match/3
    with `phases` (fuse adds each match phase's sets and result) and `rally.phase`.
  - Score model: `SetModel(end_weights)` conditions a set on its winner (exact: Z(A)+Z(B)=Z,
    tested); fuse combines only the set-winner sequences of a finished match
    (`match_outcomes`) and filters them by the given result. Practice rallies are out of the
    model, the EM calibration and the format choice.
  - Result: 125 match rallies, 70 practice rallies. Sets **6-3, 7-5**, team A (P1+P2). Each set
    alone: set 1 A 0.64, set 2 A 0.999 (consistent with the user; before, with practice in the
    calibration, set 1 came out 3-6). Format: golden point both sets.
  - Insights on match points only: recovery (P1 95 %, P2 46 %, P4 57 %), net presence (A 17 % vs
    B 37 %), reaction delay (P4 0.53 s); observation: lob follow 13 %. Stamina rules now compare
    set 1 with set 2 (rallies() = points): nothing significant. Coordination shows 2 pairings.
  - Tests: score-model end weights, match outcomes, configured result reproduced (real-data
    invariant), practice rallies never tallied (JS + parity cases), upgrade /1,/2 -> /3.

## 2026-12-17 web agent: uncertainty, reaction, replay inset, serves gallery
- **Stats uncertainty** (1deb4b5): every rate cell in the comparison table and the Player card has N, a
  90% Wilson interval drawn as a thin 0–100 % bar under the value, and the low-confidence share of the
  data behind it (basis per row: shots / serves / points / bounces / tracks); N < 10 greyed; time
  shares get no interval (seconds are not independent events). Real match: 112 interval bars, 5 cells
  greyed (2nd serves in, mostly); shot low-confidence ~4 %, points ~1 % after the phase change.
- **Reaction** (1deb4b5): `analyses/reaction.js`. Real match (before the practice split): time to get
  moving 0.53–0.66 s median (n 182–247 per player), 9–19 % already moving at the hit, first step towards
  the ball 72–82 %, in position when the opponents hit back P1 95 %, P2 43–46 %, P3 71 %, P4 58 %. The 5 Hz
  limit: speed per 0.2 s step, onset interpolated between step midpoints (±0.1 s), includes acceleration
  to 1.2 m/s. Insights (BH q 0.1): recovery P1 strength / P2 weakness and reaction-delay P4 strength
  pass. Recovery is confounded with style (no-man's land counts as out of position); the detail says so.
- **Rally replay video inset** (efa121d): muted second `<video>`, follows the Player (`syncStep`:
  seek > 0.35 s, rate nudge 0.06–0.35 s). Playwright on the proxy: inset 548.25 vs Player 548.30 after
  2 s of play; drag and × work.
- **Serves** (5b63b5d): 1st / 2nd filter, Play all (21 second serves on the real match), serve gallery:
  48 frames grabbed at the contacts in ~10 s headless, cropped around the server; first version missed
  that the proxy loads after the views mount (gallery now redraws on the Player's `source` event).
- Not done: **Progress view** (multi-match). Stopped for the day; design in meta/TASKS.md.
- scripts/test.sh: 26 suites green.
- 09:46 Wrap-up: phases + known result landed (A won 2-0: 6-3, 7-5); feature batch 3 (4/5); review pipeline-3 open. Session report + transcript in meta/sessions/.

## 2026-12-17 v4 ball overlay

See [session handoff](sessions/2026-12-17-ball-tracking.md). Full export, independent scoring and Astra playback review pending confirmation.

## 2026-12-17 Blind benchmark of the v4 ball overlay (orchestrated, Claude subagents)

See [session report](sessions/2026-12-17-ball-overlay-blind-benchmark.md).
- Goal: marker right ~99% of the time on visible-ball live-play frames (≤24 source px; a missing
  marker is a miss), or show diminishing returns.
- Old benchmarks were biased: `ball_validation.json` labelled only the detector's top proposal
  (244/758 frames), and its "13 px above" errors were label off-centring (no systematic offset).
- New blind random set `labels/ball_random.json` (149 unused rallies, split by rally, seed
  20261217): TUNE 350, TEST 550. Tracker-independent proposal sheets, blind AI labellers, zoom pass
  over "none", human audit of TUNE (46 frames), two AI adjudicators on contested TEST frames.
- TUNE: 245/255 (96.1%) at 7c984ff -> 248/255 (97.3%) at 4d242ac; false markers 2/41 -> 1/41.
  Rejected: static-blob mask, per-frame off-court floor rules (net-negative on lobs).
- TEST (frozen 4d242ac, scored once): 397/406 = 97.8% [95.8, 98.8]; false markers 6/60 = 10%;
  84/550 ambiguous. 6 of the 15 errors are jumps to off-court objects.
- Verdict: diminishing returns. 99% needs ≤4 misses of 406, from at least two separate error
  classes; the whole TUNE round bought 3 errors of 255.
- The user questioned the per-frame bar: ball PATHS matter more. Next step is the user's choice:
  on-video path continuity or the 3D flights behind the stats.
- Step E, one Astra playback audit of 5 viewer clips: it confirmed the three off-court jumps, found a fourth off-court run in R104, and suggested the overlay may lag the picture 1–3 frames on fast shots (unverified, headless). pipeline/astra.py needs the stale `local-video` codex flag removed.

## 2026-12-17 Behaviour-preserving tidy-up (orchestrated, Claude subagents; branch tidy/sturdy-base)

Plan, audits and status: [meta/reviews/2026-12-17-tidy/](reviews/2026-12-17-tidy/).
- Safety nets first: `scripts/golden.sh` (recomputable pipeline outputs, every analysis, ball bench:
  byte-identical to the baseline at 8ba2148), `scripts/ui-snapshots.mjs` (DOM text, console,
  screenshots), `tests/pipeline/test_astra_cache.py --check` (Astra keys and calls, zero credits).
- Code moved without output changes: fuse.py → pipeline/fusion/; model.py → facade over schema.py,
  geometry.py, overrides.py, validation.py; players.py → pipeline/player_tracking/; ball.py →
  ball_* modules + court.py + ball_params.py; ball research tools → tools/ball/; shared astra_job.py,
  astra_clips.py, jsonio.py (atomic writes), media.py, player_tracks.py, end_types.py; web
  views/common.js → views/kit/, viewer/rallycard, banner, speed, ui/viewhost, keys, rallyfilter,
  balltrail.js, analyses/common/{stats,serve,num}.js, analyses/partnerships.js.
- Docs (F8): AGENTS.md restructured (Layout, Regression gates; the "snap hit times to audio onsets"
  contradiction removed), PLAN.md architecture as built, TASKS.md reduced to open work, README
  figures refreshed with sources.
- Behaviour changes found but not made: TASKS.md "Tidy-up follow-ups (user decisions)".

## 2026-12-18 01:30 Tidy-up round 2: the follow-ups (session report: meta/sessions/2026-12-17-tidy-up.md)
- Five worktree agents (meta/reviews/2026-12-17-tidy/round2/): ball (net tape height = schema parabola
  0.88/0.92 everywhere, seeded per-flight RNG, sync-skip warnings, source fps from the match), fusion
  and run.py (stage code inputs from imports, input scan test, no-Astra ball events by time, endings
  by id, line-up before the first from_s), Astra (frozen KEY_FLAGS, stale local-video flag dropped,
  every key unchanged; A-2/A-4/A-5/A-11), web (one rally formatter, rename through the serialised
  overrides writer, visible save errors, no synthetic 404s, caches invalidated on correction and
  rename), lint (ruff, lint suite in test.sh). Plus package.json, prototype zip out of the tree,
  astra_merge stage no longer rewrites overview.json.
- court7 rerun (no Astra; ball track 195 rallies in 20 min): result unchanged; winners R040 A→B,
  R044 B→A (score model, ball evidence dropped out; logged), R056 end reason unknown→net; agreement
  with adjudication round 2: 31→33 of 63.
- Gates before re-recording: 51/51 suites, golden 393/393 identical (frozen inputs), UI differences
  only from the intended items and the new court7 data. Golden, UI and Astra baselines re-recorded.

## 2026-12-18 Tidy little and often (proposal: meta/reviews/2026-12-17-tidy/little-and-often-proposal.md)
Scott approved the proposal written after the tidy-up; set up so a tidy-up day is not needed again.
- `scripts/gate.sh` (`npm run gate`): clean tree, test.sh, golden, UI, Astra cache in one command, summary table.
- `tests/structure/` (6 ratchet suites in test.sh, exceptions in `allowlist.json`, which may only shrink): file size
  budgets (py 800, js 500), layering, one owner per artefact, every import tracked by git, court constants with one
  owner, complexity (C901 > 15 capped per function). Each check was shown to fail on a planted violation
  (round2/G6-status.md). The allowlist's debt is in TASKS "Structure ratchets".
- AGENTS.md "Tidy little and often": refactor first, a definition of done every agent brief carries, shape review of
  every merge, baselines kept current, a tidy slice per session on `git diff tidy-checkpoint..HEAD` with
  `meta/TIDY_CHECKLIST.md`. Tag `tidy-checkpoint` set at 9ebc7a8 (end of the tidy-up).
- Hook (`.claude/settings.json`, now tracked; `scripts/hooks/tidy-status.sh`): SessionStart prints the commits since
  the tag and any open MUST-READ note; Stop shows a reminder when a note is open or more than 10 commits are past the tag.
- Gates on main after the merge: test.sh 57/57, golden 393 identical, UI 160 identical, Astra snapshot identical.

## 2026-12-19 Docker on homeserver (Claude subagent; branch docker)
- `Dockerfile` (ubuntu:24.04 like the host: ffmpeg 6.1.1, Python 3.12.3; Node 24.14.1; requirements + ruff in
  `/opt/venv`; codex-cli 0.178.0; en_GB.UTF-8, Europe/London; uid 1000) and `compose.yaml` (`web`: restart
  unless-stopped; `pipeline`: `run --rm`, cpu_shares 64). `~/docker/padel-video/compose.yaml` includes it for
  `~/scripts/docker`. Behaviour-preserving: host network (loopback-only writes), repo mounted at its host path,
  host `.venv` hidden by a tmpfs so the existing `python3` fallbacks pick `/opt/venv` (no code change).
- Checks in the container: test.sh 57/57 (same results as the host), Astra snapshot identical (74 answers, 34
  commands), web on :3001 = the systemd server byte for byte (`/`, `/api/matches`, `/api/status` apart from its
  timestamp, 720p Range), PUT overrides from 127.0.0.1 200 (file byte-identical), from the tailnet IP 403.
- `scripts/bench_machine.py` (machine benchmark) container vs host back to back: proxy 42.5 / 40.8 s, players
  55.0 / 54.8 s, ball 83.5+139.1 / 85.0+138.7 s; both estimate 2.3 h for a full match (host earlier today: 2.5 h).
- codex sees the login (`codex login status`), but its bubblewrap sandbox fails on this host and in the container
  (TASKS "Infrastructure"). Playwright stays on the host (UI baselines are host-Chromium screenshots).
- `scripts/gate.sh` on the host: clean, test, golden (393 identical; also identical in the container), astra PASS;
  ui FAIL on pixels only (70 screenshots, all in the header title, DOM text identical): the baselines are from
  the WSL machine (2026-12-18 00:42), so homeserver's fonts differ. No web code changed; not re-recorded.
- Cutover: systemd `padel-video.service` stopped and disabled (unit kept), `padel-video-web-1` serves :3000;
  the checks above repeated on :3000 and after `docker restart`. Rollback: ENVIRONMENT "Docker".
- UI baselines re-recorded on homeserver (Scott's OK): the WSL ones failed only on fonts (70 PNGs, header title and italic text; DOM text and console identical). Old set in `work/golden/ui-wsl-backup-2026-12-19/`; the new `api-status.json` has homeserver's file times (court7 Pipeline tab: 8 stages not done, `pipeline/schema.py` newer). `gate.sh`: all gates pass.

## 2026-12-19 Review gate: no unreviewed code into main (Claude subagent; branch review-gate)
- AGENTS.md "Branches and review": work on branches; a different agent reviews the diff cold (TIDY_CHECKLIST §0
  open-ended pass, then the checklist) and commits `meta/reviews/<date>-<branch>.md`; main only advances by
  `git merge --no-ff` with a `Reviewed:` trailer.
- Versioned git hooks `scripts/git-hooks/` (`core.hooksPath`, not yet activated): pre-commit refuses direct commits
  on main; pre-push to main checks every new first-parent commit is a merge whose review approves the merged head
  (later commits may only touch the named review file), then runs `scripts/gate.sh` on the checked-out, clean pushed commit.
  `tests/hooks/test_git_hooks.py` covers the accept/refuse cases in a throwaway repo with a stub gate.
- Review (meta/reviews/2026-12-19-review-gate.md, changes needed) fixed: pre-push also requires the merge's tree to
  be the plain `git merge-tree` of its parents (no content added in the merge commit; conflicts are resolved on the
  branch), allows only the named review file to change after `Head:`, trims the trailer without xargs; the
  first-push-to-an-empty-remote case is documented (--no-verify, Scott); 9 more test cases.

## 2026-12-19 Tidy fixes after the Docker and review-gate reviews (Claude subagent; branch tidy-fixes)
- One owner each: the proxy encode args are `media.PROXY_ARGS` (run.py make_proxies and bench_machine.py);
  `ball_verify.score_window(match, cpath, root=None)` scores one window into any ball-cache root (bench_machine no
  longer monkeypatches `score_path`). bench_machine.py takes the default match from `match_cli`, refuses a match
  without player/ball caches (it said 0 h) or without a rally after the slice start.
- `$PYTHON` is the one override of the Python everything uses (`scripts/lib/python.sh` for test/gate/golden.sh,
  run.py PY, golden.py, `npm run lint`, test_complexity's ruff); compose sets `/opt/venv/bin/python`, so the tmpfs
  over `.venv` is gone. test.sh now also falls back to the main checkout's `.venv` (as gate.sh did).
- compose: `~/.codex` and `~/.config/Ultralytics` only in `pipeline`; mounts and `HOME` all from `${HOME}`.
- pre-push: refuses on git < 2.38 with a clear message (no `merge-tree --write-tree`); finds node through
  `~/.local/share/mise/shims` (the first real push failed with `node: command not found`: `mise` is a shell
  function, not on the hook's PATH). Hook tests: the unreviewed merge is now the older of two, octopus and
  conflicting-parents refusals, node from the shims and its refusal.
- Docs: Docker binds 0.0.0.0 (LAN/tailnet read-only), data/<m>/ is local only, ENVIRONMENT leads with homeserver.
- bench_machine.py's proxy step now uses the real proxy args, incl. `-movflags +faststart`: its timings are not
  comparable with the earlier 42.5 / 40.8 s (Docker entry above).

## 2026-12-19 Astra smoke test from the Docker pipeline container (Claude subagent; branch astra-smoke)
- 1 call via `pipeline/astra.py` (20 s of the 360p10 proxy, fps 1, res 240, scratch match `astra-smoke`): failed before
  any model request, 0 tokens. homeserver's codex login (2026-05-28) has a dead refresh token. codex-cli 0.178.0,
  gpt-6.3-astra in the catalog, flags load. The bubblewrap sandbox failure did not show at start-up (it wraps shell
  commands only). Needs `codex login` by Scott, then one re-run (TASKS "Infrastructure"; ENVIRONMENT "Docker").

## 2026-12-19 Content-based staleness in run.py (Claude subagent; branch content-staleness)
- Refactor first (behaviour-preserving): run.py (837 lines, allowlisted over budget) is now the CLI (~110 lines) over
  the `pipeline/orchestrator/` package, one module per responsibility (stage_table, code_deps, staleness, astra_cost,
  execute, new_match, report, local_stages, common). Its size allowlist entry is gone. `status --json`, `--status`
  and the `all --no-astra --dry-run` plan on court7 matched a5c9b86 (paths normalised).
- Staleness by content: a stage that completes records its input and output fingerprints (size + SHA-256; a file
  whose size and mtime are unchanged keeps its recorded hash unread) in `work/<m>/stage_state.json`; stale = the
  inputs' content differs from the record. Without a record (every existing match until accepted), or when the
  outputs changed since the record, the old mtime rule decides and the reason says so. `/api/status` gains `rule`
  and `changed` per stage. `run.py accept --match <m> --stage S` records the current fingerprints of the named stages,
  only with evidence per stage (docs/PIPELINE.md "Fingerprints" lists what a golden pass vouches for).
- Review fixes (meta/reviews/2026-12-19-content-staleness.md): `accept` needs `--stage`; inputs fingerprinted before
  the run (shots' pose cache, its `self_inputs`, after); a per-match flock around `all`/`--stage`/`accept`; `all`
  refreshes the file times of same-bytes files in fresh records (no re-hash on every /api/status); a corrupt file or
  malformed record is "no fingerprint" (mtime rule, reason given); stale when inputs and outputs both changed.
- Why: on court7 `status` showed 8 stages "not done" (`pipeline/schema.py is newer`) with current outputs, and
  `all --no-astra` would have re-run the multi-hour ball stage for identical output. To do after the merge: golden
  check, then `run.py accept --match court7_2026-12-16 --stage ...` for the stages it vouches for.

## 2026-12-22 Pipeline worker for the "Add match" wizard (Claude subagent; branch am-worker)
- `pipeline/worker.py` + `pipeline/jobs/` (contract, requests, state, outcome, eta, notify, astra_login, runner):
  a file-based queue (request files in `work/_queue/requests/`, status in `work/<m>/job.json`, one writer each,
  `tests/structure/test_worker_files.py`) that runs one match phase at a time as `run.py` subprocesses: `new` ->
  `all --no-astra` -> gate (players, facts confirmed; Astra approved) -> `all --use-approval`. States queued,
  running, needs_you, waiting_credits (5 h), done, failed, cancelled; resumes after restarts. docs/WORKER.md.
- Astra approval for unattended runs: `run.py all --use-approval` spends only within `work/<m>/astra_approval.json`
  (approved minus paid since), else exit 5 before any call; interactive and `--yes-astra` unchanged. Login check
  before Astra: in the container today `codex plugin list` reports the 401 (dead refresh token, TASKS
  "Infrastructure"), so the worker would say needs you "Astra login expired".
- Progress: `pipeline/progress.py` files (proxy seconds, players chunks, ball rallies), `run.py` records the current
  stage (`work/<m>/progress/_run.json`), ETA from learnt per-stage rates. Proxies now in ONE ffmpeg decode: on a
  20 s court3 clip the three outputs are byte-identical to the three separate encodes, 7.3 s vs 10.8 s.
- Pushover pushes (ntfy.yml's user key, mounted read-only) on needs_you / waiting_credits / done / failed, one per
  change; one real test push sent and received ("sent").
- Court 3 fixes: crop_y0 rounded to even (+ cache check); ids `courtN_YYYY-MM-DD_HHMM` (registered videos keep
  theirs); ball masks and holdout per match only (court7's moved into its config, court3's 3 logos added); fuse
  without an overview credits the players.json line-ups for the fallback sides.
- Smoke: the real worker on a 20 s synthetic video (temp match): new (proxies, stills) -> local -> needs you
  "calibration", as designed. compose service `worker` (profile `worker`), `docker compose config` OK; not started.
- gate.sh from the worktree: test PASS, astra PASS (snapshot identical), golden: court7 with Astra identical; the
  10 differences are all the intended fuse change in the no-Astra variant (9 rallies' `prov.sides` astra ->
  fused, note "overview" -> "players.json line-ups", one fuse_report line): baselines NOT re-recorded (needs
  Scott's OK). ui: synthetic ran, court7 timed out loading in the worktree (known); no web code changed. clean:
  only the temporary .venv/work/assets symlinks.

## 2026-12-22 Add-match wizard: AI calibration first pass + confirm page (Claude subagent; branch am-calib-ai)

- Scott: for a new court "an AI does the first pass, then the human confirms or refines", with special handling
  of the two near corners that are out of frame. `pipeline/calib_ai.py propose`: background with pixel rulers +
  zoomed crops where the landmarks were on another calibration -> one `claude -p` call
  (`pipeline/claude_cli.py`: stream-json images in, JSON schema out, no tools, `--safe-mode`) -> answer checks
  (`calib_ai_answer.py`: vocabulary without the near corners, in-frame, RANSAC outliers) -> guides +
  `calibrate.fit_camera` on the background -> points snapped to the refined line crossings -> score (fit RMS,
  snap distances, inliers, drift) -> `calibration_points.json` with `status: proposed` + `ai` record.
  `calib_setup.py guides` refuses a proposal until a person confirms it on calibrate.html (now: drag points,
  margin with the projected near corners, proposal score card, Confirm saves `status: confirmed`; the server
  validates the status and keeps the `ai` record). `guides_from_points` split into `point_homography` +
  `guide_geometry` (complexity entry removed from the allowlist).
- Measured (temp copies, crops placed from the other court; reference = the accepted calibration's keypoints):
  court3 answer 9.5 px RMS (worst far left corner 24 px), snapped 1.2 px RMS (max 2.5), calibrate.py 1.39 px
  reprojection RMS, keypoints 1.1 px from court3's own; court7 answer 3.5 px RMS (max 5.4), snapped 0.6 px
  (max 2.0), calibrate.py 1.09 px, keypoints 0.4 px from court7's. Each call ~20-27 s, ~11k input tokens
  (opus). court3 with its own positions as the crop prior: answer 3.9 px RMS, snapped 0.6 px.
- Docker: the image installs `@anthropic-ai/claude-code@2.1.353` (npm), the `pipeline` service mounts `~/.claude`
  read-only at /seed/claude and `claude_cli.py` seeds the credential into `CLAUDE_CONFIG_DIR` per call (the
  scottcast pattern). Checked with a throwaway image only; the live stack was not rebuilt.

## 2026-12-22 Add-match wizard: web side (Claude subagent; branch am-web)

- Scott: a separate Add match wizard; everything a match needs happens in the web app, from any device on the
  LAN or tailnet; Astra spend asked every time, one tap. Built: chunked resumable upload (`src/api/uploads.js`,
  `assets/uploads/<id>/`, `.part` size = what the server holds, same name + size resumes, then a `new`
  request), the worker API (`src/api/jobs.js`: status, requests, facts -> match_config `phases` + `confirm
  facts`, player check frames via ffmpeg), `/api/matches` with matches being added, the wizard page
  (`web/wizard.html`, `web/js/wizard/`), the Pipeline tab's Worker section, the header switcher + "+ Add match".
- Write policy changed deliberately in one place (`src/lib/policy.js`, docs/WEB.md "Who may write"): writes from
  private clients (LAN, tailnet 100.64/10) under a Host a rebinding page cannot have, same-origin, the route's
  content type. Until now: loopback only (the calibration page's Confirm was refused over the tailnet).
- server.js 414 -> ~310 lines (helpers to `src/lib/`). The approval estimate now carries `usd_api_equivalent`
  (`astra_cost.usd`, also used by the run estimate). Tests: `tests/server/wizard-api.mjs` (93 checks, temp queue
  and upload dir; the Python `jobs/requests.validate` accepts the web's request files), `tests/views/wizard.mjs`
  (45). `scripts/test.sh` all 68 suites pass. UI snapshots (worktree, baseline of 2026-12-19): 70 text + pixel
  differences, all expected: "+ Add match" in every header, the court7 Pipeline tab's Worker section, and a
  Court 3 switcher option (data newer than the baseline); logs identical. Baselines NOT re-recorded (needs Scott).

## 2026-12-22 Add-match wizard: integration, AI calibration in the worker, end-to-end run (Claude subagent; branch am-integrate)

- Worker: after `new`, a match without reusable guides goes to phase `calib` (`calib_ai.py propose`, one Claude
  call), then needs you `calibration` with the proposal's score (`{ok, why, rms_px, points}`) or the AI's error.
  The confirmation is one mechanism, the points file's `status` (`pipeline/calib_status.py`, read by the worker's
  wake-up, the calibrate stage and calib_ai; no `confirm` item). The calibrate stage exits 2 (not 1) on an
  unconfirmed proposal, so the job waits instead of failing. Wizard card: running / score / AI error / "sent"
  between Confirm and the worker noticing. docs/WORKER.md "Calibration".
- End to end (host worker with the main .venv, worktree server on :3002, `PADEL_NOTIFY=0`, Playwright through
  the wizard; 3-min stream-copied excerpt of court3 from 20:00): upload 94 MB in 0.4 s, worker took it in 3 s;
  `new` 53-59 s; reuse against court3 FAILED on the first run (left side wall inlier 0.44 < 0.5 at 1.36 px RMS)
  so the AI path ran: calib_ai 29 s (answer 18 s, 10.9k tokens), score ok (fit 1.08 px, drift 0.38 px); Confirm
  on calibrate.html picked up within 2 s; calibrate 21 s, activity 10 s, players 2 min (4 chunks), facts +
  players confirmed in the wizard, stopped at the Astra approval (4 calls, 213k tokens; not approved, no Astra
  call). Fix: side-wall edges need inliers >= 0.35 (others still 0.5); on the excerpt's background: same camera
  accepted (1.36 px), mirrored / shifted 12 px: lines not found, shifted 8 px: refused (8.3 px RMS). Second
  upload: reuse accepted, no human calibration step, `new` -> players -> gate in 3 min 5 s.
- Small fixes found on the way: the wizard printed "null" in the analysis card (`replaceChildren` with a null
  child), "about under a minute left", calibrate.html's confirm message now points back to the wizard.

## 2026-12-22 Add-match review fixes, web side (Claude subagent; branch am-fix-web)

- Review findings 6, 7, 9, 14-17, 21-24 (`~/claude-workspace/add-match-findings.json`); the pipeline side is
  branch am-fix-pipe.
- `approve` is accepted only while the job needs you `astra_approval`, passes no amount (the worker takes the
  need's estimate) and a stale page's amount is refused (409). `confirm` while the job needs you only for items
  among its needs; otherwise it is a pre-confirmation. Facts saved while the job waits for something else are
  written, the confirm waits (`deferred`). Wizard: "Each run asks again: this approval covers this run only, ..."
  (the worker drops the approval at done / cancelled, branch am-fix-pipe). Calibration card: a fit that failed
  the worker's quality gate shows CALIBRATION_QUALITY_TEXT (mirrored from contract.py, tested) + the reason, the
  calibration page link and "Go on as it is" (`run`).
- Write policy: the `Tailscale-Funnel-Request` header refuses a write; a proxied request (X-Forwarded-For,
  Forwarded, X-Real-IP) is refused unless `WRITE_TRUST_PROXY=1` (then the last X-Forwarded-For entry must be
  private); `*.ts.net` is no longer a default write Host. docs/WEB.md says how to add a Caddy route safely.
- Uploads: free disk checked against the new upload plus what the unfinished ones still need, and per chunk
  (507, which the client no longer retries); unfinished uploads idle 7 days are deleted at start and on create;
  a refused upload can be sent again (a fresh `new`; "Send it to the worker again" in the wizard).
- Wizard polling is one loop (`wizard/poll.js`); facts and players name the teams from the line-up at the match
  start (`lineup` in `GET /api/jobs/<m>` and the player check; team A = P1's pair, as lineup_rules); "Another
  frame" uses the server's `of`; the Pipeline card says "AI proposal, not confirmed" (`points_status`).

## 2026-12-22 Add-match review fixes, pipeline side (Claude subagent; branch am-fix-pipe)

- From the add-match review (findings 1-8, 10-13, 18-20). `new` resumes after a restart (`run.py new --resume`
  keeps the match_config of the same video, refuses another video's); a `new` never takes another video's id
  (an id from the file name gets `_2`, an asked-for one is refused) nor replaces an unfinished job. `astra_login`
  only when an Astra-kind stage failed AND a fresh login check fails (a bare "401" in a local stage's log was an
  endless login loop). The approval budget counts every paid attempt (`astra_cost.paid_usage`: attempts.json,
  failed ones included; reports keep `astra_usage`); `test_astra_cache.py --check`: snapshot identical. No up-front
  approval check when 0 calls are due. `approve` only while the job waits on one, capped at its estimate; a
  request requeues a needs-you job only when it clears one of its needs; the approval is dropped at done /
  cancelled (every run asks again). Requests validated like the web's (types, MATCH_ID); a handler error
  finishes the request instead of failing the running job or crash-looping. Seeded claude credential copied
  only when newer (expiresAt). Calibration quality gate for unattended runs (exit 6, needs you `calibration`
  with `quality`). calib_ai re-checks the points status just before writing. Heartbeat during the login check;
  ETA at 100 % falls back to the rate. `~/.claude` mount: left whole, the exposure documented (ENVIRONMENT).
- Side-wall floor 0.35 re-measured (docs/CALIBRATION.md "New match"): no wrong camera reached the inlier test on
  either background (court3 vs court7 guides and back: lines not found; shifts >= 6 px refused or not found);
  same / nudged side-wall fractions 0.46-0.68. Kept 0.35.
