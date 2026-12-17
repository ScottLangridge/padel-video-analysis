# Visual QA by GPT-6.3 Astra (2026-12-17)

What Astra looked at: real screen recordings of the running app (`node src/server.js`), with no app code or docs given. Prompts, schema, recorder, driver and the full answers are in `meta/reviews/2026-12-17-astra-visual-qa/`.

## Setup
- The `record_localhost` MCP tool (`~/browser-tools/local-video.cjs` → `record.cjs`) takes **no arguments**: it opens `http://localhost:3000` in Playwright's Chromium, waits 15 s and returns the WebM. It cannot deep-link, start playback or change tabs. I used the same recorder with a URL, a duration and a start action added (`rec.cjs`, 1280x800, Playwright `recordVideo`).
- **Playwright's Chromium (chromium-1259) plays H.264**: `canPlayType` returns "probably" and the proxy reaches readyState 4 and plays. So the `?video=` WebM override was not needed. The recordings use the real `match_720p25.mp4`. docs/WEB.md's QA note said the opposite; I corrected it.
- No `&autoplay` param was added. The recorder calls `window.padel.player.play()` after load.
- Recordings (trimmed and re-encoded VP9 in `work/qa/`, gitignored):
  1. `astra_viewer_condensed.webm` (27 s): the Viewer at `?t=1170`, condensed mode, playing across the R028 → R029 boundary (R028 ends at 1178.7 s, R029 starts at 1192.3 s, pads of 1.5 s, so the expected jump is 1180.2 → 1190.8 s).
  2. `astra_viewer_vs_replay.webm` (42.5 s): 17.5 s of recording 1 (the jump and the start of R029), then the Rally replay tab playing R029 from `?view=replay&t=1191`. Astra could therefore compare the 3D replay with the video of the same rally.
- Calls: `pipeline/astra.ask(clip=...)` with the exact-script exec and frames only. Call 1 used fps 2, res 600 (54 frames, measured PNG payload 52 MB). Call 2 used fps 2, res 480 (85 frames, 31.5 MB). Effort was low, with `--ephemeral` and `--json`.

## Cost
| call | input (cached) | output |
|---|---|---|
| 1, Viewer condensed | 54,275 (11,675) | 1,605 |
| 2, Viewer vs replay | 51,089 (11,754) | 1,781 |
| **total, 2 of the 4 allowed** | **105,364** | **3,386** |

Call 2 is cached as `incomplete_delivery`, but all 86/85 frames arrived: every page was fetched and the answer describes the last frame at 42.5 s. The token floor in `verify_delivery` assumes 16:9 frames. These are 16:10 (768x480, not 853x480), so the floor was 51.4k and the actual input 51.1k: a false alarm. **Follow-up for `pipeline/astra.py`:** `ask()` should pass the clip's real aspect to `verify_delivery` and `payload_bytes`.

## What Astra saw (verbatim, shortened)
- Playback: "Yes. The underlying footage plays. Players run, swing, change direction and walk between points." Clock 19:30.0 → 20:05.6.
- Condensed: "Between 10.5 and 11.0 s the clock jumps from 19:40.0 to 19:50.7 and the rally changes from 28 to 29. Before the cut, play has stopped, Player 1 is walking … Afterward, Player 2 is suddenly at the near-left baseline preparing to serve." It saw no overlays left behind after the cut. **As expected**: 1180.2 → 1190.8 s.
- Players: "The identities and general positions track well … The discs sometimes sit beside or behind the shoes … but I see no sustained player identity swap or large drift." There are no player boxes (that layer is off by default), only labels and floor discs.
- Ball: "The path broadly follows the exchanges, but the marker is not reliably centered on the real ball. At 9.0–10.0 s the yellow marker is up against the right glass while the small pale ball is visibly farther down the court. At 20.0 s the hollow ring is above and left of the pale ball."
- Bounces and hits: "Green expanding ellipses appear at apparent bounce locations … Colored rings and temporary shot captions such as 'Player 2 forehand' … appear around or below the hitter's floor position."
- Minimap: "Broadly yes … The yellow ball disappears from the diagram while a yellow marker is still visible on the main video around 9.5–10.0 s."
- Replay vs video: "The overlapping portion looks broadly consistent … orange Player 2 near left, red Player 1 near right, blue Player 3 far left and green Player 4 far right … I see no clear reversal of teams, wrong server or different hitter in this interval."
- Replay physics: "Most tracked shots look plausible … The inferred trajectories are less convincing. Around 19:57 the lob appears very high over the far-left wall area … Around 20:10–11 the inferred ball stays almost stationary on screen near the far-left player despite changing indicated heights. Around 20:11–14 it moves abruptly from Player 3 toward Player 4 … then rises high near the far back wall." The capsules "generally move coherently along the floor without obvious jumps".
- Glitches: "overlapping far-player name tags around 21.5–22.5 s" (Viewer and replay). Floor markers are clipped at the bottom edge of the video. The shot list is cut off at the panel edge. Small text. The replay court is small, with empty sides.

## Triage
| # | observation | verdict | action |
|---|---|---|---|
| 1 | Video plays; condensed jumps at the right times; no leftovers after the cut | works | none |
| 2 | Far pair's name labels overlap (Viewer and replay) | **web bug** | **fixed**: `ui/dom.js stackLabels` (pure) lifts a covered label above the one it would hide. Used by `viewer/overlay.js` (players layer) and `views/replayscene.js`. 2 tests in `tests/viewer/run.mjs`. Checked on screenshots at 1201.4 s (Viewer) and 1201.6 s (replay): both far labels are readable. |
| 3 | Ball marker off the real ball at 9–10 s and 20.0 s | **tracker, not web sync** | Stills at those times show a hollow ring, which is physics fill (conf < 0.5) drawn as "not seen". The real ball is visible a few px away, so the detector missed a visible ball. The overlay times by `video.currentTime` per frame, so a lag is at most one rAF. At 9–10 s the ball is dead (post-roll, ball against the right glass). For the ball tracker owners (`pipeline/ball*.py`). |
| 4 | Replay's inferred ball stationary while its height changes (20:10–11) and drifting P3 → P4, then up near the back wall (20:11–14); inferred lob over the far-left wall (19:57) | **tracker physics fill** | The replay draws the track as given. For the ball tracker owners: the fill in R029 ~1199–1214 s is implausible (a near-vertical fill in image space, and a lob outside the court volume). |
| 5 | Minimap hides the ball at the rally end while the video overlay still shows it in the post-roll | by design, inconsistent | The minimap is scoped to the rally (`rallyAt`), the trail is not. Showing dead-ball fill is of little value. One option: hide the overlay ball outside `rallyAt` + 0.5 s. Not changed, because it would also hide good tracks of fed balls. Decision for the owner. |
| 6 | Floor markers clipped at the bottom edge of the video | camera framing | none (the near baseline is at the image edge) |
| 7 | Shot list "cut off" | by design | `.shots` scrolls (max-height 150 px) and the side column scrolls. The half row shows that it scrolls. |
| 8 | Replay court small, with empty sides | cosmetic | A tall court in a wide 1220x520 canvas in the Broadcast preset. Side / Top-down fit better. Not changed. |
| 9 | Viewer "holds at 20:05.6", replay "stalls at 20:14" at the ends | **recording artifact** | Playwright's video repeats its last frame(s) while the context closes. Expected end ~20:15.6, seen 20:14 (~1.5 s tail). Not the app. |
| 10 | Small text (minimap labels, timeline, legend) | cosmetic | none at 1280x800 |

## Reproduce
```
node src/server.js &
node meta/reviews/2026-12-17-astra-visual-qa/rec.cjs "http://localhost:3000/?view=viewer&t=1170" 26 <dir> "window.padel.state.set('condensed', true); window.padel.player.play()"
node meta/reviews/2026-12-17-astra-visual-qa/rec.cjs "http://localhost:3000/?view=replay&t=1191" 24 <dir> "window.padel.player.play()"
# trim from 3.5 s, VP9 crf 20 -> work/qa/astra_*.webm, then:
.venv/bin/python meta/reviews/2026-12-17-astra-visual-qa/run.py 1   # (2)
```
The answers are cached under `work/court7_2026-12-16/astra/cache/`, so a re-run with the same clip bytes costs nothing.
