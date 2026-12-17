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
```

- The server binds to **127.0.0.1**. In WSL2, a Windows browser normally reaches it at
  `http://localhost:3000` through WSL's localhost forwarding. If that does not work,
  `HOST=0.0.0.0 node src/server.js` and open the WSL IP. This exposes `data/` and `work/` to
  your LAN. Saving corrections still needs a loopback client.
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
| **Stats** | Partnership table plus a comparison table of ~35 metrics for P1–P4 (▲/▼ only where significant), shot mix, small multiples, CSV export. |
| **Player card** | One printable page per player: key stats against the match average, strengths and weaknesses, heatmap, serve map, error map. |
| **Rally replay** | Animated 3D replay of the rally at the playhead, synced to the video. Camera presets (incl. the real camera's view) on keys 1–4. Dashed = physics-filled ball. |
| **Shot explorer** | Every shot's ball flight on one court. Filter by hitter, phase, contact zone, type and outcome. Play one shot or all of them. |
| **Serves** | Serve contact → bounce per server and box, T/body/wide, 1σ ellipses, bounce density, consistency table. |
| **Heatmaps** | Position heatmaps per player (mirrored / split by end / as filmed) with zone-time split. |
| **Rallies** | Sortable, filterable table of every rally, length histograms, CSV. Click a row to play it. |
| **Momentum** | Point-differential step chart per line-up, with runs, biggest leads and lead changes. |
| **Highlights** | Ready-made reels (longest rallies, best points, comebacks, winners per player). "Play reel" or "Copy link". |
| **Pipeline** | Stage states, coverage, Astra usage and calibration for the match (`/api/status`). |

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
   ├─ ball (needs Astra rally windows + hit times)                       LOCAL CV
   └─ fuse (+ score_model HMM)  ──►  data/<match>/match.json + tracks.json   (docs/SCHEMA.md)
                                          │   + overrides.json (your corrections)
                                          ▼
               src/server.js  ──►  web/ (vanilla ES modules; analyses run in the browser)
```

- **Local CV** does everything that needs pixels and geometry: the court homography and 3D camera
  ([CALIBRATION](docs/CALIBRATION.md)), player detection, tracking and identity at 5 Hz
  ([PLAYERS](docs/PLAYERS.md)), the ball tracker (candidate detection, a small CNN verifier, 3D
  ballistic flight fitting; [BALL](docs/BALL.md)), activity and in-play windows.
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
about 25 minutes of unscored practice with the partners swapped (P1+P4 vs P2+P3). 195 rallies
(125 in the match, 70 in practice), 1307 shots. The session's phases come from the players
(`phases` in `match_config.json`); practice rallies play in the Viewer but are not points and do
not enter any stat.

**Reliable**
- **Rally segmentation**: start/end of every rally. Adjudication found no missed points.
- **Player tracking**: all 4 players positioned in **89 %** of on-court time (99 % for at least
  3). Identity was verified by eye at 24 random times and after each changeover.
- **Hitter's team**: Astra and the player tracks agree on the hitter's end/team for every hit.
  The exact player within the team is weaker (two Astra calls agree ~71 %; fuse corrects it with
  ball contact).

**Weaker, treat with care**
- **Point winners** come from a model posterior: median confidence **0.97**, 132 of 187 above 0.9.
  Set 1 on its own evidence is uncertain (A 0.64); the result the players gave (A won 2-0) and
  set 2 (A at 0.999) settle it as 6-3. Unsure rallies are hatched on the ribbon.
- **Ball**: ~70–80 % of confident (conf ≥ 0.5) positions are on the ball (68 % clearly, more
  plausibly). Bounces at conf ≥ 0.5 are 95 % right. About half of play time has a confident
  position. The rest is physics fill, drawn dashed.
- **Shot types** (bandeja, víbora, lob, ...) come from Astra at 1 fps and are weak (two calls
  agree on 2 of 3). A local classifier (`pipeline/shots.py`) was in progress at the time of writing.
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
| Court zones (net < 4.5 m, no-man's land, back) | `ZONES` in `web/js/config.js` (and `ZONES` in `pipeline/model.py` to match) |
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
| Data model | `docs/SCHEMA.md`, `pipeline/model.py` (writer/validator), `web/js/model.js` (loader) |

## Process a new match

```bash
python3 pipeline/run.py new --video /path/to/Court7___DD-MM-YYYY___....mp4
python3 pipeline/run.py all --match <id> --no-astra   # free: local stages only
python3 pipeline/run.py all --match <id>              # + Astra: prints calls/tokens, asks y/N
python3 pipeline/run.py status --match <id>           # or the app's Pipeline tab
```

- `new` probes the video, writes `data/<id>/match_config.json`, makes the proxies (~2× real
  time) and a player-free background still, and **tries to reuse an earlier calibration** if the
  camera is in the same position (≤ 3 px RMS, or ≤ 6 px "nudged"). If that fails, click the court
  landmarks at `http://localhost:3000/calibrate.html?match=<id>` and run `run.py calibrate --match <id>`
  ([CALIBRATION](docs/CALIBRATION.md#new-match)).
- **Cost gate**: before any Astra stage, `all` prints the expected calls and input tokens (about 52
  calls / 2.9M tokens for 90 minutes, minus cached answers) and waits for a "y". Without a
  terminal it stops (exit 2). `--yes-astra` skips the question, so only use it on purpose.
- `--no-astra` gives rallies from local CV only, with no shots, servers, winners or scores.
- CV stages are slow on this CPU (players ~1.6 h, ball 2–4 h) and resumable. Details:
  [PIPELINE](docs/PIPELINE.md#process-a-new-match).

## Astra usage tonight

From `meta/ASTRA_USAGE.md`: **73 calls**, **3.81M input tokens** (1.00M of them cached) and
**136k output tokens**, about 3.95M in all. Breakdown: experiments ~0.26M,
full-match annotation 1.76M, endings pass 1.51M, adjudication 0.18M, app visual QA 0.11M,
plus a 9k smoke test.

Raw answers are cached in `work/court7_2026-12-16/astra/` (gitignored; never delete it). The
merged results are committed in `data/court7_2026-12-16/astra/` (`annotations.json`,
`endings.json`, `adjudication.json`, `overview.json`, `chunks.json`). The pipeline never
re-requests a cached answer, so re-running anything on this match costs no credits. See
[meta/ASTRA.md](meta/ASTRA.md) for what the model can and cannot do and the recipe.

## Repo map

| Path | What |
|---|---|
| `src/server.js` | Dependency-free static + API server (range requests, overrides PUT/PATCH, `/api/status`) |
| `web/` | The app: `index.html`, `calibrate.html`, `js/` (viewer, views, analyses, insights), `css/` |
| `pipeline/` | Python stages, `run.py` orchestrator, `prompts/` (Astra templates), `models/` (ball verifier weights) |
| `data/<match>/` | Committed outputs: `match.json`, `tracks.json`, `match_config.json`, calibration, merged Astra results, `overrides.json` once you correct something |
| `work/<match>/` | Regenerable stage outputs, raw Astra cache, proxies (gitignored) |
| `assets/` | Source videos (gitignored) |
| `docs/` | [PIPELINE](docs/PIPELINE.md), [SCHEMA](docs/SCHEMA.md), [WEB](docs/WEB.md), [ANALYSES](docs/ANALYSES.md), [BALL](docs/BALL.md), [PLAYERS](docs/PLAYERS.md), [CALIBRATION](docs/CALIBRATION.md) |
| `tests/` | Node and Python suites, run by `scripts/test.sh` |
| `scripts/` | `test.sh` |
| `prototype/` | The earlier throwaway prototype. Reference only, nothing here depends on it |
| `meta/` | Project notes, listed below |

`meta/`: [PLAN](meta/PLAN.md) (architecture and decisions) · [TASKS](meta/TASKS.md) (what is
done and open) · [LOGBOOK](meta/LOGBOOK.md) (what was done overnight, by whom, with measured
results) · [IDEAS](meta/IDEAS.md) (feature backlog) · [reviews/](meta/reviews/) (adversarial
reviews and Astra's visual QA of the app) · [ASTRA](meta/ASTRA.md) /
[ASTRA_USAGE](meta/ASTRA_USAGE.md) · [ENVIRONMENT](meta/ENVIRONMENT.md) (venv, CPU notes) ·
[AGENTS.md](AGENTS.md) (rules and lessons learned for agents).
