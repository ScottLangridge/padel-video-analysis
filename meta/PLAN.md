# Plan: Padel Video Coach

## Vision
Load a fixed-camera padel match recording and get:
- **Condensed playback** with warmup and dead time cut, a skippable rally timeline (one block per rally, coloured by the team that won it).
- **Overlays** on the video: ball trail, bounce markers, player positions/IDs, hit markers.
- **Court minimap** (top-down) synced to the video.
- **Stats** for all 4 players and a comparison table: hits, % in, out left/right/back/net, court-zone time (net / no-man's-land / back), distance run, serve stats, rally length, winners/errors, and more.
- **Dedicated views**: serve overlay + bounce heatmap, position heatmaps, shot-placement maps, rally explorer, momentum graph.

## Architecture (as built)

Two halves joined by one canonical data model. Flow diagram: README "How it works"; stage details: docs/PIPELINE.md.

```
assets/<video>.mp4 (source, gitignored)
   │  pipeline/run.py: stages in order, each cached on disk (missing / stale / fresh)
   ▼
work/<match>/      regenerable stage outputs (gitignored): proxies, players/ + players.json,
                   rallies_local.json, ball/ + ball.json, shots/ + shots.json, astra/ (raw Astra answers,
                   never re-requested), fuse_report.md
data/<match>/      local only: match_config.json, calibration.json, astra/ (merged Astra results),
                   labels/, match.json + tracks.json (fuse output), overrides.json (human corrections)
   ▼
src/server.js → web/ (vanilla ES modules, no build step; analyses run in a Web Worker)
```

### Pipeline (Python 3.12, CPU only)
- **Stages** (`orchestrator/stage_table.py` `stages()`, in order): proxy, calibrate, activity, astra_overview, players, rallies_local,
  astra_annotate, astra_merge, ball, shots, astra_endings, fuse. Kinds: `local` (free), `astra` (paid; runs only
  when its output is missing, after a cost estimate and the user's yes), `needs_astra` (local but reads Astra
  output; skipped by `--no-astra`). CLI: `run.py new | calibrate | all [--no-astra] | status`, or `--stage S`.
- **Local CV**: calibration (homography + 3D camera with lens model), player detection/tracking/identity at
  5 Hz with own court-space tracklets (`players.py` → `player_tracking/`, OpenVINO YOLO), ball candidates +
  CNN verifier + 3D ballistic flights + an image-space track for the overlay (`ball.py` → `ball_*`), shot
  types from ball and pose features (`shots.py`), an in-play score for rally windows without Astra
  (`rallies_local.py`). Audio is not used for timing (hall-wide 8 kHz).
- **Astra** (only through `astra.py`, every answer cached and logged): a 1 fps full-match pass in 180 s
  chunks (`astra_annotate` + deterministic `astra_merge`), a 4 fps endings pass (`astra_endings`), targeted
  adjudication (`astra_adjudicate`); shared run loop in `astra_job.py`.
- **fuse** (`fuse.py` → `fusion/`): joins everything into match.json + tracks.json; picks the hitter within
  the team, trims post-point and phantom hits, and infers winners, confidences and `score_before` with a
  padel-scoring HMM (`score_model.py`). Deterministic; no Astra, no detector.
- **Match-specific facts** come from `data/<m>/match_config.json` via `config.py`; the session structure
  (`phases`) comes from the players and is never inferred.

### Data model
- `match.json` (`padel-match/3`) + `tracks.json` sidecar (`padel-tracks/1`): events and tracks in court
  metres (origin at the court centre, x across the 10 m width, y along the 20 m length) plus pixels for the
  overlays, with provenance and confidence per field. Spec: docs/SCHEMA.md. Writer/validator:
  `pipeline/model.py` (facade over `schema.py`, `geometry.py`, `overrides.py`, `validation.py`); browser
  loader: `web/js/model.js`, parity-tested.
- `overrides.json` (`padel-overrides/1`): a JSON merge-patch of human corrections applied on top by both
  loaders, so the user fixes data without re-running the pipeline.

### Web app
- `src/server.js`: dependency-free static + API server (range requests, overrides PUT/PATCH, `/api/status`).
- `web/js/`: `viewer/` (video, condensed playback, overlay, timeline, minimap), `views/` (one module per tab,
  `views/registry.js` = tab order; shared parts in `views/kit/`), `ui/` (shell), `analyses/` (pure plugins
  `{id, title, description, needs?, compute(match, opts?, ctx?)}`, run in a Web Worker; 22 registered),
  `insights/` (statistical rules engine, Benjamini–Hochberg), `score.js` (tally, parity with
  `pipeline/score.py`), `config.js` (colours, zones, names: one place). docs/WEB.md, docs/ANALYSES.md.

### Division of labour
- **Local CV (free, slow, CPU)**: everything that needs pixels and geometry (above).
- **Claude subagents**: all code, all still-image inspection (calibration, QA of overlays from screenshots),
  labelling with path context.
- **Astra (scarce)**: only what needs *video* understanding: rally boundaries, server, hits with hitter, the
  ending and the point winner, adjudication of doubtful rallies, and QA of browser recordings.

### Regression gates
`scripts/test.sh` (every suite), `scripts/golden.sh check` (recomputable pipeline outputs, every analysis,
the ball bench: byte-identical to a baseline), `node scripts/ui-snapshots.mjs check` (DOM text, console,
screenshots), `tests/pipeline/test_astra_cache.py --check` (Astra cache keys and calls, zero credits);
`scripts/gate.sh` runs them all. test.sh includes the structural fitness tests (`tests/structure/`, ratchets on
file size, layering, artefact owners, tracked sources, court facts, complexity). When each must pass: AGENTS.md
"Regression gates".

## Phases
0. Setup: env, proxies, research, prototype review (prototype = reference only): done
1. Data model + schema doc + calibration + activity-based rally candidates: done (rally windows now come from Astra, or from `rallies_local` without it)
2. Astra experiments: done (recipe: 180 s chunks, fps 1, res 240 + audio; meta/ASTRA.md)
3. CV tracking, players (full match) and ball: done (ball overlay v4: 97.8 % on the blind TEST set)
4. Astra batch annotation of all rallies: done (plus the endings pass and two adjudication rounds)
5. Fusion → match.json: done (score-model HMM)
6. Web app (viewer, timeline, overlays, minimap): done
7. Analyses + dedicated views: done
8. QA loop (Astra watches browser recordings sparingly; Claude QA via screenshots): done for this match; repeat after big UI changes
9. Polish, docs, features: ongoing (open work in TASKS.md). 2026-12-17: behaviour-preserving tidy-up (meta/reviews/2026-12-17-tidy/)

## Quality process (user directive, 00:55)
- Rewrites are encouraged when a better approach appears (e.g. a more accurate ball-tracking method), even if it means rewriting large parts of the code.
- Build quality in: after each major component, an **adversarial reviewer** subagent (fresh context, given the code, not my conclusion) hunts for bugs, bad abstractions and inaccuracy. Findings go to TASKS.md.
- Measure accuracy against a ground-truth set wherever possible, so "better" is a number, not a feeling.
