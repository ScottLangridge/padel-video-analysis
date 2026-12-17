# Session report: overnight build, 2026-12-16 23:45 → 2026-12-17 ~10:00

Orchestrator: Claude Opus 5.5 (Claude Code), in goal mode. All coding and research was delegated to Claude subagents; all video understanding was delegated to GPT 6.3 Astra via `codex exec`.
Companion files:
- `meta/sessions/2026-12-17-transcript.md`: condensed full transcript (user messages verbatim, orchestrator text, every agent brief, every subagent report; tool outputs omitted).
- Raw log (not in git): `~/.claude/projects/-home-scott-personal-padel-video-coach/5e44a54c-caf2-4884-90ae-05dacd6c489a.jsonl`.
- `meta/LOGBOOK.md`: chronological per-agent log lines.
- `meta/TASKS.md`, `meta/IDEAS.md`, `meta/PLAN.md`, `meta/reviews/*`, `meta/ASTRA*.md`.

This report is the entry point for any agent that needs to understand **what exists, why it's that way, and what to do next**.

---

## 1. The user's brief (verbatim where it matters)

### 1.1 Smoke test (before the build)
> "can you prompt codex? Test it by asking it to use 6.3 astra's native video capability and the skill described in agents.md to tell you what is running on the webserver. Tell it that it CANNOT cheat by reading code or devtools"

Result: `codex exec --model gpt-6.3-astra` with the AGENTS.md `record_localhost → get_metadata → video_view` skill correctly described a bouncing-ball canvas page (9,331 tokens). This proved the Astra video path works.

### 1.2 The main brief (verbatim)
> I made a prototype proof of concept padel video tool. That is in the zip under prototype.
>
> Soon I'm gonna kick you off and I'm gonna go to sleep. What I want you to do is spend all night, Y until you or codex runs out of tokens, building the proper version of this tool.
>
> It should be built flexibly and extensively so that if I come back in the morning and see things I don't like, I can change them. You should be using Git properly. You should be using the meta folder to keep track of things like tasks, lists, a logbook of everything that's been done, and anything else you happen to want to jot down. If you want one you can make a scratch folder in there too. You should also be maintining your AGENTS.md with info about how the tool you're building works/is architected, and anything you learn the hard way that should be persisting past this session (e.g. best practices for prompting astra economically).
>
> Note that GPT 6.3 Astra has incredible video capability. If you don't know about it yet, then research to make sure you understand what it's capable of. That can be the first thing in the AGENTS.md (or perhaps meta, with a pointer to it in agents.md)
>
> I don't have very much usage available for OpenAI and therefore GPT 6.3 Astra, so you should make sure you use it extremely economically. Dont shy away from it when it will have impact - the project is built around its capability for video processing. But do as much as you can to use the tokens wisely. No OpenAI model should be doing any coding work unless absolutely necessary/making tweaks to something so closely tied to something that needs video such that it's more efficient to let it handle it as one prompt rather than change review cycles. TLDR, all codex should do is the work that only 6.3 Astra and its video capability can manage. Note that my open ai credits refresh every five hours, so if you run out you can progress without it as far as you can, then set a timer to wait for them to refresh.
>
> On the tool itself, it should help me view a game of padel and understand how I did. It should show me the whole game, with any non-game time cut out (e.g. warmup, time between point ending and next serve) and it should allow me to skip. Maybe on some kind of timeline, which might have a block assigned to each rally and a colour showing which team won it. It should track ball position and positions of all four players. It should be possible to get stats such as number of hits per player, percent of hits that were in, number of hits that went out at the left, right and back individually, amount of time spent at the net/at the back/in no mans land and so on. Probably the game should be read in and processed, then represented in some way that gives us scope to easily add all sorts of analysis that we may not think we need right now. There should be a video viewer with an overlay showing things like a mark where the ball bounces and a trail behind it. There can be dedicated views for interesting aspects of the game. E.g. a serve view that shows all your serves overlayed at once, and maybe a heatmap so you know how consistent you are. Basically, be creative in coming up with interesting and useful information you can tell me about my game.
>
> You are to act as the orchestrator. You do basically none of the work yourself, instead you keep abreast of the high level project, make the plans and keep things moving - delegating coding and video review work to appropriate subagents or tool calls. Its important that you keep your context light and focused, becuase you are responsible for driving the project in a good direction and even most of the design. I will be going to bed and seeing the result in the morning.
>
> I think that's a pretty good primer. /grill-me for any crucial details you think you need before I go to bed. Do not bother me with trivia.

### 1.3 Grill-me answers (decisions)
| Question | Answer |
|---|---|
| Footage? | "I just put a video in assets for you. It's big, so feel free to process/clip it up as you need to." → `assets/Court7___16-12-2026___20-00-46___21-30-17__…mp4`, 89 min (5354 s), 1920x1080, 50 fps, 2.7 GB, fixed camera. |
| Which player is "me"? | "Stats for all four players, it'll be interesting to see things like comparison tables showing how the players stack up" → no special "me"; per-player plus comparison. |
| Local CV vs Astra split (no GPU here) | "use your judgement. Balance getting something meaningful done tonight (I hope to wake up to a finished product) against preserving astra usage. This probably means testing small first, with timeouts in case it takes longer than expected then scaling up. Also tricks like dropping resolution or framerate where full fidelity isnt needed" |

### 1.4 Mid-session user directives
- **00:45** "the prototype is completely thrown away and only exists as a reference. Nothing that has been done, no decision that has been made there, should be taken for granted. You're designing and recreating this from scratch."
- **~00:50** Goal set (`/goal`): "the tool is close to perfect and there is no more meaningful improvement to be had … (this should be considered a VERY high bar …) or you have exhausted the openai credits twice over".
- **00:55** "you are encouraged to go back and refactor or even rewrite stuff … ensuring continuous quality and sensible abstractions should be built into the orchestration (e.g. with adversarial reviewers), so the amount to rewrite should usually stay limited".
- **~09:20 (morning)** Correction: "it was warm up > set one > swap ends > set two > match end (same team won both sets) > swap partners and have a hit about without counting score for the rest of the timeslot." The pipeline had treated the post-match hit-about as a scored "set 3". See §7.
- **~09:30** "bring the server up" → `node src/server.js` on 127.0.0.1:3000 (started as a background task in this session; stop it by its PID / task when done).
- **~09:35** "wrap up current work and write a highly detailed session report in meta … After that, we'll stop for today."

---

## 2. What was built (state at end of session)

### 2.1 Architecture
```
assets/<video>.mp4 (gitignored)
  │ pipeline/ (Python 3.12 .venv, CPU-only; run.py orchestrates, mtime-cached)
  ├─ activity.py        per-second audio/motion signal (rough rally candidates)
  ├─ calibrate.py       homography + lens + 3D camera P + court masks (≈1 px RMS)
  ├─ players.py         YOLO11n (OpenVINO) 5 Hz → tracklets → 4 identities by appearance; line-ups; changeovers
  ├─ astra_annotate.py  Astra full-match pass: 30 × ≤180 s chunks (rallies, hits, hitters)  ┐
  ├─ astra_merge.py     deterministic merge of cached chunk answers                          │ GPT 6.3 Astra
  ├─ astra_endings.py   Astra targeted pass on rally endings (winner/how), labelled clips   │ via codex exec,
  ├─ astra_adjudicate.py Astra targeted questions (rounds 1–2)                               │ cached forever
  │                      (astra.py = cached wrapper, ledger, frame-delivery checks)          ┘
  ├─ ball.py / ball_flight.py / ball_verify.py  ball v3: diff-blobs → CNN verifier → 3D ballistic flights
  │                      anchored on hit times; bounces/walls/net; hit_support
  ├─ shots.py           local shot-type classifier (ball geometry + near-side pose)
  ├─ hits_audit.py      phantom-hit audit tooling + labels
  ├─ score_model.py / score.py  padel score model (HMM/Viterbi over evidence) + deterministic tally
  └─ fuse.py            evidence fusion → data/<id>/match.json + tracks.json (schema padel-match/2→3)
  ▼
data/<id>/match.json, tracks.json, match_config.json, calibration.json, astra/*.json, labels/*.json
  ▼
src/server.js (no deps; Range, /api/matches, /api/status, overrides PUT/PATCH with Host/Origin guard)
  ▼
web/ (vanilla ES modules, no build): Viewer (condensed playback, rally ribbon, overlays, minimap),
     Insights, Review queue, Stats, Player card, Rally replay (3D), Shot explorer, Serves, Heatmaps,
     Rallies, Momentum, Highlights, Pipeline, (+ Progress view from batch 3)
     analyses = pure plugins (web/js/analyses/*), run in a module Web Worker; Insights = tested rules
     (Fisher/permutation + Benjamini–Hochberg q=0.1); overrides.json = human correction layer
```
Key docs: `docs/SCHEMA.md` (data model), `docs/PIPELINE.md` (stages, evidence, score model), `docs/WEB.md`, `docs/ANALYSES.md`, `docs/BALL.md`, `docs/PLAYERS.md`, `docs/CALIBRATION.md`, `README.md` (user-facing quick start + "change X → edit Y" table).

### 2.2 Core design decisions (and why)
1. **One canonical data model** (`match.json` + columnar `tracks.json`), court coordinates in metres (origin at the net centre, near side y<0), plus source-px for overlays. *Why:* any future analysis only needs this file; pipeline and UI evolve independently.
2. **Analyses are pure plugins over the model** (`{id, compute(match)}`), and every number carries its clips. *Why:* cheap to add stats; every stat is playable.
3. **Overrides layer** (`data/<id>/overrides.json`, id-keyed merge patch) for human corrections. *Why:* the user fixes data without re-running anything; the Review queue and the correction UI write here.
4. **Astra only for what needs video understanding:** rally structure, hitter, endings/winners, adjudication, visual QA of the app. Everything metric (positions, ball, geometry) is local CV. *Why:* credits are scarce, and Astra is not a per-frame tracker.
5. **Every Astra answer is cached by content hash and never re-bought;** the ledger is in `meta/ASTRA_USAGE.md`. Frame delivery is verified independently of the model's self-report.
6. **Evidence fusion with calibrated reliabilities and a padel score model** for winners. *Why:* any single source (Astra 1 fps, endings 4 fps, ball tracker) is ~80–90% reliable; the score structure (server = whole game, serve-side parity, rotation, set ends) adds strong constraints.
7. **Adversarial reviewers after each major component** (5 reviews, see §5). Fixes were tracked per finding.
8. **Statistical honesty in Insights:** findings must survive tests with multiple-comparison control. Descriptive observations are labelled as such.
9. **Tests use invariants on real data;** exact values are pinned only on synthetic fixtures (`scripts/test.sh` runs every suite).

---

## 3. Timeline (condensed; times GMT, 2026-12-17)

| Time | Event / decision |
|---|---|
| 00:20 | Astra smoke test OK (9.3k tokens). |
| 00:28 | Repo skeleton, `.gitignore` (assets/, work/, media), meta/ skeleton, initial commit. |
| 00:30 | Grill-me (3 questions). Prototype zip found to contain derived data but no video; the user added the 90-min video to assets/. |
| 00:35 | Parallel agents: Astra research → `meta/ASTRA.md`; prototype analysis → `meta/PROTOTYPE_NOTES.md`; proxies/env. The env agent was first **blocked by the auto-mode classifier** ("Undermining Oversight"), likely due to a `curl … \| sh` uv install in its brief; relaunched using the already-installed `uv`. |
| 00:45 | User: the prototype is reference only. Rule recorded in PLAN/LOGBOOK; agents informed. |
| 00:48 | Schema agent → `docs/SCHEMA.md`, `pipeline/model.py`, `web/js/model.js`, synthetic match. |
| 00:55 | User: rewrites are encouraged; use adversarial reviewers. Quality process added to PLAN. |
| 01:00 | Core web viewer and analyses/views built in parallel against synthetic data (split file ownership). |
| 01:05 | Prototype notes: a different (59-min) video, same court/camera; nothing reusable as data. |
| 01:10 | Calibration: homography 1.03 px RMS, lens model, 3D camera P (camera ~3.9 m high, behind the near glass), court masks; the camera is static all match. |
| 01:30 | Player tracking (full match) and Astra experiments (6 calls) launched. Review #1 (web+model) → 4 High findings, all fixed (schema → padel-match/2: serve attempts/lets inside the point, padel out rules, one projection implementation per language). |
| 01:50 | **Astra experiments' key finding:** `codex exec` silently drops frames (10k-output-token cap, 30 s yield, 64 MiB output cap). Fix: an exact-script `// @exec` call; recipe: 180 s chunks, fps 1, res 240, frames+audio, ~51k tokens/chunk. |
| 02:00–03:20 | Astra full-match annotation: 2 overview calls, 3 pilot, 31 chunk calls; 200 rallies, 1361 hits. Ball R&D v1 (3D physics fit). Env: source audio is 8 kHz and picks up the whole hall, so audio onsets are useless for hits. |
| 03:00 | Player tracking done: 97 min; all 4 tracked in 89% of samples (interpolated); identities verified on 96 crops; 2 changeovers; set-3 partner swap detected (it later turned out to be practice). |
| 03:30 | Fuse v1 → the first real match.json. Review #2 (players/astra/calibrate): junk boundary rallies, Astra player-within-team unreliable (team reliable 1339/1339), hard-coded constants. Fixes → 195 rallies, match_config.json, cost-safety hardening. |
| 04:00 | Web QA on real data: partnership stats, unsure-winner hatching, correction UI, 0.5 s first paint. Net-zone investigation: zones re-cut (net < 4.5 m, transition 4.5–7, back ≥ 7) from the data; hidden-feet biases fixed. |
| 04:10 | Astra endings pass (25 calls incl. a 33-rally redo, 1.51M in): games fitting the score 3/29 → 11/29. Fuse v2 score model (parity, rotation, Viterbi): median winner confidence 0.60 → 0.96. Insights engine (first version). |
| 05:00 | Ball v2 full-match run (hit-anchored flights; 681 bounces, 127 walls). Feature batch 2 (returns, coordination, top-speed fix, Highlights, Player card, CSV export, deep links). Rally replay 3D + Shot explorer. |
| 05:45 | Astra adjudication round 1 (3 calls): no missing points; 4 rallies are not points; set-1 game 2 resolved. Client-side score recompute (score.js / score.py parity). |
| 06:00 | Astra visual QA of the running app (2 calls): real H.264 playback, condensed skip correct, overlays track players; label overlap fixed; two ball-physics bugs found. One-command pipeline for new matches (`run.py new/all/status`, calibration reuse/page, Astra cost gate, `--no-astra`). |
| 07:00 | Polish: `scripts/test.sh`, tab overflow menu, 0.25x slow-mo. Review #3 (web): non-points counted, Insights overclaiming, raw-count "best" marks → fixed. Insights rebuilt with real tests + BH (6 of 123 survive). Review queue feature (one-key verification → overrides). |
| 08:00 | Analyses moved to a Web Worker (no main-thread task > 200 ms at normal load). Shot-type classifier (local) beats Astra 46/55 vs 28/55 at the time (later 43/55 on current inputs). README. Adjudication round 2 (8 calls; 7 of 19 flips accepted by the posterior). |
| 09:00 | Phantom-hit audit: ~10% of hits are phantoms (mostly dead-ball); hit times from the ball track (median error 0.07 s vs Astra 0.20 s). Ball v3 (CNN verifier): precision 68→82/120, contacts 95% at conf ≥ 0.5. Set-1 investigation: `set_breaks_complete` flag → 6-3. Robust score tests. Feature batch 3 started (uncertainty bars, reaction metrics, replay video inset, serve reels, Progress view). Review #4 (pipeline+data) started. |
| ~09:20 | **User correction:** only 2 scored sets; after match end, unscored practice with swapped partners. A match-phases agent was launched (phases in config/schema, practice ≠ points, Include-practice toggle, timeline bands). |
| ~09:35 | Review #4 reports: committed match.json had **set 1 at 3-6** (regressed by ball v3 upstream changes), practice rallies scored and skewing reliability fits, stale shots.json, circular hitter choice, Astra sources not independent. A known-result constraint (`match_config.result`, A won 2-0) was sent to the phases agent. Wrap-up ordered. |

---

## 4. GPT 6.3 Astra usage
- **Total: 86 ledger rows, ≈4.32M input tokens (≈1.1M cached), ≈145k output** (`meta/ASTRA_USAGE.md`). Credits were **never exhausted**; no quota or rate-limit error all night. The "credits exhausted twice" goal condition was nowhere near met.
- Spend by purpose (approx. input): experiments 0.26M · overview 0.11M · full-match annotation 1.48M (+ pilot/re-asks ~0.3M) · endings 1.51M · adjudication r1 0.18M · r2 0.52M · visual QA 0.11M.
- **Most important lessons** (also in AGENTS.md and meta/ASTRA.md):
  1. `codex exec` silently truncates frame delivery; use the exact-script `// @exec` technique and verify delivery from the JSONL + input tokens, never from the model's self-report.
  2. Fixed overhead is ~11.6k input tokens per request and ~23k per call; frames cost ~120 tokens at res 240 and ~205–222 at res 360.
  3. The binding per-call limit for dense clips is the 64 MiB output cap (~178 frames at ~320 KB/frame), not tokens.
  4. Two-panel labelled clips (full court + magnified far half, other courts blacked out, R-labels burned in) work well for batched rally questions.
  5. At ≤2.5 fps Astra can't tell "bounced then hit the glass" from "hit the glass first"; down-weight lob/glass endings.
  6. Astra's hitter TEAM is reliable; the player within the team is not (~70%). Its hit times are ±0.2 s, and it adds post-point "hits".
  7. The hall audio is useless locally but helps Astra a little when combined with frames.

---

## 5. Reviews (all in `meta/reviews/`)
| Review | Scope | Outcome |
|---|---|---|
| `2026-12-17-web-model.md` | schema, server, viewer, analyses v1 | 4H/9M/9L; all H/M fixed (padel-match/2) |
| `2026-12-17-players-astra.md` | players, astra*, calibrate | merge bug, cost safety, generalisation; fixed |
| `2026-12-17-astra-visual-qa.md` | Astra watching the app | playback/overlays OK; label overlap fixed; ball issues → v3 |
| `2026-12-17-web-2.md` | web layer v2, statistical honesty | H1–H5 fixed (points-only, tested Insights, BH) |
| `2026-12-17-pipeline-3.md` | fuse/score/shots/ball/data | **OPEN** (see §7): set-1 regression, practice scored, stale shots, circular hitter, source independence, medium items |

---

## 6. Data quality: honest status (court7)
- **Rally segmentation:** solid. 195 Astra rallies; 4 adjudicated non-points; post-point trimming; condensed playback verified visually by Astra.
- **Players:** all 4 tracked in 89.2% of on-court samples (≥3 of 4 in 99%); identity correct in all 96 audited crops; positions within ~0.2 m (feet vs painted lines).
- **Hitters:** team ~100% consistent with geometry; the player is right in 53/54 audited real hits. ~10% of Astra hits are phantoms (mostly dead-ball); the filter drops some, so per-player counts are inflated by roughly 5–8%.
- **Hit times:** ball-refined, median 0.07 s error.
- **Ball (v3):** ~82/120 confident samples on the ball, 12.5% wrong; 57% of samples have conf ≥ 0.5; contacts 95% right at conf ≥ 0.5; **walls weak** (low confidence by design).
- **Shot types:** local classifier 43/55 on labels (Astra 28/55); forehand/backhand side calls are the weak part.
- **Winners:** evidence-fused posterior, median confidence ~0.97 (before the phase fix). **Set 1 was 3-6 in the last committed output but should be 6-3** (user: the same team won both sets). Fixed only if the phases agent's known-result constraint landed (see §7).
- **Match structure:** warm-up → set 1 → set 2 → match end → practice. Until the phases change lands, the practice period is wrongly scored as "set 3".

---

## 7. State at wrap-up and open issues

> **Final state of the wrap-up agents:** see §9. Items 1 (phases + known result) and 4 (feature batch 3) below landed; their remaining TODOs are listed in §9.

Open issues, highest priority first:
1. **Match phases + known result** (in flight at wrap-up): phases in config/schema (padel-match/3), practice rallies not points, best-of-3 match over at 2 sets, `match_config.result` hard constraint (A won 2-0), no reliability fitting on practice, timeline phase bands, "Include practice" toggle. Verify set scores = 6-3, 7-5, A wins.
2. **Review #4 (pipeline-3) findings:**
   - stale shots.json (re-run shots → fuse)
   - circular hitter choice (ball placed at Astra's hitter, then hitter picked by ball proximity): needs independent evidence (players' swing/pose, ball approach direction) or should be dropped as a source
   - Astra sources treated as independent witnesses: model the correlation, or get a small hand-labelled winner set (the Review queue can produce one in ~15 min of the user's time)
   - endings "usable" rules duplicated in 6 places: an evidence registry refactor of fuse
   - 26 bounces credited after the next hit
   - `set_break: null` semantics differ between fuse and astra_merge
   - adjudication wired to court7 ids
   - undeclared stage inputs (ball ← players.json, detector weights)
   - the generated timestamp derived from file mtimes
3. **Fuse maintainability:** fuse.py has grown by accretion across ~6 agents. Recommended refactor: explicit evidence registry (source → per-rally observations + reliability model) and separate modules for segments / hits / winners / score / ball attribution. Do it test-first against the current output.
4. **Feature batch 3** (in flight at wrap-up): Stats uncertainty, reaction metrics, replay video inset, serve reels/thumbnails, Progress view. Check its final report/commits in LOGBOOK.
5. Smaller: walls detection; verifier fooled by shoes; far-court pose; prototype zip (1.2 MB) still in git (harmless); dead functions listed in pipeline-3.

## 8. Recommended next steps (prioritised)
1. **Ask the user for 15 minutes in the Review queue** ("Unsure winners" and "Points I lost" queues). Their verdicts are ground truth, which also lets us *measure* winner accuracy and calibrate the fusion honestly (fixes the circularity concern in review #4).
2. Finish and verify the phases/known-result change (if incomplete); re-run shots → fuse; confirm all Insights on match-phase data; update README's score.
3. Fuse refactor to an evidence registry (see §7.3), with the pipeline-3 medium items folded in.
4. Hitter attribution without circularity: pose/swing detection near the contact (a near-side pose model already exists in shots.py), and ball approach direction.
5. Ball: wall contact detection (velocity reversal near the glass planes after a bounce); verifier hard negatives (shoes); more labelled positives from the audit tools.
6. Product: process a **second match** with `run.py new/all` (tests generalisation and makes the Progress view meaningful); add a "session summary" export (PDF/print of Insights + Player cards).
7. Astra budget: plenty left. Good uses: (a) a dense 4 fps pass over set 1 only, for an independent winner check; (b) Astra visual QA after big UI changes; (c) shot-type adjudication on a sample, to train the local classifier.

## 9. Wrap-up agent results (final state, ~10:00)

### 9.1 Match phases + known result: DONE (commit 85ec715; 26/26 suites pass)
- Final score: **team A (P1+P2) won 2-0: 6-3, 7-5** (both sets golden point). 125 match points, 70 practice rallies (kept for playback, no winner or score).
- Without practice skewing the reliability fits, each set's own evidence already favours A (set 1 P=0.64, set 2 0.999). Set 1 is additionally fixed by `match_config.result` (A won 2-0) as a hard constraint, plus the best-of-3 logic. Fuse warns loudly if a set's own evidence ever contradicts the configured result.
- Done: match_config `phases` (warm-up / match until 3872.2 s / practice); schema **padel-match/3** with upgrade paths in model.py and model.js; reliabilities fitted on match rallies only; isPoint() and score.py/score.js exclude practice; tests for configured-result reproduction and practice exclusion.
- Surviving Insights (match points only, BH q=0.1): recovery position (P1 strength 95%, P2 46%, P4 57%); net presence (A at the net 17% vs B 37%); reaction delay (P4 0.53 s vs ~0.65 s). Plus one labelled observation: lobbers moved forward after 13% of lobs. Set 1 vs set 2 stamina comparisons were not significant.
- **TODO (in meta/TASKS.md):** "Include practice" toggle, timeline phase bands, distinct drawing for practice rallies, phase shown in the Rallies and Review views.

### 9.2 Feature batch 3: 4 of 5 DONE (1deb4b5, efa121d, 5b63b5d, 48073d9)
- Stats and Player card uncertainty: N, 90% Wilson interval bars, low-confidence share; N<10 greyed.
- Reaction metrics (`web/js/analyses/reaction.js`): time to move, first-step direction, recovery; the 5 Hz limits are documented. 3 tested Insights rules.
- Rally replay video inset (draggable, synced within 0.05 s, toggle V).
- Serves view: 1st/2nd filter, Play all, gallery of frames grabbed at serve contact.
- **TODO:** Progress (multi-match) view (design in TASKS.md); bigger crops for far-end servers; uncertainty in Insights/Serves/Rallies.

### 9.3 Review #4 (pipeline-3): findings OPEN
See `meta/reviews/2026-12-17-pipeline-3.md`. C1 (set-1 regression) and C2 (practice scored) are resolved by §9.1. Still open: stale shots.json; circular hitter choice; non-independent Astra sources; duplicated endings "usable" rules; misattributed bounces; `set_break` semantics; court7-wired adjudication; undeclared stage inputs; mtime-derived timestamps; dead code.

### 9.4 Server
`node src/server.js` was started for the user at 127.0.0.1:3000 as a background task of this session. It may still be running; stop it with Ctrl-C / its PID (`pgrep -af src/server.js`).

### 9.5 Updated next-step order (supersedes §8 item 2)
1. The user spends ~15 min in the Review queue → ground-truth winners → measure and calibrate fusion.
2. Finish the phases UI TODOs (toggle, bands, practice styling).
3. Re-run shots → fuse (stale shots.json); then the fuse evidence-registry refactor, folding in the pipeline-3 items.
4. Hitter attribution from independent evidence (pose/swing, ball approach).
5. Process a second match; build the Progress view.
