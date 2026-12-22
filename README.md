# Padel Video Coach

Turns one fixed-camera padel match recording (court system footage, ~90 min) into an interactive
analysis app. A Python pipeline (local computer vision plus a few batched calls to the GPT 6.3
Astra video model) writes one canonical file, `data/<match>/match.json`. A build-free web app
reads that file and gives you condensed playback with a rally timeline, ball/player overlays, a
court minimap, per-player stats, a plain-English match report, and views for serves, heatmaps,
shots, momentum and a 3D rally replay. Every number can be clicked to play the clips behind it.
Your corrections go into `overrides.json` on top of the pipeline output, so you never need to
re-run the pipeline to fix the data. The first match, `court7_2026-12-16` (Court 7, 16 Dec 2026),
is fully processed.

## Quick start

```bash
node src/server.js          # http://localhost:3000   (no npm install: no dependencies)
PORT=3001 node src/server.js
scripts/test.sh             # every suite: node, python (.venv), match.json validation; -v for output
scripts/gate.sh             # every regression gate (clean tree, test.sh, golden, UI, Astra cache), summary table

# or in Docker (homeserver): the same image runs the app and the pipeline
docker compose up -d web                            # http://localhost:3000, restarts with the machine
docker compose run --rm pipeline scripts/test.sh    # any pipeline/test command, at low CPU priority
```

Setup (once): Node >= 22, Python 3.12 in `.venv` from `requirements.txt` (only the pipeline and
the Python tests need it), ffmpeg, and Playwright with its Chromium in `~/browser-tools` (browser
QA and UI snapshots only). The commands are in [meta/ENVIRONMENT.md](meta/ENVIRONMENT.md#setup).
The Docker image has all of it except Playwright (host-only):
[meta/ENVIRONMENT.md "Docker"](meta/ENVIRONMENT.md#docker-homeserver-since-2026-12-19).

- `node src/server.js` binds to **127.0.0.1**. In WSL2, a Windows browser normally reaches it at
  `http://localhost:3000` through WSL's localhost forwarding. If that does not work,
  `HOST=0.0.0.0 node src/server.js` and open the WSL IP. This exposes `data/` and `work/` to
  your LAN, and lets LAN devices save (docs/WEB.md "Who may write").
- The Docker `web` service sets `HOST=0.0.0.0` with host networking: on homeserver the app is usable from
  any device on the LAN and the tailnet, phone included: corrections, uploads and the Add match wizard
  (writes: [docs/WEB.md "Who may write"](docs/WEB.md#who-may-write)). On homeserver the container holds
  :3000, so a host `node src/server.js` needs `PORT=3001`.
- The video is the 720p proxy in `work/proxy/` (gitignored, on this machine). Without it the app
  runs on a simulated clock and shows a "No video yet" note.
- Deep links: `?match=<id>&view=<tab>&t=<seconds>&rally=R042&playlist=best`.
- `?` in the app shows every shortcut. `window.padel` in the console exposes the loaded match.

## Tour of the tabs

| Tab | What it is for |
|---|---|
| **Viewer** | Video with **condensed mode** (C: dead time cut, only rallies), a **rally ribbon** (one block per rally, coloured by the winning pair; hatched = unsure, green foot = verified by you), overlays (court lines, player boxes, labels, ball trail, bounces, hits; keys 1–6), a top-down **minimap**, a filter bar, and a rally card where you can correct the result. |
| **Insights** | The match report: score by set, key takeaways, strengths and things to work on per player, partner findings. Every finding is a statistical test (Benjamini–Hochberg, q = 0.1), and ▶ plays its clips. |
| **Review** | Review queue: check points quickly with the keyboard (points I lost, my errors, unsure winners, pipeline-flagged). Your answers go to `overrides.json`. |
| **Stats** | Partnership table plus a comparison table of 52 metrics for P1–P4 (▲/▼ only where significant), shot mix, small multiples, CSV export. |
| **Player card** | One printable page per player: key stats against the match average, strengths and weaknesses, heatmap, serve map, error map. |
| **Rally replay** | Animated 3D replay of the rally at the playhead, synced to the video. Camera presets (incl. the real camera's view) on keys 1–4. Dashed = physics-filled ball. |
| **Shot explorer** | Every shot's ball flight on one court. Filter by hitter, phase, contact zone, type and outcome. Play one shot or all of them. |
| **Serves** | Serve contact → bounce per server and box, T/body/wide, 1σ ellipses, bounce density, consistency table. |
| **Heatmaps** | Position heatmaps per player (mirrored / split by end / as filmed) with zone-time split. |
| **Rallies** | Sortable, filterable table of every rally, length histograms, CSV. Click a row to play it. |
| **Momentum** | Point-differential step chart per line-up, with runs, biggest leads and lead changes. |
| **Highlights** | Ready-made reels (longest rallies, best points, comebacks, winners per player). "Play reel" or "Copy link". |
| **Pipeline** | The worker's job for the match (state, stage, % and ETA, what it needs from you, the last error and log, retry / cancel), then stage states, coverage, Astra usage and calibration (`/api/status`). |

**Header:** the match switcher lists every match, including those still being added (they open the
wizard), and **+ Add match** opens the wizard.

**Add match wizard** (`/wizard.html`, works on a phone): upload the video (resumable: pick the same
file again after a drop), then follow the match through the worker's steps. Cards marked "Needs you":
calibration (opens the calibration page), the match facts (warm-up end, match start and end, best of,
final set, result, practice after; "Use video time" buttons next to the video), the players (a still
of each, confirm who is who and type the names), and the Astra approval (one tap; shows calls, tokens,
rough dollars). Then "Open the match". Reopening the wizard for a match shows where it is
([docs/WEB.md](docs/WEB.md#add-match-wizard)).

**Key shortcuts (Viewer):** Space/K play · ←/→ ±5 s · J/L ±10 s · ,/. frame · ↑/↓ speed ·
S 0.25× slow-mo · N/P next/previous rally · C condensed/full · A/B set the rally winner ·
1–6 overlays · M mute · F fullscreen · Esc clear a clip playlist · ? help.
**Review queue:** 1/2 winner pair · E/F unforced/forced error by the last hitter · W winner by
the last hitter · X not a point · H+1–4 set the last hitter · U skip · Z undo · R whole rally.
Full list: [docs/WEB.md](docs/WEB.md#keyboard-shortcuts).

## How it works

```
assets/<video>.mp4  (1080p50, gitignored)
   │  pipeline/run.py   (Python 3.12, CPU only; each stage cached on disk, rerunnable alone)
   │
   ├─ proxy ─ calibrate ─ activity ─ players ─ rallies_local            LOCAL CV (free)
   ├─ astra_overview ─ astra_annotate ─ astra_merge ─ astra_endings      ASTRA (video model, paid)
   ├─ ball ─ shots (need Astra rally windows + hit times)                LOCAL CV
   └─ fuse (+ score_model HMM)  ──►  data/<match>/match.json + tracks.json   (docs/SCHEMA.md)
                                          │   + overrides.json (your corrections)
                                          ▼
               src/server.js  ──►  web/ (vanilla ES modules; analyses run in the browser)
```

- **Local CV** does everything that needs pixels and geometry: the court homography and 3D camera
  ([CALIBRATION](docs/CALIBRATION.md)), player detection, tracking and identity at 5 Hz
  ([PLAYERS](docs/PLAYERS.md)), the ball tracker (candidate detection, a small CNN verifier, 3D
  ballistic flight fitting; [BALL](docs/BALL.md)), shot types from ball and pose features
  (`shots`), activity and in-play windows. Run order (`run.py`): proxy, calibrate, activity,
  astra_overview, players, rallies_local, astra_annotate, astra_merge, ball, shots, astra_endings,
  fuse.
- **GPT 6.3 Astra** does only what needs *understanding video over time*: rally boundaries,
  server, every hit with its time and hitter, the ending, and who won the point (a 1 fps
  full-match pass, a 4 fps endings pass, targeted adjudication). CV cannot reliably tell a point's
  end or winner from one camera, and Astra cannot track a ball frame by frame. Astra credits are
  scarce, so every answer is cached forever.
- **fuse** joins them. It picks the hitter within the team from ball contact and positions,
  combines the winner evidence with a padel-scoring HMM to get winners with confidences and
  `score_before`, and trims post-point hits ([PIPELINE](docs/PIPELINE.md#fuse)). Its report is
  `work/<match>/fuse_report.md`.

## Data quality, honestly

On `court7_2026-12-16`: warm-up, then a best-of-3 match that **P1+P2 (team A) won 6-3, 7-5**, then
about 25 minutes of unscored practice with the partners swapped (P1+P4 vs P2+P3). Ends swapped
only at set breaks. 195 rallies (125 in the match, 70 in practice), 1307 shots. The session's
phases come from the players (`phases` in `match_config.json`); practice rallies play in the
Viewer but are not points and do not enter any stat. (A "set 3" that the pipeline once
reconstructed was this practice.)

Figures below are as of 2026-12-17 (tidy-up branch), with their source in brackets.

**Reliable**
- **Rally segmentation**: start/end of every rally. Adjudication found no missed points.
- **Player tracking**: all 4 players positioned in **89 %** of on-court time (99 % for at least
  3). Identity was verified by eye at 24 random times and after each changeover.
- **Hitter's team**: Astra and the player tracks agree on the hitter's end/team for every hit.
  The exact player within the team is weaker (two Astra calls agree ~71 %; fuse corrects it with
  ball contact).

**Weaker, treat with care**
- **Point winners** come from a model posterior: median confidence **0.99**, 101 of the 123 match
  rallies with a winner above 0.9 (`rallies[].prov.winner_team.confidence` in
  `data/court7_2026-12-16/match.json`). The result the players gave (A won 2-0) is a hard
  constraint; each set's evidence alone also prefers A (`work/<match>/fuse_report.md`, "Phases").
  Only 18 of 21 games are fully explained by the observed rallies (same report, "Score model").
  Unsure rallies are hatched on the ribbon.
- **Ball, video overlay**: the marker is on a visible ball (within 24 source px) on **97.8 %**
  (95 % interval 95.8–98.8) of the blind TEST frames, and drawn on 6 of 60 frames without a ball
  ([BALL_BENCH](docs/BALL_BENCH.md), session report `meta/sessions/2026-12-17-ball-overlay-blind-benchmark.md`).
- **Ball, 3D flights** (what the stats use; last measured on tracker v3, [BALL](docs/BALL.md#accuracy)):
  of 120 random confident (conf ≥ 0.5) positions, 68 % are clearly on the ball and 87 % on it or
  plausibly so. Contacts at conf ≥ 0.5 are 95 % right (58 of 61). 47 % of play time has a
  confident position; the rest is physics fill, drawn dashed.
- **Shot types** (bandeja, víbora, lob, ...): the local classifier (`pipeline/shots.py`, stage
  `shots`) gets 43 of 55 hand labels right against Astra's 28 (11 of 16 vs 5 of 16 on the
  validation split; [PIPELINE](docs/PIPELINE.md#shots)). fuse uses its type when its confidence
  is at least 0.3, else Astra's. Still weak: treat per-type stats with care.
- **Walls** (glass/fence contacts) are hints only: most are not visible to the camera.

**Fixing the data** (never re-runs the pipeline): use the **Review** tab (keys above), or the
Viewer's rally card ("Who won?", A/B keys, end reason), or rename players in the Viewer's Players
panel. Edits are applied at once (score re-tallied, stats and Insights recomputed) and saved to
`data/<match>/overrides.json`, a JSON merge-patch over `match.json`
([SCHEMA §12](docs/SCHEMA.md#12-overridesjson-human-corrections)). You can also edit that file by
hand. Analyses then use your verdicts (`verified`, `not_a_point`, `error_type`, `last_hitter`).
If you re-run fuse and it adds or removes rallies, the rally ids shift, and stale override keys
show as warnings.

## Changing things

| I want to change… | Edit |
|---|---|
| Court zones (net < 4.5 m, no-man's land, back) | `ZONES` in `web/js/config.js` (and `ZONES` in `pipeline/schema.py` to match) |
| Team / player colours | `TEAM_COLOURS`, `PLAYER_COLOURS` in `web/js/config.js`; per player: `players.P1.colour` in `overrides.json`; CSS tokens at the top of `web/css/app.css` |
| Player names / team names | Click a name in the Viewer's Players panel, or `players.P1.name` / `match.teams.A.name` in `data/<match>/overrides.json`; defaults `TEAM_NAMES` in `config.js` |
| Condensed playback padding, confidence thresholds | `PLAYBACK`, `CONFIDENCE` in `web/js/config.js` |
| Analysis thresholds (serve T/wide, unforced-error rule, sprint speed, heatmap cell, …) | `DEFAULTS` in `web/js/analyses/settings.js`, or override with `export const ANALYSIS = {...}` in `config.js` |
| Insights settings (FDR q, min samples, number of takeaways, per-rule constants) | `DEFAULTS` in `web/js/insights/settings.js`, or `export const INSIGHTS = {...}` in `config.js` |
| Add an analysis | New `web/js/analyses/<id>.js` + list it in `analyses/index.js`; Stats row in `comparison.js` ([ANALYSES](docs/ANALYSES.md#add-an-analysis)) |
| Add a view / tab | New `web/js/views/<id>.js` + `web/js/views/registry.js` (order = tab order) ([ANALYSES](docs/ANALYSES.md#add-a-view), [WEB](docs/WEB.md#adding-a-view)) |
| Add an overlay layer | `LAYERS` in `web/js/viewer/overlay.js` ([WEB](docs/WEB.md#adding-an-overlay-layer)) |
| Add an Insights rule | `web/js/insights/rules/*.js` + `rules/index.js` + its `minN` in `insights/settings.js` ([ANALYSES](docs/ANALYSES.md#insights-engine)) |
| Scoring rules (tally, golden point / advantage) | `web/js/score.js` and `pipeline/score.py` (parity-tested; change both); score inference: `pipeline/score_model.py` |
| Keyboard shortcuts | `web/js/viewer/keyboard.js` (Viewer), `web/js/views/review.js`, `web/js/views/replay.js` |
| Astra prompts | Templates in `pipeline/prompts/`, copied per match to `data/<match>/astra/prompts/` by `run.py new` (edit the per-match copy for one match); player clothing descriptors: `players` in `data/<match>/match_config.json` |
| Match-specific facts (paths, changeovers, descriptors) | `data/<match>/match_config.json` (read via `pipeline/config.py`) |
| Data model | `docs/SCHEMA.md`, `pipeline/model.py` (writer/validator; facade over `schema.py`, `geometry.py`, `overrides.py`, `validation.py`), `web/js/model.js` (loader) |

## Process a new match

```bash
python3 pipeline/run.py new --video /path/to/Court7___DD-MM-YYYY___....mp4
python3 pipeline/run.py all --match <id> --no-astra   # free: local stages only
python3 pipeline/run.py all --match <id>              # + Astra: prints calls/tokens, asks y/N
python3 pipeline/run.py status --match <id>           # or the app's Pipeline tab
```

- `new` probes the video, writes `data/<id>/match_config.json`, makes the proxies (one decode of
  the source) and a player-free background still, and **tries to reuse an earlier calibration** if the
  camera is in the same position (≤ 3 px RMS, or ≤ 6 px "nudged"). If that fails, click the court
  landmarks at `http://localhost:3000/calibrate.html?match=<id>` and run `run.py calibrate --match <id>`
  ([CALIBRATION](docs/CALIBRATION.md#new-match)).
- **Cost gate**: before any Astra stage, `all` prints the expected calls and input tokens (about 52
  calls / 2.9M tokens for 90 minutes, minus cached answers) and waits for a "y". Without a
  terminal it stops (exit 2). `--yes-astra` skips the question, so only use it on purpose.
- `--no-astra` gives rallies from local CV only, with no shots, servers, winners or scores.
- CV stages are slow on this CPU (players ~1.6 h, ball 2–4 h) and resumable. Details:
  [PIPELINE](docs/PIPELINE.md#process-a-new-match).
- Unattended: the `worker` service runs these one match at a time and pushes to Scott's phone when a
  match needs him (calibration, players, facts, the Astra approval) or is done ([WORKER](docs/WORKER.md)).
  From the browser: **+ Add match** (the Add match wizard) uploads the video and answers what the worker asks.

## Astra usage (court7)

As of 2026-12-17, `python3 pipeline/run.py status --match court7_2026-12-16` (totals of
`meta/ASTRA_USAGE.md`): **81 calls**, **4.40M input tokens** (1.11M of them cached) and **150k
output tokens**. The big items (SUMMARY rows of the ledger): experiments ~0.26M, full-match
annotation 1.76M, endings pass 1.23M + redo 0.28M, adjudication 0.18M + round 2 0.52M, app visual
QA 0.11M. The ledger is the current source.

Raw answers are cached in `work/court7_2026-12-16/astra/` (gitignored; never delete it). The
merged results are in `data/court7_2026-12-16/astra/` (local only, gitignored like all real match data: `annotations.json`,
`endings.json`, `adjudication.json`, `overview.json`, `chunks.json`). The pipeline never
re-requests a cached answer, so re-running anything on this match costs no credits. See
[meta/ASTRA.md](meta/ASTRA.md) for what the model can and cannot do and the recipe.

## Repo map

| Path | What |
|---|---|
| `src/server.js` | Dependency-free static + API server (range requests, overrides PUT/PATCH, `/api/status`) |
| `web/` | The app: `index.html`, `calibrate.html`, `js/` (viewer, views, analyses, insights), `css/` |
| `pipeline/` | Python stages, `run.py` orchestrator, packages `fusion/` and `player_tracking/`, `prompts/` (Astra templates), `models/` (ball verifier weights). Layout: [AGENTS.md](AGENTS.md#layout) |
| `tools/ball/` | Ball research tools (`python -m tools.ball.<name>`: check sheets, labels, diagnosis, verifier training); the pipeline never imports them |
| `data/<match>/` | Match outputs, local only (gitignored; the repo carries `data/synthetic/`): `match.json`, `tracks.json`, `match_config.json`, calibration, merged Astra results, `overrides.json` once you correct something |
| `work/<match>/` | Regenerable stage outputs, raw Astra cache, proxies (gitignored) |
| `assets/` | Source videos (gitignored) |
| `docs/` | [PIPELINE](docs/PIPELINE.md), [SCHEMA](docs/SCHEMA.md), [WEB](docs/WEB.md), [ANALYSES](docs/ANALYSES.md), [BALL](docs/BALL.md), [BALL_BENCH](docs/BALL_BENCH.md), [PLAYERS](docs/PLAYERS.md), [CALIBRATION](docs/CALIBRATION.md) |
| `tests/` | Node and Python suites, run by `scripts/test.sh`; `tests/structure/` holds the structural fitness tests ([docs/PIPELINE.md](docs/PIPELINE.md#structural-fitness-tests)) |
| `scripts/` | `gate.sh` (every regression gate), `test.sh` (all tests), `golden.sh` (pipeline/analysis regression check), `ui-snapshots.mjs` (UI regression check), `ball-bench.mjs` + `ballbench-lib.mjs` + `ball-marker.mjs` (ball overlay benchmark), `browser.cjs` (Playwright helper), `bench_machine.py` (machine benchmark: times the heavy local stages on a slice of a processed match, estimates a full match), `lib/python.sh` (which Python the shell scripts use) |
| `meta/` | Project notes, listed below |

`meta/`: [PLAN](meta/PLAN.md) (architecture and decisions) · [TASKS](meta/TASKS.md) (what is
done and open) · [LOGBOOK](meta/LOGBOOK.md) (what was done overnight, by whom, with measured
results) · [IDEAS](meta/IDEAS.md) (feature backlog) · [reviews/](meta/reviews/) (adversarial
reviews and Astra's visual QA of the app) · [ASTRA](meta/ASTRA.md) /
[ASTRA_USAGE](meta/ASTRA_USAGE.md) · [ENVIRONMENT](meta/ENVIRONMENT.md) (setup, venv, CPU notes) ·
[PROTOTYPE_NOTES](meta/PROTOTYPE_NOTES.md) · [sessions/](meta/sessions/) (session reports and
transcripts) · [AGENTS.md](AGENTS.md) (rules and lessons learned for agents).
