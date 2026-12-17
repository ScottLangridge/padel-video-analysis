# F10 status (pipeline fix package)

The branch is `worktree-agent-a07dc2dbd9514bb54`, merged with tidy/sturdy-base at ab6314b. Each commit below passed all three gates: test.sh, the astra snapshot and golden IDENTICAL.

Done:
- A: the logo masks and the verifier holdout are code defaults again, in `pipeline/ball_config.py`; match_config `ball` can override them. The court7 `ball` key is removed (it was identical to the defaults).
- B: MOVED_CODE now has astra_merge (astra_job, jsonio) and fuse (lineup_rules). `tests/pipeline/test_stage_inputs.py` checks that every module a stage imports is either an input or a listed non-input.
- C: the fallback stays removed. The 8ba2148 lookup over all 195 track windows and 195 hits windows found an exact cache every time. Probe: scratchpad F10/fallback_probe.py.
- config.py is split into config / artefacts / match_cli / lineup_rules, with no facade.

Next, in the brief's order: adopt team_in, plus the three "other team" helpers in lineup_rules. After that: trim model.__all__, the players.py re-exports, the court constants, ROOT, the tools/ball bootstrap, the PlayerTracks docs, the track-path unit tests, and the polish items.
