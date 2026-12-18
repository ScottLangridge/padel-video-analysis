# G1 status: ball and court constants (round 2)

All six items done. Branch `worktree-agent-a7610aefdc447e39c`, on top of f1b0708.

## Items

1. **Net height: one source, real sag.** Done in 4e251ca. `court.net_tape_height(x)` reads
   `schema.COURT` (0.88 m at the centre, 0.92 m at the posts). The height is a parabola in x/HW,
   held at post height beyond the posts. Why a parabola: a tensioned cable sags as a catenary,
   which at a 4 cm sag over 5 m differs from a parabola by much less than 1 mm. It is also the
   shape `calibrate.py` already fits the camera to, so the camera and the fitter agree on where
   the tape is. The ball flight fitter (`violations` for net crossings and net contacts, and the
   `refine` residual and penalty) and the players export (`net_tape_row`) now use it.
   `NET_H_FLAT` and `NET_TAPE_Z` are deleted. Every caller has the ball's or the tape point's x,
   so no single height is needed anywhere. Test: tests/pipeline/test_court.py (shape, parity with
   `calibrate.net_tape_height`, the fitter flags a 0.95 m crossing near a post but not at the
   centre).
   Measured effect (scratch, read-only):
   - Ball: 14 court7 rallies (58 flights) were re-tracked, each in a fresh process, with the
     B-2 fix only and then with B-2 plus the sag. 6 of the 58 flights change their chain. No flight
     changes its contacts or outcome. The net clearance moves by -1.5 to +2.0 cm (r105 flight 1:
     +1.1 cm becomes -0.4 cm over the tape).
   - Players: the tape's image row moves by up to ±1.35 px, against a ±2–3 px test window. 340 of
     100,476 boxes are re-placed (up to 2.8 m). Net-tape hidden-feet boxes go from 2189 to 1955,
     and their median |y| from 2.51 to 2.45. docs/PLAYERS.md already shows the new values, so it
     will match only after the rerun.
2. **B-2 RNG.** Done in 8372b0e. `contact_grid` takes `rng` from its caller and has no default.
   `fit_flight(seed=...)` creates its own generator. `track_rally` passes
   `flight_seed(rally id, flight index)` (crc32). Re-tracking one rally now gives the same record
   as the full run. Measured on the same 14 rallies, old code in a fresh process against the
   existing checkpoints (which shows the bug): 3 of 58 chains differ. r056 flight 5 even becomes
   `net` instead of `out_right`. The new seeded code against the old code changes 3 of 58 chains.
   Tests: `TestFitRandomness` in test_ball_track_seams.py.
3. **B-12 proxy sync skip.** Done in 53c7486. `ball_sync.align` now returns the reason for a skip
   (None when it synced). Export counts the reasons and prints one line per reason. Missing proxy
   config, missing proxy file, an fps ratio other than 2:1, and a missing image track print a
   `WARNING`. Short or peak-less windows are only noted. I chose a warning over an error because
   ball.json is still valid (3D, events, outcomes): only the overlay is up to one frame off the
   proxy. Short or peak-less windows are normal per-window cases, and an error would block the
   whole stage for them. ball.json bytes are unchanged. Tests: test_ball_sync.py.
4. **hits_audit `--match`.** Done in 004d762. It now uses `match_cli.add_match_arg` and
   `match_arg`. Test in test_match_arg.py: with two configs, `--match X` works, and leaving it out
   exits.
5. **fps 50 default.** Done in 3af5821. `ball_cache.source_fps(match)` reads match_config
   `video.source.fps` and probes the video with ffprobe when that is missing. It has no default.
   `load_window_cands`, `ray_aligned_s`, `ball_image.image_samples`, the tools' `crop_sheet`,
   `label_rally` and `check_sheet`, and the hits_audit sheets (`source_geometry`, which also drops
   the 1920x1080 guess) now receive the fps explicitly. `ball_image`'s 50 is renamed `TUNED_FPS`:
   it is the decoder's time unit (20 ms), not a video rate. The output for court7 is identical
   (its source is 50 fps). Tests: test_ball_config.py `TestSourceFps`.
6. **Ball scripts' `--match`.** Ticked in TASKS as accepted, with no code change.

TASKS lines ticked in 18a51ef.

## Gates (after a clean `git status`)
1. scripts/test.sh: all 49 suites passed.
2. Astra cache snapshot: identical, no calls.
3. golden check: IDENTICAL (393 files).
4. UI snapshots: OK, 160 files match. The 404s on the synthetic match are the known TASKS item.

There are no golden or UI differences. Golden builds ball.json with `ball.py export` from the
existing checkpoints and reads the existing players.json. Items 1 and 2 change only `ball track`
and `players export`, which golden does not run. Items 3–5 leave the output identical.

## Stages the orchestrator must rerun on court7 for the change to take effect
- **players: `export` step only** (the cheap one, from the cached tracklets.npz and
  identities.json). The detector is not needed: the tape height affects only
  `refine_hidden_feet` in the export.
- **ball: `track`** after deleting `work/court7_2026-12-16/ball/rallies/*.json`. Track never
  refits existing checkpoints, so without the delete the B-2 and sag changes do nothing. Candidates
  and verifier scores are cached, so this is CPU fitting only, about 5.8 CPU-hours in the last run.
  Then run `ball export`.
- Then **fuse** and everything downstream (shots, the committed match.json), and re-record the
  golden, UI and ball-bench baselines.

## Follow-ups outside my area (not done)
- `calibrate.py` keeps its own copy of `net_tape_height`, with the same formula. It could import
  `court.net_tape_height`; the output would be unchanged.
- `web/js/views/shotdata.js` `netTape` uses a **linear** sag, while Python uses a parabola. They
  differ by at most 1 cm, at |x| = 2.5 m. This should be one shape: web owner's decision.
- tools/ball/diag.py hard-codes `PROXY_FPS = 25.0` (the proxy rate, not the source fps).
- Measurement scripts and outputs: /tmp/claude-1000/s/369534157311/scratchpad/round2/G1/
  (run_one.py, compare.py, compare.txt, players_effect.py).
