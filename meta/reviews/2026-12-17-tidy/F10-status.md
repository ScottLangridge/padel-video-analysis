# F10 status (pipeline fix package)

The branch is `worktree-agent-a07dc2dbd9514bb54`, merged with tidy/sturdy-base at 9da1f54. Final gates were run on a clean `git worktree add` of HEAD.

Done:
- A: the logo masks and the verifier holdout are code defaults again, in `pipeline/ball_config.py`, for every match. match_config `ball` can override them. The court7 `ball` key was identical to the defaults and is removed, so match_config.json is byte-identical to 8ba2148.
- B: MOVED_CODE now covers astra_merge (astra_job, lineup_rules, jsonio), shots (lineup_rules) and fuse (lineup_rules). `tests/pipeline/test_stage_inputs.py` walks each stage's transitive pipeline imports. Every module must be either an input or listed in NOT_INPUTS.
- C: the fallback stays removed. I ran the 8ba2148 lookup over all 195 track windows and all 195 hits windows of court7, and every one found its exact `cands/` cache. court7 is the only match with ball work.
- config.py is split into config / artefacts (ROOT) / match_cli / lineup_rules. There is no facade.
- team_in is adopted in shots.py and hits_audit.py. The three "other team" helpers are now lineup_rules.opponent_or_none, opponent_or_unknown and far_team_of.
- astra_job has the max_fails=None guard.

Second session (also done; each step gated and committed):
- Court constants come from schema.COURT.
- model.__all__ is trimmed to the names read as `model.<name>`.
- players.py no longer has its test-only re-exports.
- ROOT is defined once, as artefacts.ROOT. calibrate and ball_verify keep their str/abspath ROOT, with a comment saying why.
- tools/ball no longer changes sys.path on import; tools/pipeline_path.py replaces it.
- PlayerTracks documents each method's contract in a table.
- New tests: test_ball_track_seams (the flight_specs / bounds / seeds pieces of ball track) and test_fusion_units.
- jsonio: the temporary file name is unique per process and thread, and the file mode stays 0644.
- media: log_flag must now be passed explicitly.
- calibrate: fit_camera returns a CameraFit dataclass.

Nothing on the F10 list remains.
