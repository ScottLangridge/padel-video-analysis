# Feature ideas backlog (curated by the orchestrator)

Status: [ ] idea · [~] in progress · [x] shipped · [-] rejected (why)

## Coaching insights (highest user value)
- [x] **Insights page / "match report"** (shipped: Insights tab, `web/js/insights/`): auto-generated, plain-English findings ranked by importance, each with a "watch the clips" button. E.g. "P2 lost 9 of 12 points when both of their team were back", "Your lob from the back led to you winning the net 70% of the time", "P3's serves to the T won 64% vs 38% wide". A rule library over the analyses: each rule = condition + template + clip set. Easy to extend.
- [x] **Formation analysis** (shipped: `formations`; transitions not yet): team formation per moment (both net / both back / split) and points won by formation; transitions (who gets to the net first after a lob).
- [x] **Net-gaining** (shipped: `net-gaining`): after each lob, did the lobbing team take the net? How long did it take?
- [x] **Shot-outcome chains** (shipped: `chains`): what happens after each shot type (e.g. after P1's bandeja, opponents' next-shot quality / winner %).
- [x] **Pressure points** (shipped: `pressure`; needs confident scores): performance on break points / game points / deuce (from the score model).
- [x] **Error map** (shipped: `error-map` data + rules, drawn on a court in the Player card): where on court each player makes errors from (contact position), and what kind.
- [x] **Return of serve** (shipped: `returns` per serve side, depth from the bounce or the next contact, errors, points won by depth; 3 Insights rules) stats: return depth, return errors, points won when returning.
- [x] **Movement** (shipped: distance per point, top speed validated and recomputed from raw 0.4 s displacements, sprints ≥ 3 m/s; `reaction`: time to get moving after the opponents' hit, already-moving share, first-step direction, recovery to a good position, 3 Insights rules; split step itself is below what 5 Hz resolves): sprint counts, top speed, reaction time after the opponent's hit, split-step proxy, distance per point.
- [x] **Partner coordination** (shipped: `coordination` + 4 Insights rules; middle winners wait for ball landing points): lateral spacing, "moving together" correlation, gap exposure (middle shots between partners).
- [~] **Fatigue/trend over match** (shipped: set 1 vs last set running and error rate in Insights): per-set trends (speed, error rate, rally length).

## Views
- [x] **Rally replay 2D/3D** (shipped: Rally replay tab, canvas 3D with presets incl. the video camera's own view, physics-filled ball dashed, synced to the video): animated top-down (or simple three-axis 3D) replay of the ball path with height, players, bounce marks; scrub synced to the video.
  - [x] Picture-in-picture of the video inside the replay (shipped: draggable muted second `<video>` synced to the Player, V toggles).
  - [x] 0.25× slow motion (shipped: 0.25 in `SPEEDS`, S toggles slow motion in the Viewer and the replay).
  - [ ] Ball speed readout and per-flight speed / spin estimate from the fitted chain (`flights[].chain` in ball.json is not exported to tracks.json yet).
  - [ ] Player pose / racket from the boxes (bbox height as a crouch proxy) instead of fixed capsules.
- [x] **Shot explorer** (shipped: Shot explorer tab; hitter, phase, contact zone, type, outcome filters; flights with height colouring; % in, depth, net clearance; play one / play all): filter shots (player, type, zone, outcome), see all trajectories overlaid on the court, play them in sequence.
  - [x] Merged with the older Shots (placement) tab (shipped: Colour by outcome with landing markers, Breakdown panel; `?view=shots` redirects).
  - [ ] Filter by bounce zone (where it landed) and by rally result; lasso a court region to filter.
  - [ ] Speed and net clearance distributions per player (histograms) next to the tiles.
- [x] **Serve view** (shipped: 1st / 2nd filter, Play all, serve gallery with frames grabbed at the contact).
- [ ] **Compare players**: radar chart + side-by-side table (exists in part).
- [x] **Highlights reel** (shipped: Highlights tab, also best points, winners per player, comebacks; one-click condensed reel): auto playlist of the longest rallies, winners, best points (rally length × winner).
- [x] **Player card** (shipped: printable, stats vs match average, heatmap / serve / error map thumbnails): per player, a one-page summary with strengths/weaknesses.
- [x] **Export** (shipped: CSV from Stats and Rallies; deep links `?match=&view=&t=&rally=&playlist=`, "Copy link to this moment"): CSV of rallies/shots; share a clip link with timestamp (URL ?t=...&rally=...).

## Data quality / workflow
- [x] **Review queue** (shipped: Review tab, `views/review*.js`; review 2026-12-17 "most valuable missing feature"): keyboard verdict per clip (1 / 2 winner, E / F / W unforced / forced error / winner by the last hitter, X not a point, H 1-4 last hitter, U skip, Z undo) over five queues (points a player lost, their errors, unsure winners, all, pipeline-flagged); answers saved as overrides (`verified`, `not_a_point`, `error_type`, `last_hitter`), double-buffered video so the next clip starts at once.
  - [~] Analyses should use the hand-checked fields (shipped: `error_type` over the unforced-error proxy in `outcomes`, a manual `rally.last_hitter` through the overrides; open: "based on N verified" notes in Insights).
  - [ ] "Worst first" ordering for Points I lost (errors by the player first, then net / transition losses), and a per-player "what cost me points" summary built from the verified answers.
  - [ ] Shot-level verdicts in the queue (wrong hitter of the error shot, shot type), and a reviewer name in the override annotations when several people check one match.
- [ ] Correction UI (shipped v1, client-side score recompute shipped): extend to hitter fixes, shot type, end reason, bulk "confirm" mode.
- [~] Confidence everywhere (shipped in Stats and Player card: N, 90% Wilson interval bar, low-confidence share, grey below N 10; not yet in Insights headlines, Serves, Rallies).
- [ ] **Multi-match Progress view**: list /api/matches, per-player trend lines (hits, % in, errors per point, net time, top speed) matched by name; see TASKS.md (started, not shipped).
- [x] One-command pipeline for a new video (shipped: `run.py new --video <file>`, then `run.py all`; calibration guidance and the Astra cost estimate before spending).
- [x] Progress/status page in the app showing pipeline stage status and data coverage (shipped: Pipeline tab, `/api/status`).
