# AGENTS.md: Padel Video Coach

Analyses a fixed-camera padel match video: condensed playback, rally timeline, ball/player overlays, per-player stats, dedicated views.

**Session history:** `meta/sessions/` (detailed session reports + condensed transcripts; latest: 2026-12-17, ball overlay: `2026-12-17-ball-overlay-blind-benchmark.md`).
**Start here:** `meta/PLAN.md` (architecture + phases), `meta/TASKS.md`, `meta/LOGBOOK.md`.
**GPT 6.3 Astra (video model):** read `meta/ASTRA.md` before any Astra call. Log every call in `meta/ASTRA_USAGE.md`.
**Environment:** `meta/ENVIRONMENT.md` (venv, proxies, CPU speeds).
**Data model:** `docs/SCHEMA.md`.
**New match:** `python3 pipeline/run.py new --video <file>`, then `python3 pipeline/run.py all --match <id> --no-astra` (free) or without `--no-astra` (prints the Astra cost and asks; never pass `--yes-astra` without the user's OK). Guide: `docs/PIPELINE.md` "Process a new match"; calibration by clicks or same-camera reuse: `docs/CALIBRATION.md` "New match"; state: `run.py status --match <id>` or the app's Pipeline tab.
**Prototype:** `prototype/` is a throwaway reference only (`meta/PROTOTYPE_NOTES.md`). Never reuse its data or assume its decisions.

## Testing
`scripts/test.sh` runs every suite (node, python incl. .venv, `model.py validate` on each match) and exits non-zero on any failure; run it before committing.

## Rules
- Only GPT 6.3 Astra can watch video. Claude must not try; call Astra via `codex exec` (template in meta/ASTRA.md). Claude CAN inspect still frames (PNG/JPG) itself.
- OpenAI credits are scarce (refresh every 5 h). Astra does ONLY work that needs video understanding: no coding, no file reading. Cache every Astra response under `work/<match>/astra/` and never re-request a cached answer.
- The source video and derived media live in `assets/` and `work/` (gitignored). Everything else is in git; commit with explicit paths.

## Browser video inspection

Use Playwright directly. Start `node src/server.js` if needed. In a persistent `node -i` terminal from the repo root, run the following one command at a time. The optional helper loads Playwright from the project or `~/browser-tools` (tested with 1.66.0 and its Chromium).

```js
const { page, record, close } = await require('./scripts/browser.cjs').openBrowser()
await page.waitForFunction(() => document.querySelector('video')?.readyState >= 3)
const clip = () => record(async p => { await p.getByTitle('Play (space)', {exact:true}).click(); await p.waitForTimeout(10000); await p.getByTitle('Pause (space)', {exact:true}).click() })
await clip()
// Inspect the returned WebM before deciding what to do next.
await page.getByTitle('Next rally (N)', {exact:true}).click()
await clip()
await close()
```

- `openBrowser({ url, viewport: { width, height }, dir })` defaults to localhost:3000, 1280×800 and `work/qa/browser/`. Use any Playwright actions inside or between recordings. Each `record` returns an absolute path to a silent WebM and keeps the page open. Pause playback explicitly during review. For exact playback durations use the media clock. The example waits ten seconds of wall time.
- Only GPT 6.3 Astra should inspect the footage. Pass each WebM path once to Video Understanding's `get_metadata` (uploads the clip), then reuse its `source_ref` with `video_view`. Forward frames with `image(block)`, follow pagination and check coverage. Describe visible evidence separately from browser telemetry. Cache observations under `work/<match>/astra/browser/` and log usage as above. Claude should delegate video inspection to Astra as described in `meta/ASTRA.md`.

## Lessons learned the hard way
- Source audio is 8 kHz mono and picks up the WHOLE hall (other courts). Local audio onsets do not track our court's hits (r≈0.04 vs motion). Never use them alone for hit timing; confirm visually.
- torch on this busy 8-core box: call `torch.set_num_threads(4)`; the default 8 threads under load ran ~15x slower.
- (Append here as they are learned.)
- Astra (codex code mode): an MCP frame reaches the model only if the exec script calls `image(block)` on it. `exec` silently drops frames beyond `max_output_tokens` (default 10k), yields after 30 s (the model may then answer from partial data), and rejects any output over 64 MiB (base64 PNG is ~230 KB per frame at res 240). Always go through `pipeline/astra.py`, which handles all three.
- Before trusting an Astra answer, read its `notes`. It says when footage was missing ("only the first 17.5 s were visible"), and the call still returns exit code 0.
- Each Astra call costs ~23k input tokens of fixed overhead (2 requests × 11.6k, never cached across runs). Batch up to ~180 s per call (fps 1, res 240, + audio ≈ 51k tokens) rather than many small calls.
- Astra times padel hits from the audio "pock" (±0.1–0.25 s even at fps 1–2). Hitter attribution by clothing and side was reliable; shot type at fps ≤2 is not. Snap hit times to local audio onsets. In the 360p10 proxy the audio lags the picture by ~0.1 s.
- In ffmpeg, `-ss` before `-i` with `drawtext %{pts}` labels the frames with their true times, but the first frame can start up to 0.5 s after the requested time. Trust the burned-in label, not the requested `-ss`.
- Astra can return `frames_complete=false` / "pagination error" with exit code 0 when the exec script stops after one page. `pipeline/astra_annotate.py run` moves such answers to `work/<m>/astra/rejected/` and asks again; never merge them.
- Match structure (warm-up / match / practice, best-of, the result) comes from the players, in match_config `phases`; never infer it, and never score play after the match ended. court7 was 2 sets (A won 6-3, 7-5); the "set 3" the pipeline once reconstructed was unscored practice with swapped partners.
- In this match the partners rotate after the match (practice: P1+P4 vs P2+P3) and ends swap only at set breaks. Check who partners whom with a still at each set start; do not assume fixed teams or the official change-of-ends rule.
- Astra winners at fps 1 fit padel game scoring in only 4/30 games: treat `winner_team` as a weak label. Game-scoring consistency (`games[].verdict` in annotations.json) is a free accuracy proxy.
- Do not snap hit times to local audio onsets: the source audio is hall-wide 8 kHz (r≈0.04 with on-court motion).
- Astra delivery: the codex event log shows the frames `video_view` FETCHED, not what exec forwarded to the model (exp 4: 360/360 fetched, 103 of 180 s seen). Input tokens tell: good answers have >= 1.2x (px/1000 + 25) per frame above the ~20k overhead. `astra.verify_delivery` checks both; never trust `frames_complete` alone.
- Two Astra calls on the same seconds (chunk overlaps) name the same hitter only ~70 % of the time, and one call's times can be 6 s off. Merge by time with one owner per rally (`astra_merge.py`), keep both candidates when they disagree, never splice at a midpoint.
- Astra calls on high-res frames are limited by the 64 MiB exec output cap, not tokens: ~320 KB of base64 PNG per 838x240 frame, so ≤ ~178 frames per call. Measure the payload with local PNGs (`astra.ask(payload_est=...)`). Black out the irrelevant areas (matte) to shrink PNGs.
- annotations.json (1 fps pass) has phantom hits after the real end of some rallies: 17 % of the "last hit" windows began after the point was over, and an unwarned prompt made Astra invent an ending. Always give the model an "already over / not visible" escape and check it.
- Point winners: use `data/<m>/astra/endings.json` (4 fps endings pass, 11/29 games fit scoring) over annotations.json `winner_team` (3/29).
- Match-specific facts (paths, prompt descriptors, overrides, canonical changeovers) live in `data/<m>/match_config.json`, read via `pipeline/config.py`. Line-ups and changeovers come from players.json; do not hard-code times, ids or camera pixel boxes in stage code.
- About 1 in 10 Astra hits is a phantom (no racket contact within 0.5 s; uniform audit of 60, `data/<m>/labels/hits_audit.json`); two thirds of the audited phantoms are dead-ball (after the point, or ball bouncing before a serve). A short window around one time estimate overstates it: a third of "no hit visible in -0.36..+0.26 s" were real hits 0.3-0.55 s away. Audit hits over ±0.8 s with `pipeline/hits_audit.py sheets`. Astra's hit confidence is the best phantom cue; ball.json flights cannot show a missing direction change (every flight is split at the Astra hit and pinned to the hitter).
- Tests must not pin values from real-match outputs (they change on every fuse improvement). Test invariants on real data; pin exact values only on synthetic fixtures.
- For ball overlay changes, benchmark the actual marker at proxy frame times with `node scripts/ball-bench.mjs data/<match>` (see docs/BALL_BENCH.md). A one-frame timing error matters. Use image_conf/image_run for v4 video and conf/flight for 3D. Fused rally IDs can differ from raw rally IDs, so match evaluation samples to windows by timestamp.
- AI image labellers miss small far-court balls in single stills: a k±1 frame audit agreed with the human on 1/46 frames, ±1 s path strips on 41/46. Always give labellers path context.
- Per-frame overlay accuracy and the 3D flight accuracy behind the stats are different things. Measure the one that matters for the goal.
