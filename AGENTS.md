# AGENTS.md: Padel Video Coach

Analyses a fixed-camera padel match video: condensed playback, rally timeline, ball/player overlays, per-player stats, dedicated views.

**Start here:** `meta/PLAN.md` (architecture + phases), `meta/TASKS.md`, `meta/LOGBOOK.md`.
**GPT 6.3 Astra (video model):** read `meta/ASTRA.md` before any Astra call. Log every call in `meta/ASTRA_USAGE.md`.
**Environment:** `meta/ENVIRONMENT.md` (venv, proxies, CPU speeds).
**Data model:** `docs/SCHEMA.md`.
**Prototype:** `prototype/` is a throwaway reference only (`meta/PROTOTYPE_NOTES.md`). Never reuse its data or assume its decisions.

## Rules
- Only GPT 6.3 Astra can watch video. Claude must not try; call Astra via `codex exec` (template in meta/ASTRA.md). Claude CAN inspect still frames (PNG/JPG) itself.
- OpenAI credits are scarce (refresh every 5 h). Astra does ONLY work that needs video understanding: no coding, no file reading. Cache every Astra response under `work/<match>/astra/` and never re-request a cached answer.
- The source video and derived media live in `assets/` and `work/` (gitignored). Everything else is in git; commit with explicit paths.

## Browser video inspection

Call the local-video MCP tool `record_localhost` to capture 15 seconds of `http://localhost:3000`. Pass the returned WebM path to Video Understanding's `get_metadata`, then pass its `source_ref` to `video_view`. Describe what you see in the footage without inferring behavior from application code.

Note that only OpenAI's 6.3 Astra can do this, since only it has the native video capability. Claude should not attempt it; instead it should call Astra as a tool. (The recorded WebMs have no audio track.)

## Lessons learned the hard way
- (Append here as they are learned.)
