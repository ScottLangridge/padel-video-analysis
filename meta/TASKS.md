# Tasks

Legend: [ ] todo · [~] in progress · [x] done · [-] dropped

## Phase 0: Setup
- [~] Astra capability research → meta/ASTRA.md
- [x] Prototype analysis → meta/PROTOTYPE_NOTES.md (different 59 min video; same court/camera; reference only)
- [~] Proxies, CV env, activity signal → meta/ENVIRONMENT.md
- [x] Repo skeleton, .gitignore, meta/

## Phase 1: Model + calibration + rally candidates
- [ ] docs/SCHEMA.md + pipeline/model.py (dataclasses + JSON writer/validator)
- [ ] Court calibration (homography) from a still → work/<m>/calibration.json
- [ ] Rally candidate windows from activity → work/<m>/rally_candidates.json

## Phase 2: Astra experiments
- [ ] 1–2 rally clip test: cost vs accuracy at 360p and different fps
- [ ] Settle the prompt + JSON schema + chunking recipe → meta/ASTRA.md

## Phase 3: CV tracking
- [ ] Court mask (exclude neighbouring courts) from calibration
- [ ] Auto-estimate audio/video offset (do not hard-code)
- [ ] Ground-truth set: ~3 rallies densely labelled (Astra + Claude frame checks) to MEASURE accuracy of every stage
- [ ] Auto end-change detection (teams swap sides)
- [ ] Player tracking full match → court coords, identity by team/side/colour
- [ ] Ball candidate tracking (best effort)

## Phase 4–5: Annotation + fusion
- [ ] Astra batch annotation (resumable, cached)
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
