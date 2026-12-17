# F10 status (pipeline fix package)

The branch is `worktree-agent-a07dc2dbd9514bb54`, merged with tidy/sturdy-base at 9da1f54. Final gates were run on a clean `git worktree add` of HEAD.

Done:
- A: the logo masks and the verifier holdout are code defaults again, in `pipeline/ball_config.py`, for every match. match_config `ball` can override them. The court7 `ball` key was identical to the defaults and is removed, so match_config.json is byte-identical to 8ba2148.
- B: MOVED_CODE now covers astra_merge (astra_job, lineup_rules, jsonio), shots (lineup_rules) and fuse (lineup_rules). `tests/pipeline/test_stage_inputs.py` walks each stage's transitive pipeline imports. Every module must be either an input or listed in NOT_INPUTS.
- C: the fallback stays removed. I ran the 8ba2148 lookup over all 195 track windows and all 195 hits windows of court7, and every one found its exact `cands/` cache. court7 is the only match with ball work.
- config.py is split into config / artefacts (ROOT) / match_cli / lineup_rules. There is no facade.
- team_in is adopted in shots.py and hits_audit.py. The three "other team" helpers are now lineup_rules.opponent_or_none, opponent_or_unknown and far_team_of.
- astra_job has the max_fails=None guard.

Not done (left for a follow-up, in the brief's order):
- trim model.__all__ (the names read are listed in the F10 report)
- drop the players.py test-only re-exports
- import the court constants from schema in calibrate, fusion/output and player_tracking/export
- remove the remaining ROOT definitions (artefacts.ROOT is the canonical one)
- the tools/ball sys.path bootstrap
- PlayerTracks contract docs
- unit tests for the ball_rally / ball_seeds pieces
- jsonio unique temp names (keep the 0644 mode)
- explicit media log flags
- the calibrate fit_camera dataclass
