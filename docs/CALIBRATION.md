# Court calibration

`pipeline/calibrate.py` maps between video pixels and court metres for a fixed camera. Court
coordinates follow docs/SCHEMA.md §2: metres, origin at the net centre on the ground, +x to the
camera's right, −y is the near half, z up.

## What it produces

`data/<match>/calibration.json` (a copy goes to `work/<match>/calibration.json`). The top level is the
schema §3.2 `calibration` object. It is valid on **raw source pixels** (1920x1080):

| key | meaning |
|---|---|
| `H_px_to_court`, `H_court_to_px` | ground-plane homography and its inverse (raw px) |
| `keypoints[]` | landmarks: `px` (detected), `court`, `reproj_error_px`/`_m`, `px_undistorted` |
| `reprojection_error_px` | RMS over the landmarks |
| `distortion` | the lens model (schema §3.2): `K`, `dist` (OpenCV radial), `fold_radius`, `H_undistorted_px_to_court` and its inverse |
| `camera` | 3D pose `rvec`, `tvec` (with `distortion.K`): court xyz → raw px |
| `ext.court_mask_px` | floor + 0.3 m polygon (px). Test player **foot points** against it |
| `ext.court_volume_mask_px` | floor + side walls up to 2 m + far glass up to 3 m. Test heads, boxes and low balls |
| `ext.mask_geometry` | where the court leaves the frame, derived from the camera and the frame edges (`mask_geometry`): first visible ground row, camera y, the floor outline's near edge (halfway between them when the near baseline is out of view: −9.33 here), and the nearest y from which both side walls are inside the frame width (−7.15 here). Nothing camera-specific is hard-coded |
| `ext.not_visible` | court corners and guide landmarks that project outside the frame (computed) |
| `ext.lens` | fit statistics: line straightness, how far the plain H is from the lens model. (Its `K`/`dist`/`H_*` copies are deprecated: player tracking now reads the lens model through `model.py`, and no reader of these copies is left.) |
| `ext.camera` | fit statistics, `P` (3x4, court xyz → undistorted px), position, height, tilt. (Its `K`/`rvec`/`tvec` copies are deprecated, as above.) |
| `ext.drift` | landmarks re-detected on single frames across the match vs the median background |

Helpers (stdlib, the only projection code; `web/js/geometry.js` is the browser port): `pipeline/geometry.py`, through the `pipeline/model.py` facade:
`court_from_px(cal, px)` and `px_from_court(cal, court)` (ground plane, lens-corrected),
`px_from_court3d(cal, xyz)` (a point at height z, for example the ball) and
`court_from_px_at_height(cal, px, z)` (where the viewing ray meets the plane at height z).
`calibrate.py` itself uses the same lens functions.

### Accuracy (court7_2026-12-16)

- H on raw px: 1.0 px RMS over 10 landmarks (max 2.5 px, at the far right net post).
- The camera is wide-angle with some residual distortion at the frame edges. The side lines bend by
  up to about 20 px in the bottom corners. The plain H is within 1 px of the lens model over most of
  the court, but it is off by up to about 50 px (0.17 m) in the bottom corners, by the side walls in the
  near half. The model.py helpers use the lens model, so they are correct there too.
- 3D camera: ground landmarks fit to 0.7 px RMS and the net tape top (not on the ground) fits to
  0.7 px RMS. Camera: about 3.9 m high, centred (x ≈ 0), at y ≈ −9.7, tilted 40° down.
- The bottom edge of the frame is at about y = −9.0. The last metre in front of the near back glass is
  not visible, so the near corners cannot be landmarks.
- The camera does not move: re-detected landmarks agree with the median to about 0.1 px (median)
  over the 90 minutes.

## How it works

1. **Median background**: the per-pixel median of 25 frames spread over the match removes the players.
2. **Guides**: `data/<match>/calibration_guides.json` has one rough segment per visible court line.
   Someone places these by eye, in source pixels, and they only need to be within `band` px of the
   real line. Lines: `far_back` (floor/back-glass edge), `far_service`, `near_service`, `centre`,
   `left_side`, `right_side` (floor/side-wall edges) and two short `net_base_*` pieces (the dark net
   cable next to each post).
3. **Refinement**: perpendicular profiles every 3 px along each guide find the sub-pixel peak of
   whiteness (painted lines), darkness (net cable) or the strongest brightness step (the edge between
   the bright floor and the dark navy base strip of the walls). RANSAC and total least squares then fit
   the line.
4. **Landmarks** are line intersections: 4 far corners and service-line ends, 2 Ts, 2 net-post bases
   and 2 near service-line ends. Their court coordinates are in the guides file.
5. **Homography**: `cv2.findHomography` (least squares over all landmarks).
6. **Lens and camera**: the radial k1, k2, k3 are fitted so that all sampled line points are straight
   after undistortion. The pinhole f, principal point and pose are fitted to the undistorted
   landmarks plus the net tape top, which is detected column by column (0.92 m at the posts, 0.88 m at
   the centre). The two fits alternate until K is stable. The tape is the non-planar constraint that
   separates f from the principal point.
7. **Masks, drift, overlays**: see the outputs above.

## New match

`pipeline/run.py new` makes `work/<match>/calib/background.jpg` (median of 15 frames: no players)
and a few raw stills, then tries to reuse an earlier calibration. `run.py calibrate --match <m>`
(also run by `run.py all`) makes the guides and runs `calibrate.py`. `pipeline/calib_setup.py` does
the guide part:

- **Same camera (automatic)**: `calib_setup.py reuse` takes every match with guides and a
  calibration and the same image size, newest first, refines its guide lines on the new
  background (`calibrate.detect_landmarks`) and measures how far the landmarks are from where the
  OLD homography puts them. Every line found (inlier fraction >= 0.5; the side-wall floor edges >= 0.35, since
  2026-12-22: court3's own 3-minute excerpt gave 0.44 on the left wall at 1.4 px RMS) and <= 3 px RMS: same camera
  position; <= 6 px RMS (max 12): camera nudged, the guides still lie within their bands. Either way
  the old guides are copied (video and check times updated) and `calibrate.py` refits everything on
  the new video. On court7's own footage: 0.99 px RMS; shifted by 4 px: accepted as nudged (4.8 px);
  8 px: refused (9.1 px); 12 px, rotated or mirrored: lines not found. Report:
  `work/<m>/calib/reuse.json`; the accepted guides record `_reused_from` (match, RMS, max, inlier fractions).
  The 0.35 side-wall floor, re-measured 2026-12-22 on both backgrounds: side-wall fractions of a same or
  nudged camera were 0.46-0.58 (court3) and 0.60-0.68 (court7), and no wrong camera ever reached the inlier
  test: court3's background with court7's guides and court7's with court3's (lines not found), court3 shifted
  6 / 8 px (refused by RMS, 6.1 / 8.2 px) or by 12 / 30 / 60 px, 8 px down or rotated 1 deg (lines not found);
  court3 shifted 2 / 4 px, 4 px down, 4+4 px, rotated 0.5 deg: accepted (2.3-5.8 px RMS). The RMS limits refuse
  a moved camera; the worker's quality gate (below) is the backstop on a bad fit.
- **Quality gate (the worker)**: an unattended run (`PADEL_CALIB_GATE=1`, set by the worker) stops after
  `calibrate.py` when the fit is poor (`calib_status.quality_problems`: landmark RMS > 2.5 px, a line's inlier
  fraction < 0.3, a drift median > 2 px at any check time; the AI score's limits) and asks a person
  (docs/WORKER.md "Calibration"). court3 and court7 pass (1.0 px RMS, drift medians <= 1.13 px).
- **New camera position: AI first pass, then a person confirms** (Scott, 2026-12-22: "an AI does the
  first pass, then the human confirms or refines"). `pipeline/calib_ai.py propose --match <m>` (about
  1 minute; one subscription Claude call through `pipeline/claude_cli.py`, the only place the pipeline
  runs `claude`):
  1. images: the background with pixel rulers (labels in source px) scaled to 1280 px, plus one
     280 px crop at 2.5x around where each landmark sat on the newest earlier calibration of the same
     image size (`--prior <match>`; `--prior none` or no calibration at all: a 4x2 grid of crops).
     About 10 images, ~11k input tokens. Prompt, images and answer are kept in `work/<m>/calib/ai/`;
     the answer is cached per input (`--fresh` asks again).
  2. Claude answers in a JSON schema (`calib_ai_answer.py`): pixel positions of the 10 landmarks that
     can be in view, `visible`, a confidence, notes. The **near corners are not in the vocabulary**:
     the camera hangs at the near back glass, so they are below and beside the frame (they are in
     `ext.not_visible` of every calibration so far). The answer is checked: names, inside the frame,
     finite; a RANSAC homography drops a point more than 20 px from the consistent others.
  3. guides through the points (as for clicked points) and `calibrate.fit_camera` on the background
     refine the lines. When the refined landmarks fit (≤ 2.5 px RMS), every point is **snapped** to
     its refined line crossing (and landmarks the answer lacked but the lines give are added);
     otherwise only points within 12 px are. Score: the fit RMS, each point's snap distance, line
     inlier fractions (each ≥ 0.3; side-wall edges are ~0.45-0.6 on good fits), camera position,
     drift on single frames at the check times (≤ 2 px). Overlays: `work/<m>/calib/ai/check/`.
  4. `data/<m>/calibration_points.json` gets the snapped points with `"status": "proposed"`,
     `"source": "pipeline/calib_ai.py"` and an `"ai"` record (raw answer points, confidence,
     dropped points with the reason, notes, score). A bad score is saved too: the person refines it.
     A file a person clicked or confirmed is never replaced (`--force` to). Exit 0 when a proposal was
     written, 2 when not (no background, Claude failed, human points present).
  The worker (docs/WORKER.md "Calibration") runs this pass by itself after `new` when reuse failed, then
  waits for the confirmation.
  `calib_setup.py guides` (and so `run.py calibrate`, which then exits 2) **refuses a proposal** until it is confirmed
  (`--accept-proposed` overrides, for tests). Then a person opens the calibration page (below): the
  proposal's points are pre-placed (dashed rings, "AI" in the list) with its score and notes; drag a
  point that is off, click to add, ✕ / Del to remove, then **Confirm points** (saves
  `"status": "confirmed"`, keeps the `ai` record). Files without `status` (clicked before
  2026-12-22) count as confirmed.
  Measured on 2026-12-22 against the accepted calibrations (crops placed from the OTHER court):
  court3 answer 9.5 px RMS (8 of 10 within 5 px, worst the far left corner 24 px), after snapping
  1.2 px RMS (max 2.5); court7 answer 3.5 px RMS (max 5.4), after snapping 0.6 px (max 2.0).
  calibrate.py on the snapped points: court3 1.39 px reprojection RMS, keypoints 1.1 px RMS from
  court3's own (max 2.1); court7 1.09 px RMS, keypoints 0.4 px from court7's.
- **Clicked landmarks**: `http://localhost:3000/calibrate.html?match=<m>` (dev server). Click the
  visible landmarks on the background (a magnifier follows the pointer; with 4+ points the court
  is drawn through their homography, and the fit error is shown), drag a point to move it, then
  Confirm: `PUT /data/<m>/calibration_points.json` (the write rules of overrides: docs/WEB.md "Who may write"). The
  picture sits in a grey margin (outside the camera's view; a checkbox hides it) where the fitted
  court shows the projected near corners as dashed diamonds: they are not clickable, and should sit
  symmetrically below-left and below-right of the frame on the side walls' continuation. On the near
  side use the near service line ends and the near T instead. An agent can write
  the same file after looking at the background still:
  `{"image_size": [1920, 1080], "points": {"far_left_corner": [u, v], "near_T": [u, v], ...}}`,
  raw source pixels; names: `far_left_corner`, `far_right_corner`, `far_service_left`, `far_T`,
  `far_service_right`, `net_post_left_base`, `net_post_right_base`, `near_service_left`,
  `near_T`, `near_service_right`, `near_left_corner`, `near_right_corner`. At least 4, not all on
  one line. `calib_setup.py guides` fits a homography to them, projects every court line, clips it to
  the frame (lines shorter than 60 px are dropped) and writes the guides with their kinds and
  bands; landmarks = intersections of the visible lines. Points newer than the guides win.
  Test: 8 of court7's landmarks with +-2 px of click noise gave a calibration of 1.00 px RMS
  (court7's own: 1.03).

Then **look** at `work/<m>/calib_check/overlay_background.jpg` (step 5 below).

## Recalibrating by hand

1. Extract a few full-resolution stills, for example:
   `ffmpeg -ss 600 -i assets/<video>.mp4 -frames:v 1 work/<match>/s_00600.jpg`.
2. Copy `data/court7_2026-12-16/calibration_guides.json` to `data/<new_match>/` and set `video` and
   `image_size`. If the camera is the same, run step 4 directly: the guides only need to be near the
   lines.
3. If the view differs, move each guide's `p0`/`p1` onto its line. Zoomed crops help: draw a pixel
   ruler and read the coordinates. Keep the guides on the parts of a line that you can see. A side-line
   guide can cross players, because RANSAC drops them. Increase `band` if a guide is rough. Drop
   landmarks whose lines are not visible, and keep at least 6.
4. Run `.venv/bin/python pipeline/calibrate.py --match <new_match> --check-dir work/<new_match>/calib_check`.
   It takes about a minute; most of it is frame extraction.
5. **Look** at `work/<match>/calib_check/overlay_*.jpg` and `masks.jpg` (court7's are in
   `work/calib_check/`). Red is the raw-px H, green the lens
   and camera model, yellow the net tape and posts in 3D, magenta the far back glass to 3 m. Cyan
   circles are landmarks re-detected on that frame. Red and green lines must lie on the painted
   lines and wall edges, and the yellow line on the net tape. Check the printed per-line
   `inliers`/`samples`: a low ratio on a straight painted line means the guide is off.
6. If `ext.drift` shows a median above about 2 px for some times, the camera moved. Calibrate each
   stable section separately (one guides file per section) and split the match by time.
