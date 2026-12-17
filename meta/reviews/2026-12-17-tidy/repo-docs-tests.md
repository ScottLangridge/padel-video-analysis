# Tidy audit: repo, docs, project meta, test suite (2026-12-17)

Scope: everything around the code (AGENTS.md, README.md, docs/, meta/, tests/, scripts/test.sh,
.gitignore, tracked data and binaries, setting up the env). Audit only: nothing was edited. HEAD
`8ba2148` on `tidy/sturdy-base`. `scripts/test.sh` passes at HEAD: 33 suites in about 30 s, slowest
5 s (test_merge, test_score_model).

## Summary

1. The docs are in good shape at the file and CLI level. Every backticked repo path in README/docs
   resolves, and every documented subcommand and flag exists. The drift is in **numbers and
   status**: README quality figures, sizes, the "in progress" shots classifier, the ~35 metrics,
   73 Astra calls, and PLAN.md's original architecture.
2. AGENTS.md has **one direct contradiction**: "Snap hit times to local audio onsets" against two
   lessons and the code. It also has a superseded pointer ("template in meta/ASTRA.md", which
   ASTRA.md itself marks *Superseded*), two conflicting winner-fit figures (4/30 vs 3/29), and the
   placeholder "(Append here…)" sitting in the middle of the list. It needs a restructure, not a
   rewrite.
3. meta/TASKS.md is the weakest file: about 20 items are done but not ticked, duplicated, or obsolete
   (SCHEMA/model.py, fusion, ball v2/v3/verifier, client-side score, video inset, Web Worker, adjudication…).
   One open task (drop a codex flag) would **change every Astra cache key**, so done naively it
   would re-pay credits.
4. Repo hygiene is mostly fine (26 MB .git). The issues are decisions, not leaks: an untracked
   `overrides.json` that holds real first names (test.sh reads it), a force-tracked
   `ball_verifier.pt` that `*.pt` ignores, empty `.aws/ .codex/ .agents/` dirs, and test temp
   folders written into the real `data/` and `work/` with two different prefixes.
5. Tests: fast and reliable. But there are 3 Python harness styles, ~16 copies of `check()` and 9
   of the real-match id, silent "skip = PASS" when `work/` is missing, and one test (`test_merge`)
   that pins exact real-match ids, hitters and times. There are no tests for fuse's main path,
   ball_flight, shots, astra_endings or calibrate. There is no single setup doc and no package.json
   (fine), and the Node ≥ 22 requirement is not written down.

---

## 1. Docs drift

### R-1: README "Data quality" figures are stale since the practice split and ball v4
- Where: README.md "Data quality, honestly" (lines ~95-110), "Stats" row in the tab table.
- Problem / Evidence:
  - "median confidence **0.97**, 132 of 187 above 0.9": match.json now has 125 match rallies and 70
    practice rallies. Rallies with a winner and confidence: 123, median 0.992, 101 > 0.9 (computed
    from `rallies[].prov.winner_team.confidence`).
  - "Ball: ~70-80 % of confident positions are on the ball": the v4 video marker scores 97.8 %
    [95.8, 98.8] on the blind TEST set (docs/BALL_BENCH.md, sessions/…blind-benchmark.md).
    Per-frame overlay accuracy and 3D-flight accuracy are different things (AGENTS lesson), so
    give both.
  - "A local classifier (`pipeline/shots.py`) was in progress": shipped. It is a `run.py` stage
    (`shots`, kind needs_astra), and fuse takes its type at conf >= 0.3 (LOGBOOK 08:40, PIPELINE.md §shots).
  - "~35 metrics": `ROWS` in `web/js/analyses/comparison.js` has 52 rows.
- Fix: recompute the four figures from match.json / BALL_BENCH.md and reword the shots sentence.
  Better: label every number with "(as of <commit>)" so the next drift is obvious.
- Risk: none · Effort: S · Needs user decision: no

### R-2: README pipeline diagram and repo map do not match run.py and the tree
- Where: README.md "How it works" diagram; "Repo map" table.
- Problem / Evidence: `run.py stages()` order is proxy, calibrate, activity, astra_overview,
  players, rallies_local, astra_annotate, astra_merge, ball, **shots**, astra_endings, fuse. The
  diagram omits `shots` and draws players before astra_overview. The repo map row "`scripts/` |
  `test.sh`" omits `ball-bench.mjs`, `ball-marker.mjs`, `ballbench-lib.mjs` and `browser.cjs`.
  The docs row omits `BALL_BENCH.md`. The meta row omits `sessions/` and `PROTOTYPE_NOTES.md`.
- Fix: add `shots` to the CV line after `ball`, and add the missing scripts and docs.
- Risk: none · Effort: S · Needs user decision: no

### R-3: README "Astra usage tonight" is a frozen snapshot with time-relative wording
- Where: README.md "Astra usage tonight".
- Problem / Evidence: it says "73 calls, 3.81M input". meta/ASTRA_USAGE.md now has 93 dated rows
  and 7 SUMMARY rows, including the browser audits and the 15:10 overlay audit. "Tonight" no longer
  means anything.
- Fix: rename it to "Astra usage (court7)". Either keep a total with an "as of" date, or say
  "see meta/ASTRA_USAGE.md" and keep only the per-purpose breakdown.
- Risk: none · Effort: S · Needs user decision: no

### R-4: Stale sizes in PIPELINE.md and WEB.md
- Where: docs/PIPELINE.md "Stages" ("match.json and tracks.json are small (about 1.1 + 3 MB)");
  docs/WEB.md "Performance" ("1.3 MB match.json + 3 MB tracks.json").
- Problem / Evidence: `du` shows 1.98 MB and 5.4 MB. The WEB.md first-paint timings were measured
  on the smaller files.
- Fix: update the sizes. In WEB.md, mark the timings with the date they were measured, or re-measure them.
- Risk: none · Effort: S · Needs user decision: no

### R-5: docs/PIPELINE.md `--no-astra` list omits `shots`
- Where: docs/PIPELINE.md "Process a new match" step 3.
- Problem / Evidence: the doc says "`--no-astra` skips the Astra stages and the ones that need
  their output (`astra_merge`, `ball`)". In run.py, `shots` is also `kind: needs_astra`.
- Fix: list `astra_merge`, `ball`, `shots`.
- Risk: none · Effort: S · Needs user decision: no

### R-6: docs/BALL.md "Next steps" item 4 contradicts the audio lesson
- Where: docs/BALL.md "Next steps" item 4 ("Audio onsets to sharpen hit and bounce times").
- Problem / Evidence: AGENTS.md gives this rule twice: "Do not snap hit times to local audio
  onsets" (r≈0.04). astra_merge.py line 674 says hits are "deliberately NOT snapped to local audio
  onsets".
- Fix: delete item 4, or reword it as "rejected: hall-wide 8 kHz audio, see AGENTS.md".
- Risk: none · Effort: S · Needs user decision: no

### R-7: meta/PLAN.md architecture describes the original plan, not the system
- Where: meta/PLAN.md "Architecture", "Principles", "Division of labour", "Phases".
- Problem / Evidence:
  - It lists `players_raw.parquet  ball_raw.csv`. The real outputs are `players.json` and `ball.json`.
  - It says "`pipeline/run.py <stage>`". The real CLI is `run.py all|new|calibrate|status`, or `--stage S`.
  - It says plugins export `{id, title, compute, render}`. No analysis has `render` (0 of 32 files).
    The real contract is in `analyses/index.js`: `{id, title, description, compute}`.
  - It says "YOLO + ByteTrack at 10 fps". players.py runs at 5 Hz and explicitly does not use ByteTrack (players.py:489).
  - It lists "audio onsets (hits/bounces)" as a local CV task. The lessons reject audio.
  - It says "Phase 0 … ← in progress".
  AGENTS.md sends every agent to PLAN.md first ("Start here").
- Fix: keep Vision and Quality process. Replace Architecture with a short pointer to the README
  diagram and docs/PIPELINE.md, plus the six principles corrected (5 Hz, own tracklets, no
  render). Mark phases 0-9 done, or replace them with "Status: see TASKS.md".
- Risk: none · Effort: S · Needs user decision: no

### R-8: Small SCHEMA.md gaps (non-`ext` fields not documented)
- Where: docs/SCHEMA.md.
- Problem / Evidence: I compared all keys of `data/court7_2026-12-16/match.json` with the words in
  SCHEMA.md, skipping free-form `ext`. These keys are undocumented: `events[].prov.player.alternatives`,
  `astra_player`, `team_note`; `rallies[].prov.winner_team.p_point`; `provenance.stages[].params.{hit_track_tol_s,
  play_pad_s, side_margin_m}`. tracks.json is fully covered. `data/synthetic/match.json` is still
  `padel-match/2` (it is loaded through `upgrade()`). That is fine, but it is not stated anywhere.
- Fix: add the five keys to the prov / provenance sections. Add one line saying synthetic is
  deliberately kept at /2 to exercise the upgrade path, or regenerate it with `synth.py`.
- Risk: none · Effort: S · Needs user decision: no (regenerating synthetic would change test inputs; prefer documenting)

### R-9: Test lists are duplicated in docs and will drift
- Where: docs/WEB.md "Server" section (lists 8 node test files by hand); README "scripts/test.sh".
- Problem / Evidence: the WEB.md list leaves out tests/analyses/* and tests/model/*.
  `scripts/test.sh` already discovers every suite.
- Fix: replace the lists with "run `scripts/test.sh`; per-suite: `node tests/<area>/<file>.mjs`".
- Risk: none · Effort: S · Needs user decision: no

### R-10: meta/README.md lists 6 of 10 entries
- Where: meta/README.md.
- Problem / Evidence: missing IDEAS.md, ENVIRONMENT.md, PROTOTYPE_NOTES.md, `reviews/`, `sessions/`.
- Fix: list all ten, one line each. Or delete the file and rely on the README `meta/` line, which is already complete.
- Risk: none · Effort: S · Needs user decision: no

Verified as accurate (no action): every subcommand and flag that README/docs/AGENTS cite for run.py,
ball.py, ball_labels.py, ball_verify.py, players.py, hits_audit.py, shots.py, calibrate.py and
model.py; the tab list against `views/registry.js`; the server routes against `src/server.js`;
the Viewer key list against `viewer/keyboard.js`; schema versions (`padel-match/3`, `padel-tracks/1`,
`padel-overrides/1`) in model.py and model.js; `astra.ask(payload_est=)`, `astra.verify_delivery`,
`astra_annotate run` → `rejected/`, and `annotations.json games[].verdict`.

## 2. AGENTS.md

### R-11: Contradiction: "Snap hit times to local audio onsets"
- Where: AGENTS.md lesson "Astra times padel hits from the audio 'pock' … Snap hit times to local
  audio onsets. In the 360p10 proxy the audio lags the picture by ~0.1 s."
- Problem / Evidence: two other lessons say the opposite. Lesson 1: "never use them alone". The
  later lesson: "Do not snap hit times to local audio onsets: the source audio is hall-wide 8 kHz
  (r≈0.04)". The code follows the "do not" rule (astra_merge.py:674). TASKS also still says
  "Ball v2 … Astra hit times (audio-snapped)".
- Fix: delete the sentence "Snap hit times to local audio onsets." Merge lesson 1 and the "Do not
  snap" lesson into one audio lesson. Keep the A/V lag fact (it is still useful for reading
  Astra's audio-based times).
- Risk: none · Effort: S · Needs user decision: no

### R-12: "call Astra via `codex exec` (template in meta/ASTRA.md)" points to a superseded template
- Where: AGENTS.md Rules, first bullet.
- Problem / Evidence: meta/ASTRA.md §"How to call it from this project" begins "> Superseded: use
  `pipeline/astra.py` … The template below is missing the exec pragma, so it silently loses
  frames." A later AGENTS lesson says "Always go through `pipeline/astra.py`".
- Fix: "call Astra only through `pipeline/astra.py` (`astra.ask`); meta/ASTRA.md explains why".
  Browser recordings are the one exception: there the WebM is passed to Video Understanding
  directly (see R-15).
- Risk: none · Effort: S · Needs user decision: no

### R-13: Duplicated or conflicting lessons
- Where: AGENTS.md "Lessons learned the hard way".
- Problem / Evidence:
  - Winner quality appears twice with different figures: "Astra winners at fps 1 fit padel game
    scoring in only 4/30 games" and "Point winners: use endings.json (11/29 games fit scoring) over
    annotations.json `winner_team` (3/29)".
  - The exec output cap appears twice: the codex lesson says "rejects any output over 64 MiB (~230 KB
    per frame at res 240)", and the high-res lesson says "~320 KB … per 838x240 frame, ≤ ~178 frames".
  - Hall audio appears twice (R-11).
  - "(Append here as they are learned.)" is the third bullet, and 21 lessons follow it.
- Fix: merge each pair into one lesson that gives both numbers with their contexts. Move the
  "append here" note into the section header.
- Risk: none · Effort: S · Needs user decision: no

### R-14: Match-specific facts and long procedures live in AGENTS.md
- Where: AGENTS.md lessons about court7 sets/result, partner rotation, hit audit (8 lines), ffmpeg
  `-ss`/drawtext, ball bench.
- Problem / Evidence: AGENTS.md's own rule says "Match-specific facts … live in
  `data/<m>/match_config.json`". The court7 result (6-3, 7-5), the practice partners and "ends swap
  only at set breaks" are already in match_config `phases` and the README. The hit-audit lesson is
  a methods note for docs/PIPELINE.md (hits audit). The ffmpeg tip belongs in meta/ENVIRONMENT.md
  or meta/ASTRA.md.
- Fix: keep the generic rule in AGENTS.md ("match structure comes from the players; never infer it;
  check partners with a still at each set start"). Move the court7 specifics and the procedures to
  the docs, and leave a one-line pointer.
- Risk: none · Effort: S · Needs user decision: no

### R-15: The "Browser video inspection" section mixes Claude steps and Astra steps
- Where: AGENTS.md "Browser video inspection".
- Problem / Evidence: the first half is a Claude/Playwright recipe. The second half ("Pass each
  WebM path once to Video Understanding's `get_metadata` … `image(block)`") is addressed to the
  Astra/codex side. The session transcript shows codex being told to "follow the skill in
  AGENTS.md". This route bypasses `pipeline/astra.py`, so its ASTRA_USAGE rows have tokens
  "unavailable" and the table format breaks (one bullet line sits inside the table, see R-27).
  It is also 25 of the file's 63 lines.
- Fix: move the recipe to `docs/QA.md` (or a "Browser QA" section in docs/WEB.md, next to "QA
  notes"). Keep a 3-line pointer in AGENTS.md. Say explicitly which steps Claude runs and which
  Astra runs. If WebM audits should go through `astra.ask(clip=…)` (as the visual QA review and
  the 15:10 overlay audit did), say so: it gives logged token counts.
- Risk: low (agents rely on the recipe; move it, do not delete it) · Effort: S · Needs user decision: no

### R-16: Proposed AGENTS.md structure (content preserved, ~45 lines)
```
# AGENTS.md: Padel Video Coach
<one-line purpose>
## Start here      PLAN/TASKS/LOGBOOK, sessions/, docs/SCHEMA.md, ENVIRONMENT, ASTRA (+ASTRA_USAGE)
## Commands        app (node src/server.js) · tests (scripts/test.sh, run before committing)
                   · new match (run.py new / all --no-astra / all; never --yes-astra without OK)
## Rules           video only via Astra (pipeline/astra.py); credits scarce, cache + log every call;
                   assets/ work/ gitignored, commit explicit paths; match facts in match_config;
                   prototype/ is reference only; tests: no pinned real-match values
## Astra lessons   delivery (image(block), 30 s yield, 64 MiB cap incl. 230/320 KB per frame,
                   verify_delivery, read `notes`, pagination → rejected/); cost (23k overhead,
                   ≤180 s batches); accuracy (hit timing ±0.1-0.25 s, hitter reliable / shot type not,
                   two calls agree ~70 % → astra_merge, phantom hits after the end → escape option,
                   winners: endings.json 11/29 > annotations 3/29, weak label)
## Data lessons    hall audio (one lesson, R-11); torch threads; match structure from players;
                   partners/ends checked with stills; ~1 in 10 hits phantom (→ docs/PIPELINE.md)
## Ball / QA       ball-bench for overlay changes; labellers need path context; per-frame vs 3D
                   accuracy; browser QA → docs/QA.md
```
Lesson by lesson: **obsolete or contradicted**: "Snap hit times to local audio onsets" (R-11).
**Duplicates to merge**: audio ×2, winners ×2, 64 MiB ×2. **Move to docs** (pointer stays): ffmpeg
-ss tip, hit-audit details, court7 result and rotation, browser recipe. **Keep as is**: everything else.
- Risk: none · Effort: M · Needs user decision: no

## 3. meta/TASKS.md

### R-17: Done items left unticked, plus duplicates and stale [~]
- Where: meta/TASKS.md (41 `[ ]`, 11 `[~]`).
- Problem / Evidence (each checked in the code or logs):
  - Done but `[ ]`: "docs/SCHEMA.md + pipeline/model.py" (both exist, padel-match/3). "Fusion →
    match.json". "Ball full-match run". "Ball v2" (the queue item "Re-fuse with full ball v2 data"
    is [x]). "Ball: CNN verifier" (`ball_verify.py`, `models/ball_verifier.pt`). "Astra winners
    weak: optional dense end pass" (endings pass done). "Court mask" (calibrate.py builds mask
    polygons). "Auto end-change detection" (players.py `segment_periods`, test_periods). "Rally
    candidate windows" (activity.py writes `rallies_candidates.csv`; superseded by
    `rallies_local`). "/api/matches only lists dirs with match.json" (server.js + WEB.md: real
    first, synthetic last). "Verify real H.264 proxy playback" (visual-QA review: chromium-1259
    plays H.264). "Review: players pipeline" (reviews/…players-astra.md). "Review: fusion" and
    "Review: ball v2 + fusion" (reviews/…pipeline-3.md). "Client-side score recompute" (a later
    [x] row exists). "Video inset in Rally replay" ([x] in the web-agent section).
    "First-tab-open … Web Worker" ([x] "Analyses in a Web Worker"). "New feature ideas backlog → IDEAS.md".
    "Validate top speed" (LOGBOOK 09:30 + ANALYSES.md "Top speed"; tests assert 3-7 m/s).
  - Stale `[~]`: "Proxies, CV env, activity". "Player tracking full match". "web+model review"
    (its own header says "all High and Medium fixed"). "Web QA + polish" (a duplicate [x] exists).
    "Investigate low net-zone time" (LOGBOOK 05:50: resolved, ZONES 4.5 m). "Astra adjudication"
    ([x] twice). "Ball v3 verifier" (three times). "Rally replay 3D" ([x] exists). "Set-1 score
    investigation" (resolved by `phases` + result constraint). "Ball v3 export + … re-fuse" (v4 since).
    "Shot-type classifier (local)" (shipped).
  - Obsolete: "Auto-estimate audio/video offset" (audio is no longer used for timing). The three
    "record_localhost" items (that MCP tool is gone; scripts/browser.cjs replaced it, and Astra
    visual QA was done twice). "Ground-truth set: ~3 rallies densely labelled" (superseded by
    `data/<m>/labels/*`, the blind ball benchmark and the hit audit). "Final review sweep +
    README" (the README exists; this tidy is the sweep).
  - The "Next (orchestrator queue, 04:00)" section is a session log, not a queue. It holds most of the duplicates.
- Fix: rewrite the file as below. The history is already in LOGBOOK and git.
- Risk: none · Effort: S · Needs user decision: no (but see R-18)

### R-18: Open task "drop `-c mcp_servers.local-video.enabled=false`" would invalidate the Astra cache
- Where: meta/TASKS.md last item; pipeline/astra.py:58-62 and 371.
- Problem / Evidence: the cache key hashes `f"{MODEL}|{effort}|{' '.join(CODEX_FLAGS)}"` (astra.py:371).
  If the flag is removed, every existing key changes. Cached answers would then be missed, and any
  re-run that reaches `ask()` would **re-pay** (the AGENTS rule: never re-request a cached answer).
  Today every *uncached* call fails at codex config load (ASTRA_USAGE 15:08). The 15:10 audit
  dropped the flag by hand.
- Fix: write this into the task: "remove the flag from the codex command line but not from the
  key (freeze a `KEY_FLAGS` constant), or add a legacy-key fallback like the existing
  `legacy_key`; test that the court7 cache still hits". Pass it to the code auditors.
- Risk: medium (credits) · Effort: S · Needs user decision: no

### R-19: Proposed TASKS.md (every genuinely open item kept)
```
# Tasks   ([ ] todo · [~] doing · [x] done; history: LOGBOOK.md and git)

## Ball
- [ ] Track continuity: suppress short jumps to off-court objects (TEST te0363, te0662, te0746;
      false te0633, te0806; R104 run from the Astra audit). Measure glitches per rally; TEST only as a sanity check.
- [ ] Lob pointer pinned to the top edge while the ball is above the frame (user policy B).
- [ ] No marker pinned to the bottom edge when the ball leaves the bottom (TEST te0772).
- [ ] Real-browser check: is the overlay 1-3 frames behind the picture on fast shots (clock.js pictureTime + rAF)?
- [ ] Separate session: accuracy of the 3D flights behind the stats (bounces, in/out, speed); GT = labels/ball_random.json.
- [ ] Optional: 21 adjudicator disagreements in work/<m>/balllab/human_queue.json.
## Astra tooling
- [ ] astra.py: stop sending the stale local-video flag WITHOUT changing cache keys (R-18).
## Web: match phases
- [ ] Global "Include practice" toggle (plan as today).
- [ ] Timeline phase bands; practice drawn distinct; condensed mode skips practice unless toggled.
- [ ] Rallies table / Review queue show the phase; practice out of the review queue.
- [ ] Browser check of Highlights / Momentum / Serves on match-only data.
## Web: features and polish
- [ ] Progress view (multi-match): design as today (progressdata.js / progress.js / tests).
- [ ] Serve gallery: zoom by contact depth for far-end servers.
- [ ] Uncertainty in Insights headlines, Serves tables, Rallies.
- [ ] `reaction` per line-up slice: share per-event results if it matters.
## Pipeline
- [ ] Shot types: local classifier shipped; accuracy still weak (README) → next round (labels/shot_types.json).
## Reviews
- [ ] Adversarial review of ball v4 + shots.py (pipeline-3 covered ball v2/v3 + fuse).
```
Also untick the IDEAS.md items that have shipped: "One-command pipeline" (`run.py new/all`),
"Progress/status page" (the Pipeline tab), and the "recompute the score client-side" part of "Correction UI".
- Risk: none · Effort: S · Needs user decision: no

## 4. Repo hygiene

### R-20: Untracked `data/court7_2026-12-16/overrides.json` holds real first names, and the tests read it
- Where: `data/court7_2026-12-16/overrides.json` (211 B: P1-P3 renamed to real first names).
- Problem / Evidence: git status shows it untracked. The README repo map says `overrides.json` is
  committed "once you correct something". No other tracked file contains these names (I grepped
  the repo, the transcript included). `scripts/test.sh` runs `model.py validate --overrides` on it,
  so the suite depends on an untracked file. Two agents' session notes say "preserve the untracked
  overrides.json".
- Fix: **user decision.** (a) Commit it: the names enter git history (the repo is private; is it ever shared?).
  (b) Keep it local: add `data/*/overrides.json` to .gitignore and update the README sentence. Do
  not delete it: it holds the user's own corrections.
- Risk: low · Effort: S · Needs user decision: **yes**

### R-21: `pipeline/models/ball_verifier.pt` is force-tracked against `*.pt` in .gitignore
- Where: .gitignore (`*.pt`); `git ls-files pipeline/models` → ball_verifier.pt (180 KB).
- Problem / Evidence: the file is needed at runtime (`ball_verify.py`) and is small, so tracking it
  is right. But the ignore rule hides the intent: a retrained file with a new name would silently
  not be added.
- Fix: add `!pipeline/models/*.pt` after `*.pt`, plus a comment ("verifier weights are committed;
  YOLO weights stay in work/models/").
- Risk: none · Effort: S · Needs user decision: no

### R-22: .gitignore gaps: empty `.aws/ .codex/ .agents/`, `.ruff_cache`, test temp folders
- Where: repo root; .gitignore.
- Problem / Evidence: `.aws/`, `.codex/` and `.agents/` are empty dirs created at 10:09
  (sandbox/tool artefacts). Git does not show empty dirs, but a credentials or config file written
  there later *would* be committable. `.ruff_cache/` is ignored only through its own inner
  .gitignore. The test suites write temp matches into the real repo dirs: tests/server makes
  `data/zz-servertest-<pid>` and tests/pipeline/test_run.py makes `data/zz_runtest_<pid>` (two
  different prefixes), plus `work/zz_runtest_*`. test.sh skips only `data/zz-*`. A killed run
  leaves them behind, and a running dev server lists them (`/api/status` lists matches that have a config).
- Fix: add `.aws/`, `.codex/`, `.agents/`, `.ruff_cache/`, `.pytest_cache/`, `data/zz[-_]*/`,
  `work/zz[-_]*/` to .gitignore. Delete the three empty dirs (ask the user first in case a tool
  expects them). Longer term, see R-31.
- Risk: none · Effort: S · Needs user decision: yes (only for deleting the dirs)

### R-23: `prototype/Padel-Video-Source.zip` (1.2 MB, binary) tracked
- Where: prototype/.
- Problem / Evidence: it is a text-only snapshot (60 files, 3.7 MB unpacked, includes
  analysis/*.json). AGENTS says never reuse it. The only reference is meta/PROTOTYPE_NOTES.md. The
  repo is small (26 MB loose objects, never gc'd), so this costs nothing today.
- Fix: keep it, or move it out of git (PROTOTYPE_NOTES already summarises it). Low priority.
  Optional: `git gc` locally.
- Risk: none · Effort: S · Needs user decision: yes (keep or drop)

### R-24: Experiment files and old prompts in `data/court7_2026-12-16/`: keep them, but label them
- Where: `data/court7_2026-12-16/astra_experiments/` (exp_1..6 + 7 prompt files);
  `data/court7_2026-12-16/astra/prompts/` (v1 and unversioned templates; `overview_1.txt`/`overview_2.txt`).
- Problem / Evidence: no code reads `astra_experiments/` (grep). It is evidence cited by
  meta/ASTRA.md ("exp_1..6.json"). `labels/*` are all live: ball_labels.py, ball-bench.mjs, fuse,
  ball.py, shots.py, hits_audit.py and tests/viewer/ball-labels.mjs read them. The court7 overview
  prompts are named `overview_1/2.txt` and differ in content from the current
  `pipeline/prompts/overview_{first,next}_v1.txt` that `astra_annotate.py overview` expects. That
  is harmless because overview.json exists, but `astra_annotate.py overview --match court7` would
  fail on missing files. Prompt text is part of the Astra cache key, so **do not rename or edit**
  the per-match prompts.
- Fix: add a 3-line README in `astra_experiments/` ("evidence for meta/ASTRA.md; not read by code")
  and in `astra/prompts/` ("prompts as sent; part of the cache keys; never edit"). Optionally move
  `astra_experiments/` to `meta/astra-experiments/`. It is not match output.
- Risk: none (if nothing is renamed) · Effort: S · Needs user decision: no

### R-25: Committed `match.json` / `tracks.json` grow the history on every re-fuse
- Where: data/court7_2026-12-16/{match.json (2 MB, 15 versions), tracks.json (5.4 MB, 6 versions)}.
- Problem / Evidence: about 60 MB raw so far (compressed far less). That is fine for now, but every
  fuse tweak commits ~7 MB.
- Fix: nothing now. Note in docs/PIPELINE.md: "commit data/ outputs at milestones, not after every
  experiment". Revisit if .git exceeds ~200 MB.
- Risk: none · Effort: S · Needs user decision: no

### R-26: meta/sessions: a 398 KB transcript and overlapping reports
- Where: meta/sessions/ (5 files); meta/reviews/.
- Problem / Evidence: `2026-12-17-transcript.md` (398 KB) is the biggest text file in git. It is
  redacted, and none of the player names appear in it. `session-report.md` (27 KB) covers the
  overnight build, and LOGBOOK repeats much of it. `ball-tracking.md` is a handoff that
  `ball-overlay-blind-benchmark.md` follows. Nothing is a true duplicate.
- Fix: none required. Optionally add a `meta/sessions/README.md` index (date, topic, one line
  each). AGENTS "latest:" then points to the index and does not need editing every session.
- Risk: none · Effort: S · Needs user decision: no

### R-27: meta/ASTRA_USAGE.md: uncommitted rows and a broken table
- Where: meta/ASTRA_USAGE.md (modified in the working tree, 5 added lines).
- Problem / Evidence: one bullet line ("- 2026-12-17 R111 Playwright visual count…") sits between
  table rows. That ends the Markdown table, so the 15:08-15:12 rows render as plain text. The
  browser rows log tokens as "unavailable". The first row has no date.
- Fix: commit the pending rows. Turn the R111 bullet into a table row (or move it below the table
  as a note). Any future script that totals the ledger should accept "unavailable".
- Risk: none · Effort: S · Needs user decision: no (commit is the user's call per usual rules)

### R-28: LOGBOOK is not chronological
- Where: meta/LOGBOOK.md headings.
- Problem / Evidence: the order runs 08:30, 09:10, (none), (none), 10:00, 06:30, 06:45, 06:50, …,
  08:40, 10:30, 09:20. Sections were appended by whichever agent finished, so readers cannot rely on order.
- Fix: leave the content. Add one line at the top: "sections are in commit order, not clock
  order". Or sort by time (pure move, low value).
- Risk: none · Effort: S · Needs user decision: no

## 5. Tests

### R-29: `test_merge.py` pins exact real-match values (forbidden by AGENTS.md)
- Where: tests/pipeline/test_merge.py (`JUNK` rally ids and times; r151 hitters `["P1","P3"]`, r089,
  r149 `len(dis) == 3`, line-up `from_s ≈ 3917.2`, `sets == {3}`).
- Problem / Evidence: the rule is "Tests must not pin values from real-match outputs". The inputs
  are frozen cached Astra answers, so the test is deterministic today. But any `astra_merge`
  improvement breaks it, and that is exactly what the rule is meant to prevent. `sets == {3}` also
  encodes the old "set 3" view that the user corrected to "practice" (the merge level still says
  set 3; check whether that is intended). test_periods.py pins changeovers at 1840 ± 30 / 3900 ± 40 s.
  Those are ground-truth set breaks, which is acceptable, but say so.
- Fix: split test_merge into (a) synthetic fixtures for the pinned behaviours (DP hit matching,
  overlap owner, disagreeing chunks), and (b) invariants on court7 (no junk fragment survives,
  ids sorted, hits inside rallies — most of these already exist). Comment in test_periods that the
  pinned times are the players' set breaks (ground truth). This is behaviour-neutral (tests only).
- Risk: low · Effort: M · Needs user decision: no

### R-30: Tests that skip silently report PASS
- Where: test_merge.py, test_periods.py, test_run.py `test_fuse_no_astra`,
  test_astra_delivery.py (no ffmpeg), plus the real-match blocks in 8 node suites.
- Problem / Evidence: they `print("skip …")` and exit 0, so test.sh shows PASS. On a fresh clone
  (no `work/`) 3 Python suites test nothing while looking green. The real-match node blocks also
  disappear when `data/court7…` is absent.
- Fix: use an exit-code convention (e.g. 77 = skipped) and have `run()` in test.sh print `SKIP`
  and count it separately. Behaviour-neutral.
- Risk: none · Effort: S · Needs user decision: no

### R-31: Duplicated harness code in ~25 files; 3 Python styles
- Where: `check()` is defined in 16 test files (two signatures: `(cond,msg)` and geometry's
  `(name,got,want,tol)`). `load(id)` is in 6. The real id `"court7_2026-12-16"` is hard-coded in
  9 files. The Python files use unittest (5 files), custom `check()` (test_run), or bare
  `assert` + `__main__` (5 files). Some node files use `node:assert`, others count with `check()`.
- Problem / Evidence: every new suite copies a harness. Adding a second real match means editing 9 files.
- Fix: add `tests/lib.mjs` (`check`, `summary/exit`, `load(id)`, `realMatches()` = every
  `data/*/match.json` except synthetic and zz-*) and `tests/pipeline/_lib.py` with the same ideas.
  Migrate file by file. Optional: move to `node:test` / `unittest` everywhere. Both are built in,
  so no new dependency.
- Risk: low · Effort: M · Needs user decision: no

### R-32: Timing assertion on a busy box
- Where: tests/analyses/insights.mjs:343 `check(Date.now() - t0 < 5000, "real match report under 5 s")`.
- Problem / Evidence: AGENTS notes that the 8-core box is often loaded ("~15x slower"). This is the
  only wall-clock assertion, and it fails if other agents are encoding.
- Fix: log the time and fail only above a generous bound (e.g. 30 s), or gate it behind `PERF=1`.
- Risk: none · Effort: S · Needs user decision: no

### R-33: Important modules without direct tests (ranked)
- Where: pipeline/ (I grepped for imports from tests/).
- Problem / Evidence:
  1. `fuse.py` (2235 lines): only the no-Astra path is tested (test_run), and that one skips
     without work/. Hitter choice, post-point trimming and the endings/adjudication merge are
     checked only through the outputs.
  2. `ball_flight.py` (1133): 0 tests. 3D flights drive the stats.
  3. `players.py` (1813): only `segment_periods`, which needs work/.
  4. `shots.py` (738): 0. 5. `astra_endings.py` (708) and `astra_adjudicate.py` (399): 0 (both paid paths; planning/merge logic is testable offline).
  6. `calibrate.py` / `calib_setup.py` (1072): 0 directly. tests/geometry covers projection parity only.
  7. `synth.py` (763): generates the synthetic fixture, and nothing checks it against model.py validate after a change.
  8. `activity.py`, `rallies_local.py`, `hits_audit.py`: 0.
  Web: the analyses and Insights rules are exercised through `analyses/index.js run` (all
  plugins), and they are fine. These have no tests: `viewer/viewer.js`, `viewer/timeline.js`,
  `viewer/minimap.js`, `views/review.js` (review-data is tested), `ui/store.js`, `ui/tabs.js`,
  `calibrate.js`. They are DOM-heavy, so the cheapest coverage is a Playwright smoke test (R-35).
- Fix: as a safety net for the behaviour-preserving refactor, start with a **golden-output test
  for fuse**: re-run fuse on the cached inputs into a temp dir, then compare match.json/tracks.json
  byte-for-byte with the committed files. Review 3 did exactly this ("byte-identical, 4 s"). It
  skips without work/ (with SKIP, R-30). Then synthetic unit tests for ball_flight and shots rules.
- Risk: none · Effort: M (golden fuse: S) · Needs user decision: no

### R-34: Helper scripts that live in tests/, and small test.sh inconsistencies
- Where: tests/model/parity.py, score_parity.py (subprocess helpers for the .mjs parity tests);
  tests/geometry/make_fixture.py (generator; fixture.json is 48 KB, built from court7's calibration);
  scripts/test.sh.
- Problem / Evidence: the helpers are fine (test.sh only runs `test_*.py`), but nothing says
  that. test.sh runs `model.py validate` with `python3` while other Python suites use `$PY`.
  model.py is stdlib, so this works, but it is inconsistent. The .mjs parity tests also call bare
  `python3`. There is no way to run one area (e.g. `scripts/test.sh python`).
- Fix: rename the helpers to `_parity_helper.py` / mention them in the test.sh header. Use `$PY`
  throughout (export it as `PYTHON` for the .mjs files: `process.env.PYTHON ?? "python3"`). Add an
  optional path filter argument. Behaviour-neutral.
- Risk: none · Effort: S · Needs user decision: no

### R-35: No browser smoke test in the suite
- Where: tests/ (Playwright is used only ad hoc through scripts/browser.cjs and review agents).
- Problem / Evidence: the app shell, the tab mounts and first paint are tested only by hand. Review
  web-2 found real bugs this way (NaN in the DOM, 4xx).
- Fix (optional): `tests/browser/smoke.mjs`. It skips when Playwright is not resolvable. It
  starts the server on a free port, opens each tab on synthetic and real data, and fails on console
  errors, 4xx, or "NaN"/"undefined" text. Keep it out of the default run if it is slow (> 20 s).
- Risk: none · Effort: M · Needs user decision: yes (adds an optional dev dependency)

## 6. Developer ergonomics

### R-36: No single setup section; the requirements are spread over four files
- Where: README Quick start (node only), meta/ENVIRONMENT.md (uv venv), requirements.txt header,
  AGENTS browser section (Playwright in `~/browser-tools`), meta/ASTRA.md (codex).
- Problem / Evidence: a new contributor cannot learn from one place that they need:
  - Node ≥ 22. The tests import `web/js/*.js` ES modules without a package.json `type`, which relies
    on Node's automatic module-syntax detection. Node 24 is in use.
  - Python 3.12 + uv + `.venv`.
  - ffmpeg/ffprobe (proxies, astra.py, test_astra_delivery).
  - codex CLI (Astra only).
  - Playwright 1.66 + Chromium (browser QA only; resolved from the project or `~/browser-tools`,
    which is outside the repo).
  ENVIRONMENT.md's pin list omits `openvino`, which is in requirements.txt.
- Fix: add a "Setup" block to the README: required (node ≥ 22, python 3.12 via uv, ffmpeg) and
  optional (codex for Astra, Playwright for browser QA, with the exact install commands). Link
  ENVIRONMENT.md for machine notes. Optional: a `.python-version` (3.12) file, which uv respects.
- Risk: none · Effort: S · Needs user decision: no

### R-37: A package.json: optional, and it must not set `"type": "module"`
- Where: repo root (none today).
- Problem / Evidence: `npm test` is not available, and Playwright is an undeclared dependency. A
  root package.json with `"type": "module"` would **break** `src/server.js` (CommonJS `require`).
  `scripts/browser.cjs` is safe (.cjs).
- Fix (optional): a minimal package.json with `private: true`, `engines.node: ">=22"`, `scripts:
  {test: "scripts/test.sh", start: "node src/server.js"}`, no `type`, and Playwright as an
  *optional* devDependency. The app keeps its no-build, no-runtime-dependency design.
- Risk: low (only if `type` were set) · Effort: S · Needs user decision: yes

### R-38: Lint/format: ruff is in use with no config; no JS linter
- Where: `# noqa: E402` comments in tests and pipeline; `.ruff_cache/` at the root; ruff is not on PATH.
- Problem / Evidence: someone runs ruff (probably via `uvx`) with default rules. Nothing records
  the rules or the line length, so agents may reformat differently.
- Fix (optional): a `[tool.ruff]` section in a small `pyproject.toml` (line-length that matches the
  current ~110-120 code, `select = ["E", "F", "W", "I"]`, lint only, no auto-format, so it stays
  behaviour- and diff-neutral). For JS, at most `node --check` over web/js in test.sh (zero
  dependencies). Skip ESLint unless the user wants it.
- Risk: none (lint only) · Effort: S · Needs user decision: yes

### R-39: Naming nits in scripts/
- Where: `scripts/ball-bench.mjs` vs `scripts/ballbench-lib.mjs`.
- Problem / Evidence: inconsistent hyphenation within one tool.
- Fix: rename to `ball-bench-lib.mjs` (2 importers: ball-bench.mjs, ball-marker.mjs, plus
  tests/viewer/ball-random.mjs and docs/BALL_BENCH.md). Optional.
- Risk: none · Effort: S · Needs user decision: no
