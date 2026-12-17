# Prototype notes (reference only)

**Status: the prototype is thrown away.** It exists only as a reference. None of its decisions, thresholds,
formats or results are taken for granted. The new version is designed from scratch. Read this file as
"lessons and ideas to consider", not "things to reuse". Its derived data (CSVs, JSON) must **not** seed the new
pipeline; at most it is an unverified rough cross-check, and section 5 shows it is for a different recording anyway.

Source: `prototype/Padel-Video-Source.zip` (text-only snapshot, zip mtimes 2026-12-16 23:15), removed from the tree on 2026-12-17; recover it with `git show b4faaf5:prototype/Padel-Video-Source.zip > Padel-Video-Source.zip`. Extracted to
`meta/scratch/prototype/Padel-Video-Source/` (gitignored). No footage, caches or binaries are included.
The README states that no Claude/OpenAI API was used; nothing in the code references Astra, codex or GPT.
The prototype was **not** produced by Astra. It is hand-tuned classical CV and DSP.

## 1. What it did end to end

Two separate implementations:

**A. Short-rally 3D replay (19 s demo clip, 950 frames, nominal 50 fps).** Mostly hand-labelled.
- `analysis/ball.txt` (ball pixel keyframes) and `analysis/players.txt` (foot pixels every 0.25-0.5 s at 480x270, doubled) were picked by hand.
- `analysis/build.py`: cubic Hermite interpolation of the labels; nudges the ball toward nearby blobs from `analysis/motion.py` (median background + temporal residual at 960x540) within 3.5 px. Ball depth comes from 25 **hand-typed depth knots** (contacts, bounces, glass); height is solved from pixel + depth. Writes `rally-replay/dist/tracks.js`.
- `rally-replay/dist/events.js`: derives contacts from velocity changes in the 3D track (hit, bounce, net cross, wall/glass, exit) and runs a padel rules engine (serve in box, double bounce, out before bounce, glass, let, fence, outside play). Node tests (`analysis/events.test.cjs`) use synthetic trajectories; `analysis/check.cjs` smoke-tests the renderer with a fake canvas.
- `analysis/export.cjs` + `render.py` render an MP4; `offline.py` builds a self-contained HTML with base64 video.

**B. Full-recording analysis (59 min 05 s, `ORIGINAL_1920x1080_50fps.mp4`, 1,831,891,085 bytes).** Automated, 2D only, Windows-only.
Order from `Rebuild-Match.ps1`; four C# tools compiled with .NET Framework `csc`; Python stages use NumPy only; FFmpeg for decode.
1. `decode.py`: one-minute raw YUV420 chunks, 640x360, 25 fps (>30 GB scratch). Audio to 8 kHz mono s16.
2. `audio.py`: locate the test clip in the master by audio cross-correlation (envelope, then sample-precise); 24 ms spectra at 4 ms hop. `bg.py`: median background from frames every 26 s. `sound.py`: onset detector (spectral flux vs local baseline + amplitude, local max over 41 samples).
3. `balls.cs`: bright blobs above background (+16) and previous frame (+14) inside a trapezoid court mask; records size, contrast, chroma, clutter. `trails.cs`: seeds pathlets from blob pairs 1-2 frames apart, grows both directions with constant velocity + gravity-like term, tolerance grows with speed and misses (max 3), greedy non-overlapping selection. `motion.py`: quality filter, split at acceleration breaks. `flights.py`: monotone arcs crossing the net row, scored heuristically.
4. `people.cs`: every 4th frame, sliding-window body template on integral images of foreground/dark/shoe/skin masks (size scales with image row); up to 5 per half. `kit.py`: white-shoe/red/pale/hair pixel counts. `assign.py`: Viterbi DP per pair over 6 candidate slots (incl. "invisible") at 6.25 Hz, combining detector score, hand-coded clothing-colour rules per player and per half, and a motion cost scaled by projected height. **End change at 1665 s hard-coded.**
5. `contact.py`: back-projects each flight to a contact time/position, tests audio onsets nearby with a **hard-coded piecewise A/V lag** (+0.103 s before 1310 s, +0.005 s to 1790 s, -0.088 s after; +0.036 s for the far end), picks the nearer player of the hitting pair. Lobs via isolated upward fragments. Dedup within 0.96 s.
6. `swing.cs`: frame-difference counts in 8 zones around each player at 12.5 Hz. `acoustic.py` / `swings.py`: tiny NumPy MLPs trained on the pipeline's own confident contacts (self-training, 5-fold by minute). No ground truth.
7. `fusion.py` / `report.py`: combine flight score with acoustic x swing salience, may reassign player, add "Swing + sound" contacts (no ball path), rank Stronger/Check, write CSVs. `build.py`: embed into `review.html` -> `Match-Review.html`.

Output: 734 contacts (643 with flight, 91 swing+sound; 415 Stronger, 319 Check; P1-P4 182/181/226/145).
Only validation: the 9 hits of the demo clip, matched in order. README calls this a development check, not accuracy.

## 2. Data formats (for orientation only; not a spec for the new version)

All full-match coordinates are **pixels in the 640x360 analysis image**, origin top-left. Times in seconds on the
master container clock; frames 0-based at 25 fps.

| file | columns | example |
|---|---|---|
| `match/results/ball_tracks.csv` (15,576 rows) | `hit_id,frame_25fps,seconds,x,y` (joins to hits.id; gaps = no sample) | `1,674,26.96,310.5,186.0` |
| `match/results/player_tracks.csv` (22,156 rows, 6.25 Hz) | `seconds,P1_x,P1_y,P2_x,P2_y,P3_x,P3_y,P4_x,P4_y` (foot point; 0,0 = missing) | `0.0,335,71,336,70,456,152,387,124` |
| `match/results/hits.csv` (734) | `id,seconds,time,player,pair,end,zone,source,review,sequence`; pair A=P1,P2, B=P3,P4; end Near/Far; zone Front/Back (feet within 5 m of net); source `Flight` / `Flight + swing` / `Swing + sound`; review `Stronger`/`Check` | `1,26.877,00:26.88,P3,B,Near,Back,Flight + swing,Stronger,1` |
| `match/results/sequences.csv` (274) | `sequence,start,end,seconds,hits,to_check,order` (alternating ends, gap <= 3.25 s; singletons included) | `1,00:26.88,00:27.72,0.85,2,1,P3 P2` |
| `match/results/players.csv` (4) | `player,hits,flight,swing_sound,stronger,check,front,back,before_change,after_change` | `P1,182,161,21,102,80,18,164,83,99` |
| `analysis/events.json` (demo) | `{events[], result, shots, raw[], settings}`. Event: `frame,time,type(hit/bounce/cross/wall/exit),x,y,z` (metres) + `uncertain,kind,label,detail,category,shot`; hits add `player,team,distance,launch,forward`; crosses add `clearance` | `{"frame":109,"time":2.184,"type":"hit","x":-2.722,"y":2.22,"z":0.794,"player":1,"team":"near","kind":"serve",...}`; result `{"kind":"out","winner":"far","label":"Out before bounce","review":true}` |
| `analysis/time.json` (demo) | array of 950 frame timestamps (s), about 0.020 s steps with jitter | `[0.0, 0.023, 0.043, ...]` |
| `analysis/motion.json` (demo) | 950 arrays of blob candidates at 960x540: `[u, v, peak_residual, n_pixels, width, height, brightness]` | `[633.9, 366.2, 137, 39, 12, 6, 248]` |
| `rally-replay/dist/tracks.js` (demo) | `[t, ball_u, ball_v, ball_X, ball_depth, ball_height, 4x(foot_u, foot_v, X, depth)]`, 960x540 pixels, metres | `[0.0,230,351,-2.948,1.95,0.998,238,418,-2.961,1.876,...]` |

**Court calibration.** None in the proper sense: no homography, no line detection. A hand-fitted 1-D perspective
formula: depth `s = 2396/(v-6) - 3.94` m (v = foot row at 960x540), lateral `X = (u-462)(s+3.94)/440`; origin mid
near baseline, net at s=10 m. Ball height/depth ambiguity resolved only by hand-typed depth knots (demo only).

## 3. Lessons: what seemed to work, what were hacks

Seemed to work (unverified beyond the 9-hit demo):
- Fixed camera -> median background + bright-blob detection + bidirectional trail linking found ball flights cheaply on CPU.
- Audio onsets carry a real hit signal; used to time contacts and to rescue contacts without a ball track. Audio cross-correlation aligned a clip with the master well.
- Clothing/kit colour plus a pair-constrained DP gave consistent player identity over an hour.
- Grouping contacts into sequences by alternating ends + a gap threshold is simple and roughly right.
- Rules engine as "ordered contacts -> decision", tested with synthetic 3D tracks: a clean separation.
- Human-in-the-loop review (confirm/reassign/remove/add hit, export) was useful.

Hacks / fragile / failed:
- Dozens of magic thresholds tuned to one recording. README: "camera, colour cues, duration, end switch and timing offsets are recording-specific".
- End change (1665 s) and A/V lag (about 190 ms drift over the hour, piecewise) supplied by hand; 1625-1685 s excluded.
- Player colour rules hand-written per player and per half.
- Classifiers self-trained on their own outputs; "Stronger/Check" are not probabilities; no measured precision/recall.
- Full match 2D only: no ball height, bounces, net clearance, in/out. The 3D demo needed hand labels, so it does not scale.
- Neighbouring courts visible through glass cause false detections (UI caveat).
- Sequences are not points: missed shots split rallies, warm-ups count, no score.
- Windows-only tooling (PowerShell, .NET csc, Segoe UI); >30 GB raw YUV on disk.

## 4. UI (for inspiration)

**`Match-Review.html`** (built from `match/review.html`; data embedded as JSON + base64 tracks; MP4 loaded from beside it):
- Header: "Demo rally 45:44" jump; "Export hits" CSV.
- Summary cards: total + per player hit counts; click to filter the log.
- Video with canvas overlay: player markers and ball trail (toggles); amber diamond on hits to check.
- Timeline: per-minute hit-activity bars (clickable) over a seek slider; play, prev/next hit, frame step, speed 0.25-2x, "+ Hit here".
- Hit log panel: filters (all/check/stronger/ball tracked/swing+sound/reviewed/removed, before/after end change); per-hit edit (confirm, reassign, remove, replay lead-in); edits kept in localStorage.
- Footer: longest sequences; caveats.

**`rally-replay/dist/`** (19 s demo):
- Three synced panels: video + overlay (ball trail, dashed where estimated; player numbers), rotatable 3D side view, overhead plan (click a player to follow).
- Fading bounce shadows; ball/players toggles; near/far colour key.
- Scrubber with event ticks, frame step, loop, speed, fullscreen, prev/next shot.
- Event bar with label + reason ("Serve in box", "Net cleared, clearance 1.57 m", "Out before bounce"); events dialog with filters and JSON export.

## 5. Same video as `assets/Court7___16-12-2026___20-00-46___21-30-17_...mp4`? **No.**

- Asset (ffprobe): 1920x1080, 50 fps, duration 5354.04 s (89:14), 2,767,026,645 bytes.
- Prototype master: 3544.755 s (59:05; seek max in UI), and `Rebuild-Match.ps1` asserts 1,831,891,085 bytes. Different file and duration.
- Both have the same bitrate (about 516 KB/s) and the same camera geometry: in an asset frame (960x540) the net is at row about 175-180
  and the centre line at column about 465-470; the prototype formula puts the net at row 178 and centre at 462. So it is very likely
  the **same court/camera (Court 7, Playsight, Nuffield Health Leeds)**, but a **different session** (or at best an unknown subset; a
  59-min cut of an 89-min file was not confirmed and nothing points to one).
- Player positions at matching timestamps (300 s, 1500 s; zero offset assumed) do not match the asset frames. Players in asset frames (orange shirt,
  green shirt + cap, dark tops) do not obviously match the prototype's IDs (light cap, green then sleeveless, white shoes, yellow racket).
- No timestamps, dates or filenames in the prototype link it to 16 Dec 20:00-21:30.
- Conclusion: its derived data is **not usable as a cross-check for this video**, not even a rough one. At most its camera formula
  is a sanity reference for our own court calibration of the same camera.

## 6. Considerations for the new version (ideas to evaluate, not decisions)

Ideas worth evaluating:
- Fixed-camera tricks (median background, foreground masks, court polygon mask that excludes neighbouring courts).
- Audio onsets as a hit-timing signal and second vote. If used, estimate A/V lag automatically, not by hand.
- Clothing colour as an identity cue, learned from seed frames (possibly one Astra call) rather than hand-written rules; pair/half constraints in tracking.
- Gravity-aware bidirectional ball-trail linking; contact = flight start nearest a player of the hitting pair.
- Hit-log shape (time, player, pair, end, zone, source, confidence, sequence) and a review/correct/export UI loop.
- Rules-as-ordered-contacts with synthetic-trajectory tests, only if 3D ball tracking is attempted.

Avoid repeating:
- Magic numbers tuned to one recording; hand-coded end change and lag; per-player hand rules.
- Self-training without ground truth; unmeasured confidence labels.
- Windows-only C#/.NET + raw-YUV-on-disk architecture (stream from FFmpeg instead).
- A 1-D perspective formula in place of calibration.

Gaps the prototype never closed:
- Real court calibration (homography from court lines/corners) so positions are in metres: distance, heatmaps, zones, speed.
- A robust person detector/tracker (for example a small CPU YOLO at low fps) instead of a template detector.
- Automatic end-change detection.
- A small hand-labelled ground-truth set from **our** video, built early, to measure precision/recall.
- Keeping observed samples separate from interpolated/reconstructed data (the README's own advice).
