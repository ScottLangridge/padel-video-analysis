# Logbook

## 2026-12-17 (overnight build, orchestrated by Claude Opus 5.5)

- 00:30 Kickoff. Decisions from the user Q&A: footage is `assets/Court7_*.mp4` (90 min, 1080p50, fixed court camera, gitignored). Stats for all 4 players plus comparison tables, no special "me". Hybrid pipeline: local CPU CV (no GPU) for dense tracking, Astra (via `codex exec`) used sparingly for what only video understanding can do. Test small, then scale; use low res/fps where possible.
- 00:45 User note: the prototype is reference-only. Nothing from it (code, data, decisions) is taken for granted; designing from scratch.
- 00:45 Data model: docs/SCHEMA.md (events canonical, child->parent refs, columnar span tracks sidecar, id-keyed merge-patch overrides), pipeline/model.py, web/js/model.js + config.js, pipeline/synth.py -> data/synthetic (40 rallies, ~0.8 MB).
- 01:03 Analysis layer: 13 pure plugins in web/js/analyses (comparison table, serves incl. T/body/wide + spread ellipses, zones/movement/partner formations from tracks, placement, rallies, momentum), 6 views (Stats, Serves, Heatmaps, Shots, Rallies, Momentum) with click-to-play clips, tests/analyses/run.mjs (synthetic + degraded, 167 checks), docs/ANALYSES.md.
- 01:09 Web core (Claude subagent): src/server.js (Range, /api/matches, PUT overrides), shell + Player (one rAF loop, MediaClock with simulated fallback when the proxy 404s, condensed/filtered/custom playlists), overlay layers on the letterboxed rect, SVG minimap, rally ribbon + filters, scoreboard, renameable players. Docs: docs/WEB.md. QA by Playwright screenshots (headless Chromium has no H.264: test with a WebM).
- 00:55 User: refactors and rewrites are encouraged when a better approach appears; use adversarial reviewers to keep rewrite scope limited.
