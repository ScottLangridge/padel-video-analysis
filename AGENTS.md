# AGENTS.md: Padel Video Coach

Analyses a fixed-camera padel match video: condensed playback, rally timeline, ball/player overlays, per-player stats, dedicated views.

## Start here
- **First, run `git status`.** If any `meta/scratch/*-MUST-READ-IF-LEFT-UNCOMMITTED*` file exists, read it, alert Scott and wait for his answer before doing anything else. He deletes it once it is dealt with.
- `meta/PLAN.md` (vision, architecture as built), `meta/TASKS.md` (open work), `meta/LOGBOOK.md` (history with measured results).
- Session history: `meta/sessions/` (detailed session reports + condensed transcripts; latest: 2026-12-17/18 tidy-up: `2026-12-17-tidy-up.md`; before it, ball overlay: `2026-12-17-ball-overlay-blind-benchmark.md`).
- Data model: `docs/SCHEMA.md`. Environment and setup: `meta/ENVIRONMENT.md` (venv, Node, Playwright, proxies, CPU speeds).
- GPT 6.3 Astra (video model): read `meta/ASTRA.md` before any Astra call. Log every call in `meta/ASTRA_USAGE.md`.
- The earlier throwaway prototype is summarised in `meta/PROTOTYPE_NOTES.md` (the zip is only in git history). Never reuse its data or assume its decisions.

## Commands
- App: `node src/server.js` (http://localhost:3000; on homeserver the Docker `web` container holds :3000, so a host server needs `PORT=3001`). Tests: `scripts/test.sh` (every suite: node, python incl. .venv, `model.py validate` on each match, ruff lint; exits non-zero on any failure). Run it before committing.
- Docker (homeserver): the app runs as `docker compose up -d web` (not systemd); run any command in the same image with `docker compose run --rm pipeline <cmd>` (e.g. `scripts/test.sh`). Playwright, UI snapshots and `scripts/gate.sh` stay on the host. Scripts pick Python from `$PYTHON` (compose sets the image's), else `.venv` (`scripts/lib/python.sh`). `meta/ENVIRONMENT.md` "Docker".
- Lint: `.venv/bin/ruff check .` (`npm run lint`, which honours `$PYTHON`; config `ruff.toml`, pinned in `requirements-dev.txt`). Lint only: never `ruff format` or `--unsafe-fixes`.
- New match: `python3 pipeline/run.py new --video <file>`, then `python3 pipeline/run.py all --match <id> --no-astra` (free) or without `--no-astra` (prints the Astra cost and asks; never pass `--yes-astra` without the user's OK). Guide: `docs/PIPELINE.md` "Process a new match"; calibration by clicks or same-camera reuse: `docs/CALIBRATION.md` "New match"; state: `run.py status --match <id>` or the app's Pipeline tab. Unattended: the `worker` service (`pipeline/worker.py`, code `pipeline/jobs/`; requests, states, approval, pushes: `docs/WORKER.md`).

## Layout
- `pipeline/run.py`: orchestrator CLI (stages, caching, cost gate); its code is the `pipeline/orchestrator/` package (stage table, staleness, Astra cost, status report, new match). `pipeline/config.py`: per-match facts from `data/<m>/match_config.json`.
- `pipeline/model.py`: facade over `schema.py` (constants), `geometry.py` (projection), `overrides.py`, `validation.py`.
- `pipeline/fuse.py`: CLI of the fusion stage; the code is the `pipeline/fusion/` package (+ `score_model.py`).
- `pipeline/players.py`: CLI of player tracking; the code is `pipeline/player_tracking/`. Readers of players.json use `player_tracks.py`.
- `pipeline/ball.py`: CLI of the ball stage over `ball_{camera,cache,detect,seeds,rally,flight,export,image,sync,verify,params}.py` + `court.py`. Research tools: `tools/ball/` (`python -m tools.ball.<name>`; the pipeline never imports them).
- Astra: `astra.py` (the only way to call it), `astra_job.py` (shared run loop), `astra_clips.py`, `astra_annotate/merge/endings/adjudicate.py`. Shared helpers: `jsonio.py` (atomic writes), `media.py` (ffmpeg/ffprobe).
- Server: `src/server.js` (static, overrides, status) + `src/api/` (matches, uploads, worker jobs) over `src/lib/` (`policy.js`: who may read / write, one place). Add match wizard: `web/wizard.html` + `web/js/wizard/` (docs/WEB.md "Add match wizard").
- Web (`web/js/`): `viewer/` (player, overlay, timeline, rally card), `views/` (one file per tab, shared parts in `views/kit/`), `ui/` (shell pieces), `analyses/` (pure plugins, run in a Web Worker; shared helpers in `analyses/common/`), `insights/` (rules engine). `docs/WEB.md` "Module map".

## Regression gates
- `scripts/test.sh`: every commit. It includes the structural fitness tests (`tests/structure/`: size budget, layering, one writer per artefact, tracked sources, court facts, complexity): when one fails, fix the code as its message says; `tests/structure/allowlist.json` only records old exceptions and may only shrink.
- `scripts/gate.sh` (`npm run gate`): every gate below plus test.sh and a clean-tree check, one summary table; outputs in a temp dir, baselines read from `work/golden` (works in a worktree). It runs once, automatically, when main is pushed (pre-push hook). Authors run only `scripts/test.sh` (~1 min) while working; run gate.sh yourself before review only when the change touches pipeline output, the web UI or Astra code, to catch a golden/UI difference early.
- `scripts/golden.sh check` (pipeline outputs, every analysis, ball bench; docs/PIPELINE.md "Golden regression check"), `node scripts/ui-snapshots.mjs check` (DOM text, console, screenshots; docs/WEB.md "UI regression snapshots") and `.venv/bin/python tests/pipeline/test_astra_cache.py --check <snapshot>` (Astra cache keys and calls; zero credits).
- A behaviour-preserving change (refactor, tidy-up) must keep golden and UI output identical and every Astra cache key unchanged. A change that is meant to alter output re-records the baselines (`record`) deliberately, as its own step, with the user's OK. Baselines live in `work/golden/` (gitignored).
- Staleness is by content fingerprints (`work/<m>/stage_state.json`). `run.py accept --match <m> --stage S` records a stage's current fingerprints so `all` does not rerun it for identical output; use it only with evidence for that stage: a golden pass vouches only for astra_merge, rallies_local and fuse (and ball, shots, astra_endings when only their last step's code changed); every other stage needs its own evidence (docs/PIPELINE.md "Fingerprints").

## Branches and review
"No non-reviewed code goes into main" (Scott, 2026-12-19).
- All work is committed on a branch (`git switch -c <name>` or a worktree) and pushed there (`git push -u origin <name>`).
- Before the merge, a **different agent** reviews the branch cold: give it the branch name, `git diff main...<branch>`
  and `meta/TIDY_CHECKLIST.md`, never the author's hand-back or rationale. It writes and commits
  `meta/reviews/<YYYY-MM-DD>-<branch>.md` on the branch (format: TIDY_CHECKLIST "Review record"). On "changes
  needed" the author fixes each finding or logs it in `meta/TASKS.md` with a reason, then the new head is reviewed.
- main only advances by `git merge --no-ff <branch> -m "Merge <branch>: <summary>" -m "Reviewed: meta/reviews/<file>.md"`,
  then `git push` from the main checkout (clean tree, merge checked out). Conflicts are resolved on the branch (merge
  main into it, re-review), never in the merge commit.
- Git hooks enforce it (`scripts/git-hooks/`; once per clone: `git config core.hooksPath scripts/git-hooks`): no
  direct commits on main; a push to main is refused unless each new first-parent commit is such a merge whose review
  approves the merged head, and `scripts/gate.sh` passes. Agents never use `--no-verify`; only Scott may.

## Rules
- **Finish the job without being asked (Scott, 2026-12-19).** Committing, pushing, merging (through "Branches and review" below), regression testing (`scripts/test.sh`, `scripts/gate.sh`) and every other quality measure here (structure tests, lint, the tidy rules below) are part of the normal way of working. Do them always, unprompted, and do not ask for confirmation. This does not lift the separate rules on paid Astra calls (cost gate, `--yes-astra`), on deleting data, or on re-recording baselines after an intended output change (that still needs Scott's OK).
- Only GPT 6.3 Astra can watch video. Claude must not try. Call Astra only through `pipeline/astra.py` (`astra.ask`); `meta/ASTRA.md` explains why (the old `codex exec` template there loses frames). Claude CAN inspect still frames (PNG/JPG) itself.
- OpenAI credits are scarce (refresh every 5 h). Astra does ONLY work that needs video understanding: no coding, no file reading. Cache every Astra response under `work/<match>/astra/` and never re-request a cached answer. Anything that feeds a cache key (prompt text, the frozen `KEY_FLAGS` string in `astra.py`, the exec script) changes every key: never edit it in place. `CODEX_FLAGS` (the flags codex is actually given) is not in the key.
- The source video and derived media live in `assets/` and `work/` (gitignored). Real match folders `data/<m>/` are local only (gitignored; the repo carries `data/synthetic/`). Everything else is in git; commit with explicit paths.
- The GitHub repo is public on purpose. Earlier commits hold court7's real data and player names in history; Scott decided (2026-12-19) this is fine and it is not to be rewritten. `data/` is gitignored for tidiness, not secrecy.
- Match-specific facts (paths, prompt descriptors, overrides, canonical changeovers) live in `data/<m>/match_config.json`, read via `pipeline/config.py`. Line-ups and changeovers come from players.json; do not hard-code times, ids or camera pixel boxes in stage code.
- Match structure (warm-up / match / practice, best-of, the result) comes from the players, in match_config `phases`; never infer it, and never score play after the match ended. Partners can rotate and ends need not follow the official change-of-ends rule: check who partners whom with a still at each set start. (court7's facts: README "Data quality, honestly".)
- Tests must not pin values from real-match outputs (they change on every fuse improvement). Test invariants on real data; pin exact values only on synthetic fixtures.
- Browser video QA (Playwright recording, then Astra watches the WebM): recipe and who does which step in `docs/WEB.md` "Browser video inspection".

## Tidy little and often
The 2026-12-17 tidy-up took a day and ~30 agents to undo one day of features added to the nearest file
(`meta/sessions/2026-12-17-tidy-up.md`). Structure is part of every change, not a later clean-up.
- **Refactor first, then the feature.** If a feature would add a second responsibility to a file, or push it
  over its size budget (the structure tests in `scripts/test.sh` say), first split or extract
  (behaviour-preserving: gates identical, its own commit), then add the feature.
- **Definition of done** for every change; the orchestrator pastes it into every agent brief and does not
  merge a hand-back that does not answer it:
  1. Did you extend an existing module or create a new one, and why? Does any file now have a second
     responsibility?
  2. Did you grep for an existing helper, constant or rule before writing one? Are new constants, paths and
     vocabularies in their owner module (`meta/TIDY_CHECKLIST.md` §2)?
  3. Did any allowlist in the structure tests grow? Why is that right?
  4. Docs, `meta/TASKS.md` and the LOGBOOK updated for what changed?
  5. `scripts/test.sh` passes; for pipeline/web/Astra changes also `scripts/gate.sh` from a clean tree: identical, or every difference explained as intended.
- **Orchestrator reviews shape, not only results.** On every merge read the diffstat: a file that grew by
  more than ~100 lines, a new import across layers, a new file in the wrong layer go back to the agent.
- **Keep the baselines current.** After an intended output change (with Scott's OK), re-record the golden,
  UI and Astra baselines in the same session, so the next refactor has a valid gate.
- **A tidy slice at the end of every session**, and after ~10 commits past the `tidy-checkpoint` tag: one
  fresh-eyes reviewer on `git diff tidy-checkpoint..HEAD` with `meta/TIDY_CHECKLIST.md`, fix what preserves
  behaviour (on a branch, merged as in "Branches and review"), log the rest to TASKS, move the tag. About
  15 minutes; never a day. A hook reminds you (`.claude/settings.json`).

## Lessons learned the hard way (append new ones to the matching group)

### Astra delivery and cost
- In codex code mode an MCP frame reaches the model only if the exec script calls `image(block)` on it. `exec` silently drops frames beyond `max_output_tokens` (default 10k), yields after 30 s (the model may then answer from partial data), and rejects any output over 64 MiB. Base64 PNG is ~230 KB per frame at res 240 and ~320 KB per 838x240 frame, so high-res calls are limited by the cap (≤ ~178 frames), not tokens: measure the payload with local PNGs (`astra.ask(payload_est=...)`) and black out irrelevant areas (matte) to shrink PNGs. Always go through `pipeline/astra.py`, which handles all of this.
- The codex event log shows the frames `video_view` FETCHED, not what exec forwarded (exp 4: 360/360 fetched, 103 of 180 s seen). Input tokens tell: good answers have >= 1.2x (px/1000 + 25) per frame above the ~20k overhead. `astra.verify_delivery` checks both; never trust `frames_complete` alone.
- Before trusting an Astra answer, read its `notes`. It says when footage was missing ("only the first 17.5 s were visible"), and the call still returns exit code 0.
- Astra can return `frames_complete=false` / "pagination error" with exit code 0 when the exec script stops after one page. `pipeline/astra_annotate.py run` moves such answers to `work/<m>/astra/rejected/` and asks again; never merge them.
- Each call costs ~23k input tokens of fixed overhead (2 requests × 11.6k, never cached across runs). Batch up to ~180 s per call (fps 1, res 240, + audio ≈ 51k tokens) rather than many small calls.

### Astra accuracy
- Astra times hits from the audio "pock" (±0.1–0.25 s even at fps 1–2). In the 360p10 proxy the audio lags the picture by ~0.1 s. Hitter attribution by clothing and side was reliable; shot type at fps ≤ 2 is not.
- Two calls on the same seconds (chunk overlaps) name the same hitter only ~70 % of the time, and one call's times can be 6 s off. Merge by time with one owner per rally (`astra_merge.py`), keep both candidates when they disagree, never splice at a midpoint.
- The 1 fps pass (annotations.json) has phantom hits after the real end of some rallies: 17 % of the "last hit" windows began after the point was over, and an unwarned prompt made Astra invent an ending. Always give the model an "already over / not visible" escape and check it.
- About 1 in 10 Astra hits is a phantom (no racket contact within 0.5 s), mostly dead-ball; Astra's hit confidence is the best cue. Audit hits over ±0.8 s (`pipeline/hits_audit.py sheets`), not a short window around one time estimate. Details: `docs/PIPELINE.md` fuse step 3, "Phantom hits" and "The audit".
- Point winners are weak labels. Game-scoring consistency (`games[].verdict` in annotations.json) is a free accuracy proxy. Complete games whose winners fit padel scoring: 4/30 in the first full 1 fps run, 3/29 for annotations.json after the re-merge, 11/29 for the 4 fps endings pass (`data/<m>/astra/endings.json`; 10/29 after the redo of the "already over" windows). Use endings.json over annotations.json `winner_team`; fuse combines both in the score model.

### Data and environment
- Source audio is 8 kHz mono and picks up the WHOLE hall (other courts): local audio onsets do not track our court's hits (r≈0.04 with on-court motion). Never use them alone for hit timing, and do not snap hit times to them; confirm visually.
- torch on this busy 8-core box: call `torch.set_num_threads(4)`; the default 8 threads under load ran ~15x slower.
- ffmpeg frame labels: trust the burned-in `drawtext %{pts}` label, not the requested `-ss` (`meta/ENVIRONMENT.md` "Gotchas").

### Ball overlay and QA
- For ball overlay changes, benchmark the actual marker at proxy frame times with `node scripts/ball-bench.mjs data/<match>` (`docs/BALL_BENCH.md`, incl. its rules for overlay changes). A one-frame timing error matters.
- AI image labellers miss small far-court balls in single stills: a k±1 frame audit agreed with the human on 1/46 frames, ±1 s path strips on 41/46. Always give labellers path context.
- Per-frame overlay accuracy and the 3D flight accuracy behind the stats are different things. Measure the one that matters for the goal.
