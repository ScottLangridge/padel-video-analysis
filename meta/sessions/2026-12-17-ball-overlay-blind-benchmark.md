# Ball overlay blind benchmark, 17 December 2026

Branch `improve/ball-tracking`. Follows [the v4 handoff](2026-12-17-ball-tracking.md). Commits
`7c984ff` (blind set and tooling) and `4d242ac` (overlay frozen on TUNE); the TEST result and these
docs are not committed yet. No Astra calls.

## Goal

Make the video ball marker right about 99% of the time on frames where the ball is visible in live
play (within 24 source px; a missing marker counts as a miss), or show that more work has
diminishing returns.

## Why a new benchmark

The older sets were biased. `ball_validation.json` labelled only the detector's top proposal (244
of 758 frames), so it favoured easy, bright balls. Its small "marker 13 px above the label" errors
were label off-centring: `ball_diag.py --bias` found no systematic offset.

## What was built

- **Blind random set** `data/court7_2026-12-16/labels/ball_random.json`. Frames are uniform over
  live play in 149 rallies that no older label set used. The split is by rally (seed 20261217):
  TUNE 350, TEST 550.
- **Labelling** without any tracker output: proposal sheets from frames k-1, k, k+1, blind AI
  labellers, refine crops for unlisted balls, and a zoom second pass over every "none" (labellers
  missed tiny far-court balls).
- **Human audit** of TUNE: the user judged 46 frames on ±1 s clips. Human answers override every
  agent label.
- **Adjudication** of TEST: the 135 frames where the blind label and the frozen tracker disagreed
  were judged by two independent AI adjudicators on ±0.8 s strips that show the frozen marker. The
  21 disagreements are excluded as ambiguous and queued in
  `work/court7_2026-12-16/balllab/human_queue.json` (not judged).
- **Tooling**: `pipeline/ball_labels.py` (sample, sheets, refine, merge with adjudication and human
  files, zoom, strips), `pipeline/ball_diag.py`, `scripts/ball-bench.mjs --random [--split test]`,
  `scripts/ball-marker.mjs`, `scripts/ballbench-lib.mjs`. Protocol: docs/BALL_BENCH.md.

## Tuning on TUNE (4d242ac)

245/255 (96.1%) at `7c984ff` -> 248/255 = 97.3% [94.4, 98.7] at `4d242ac`. False markers on no-ball
frames 2/41 -> 1/41.

Kept: no marker outside the image, a short hold of slow run ends, a contact join only when both
tangents meet within 4 px (no teleport), and a neighbour rule that drops short runs whose floor
projection is more than 20 m from the centre line.

Tried and rejected: a static-blob mask (it lost real balls), and per-frame off-court floor rules.
They removed as many real lob markers as false ones, because the camera is inside the court at
3.9 m, so a ray mask cannot separate the neighbouring courts from our lobs.

## Result on TEST (frozen 4d242ac, scored once)

| Measure | Result |
|---|---|
| Visible ball, marker ≤24 px (≤12 px the same) | 397/406 = 97.8% [95.8, 98.8] |
| Match / practice | 279/284 = 98.2% / 118/122 = 96.7% |
| False marker on no-ball frames | 6/60 = 10% [4.7, 20.1] |
| Ambiguous, not scored | 84/550 (15%), mostly racket contact and lob tops |

Caveats:
- 99 adjudicated "yes" labels sit on the marker by construction (tracker-assisted, optimistic).
- Blind-only labels give 298/299, but blind labellers skip the hard far balls (pessimistic on
  coverage).
- If all 21 disputed frames were tracker hits: 418/427 = 97.9%.
- The 15% ambiguous frames are a coverage gap: contact and lob tops are not measured.

## Error taxonomy (TEST: 9 misses, 6 false markers)

| Class | Frames | Count |
|---|---|---:|
| Jump to an off-court object (hall, neighbouring court, light) | misses te0363, te0662, te0746 (786–1552 px off); false markers te0633, te0806, te0429 (ceiling light) | 6 |
| Fast near-camera streak off-centre or missing | te0399 (74 px), te0853 (48 px), te0758 (missing) | 3 |
| Missing at the hand or contact | te0846 (contact); te0373 (pre-serve, ball in the server's hand: arguably correct under the user's "do not mark a held ball" rule); te0642 (possible dead ball near the camera) | 3 |
| Spare or rolling ball marked | te0465, te0725 | 2 |
| Ball below the bottom edge, marker pinned there | te0772 | 1 |

## Diminishing returns

- 99% on TEST needs at most 4 misses of 406: remove at least 5 of the 9, across at least two
  classes. Each class needs separate work: off-court rejection that keeps lobs, centring of
  near-camera streaks, reacquisition at contact.
- The whole TUNE round (about a day of agent work) bought 3 errors of 255 (+1.2 points), and the
  per-frame off-court rules were net-negative.
- The upper 95% bound on TEST is 98.8%.
- Detector ceiling (measured: `ball_diag.py --limit-px 24` on the 15 TEST errors, output in
  work/court7_2026-12-16/balldiag/test_final). For each miss, is there a tracker candidate on the
  labelled ball, and did it pass the 0.44 verifier cut?
  - No usable candidate at all (nearest 16–345 px, or verifier score ≤ 0.03): te0642, te0662,
    te0746, te0853. No decoder or rule change can recover these; they need a new detector.
  - Candidate present but below the cut (score 0.26–0.33): te0373 (held ball: correct by policy),
    te0758, te0846. Recoverable only by lowering the cut, which adds false markers.
  - Candidate kept, decoder chose wrong: te0363 (3.6 px at k−1, then a one-frame jump), te0399.
  - So even a perfect decoder and cut give at most 401/406 = 98.8%, below 99%. 99% needs new
    detection of small/near-camera balls (retraining the detector and verifier), which is
    multi-day work, then a fresh unseen test set to prove it.
  - 4 of the 6 false markers have verifier scores 0.94–0.99 (a light, a spare ball, a
    neighbour-court ball): the verifier cannot tell them from our ball, and the context rules
    that could (static, off-court) were net-negative on TUNE.
- So another 24 hours is very unlikely to reach a demonstrable 99%. Even if it did, proving it
  needs about 2 errors in 400 fresh frames and a fresh unseen set.

## User decisions

- Never mark spare balls.
- Do not mark a ball held in the hand. The pre-serve bounce trail is fine.
- A lob above the frame: a pointer pinned to the top edge that follows the ball (not built).
- A continuous marker through contact only if it does not teleport. No hit animation without a
  prototype.
- After the point: a mild preference to keep tracking a naturally moving live ball.
- The user questioned whether per-frame 99% is the right bar. The accuracy of the ball PATHS
  matters more.

## Not done

- The 21 disputed TEST frames in `human_queue.json` are not judged.

## Next steps (pending the user's choice)

1. **On-video path continuity**: count glitches per rally (jumps, gaps, wrong-object runs) rather
   than per-frame position.
2. **3D flights behind the stats**: bounce points, in/out and speed. The verified ball positions in
   `ball_random.json` can be reused to check the flights.

## Closing decision (user, 2026-12-17)

- Per-frame accuracy work stops here: the user explicitly accepted that another 24 hours would not reach 99% and closed the goal at 97.8%. The user agreed that per-frame
  99% was a stricter bar than usability needs.
- Next, as separate tasks (meta/TASKS.md, "Ball overlay after the blind benchmark"):
  - a continuity check of the ball track. It should remove the most visible glitches (jumps to the
    hall, roof or neighbour courts), worth roughly +0.7 points per frame but far more in glitches
    per rally;
  - the lob pointer at the top edge, and no marker pinned to the bottom edge;
  - a dedicated session on the 3D flights behind the stats (bounces, in/out, speed), reusing this
    label set as ground truth.
- Not worth the time: lowering the verifier cut, static/off-court per-frame rules (net-negative
  on TUNE), retraining the detector for <1 point.

## Step E: Astra playback audit (one call)

- 5 viewer clips of ~6 s (R010 732, R021 993, R104 3240, R127 3987, R168 4850), recorded with
  scripts/browser.cjs, joined to 32 s, fps 4, res 340, 130 frames. Delivery verified; 52,856 in /
  2,624 out tokens. Files: work/court7_2026-12-16/astra/browser/overlay_audit/ (result.json,
  clips_and_comparison.json), ball_overlay_audit_1.json, logged in meta/ASTRA_USAGE.md.
- Verdict per clip: the marker "mostly" follows the ball, including through most hits.
- Confirmed with high confidence: the off-court jumps te0363 (hall), te0662 (outside the right
  wall), te0746 (over the right neighbour court). te0853 was seen as a lag. te0846 (missing at
  contact) was seen but marked unsure. te0399 was not confirmed at its exact time.
- New: a second off-court run in R104 (3238.96–3239.40, 0.45 s, verifier conf 0.76–0.99), and
  marker gaps around the R127 jump. These are the same class the continuity check targets.
- New, unverified: on fast shots the overlay may be drawn 1–3 frames BEHIND the video picture
  (two stills checked: the marker sits on the track sample for an earlier time). The tracker is
  right, so this points at the viewer's render sync (web/js/viewer/clock.js pictureTime, rAF), not
  ball.json. Recorded in headless Chromium on a busy box, so check in a real browser first.
- Tooling problem: `~/.codex/config.toml` no longer defines `local-video`, so the flag
  `-c mcp_servers.local-video.enabled=false` in pipeline/astra.py CODEX_FLAGS makes codex reject
  its config (a zero-token failure). The audit removed it for its own run only; astra.py itself
  still needs the fix.
