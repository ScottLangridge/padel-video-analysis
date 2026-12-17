# Browser video inspection, 17 December 2026

We switched browser QA to direct Playwright control. The old recorder opened a fresh page and waited 15 seconds. On the actual viewer this captured a blank startup frame followed by a paused Rally 1 at 9:06.5. The recording worked, but the viewer needed someone to press Play.

## What changed

- `scripts/browser.cjs` opens Chromium and exposes the Playwright page, a recording function and a close function. Each recording produces a separate silent WebM while the tab stays open. The caller controls navigation, actions, timing, viewport and output directory.
- `AGENTS.md` contains a Node REPL example. Keep the process running while inspecting clips. Start the app with `node src/server.js`. Playwright is optional and can be installed locally or in `~/browser-tools`. We tested 1.66.0 with its Chromium.
- Removed the global `local-video` registration on this machine with `codex mcp remove local-video`. This machine-local change is outside Git. The old scripts and Playwright installation remain in `~/browser-tools`. Video Understanding is still required to inspect the clips.

## Verification

1. In a direct Playwright run, clicked Play, waited ten seconds and clicked Next Rally. The sampled recording showed the OUT marker in Rally 1 at 8 seconds, Rally 2 by 14 seconds and a swing with a yellow trail at 18 seconds.
2. Tested the helper by recording two clips in one tab, pausing after each and advancing a rally in between. Both WebMs decoded at 1280×800. The browser reported paused playback at approximately 9:09 and 9:48 respectively.
3. A separate visual-only player identification exercise was interrupted before any frames were reviewed. It yielded no identification result.

## Limits

Review happens after each clip is finalized and uploaded. Pause the player during review to keep the same position. Ten seconds of wall time advanced the video by about 8.7 seconds in the first run. Use the media clock when precise timing matters and the task allows telemetry. For visual-only tests, restrict observations to recorded frames and choose actions from visible controls.
