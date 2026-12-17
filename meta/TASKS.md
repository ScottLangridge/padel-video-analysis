# Tasks

Legend: [ ] todo · [~] in progress · [x] done · [-] dropped

## Phase 0: Setup
- [x] Astra capability research → meta/ASTRA.md
- [x] Prototype analysis → meta/PROTOTYPE_NOTES.md (different 59 min video; same court/camera; reference only)
- [~] Proxies, CV env, activity signal → meta/ENVIRONMENT.md
- [x] Repo skeleton, .gitignore, meta/

## Phase 1: Model + calibration + rally candidates
- [ ] docs/SCHEMA.md + pipeline/model.py (dataclasses + JSON writer/validator)
- [x] Court calibration (1 px RMS, 3D camera P, masks)
- [ ] Rally candidate windows from activity → work/<m>/rally_candidates.json

## Phase 2: Astra experiments
- [x] Experiments (6 calls): recipe = 180 s chunks, fps1 res240 +audio, ~51k tok/chunk
- [x] pipeline/astra.py cached wrapper

## Phase 3: CV tracking
- [ ] Court mask (exclude neighbouring courts) from calibration
- [ ] Auto-estimate audio/video offset (do not hard-code)
- [ ] Ground-truth set: ~3 rallies densely labelled (Astra + Claude frame checks) to MEASURE accuracy of every stage
- [ ] Auto end-change detection (teams swap sides)
- [~] Player tracking full match → court coords, identity by team/side/colour
- [x] Ball tracking R&D: pipeline/ball.py, ~85% position precision, bounce 13/15
- [ ] Ball full-match run (after players done; ~1–2 h, 3 procs)
- [ ] Ball v2: segment flights using Astra hit times (audio-snapped) as anchors; arcs across gaps/lobs; wall contacts; hitter from player tracks
- [ ] Ball: CNN verifier for seed candidates (precision)

## Phase 4–5: Annotation + fusion
- [x] Astra batch annotation: overview → pilot → full (resumable, cached) → data/court7_2026-12-16/astra/annotations.json
- [ ] Astra winners are weak (4/30 games fit scoring): optional dense end-of-rally pass
- [ ] Fusion → data/<m>/match.json

## Phase 6–7: Web app + analyses
- [x] Viewer: condensed playback, rally timeline, skip controls (synthetic data)
- [x] Overlays: ball trail, bounces, players
- [x] Minimap
- [x] Stats + comparison table (13 analyses, 6 views)
- [x] Serve view, heatmaps, shot placement, momentum
- [ ] /api/matches must only list dirs with match.json; default to the real match once built
- [ ] Verify real H.264 proxy playback (headless Chromium lacks H.264; Astra record_localhost QA)

## Phase 8–9: QA + polish

## Reviews
- [~] web+model review (meta/reviews/2026-12-17-web-model.md): fixes in progress
- [ ] Review: players pipeline
- [ ] Review: ball pipeline
- [ ] Review: fusion
