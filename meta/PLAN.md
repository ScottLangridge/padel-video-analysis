# Plan: Padel Video Coach (proper version)

## Vision
Load a fixed-camera padel match recording and get:
- **Condensed playback** with warmup and dead time cut, a skippable rally timeline (one block per rally, coloured by the team that won it).
- **Overlays** on the video: ball trail, bounce markers, player positions/IDs, hit markers.
- **Court minimap** (top-down) synced to the video.
- **Stats** for all 4 players and a comparison table: hits, % in, out left/right/back/net, court-zone time (net / no-man's-land / back), distance run, serve stats, rally length, winners/errors, and more.
- **Dedicated views**: serve overlay + bounce heatmap, position heatmaps, shot-placement maps, rally explorer, momentum graph.

## Architecture (decisions)

Two halves joined by one canonical data model:

```
assets/<video>.mp4
   │  pipeline/ (Python 3.12, .venv, CPU-only)
   ▼
work/<match_id>/        ← cached, regenerable stage outputs (gitignored)
   proxy/  activity.csv  calibration.json  players_raw.parquet  ball_raw.csv
   astra/<chunk>.json   (raw Astra annotations, NEVER re-requested if present)
   ▼
data/<match_id>/match.json   ← THE canonical model (schema: docs/SCHEMA.md)
   ▼
web/ (static app, served by src/server.js; vanilla JS ES modules, no build step)
   analysis plugins compute stats from match.json in the browser
```

### Principles
1. **Stages are idempotent and cached.** Each stage reads inputs, writes one output, and skips if the output is newer. `pipeline/run.py <stage>` runs a stage or everything.
2. **Astra output is cached forever** in `work/<match>/astra/`. Every call is logged in `meta/ASTRA_USAGE.md`. A raw response is never thrown away.
3. **Canonical model = events + tracks in court coordinates** (metres, origin at the court centre, x across the width (10 m), y along the length (20 m)) plus pixel coordinates for overlays. Analyses are pure functions over the model, so new stats are cheap to add.
4. **Analysis plugins** (`web/js/analyses/*.js`): each exports `{id, title, compute(match) -> result, render(el, result)}`. Adding a stat means adding one file.
5. **Flexible UI**: config in one place (`web/js/config.js`: colours, zone boundaries, team names, player names). Player names are editable in the UI and persisted to localStorage plus an optional `data/<match>/overrides.json`.
6. **Human correction layer**: `overrides.json` can fix rally winners, player IDs, etc. It is applied on top of the pipeline output, so the user can fix mistakes without re-running anything.

### Division of labour
- **Local CV (free, slow, CPU)**: player detection+tracking (YOLO + ByteTrack at 10 fps on 360p/720p), court homography, ball candidate detection, audio onsets (hits/bounces), activity → rally candidate windows.
- **Claude subagents**: all code, all still-image inspection (court calibration from a frame, QA of overlays from screenshots).
- **Astra (scarce)**: only what needs *video* understanding: per-rally semantic annotation (rally start/end, server, sequence of hits with hitter, bounce/outcome, out direction, point winner), plus spot validation of CV tracks. Batched, low-res, low-fps, structured JSON.

## Phases
0. Setup: env, proxies, research, prototype review (prototype = reference only, never seed or assumption)  ← in progress
1. Data model + schema doc + calibration + activity-based rally candidates
2. Astra experiments (tiny): measure cost/accuracy on 1–2 rallies, settle the prompt + sampling recipe
3. CV tracking: players (full match), ball (best effort)
4. Astra batch annotation of all rallies (within budget, chunked, resumable)
5. Fusion → match.json (events + tracks, court coords)
6. Web app: viewer + timeline + overlays + minimap
7. Analyses + dedicated views (serve view, heatmaps, comparison table, ...)
8. QA loop: Astra watches recordings of the app (AGENTS.md skill) sparingly; Claude QA via screenshots
9. Polish, docs, keep iterating on features until the goal is met

## Quality process (user directive, 00:55)
- Rewrites are encouraged when a better approach appears (e.g. a more accurate ball-tracking method), even if it means rewriting large parts of the code.
- Build quality in: after each major component, an **adversarial reviewer** subagent (fresh context, given the code, not my conclusion) hunts for bugs, bad abstractions and inaccuracy. Findings go to TASKS.md.
- Measure accuracy against a ground-truth set wherever possible, so "better" is a number, not a feeling.
