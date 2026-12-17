# F2 (ball) status, 2026-12-17

Branch `worktree-agent-a523d05eae3583c7a`. Last gate-passing commit: `6963d3f` (every commit
below passed scripts/test.sh and golden.sh check: 393/393 identical). No work in progress is
uncommitted.

Commits: d544340 split ball.py; 0e1eba6 tools/ball; 1b0b3c3 export decomposition + ball_image
constants; 6963d3f bench loader + proxy cache path.

## Done
- B-18 ball.py split: ball_camera, ball_cache (BallCache, one owner of paths, B-8), ball_detect,
  ball_seeds (proposals -> seed_segments, B-21), ball_rally, ball_export; ball.py = CLI track|hits|export.
- B-3 P is one read-only MappingProxyType in ball_params.py (6 dead keys dropped, values asserted equal).
- B-4 court.py (G, K_DRAG, HW, HL, NET_H_FLAT 0.90, SERVICE_LINE); CAMERA_C globals replaced by cam.C / Fitter.cam_c.
- Cycle ball <-> ball_verify broken. B-1 tools/ball/{labels,diag,check,verifier_train,markers}.py (`python -m tools.ball.X`).
- B-5 v2 branches removed from export/rally_samples (kept in tools check); B-6 v1 cache fallback removed;
  B-7 export decomposed; B-10 ball_image constants named; B-17 track_rally helpers (statement order kept);
  B-20 dead helpers removed; B-15/X-6 logo masks + verifier holdout rallies -> match_config `ball` (config accessors
  appended to config.py); --match defaults to config.default_match().
- B-9 (partial) loadBenchMatch in ballbench-lib.
- Tests: test_ball_layout.py (pipeline never imports tools), test_ball_export.py (synthetic).
- Track check (not in golden): scratch harness ran track_rally on r184/r122/r031/r047, detection, mask,
  verifier scores, diag, labels merge, check sheets, verifier sheet/labels before vs after in fresh
  processes: identical at commits d544340/0e1eba6 (a final re-run on 6963d3f was in progress at shutdown).

## Skipped / left
- Deferred by plan: B-2 RNG, B-12 silent sync skip. Not done: B-11 dataclass, B-13 logging, B-16 media
  geometry, B-19 merge layers, B-24 --records arg, X-13 _wls dedupe.
- Web package: B-9 extract ballMarker(match, t) from overlay.js draw; B-22 move ballTrail to web/js/balltrail.js.
- F1 (run.py): ball stage inputs should list pipeline/ball_*.py, court.py, models/ball_verifier.pt (B-14).
- Drift: net height 0.92 (dead, removed from ball.py) vs 0.90 flight fitter vs model.COURT 0.88/0.92 vs players 0.9.

## Next steps
- Optionally re-run the track harness on HEAD; then hand back the report.
