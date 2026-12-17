# Adversarial review: players.py, astra*.py, calibrate.py (2026-12-17)

Scope: `pipeline/players.py` (+ `docs/PLAYERS.md`), `pipeline/astra.py`, `pipeline/astra_annotate.py`,
`pipeline/astra_merge.py` (+ `meta/ASTRA.md`), `pipeline/calibrate.py`. Outputs checked:
`work/court7_2026-12-16/players.json`, `data/court7_2026-12-16/astra/{overview,chunks,annotations}.json`,
the raw chunk answers `work/court7_2026-12-16/astra/chunk_cNN_v2.json`, and `work/.../ball.json` as a
third source. Check scripts were run from the scratchpad. Nothing in the code was changed.

## Summary of data-level checks

| Check | Result |
|---|---|
| Astra hit times inside their rally | 1361 / 1361. No overlapping rallies, no duplicate hit times (< 0.3 s) |
| Hitters alternate teams (faults and lets excluded) | 0 violations in 1126 consecutive pairs (see finding 2: too perfect) |
| Hitter's end (Astra team + chunk `near_team`) vs that player's `y` sign in players.json | 1339 agree, 0 disagree, 22 have no position. Set 3 (P2/P4 relabel) included |
| Hitter's team and near team vs players.json `lineups` | 1361 / 1361 agree on both |
| Astra `serve_side_camera` vs players.json x of Astra's server | 192 agree, 3 disagree |
| Returner on the diagonal from the server (players.json x signs) | 186 agree, 3 disagree (all near x = 0) |
| ball.json hits (3 windows) vs Astra hitter = the players.json player nearest the ball | 22 / 25 agree. Of the 3 that differ, the 920.25 s still shows Astra is right (P1 is serving) and ball.json's court position is wrong; the 2 far-end cases cannot be judged from a still |
| Astra hit time vs ball.json hit time | n = 27, median -0.07 s, median abs 0.16 s, p90 0.44 s |
| players.json speed > 8 m/s | 0 between two observed samples. 6 steps for P2 (max 8.5 m/s) touch interpolated samples. 0 jumps > 8 m/s across 0.4-5 s gaps |
| players.json outside the court + 0.6 m | 0 samples. **Vacuous**: guaranteed by the detection filter (players.py:254, :479) |
| Player on the wrong half for its line-up (> 0.5 m past the net) | P1 87, P2 51, P3 107, P4 0 of ~23.5k samples (≤ 0.5 %) |
| Two players within 0.3 m of each other | 9 samples in total |
| Source vs proxy timeline (pixel diff of source frame vs proxy at ±2 s) | In sync at 5 s, 1500 s, 4000 s (best offset 0.0 s each). The source video stream has `start_time = 1.342 s`. players.py's first chunk still has 300 frames (ffmpeg pads), so its time labels are correct |
| Serve: Astra's server is the deeper player of its pair | 210 yes, 17 no. Stills (4109 s, 2132 s) show the 17 are a both-back formation (both players at y ≈ -8), not errors. Inconclusive as a check |
| Overlap self-consistency: the same 8 s seen by two consecutive chunks | 66 hits reported in overlaps. Only 19 pairs match within 1.2 s, and 28 hits appear in one chunk only. Of the 19 matched pairs, 12 name the same player and 16 the same team |
| Game scoring (`games[]`) | Only 3 `valid` + 1 `golden_ok` of 29 complete games. The server rotation is perfectly regular (P2, P3, P1, P4, ...), so the grouping is fine and the failures come from `winner_team` or from missed or extra rallies |

Overall: players.json and Astra agree very well on **which end and which team** hit, including the
set-3 line-up, and on the serve side. Two things are weak: Astra itself at chunk edges, and its
point winners.

---

## HIGH

### 1. Chunk-edge fragments and duplicate rallies survive the merge (astra_merge.py:283-297, :151-165)
**FIXED** (cc3c9f1). Pairing within 4 s plus time-matched hits (order-preserving DP), one owner per pair, both hitters kept where the calls disagree (x0.5 confidence, `hits[].alternatives`), one-call-only hits x0.7, fragments dropped when the neighbour saw that time with margin, no hit before the serve. r066, r067 and r150 are merged into r065, r068 and r151; r040 and r192 are dropped (`dropped_fragments`). r089 now has P1 serve + P4 return (both calls) + P2 volley (c14 only). The 8 s overlap stays: with this merge a 30 s overlap would add ~15 % credits for little gain. Regression test: `tests/pipeline/test_merge.py`.
**Rally id changes:** r040, r066, r067, r150, r192 are retired (never reused; `summary.ids`). All other 195 ids are unchanged and still in time order. Spans/hits changed for r008, r033, r059, r089, r160, r166, r174, r183, r184 (merged across an overlap).
All 5 rallies flagged `cut_by_chunk_edge` are junk that the stitcher should have merged or dropped:

| id | span (s) | chunk | what it is |
|---|---|---|---|
| r040 | 1486.0-1487.5 | c07 | 1 hit at the clip start ("follow-through, preceding exchange missing"). r039 ended at 1476.5 |
| r066 | 2163.0-2163.9 | c11 | tail of r065 (c10, ends 2161.7): 1 P4 volley, `winner B` |
| r067 | 2170.0-2171.0 | c10 | 0 hits, "preparation for the next serve" = start of r068 (c11, serve 2173.98) |
| r150 | 4403.8-4407.0 | c24 | serve 4404.45 + return 4406.75, a **duplicate of r151** (c25: serve 4410.40 + return 4412.13). The still at 4404.45 s shows P1 walking back, not serving. The still at 4410.4 s shows the serve follow-through. c25 covers 4399-4569 and reports nothing at 4404 |
| r192 | 5183.0-5184.6 | c30 | 1 hit at the clip start, `winner B`; tail of r191 (c29) |

Cause: `merge_annotations` only stitches when **both** chunks report a rally and their spans overlap
within 1 s (`> -1.0`). The gaps here are 1.3-1.35 s, or the rally was reported by one chunk only, or
its time is off by 6 s. Effect: rally count +5 (2.5 %), 3 phantom `winner B` points, wrong game
verdicts (r040 got `winner_conflicts_game_scoring`).

Second effect: the stitch splits hits at the middle of the overlap. Where the chunks disagree, hits
are lost. r089 (2787-2795): c14 has P1 serve 2790.39, P4 return 2791.94, P2 volley 2794.38. c15 has
P4 lob 2787.58, P1 forehand 2790.73, P4 forehand 2791.93. The stitched rally keeps 2 hits:
the serve from c14 and the forehand from c15.

Fix: in the overlap, choose a single owner per rally, not a hit-level splice. Prefer the chunk where
the rally lies furthest from that chunk's edges, and take all its hits. Drop any fragment that starts
or ends within EDGE of a chunk edge when the neighbouring chunk covers that time with margin, whether
or not the neighbour reports it. Make the match tolerance several seconds and test hit-sequence
similarity, not only the span. Better structurally: make the overlap larger than the longest rally
(≥ 30 s) and let each chunk own only its central part.

### 2. Astra's hitter IDs and point winners are less reliable than the clean flags suggest (data)
**FIXED in part.** `summary.overlap_self_agreement` reports the repeat measurement with the new matching: 24 pairs, same player 17 (71 %), same team 21 (88 %), 8 one-call-only hits. Disagreements lower the confidence and keep both candidates. **DEFERRED** to the fusion owner (pipeline/fuse.py): using end/team from players.json and the ball as hard constraints.
- Overlap self-consistency (above): two calls on the same frames agree on the player for 12 of 19
  matched hits and on the team for 16 of 19. 28 of 66 hits are reported by one call only. In c24/c25
  (4399-4401 s) the team order is inverted for 3 consecutive hits. Edges are the worst case, but this
  is the only repeat measurement there is.
- `winner_team`: 25 of 29 complete games break padel scoring, e.g. game 4 (P1 serving) A 1 - B 6 in 7
  rallies, game 29 A 2 - B 7. `winner_inconsistent_with_end_reason` fires only once, so the winner
  follows the last hitter and end reason. The errors are in those, or in missed or extra rallies.
- 0 same-team consecutive hits in 1126 pairs, although 24 rallies have hit gaps > 3 s. Missed hits
  would break alternation, so the model is probably **enforcing** alternation. The alternation check
  therefore cannot detect missed hits.

Fix: treat Astra hitter and winner as priors to fuse, not as ground truth. Use the checks that work
as hard constraints in fusion: end and team from players.json (100 % agreement), and the nearest
player to the ball where ball.json exists. Keep `game_fit` as a flag only. Report the overlap
self-agreement as a metric in `summary`.

### 3. Hard-coded match facts in the Astra pipeline will silently produce wrong data on a new video
**FIXED** (517bb17, 2496d78, cc3c9f1). `data/<m>/match_config.json` read through `pipeline/config.py`; `--match` everywhere (defaults to the only config). Clip source from `astra.source`, in clip names and the cache key (legacy keys still hit: zero re-spend, verified on all 33 cached chunk answers). Line-ups from players.json (`config.lineups`), `LINEUPS` gone. Prompt versions carry their player rendering: v1/v2 `fixed_teams` (what was sent), v3 `lineup` (from the line-up at the chunk). The set-3 relabel is derived per chunk from what its prompt listed vs the real line-up, team letters included (`serving_team`, `winner_team`, changeovers). `plan` refuses a chunk that holds play under two line-ups. Overview source string and conventions are generated.
- `astra.py:39` `DEFAULT_SOURCE = work/proxy/match_360p10.mp4` is **global, not per match**, and
  `build_clip` (astra.py:89) leaves the source out of the clip name. A second match would cut clips
  from the first match's proxy. `astra_annotate.py:36` `ACTIVITY = work/activity.csv` has the same
  problem.
- `MATCH` constants: astra_merge.py:22, astra_annotate.py:33. There is no `--match` flag.
- `LINEUPS` with `from_s: 3905.0` and the P2/P4 relabel (astra_merge.py:34-40),
  `OVERVIEW_PARTS` (:26), the source string "2 calls (0-2680 s, 2680-5354 s)" (:82), and the
  conventions text "set 3: P1+P4" and "ends swap only between sets" (:399, :402).
- `PLAYER_DESC`, `TEAM_DESC`, `TEAM_PLAYERS` (astra_annotate.py:51-59) describe this match's clothes.
  `render_prompt` ignores line-ups, so the set-3 prompts told the model that the black-shirted near
  player is "P2 = charcoal". The relabel hack exists to undo that.

The relabel is correct here. c22 starts at 3917.5 > 3905 and c21 ends at 3861.25, so no chunk
straddles the change. All set-3 hits land on the right end and team in players.json (1361/1361).
It is correct only because no chunk straddles a line-up change, and because the team letters in
the prompt happen to match "A = the team with P1". `serving_team` and `winner_team` are not
relabelled (astra_merge.py:341, :344).

Fix: one per-match config (`data/<m>/match.json`: video, proxy, line-ups per set, player
descriptors). Make players.json `lineups` and `changeovers` the source of line-ups (they agree
exactly: P1+P4 vs P2+P3 from set 3). Render each chunk prompt from the line-up at that chunk, so no
relabel is needed. Assert that no chunk straddles a line-up change. Add `--match` everywhere.

### 4. players.py is tuned to this camera and this match's format (players.py:54-58, 686, 883-925, 1240, 1313-1325, 1475)
**FIXED** (517bb17). Tiles and crop are derived from the calibration (`derive_tiles`: far 537..1363 x 145..421, near from y 208, crop 145 for this camera); this match pins the values its cached detections used (`match_config.json` `detect`), and new chunks record their tiles. `segment_periods` no longer assumes long periods: 10 s bins, 90 s windows with a 20 s guard, clipped at boundaries already found, plus a swap test (players reappear on the other half). `tests/pipeline/test_periods.py` interleaves set-1/set-2 footage in ~2 and ~4.5 min blocks (odd-game changes): 9/9 joins found within 20 s; the old version found 2/9 (it did find all of a gentler 2.5-6 min variant). On this match: same 2 boundaries, identical tracks for all 4 players. Naming uses the overview's `start_end`/`start_position` after its `warmup_end_s` and is checked against its clothing words (lightest/darkest/reddest: 3/3 agree, `naming` in players.json). `grab()` uses the calibrated size.
- `TILES` (far tile 560-1360 x 100-420 px) and `CROP_Y0 = 100` are pixel boxes for this camera.
  Derive them from the calibration: project the far half and the court volume.
- `segment_periods` assumes long end periods: windows of `PERIOD_WIN` x 30 s = 3 min on each side,
  and `PERIOD_SPLIT = 0.55`, tuned on this match's two changeovers (0.78, 0.69). Standard padel
  changes ends after every odd game, so periods are ~1-2 games (3-8 min). The 3-min windows would
  then straddle the next changeover and dilute the score, and identities, line-ups and
  `team_cost` would all degrade. Test this on a match that changes ends often, or segment from
  occupancy (both halves' colours) at a finer scale.
- Naming (players.py:1313-1325): P1-P4 = near pair of the first line-up, ordered left to right by
  median x over 600-720 s (`WARMUP_S = 600`). Astra names players by its own overview. The two agree
  here (P1 orange near-left, etc.) **by convention, not by matching**. Match the names by appearance
  (the overview descriptors against `colours` and `appearance`), or make players.json the single
  owner of names and feed them to the Astra prompts.
- `grab()` hard-codes a 1920x1080 frame (players.py:1475).

## MEDIUM

### 5. astra.py accepts partial-frame answers on the model's word (astra.py:247-274, astra_annotate.py:133-135)
**FIXED** (2496d78). `astra.verify_delivery`: page `frame_count` sum ≥ 95 %, final page, no page error, no STOPPED/Script running marker, **and** input tokens ≥ 0.85 x the estimated image tokens above the overhead (the log alone misses exp 4: all frames fetched, 103/180 s forwarded). On all cached answers exactly the 3 known partial ones fail (exp 2, exp 4, rejected c16). Old answers are re-verified from their event logs when read.
The only check for truncation is the model's self-reported `frames_complete`. Nothing verifies that
the exec output ended with `pages=N`, that no `STOPPED:` line appeared, or that the number of images
forwarded matches `dur x fps`. The JS emits all of these, and they are in `events.jsonl`, but nothing
parses them. A "Script running" partial answer with `frames_complete: true` is cached for good.
Fix: parse the events after each call and refuse to cache unless `pages=` is present and the image
count is ≥ 95 % of the expected count.

### 6. Re-spend and loop paths (astra_annotate.py:185-199, astra.py:255-264)
**FIXED** (2496d78, cc3c9f1). At most one re-ask per chunk window (`rejected/` count); a cache key at most 2 paid attempts (`attempts.json`); 2 consecutive non-quota failures or unusable answers stop `run` (exit 4); malformed answers are cached raw with `status: malformed`; per-match flock with a cache re-check inside the lock; `run` only fills gaps unless `--upgrade`. QUOTA_RE left as is (false positives only stop the run).
- `reject()` runs on every `run`. If the re-asked answer again reports `frames_complete: false`,
  every later `run` rejects it and pays again. There is no attempt counter. Keep a count per chunk
  in `rejected/` and stop after 1 retry.
- A non-quota failure (`RuntimeError`, `JSONDecodeError` on a malformed answer) is logged, and the
  loop moves to the next chunk. A systematic failure such as auth, a codex upgrade or a schema
  mismatch would try all 30 chunks, each possibly running to the 600 s timeout with input tokens
  spent. Add a breaker that stops after 2 consecutive failures.
- A malformed `answer.json` raises at astra.py:264 **after** the spend and is not cached as raw
  text, so the next run pays again. Save the raw answer before parsing.
- There is no lock: two concurrent `run`s pay twice for the same chunk.
- `QUOTA_RE` matches "credits?" or "429" anywhere in the stderr tail. False positives only stop the
  run, which is safe.

### 7. Cached chunk answers are validated by start time only (astra_annotate.py:120-125)
**FIXED** (cc3c9f1). Answers are found by window (start + duration) and, for new answers, the near team and prompt version stored in `meta`; chunk ids no longer matter, so a re-plan that renumbers reuses them.
`answer_path` accepts a tag file whose `offset_s` equals the chunk start. A re-plan that keeps the
start but changes `dur_s` or `near_team` reuses the stale answer. `_cut_end` is then computed
against the new `dur_s`. `plan()` also renumbers ids. Compare the cache key (or dur, near and prompt
version) with the plan entry.

### 8. Line-up boundaries in players.json are quantised to 30 s bins (players.py:920, :1157-1174)
**FIXED** (517bb17). Line-up `t0`/`t1` = changeover `t_to` (1857.4, 3917.2); the changeover search is bounded by the neighbouring boundaries instead of ±3 min.
Line-up `t0`/`t1` are the period edges (1830, 3930). The changeover intervals that were found are
1822.4-1857.4 and 3872.2-3917.2. From 3917.2 to 3930 s, players.json still reports the set-2
line-up, although players are already in set-3 positions. That is 13 s, and c22 starts at
3917.5. No Astra hit fell in that window this time. Set line-up `t0` to the changeover `t_to`.

### 9. Three different times for one event
**FIXED** (517bb17, cc3c9f1). Canonical: players.json changeover intervals, recorded in `match_config.json` `changeovers` by `config.py sync-changeovers` (set 3: 3872.2-3917.2 s, boundary 3917.2). `config.lineups`/`changeovers` serve every consumer (merge, plan, sets); the overview's 1837.5/3911.25 stay as Astra's raw observation only.
For the set-3 changeover: `LINEUPS` uses 3905, the overview 3911.25, and players.json 3872-3917
(line-up from 3930). For set 2: 1837.5 vs 1822-1857 (line-up from 1830). Every consumer picks a
different one. Pick one owner (players.json `changeovers`) and derive the rest from it.

## LOW

10. **Some data checks are vacuous by construction.** "Outside the court" is impossible:
    detections beyond 0.6 m are dropped (players.py:254, :479). Teleports are prevented by the
    tracker gate and the `reachable` check. Padel allows play outside the court through the side
    openings, and such players vanish from players.json rather than being flagged. Consider keeping
    them with a flag.
    **WONTFIX for now**: keeping off-court players with a flag needs a re-detection (the detect filter drops them at 1.6 m); noted for the next detection run.
11. `fresh()` does not track the calibration or the parameters (players.py:623, :1204, :1274).
    `stage_tracklets` recomputes the feet from the calibration, but a calibration change does not
    trigger `all`. Also, the detect-time filter at `on_court(xy, 1.6 m)` (players.py:254) uses the
    old calibration, so "no re-detection needed" (players.py:628) is only partly true.
    `provenance` records neither a calibration hash nor a code version (`pipeline/model.py` is
    currently modified in the work tree).
    **FIXED** (517bb17): `tracklets` is stale when calibration.json is newer; provenance has `calibration_sha256` and `code` (git hash + dirty flag). The detect-time 1.6 m filter still uses the calibration of the detection run (documented).
12. `identity_consistency` compares against prototypes built from the same assignment
    (players.py:1430). It is self-referential, as the docstring says. P4 is consistent in only
    86 % of windows, and there are 67 suspected switch runs. That is worth a still-based audit on
    the far half in sets 1-2, where black (P4) and charcoal (P2) are opponents.
    **DEFERRED**: needs a still-based audit of the far half in sets 1-2.
13. calibrate.py: `np.interp` in `refine_camera` (:476) assumes the projected tape `u` rises with
    court x. That is true for this camera and silently wrong for a mirrored one. `detect_net_tape`
    indexes `sig[ys, ui]` without bounds checks (:448). The mask geometry (`y_min = -9.3`,
    `wall_y_min = -7`, :366-373), `not_visible` (:640) and the overlay times `(0, 2700, 5100)` (:607)
    are specific to this camera. Derive them from the camera position and the frame edges.
    **FIXED** (4cb1316): sorted u for np.interp, bounds check in `detect_net_tape`, `mask_geometry` derives -9.33/-7.15 (were -9.3/-7), `not_visible` computed, overlay times from `check_times`. Checked with a full run into a scratch match.
14. astra.py: if the process dies between writing `answer.json` and `result.json` (:269-270), every
    later call raises on the missing `result.json`. Write `result.json` first, or check both.
    Clip names leave out the source (see 3).
    **FIXED** (2496d78): result.json is written before the tag file; a dir with only answer.json is rebuilt, not re-paid; clip names carry the source.
15. The source video stream starts at 1.342 s (audio at 0). ffmpeg `-ss` and the proxies are
    consistent (checked), but any reader that uses container PTS directly (OpenCV `POS_MSEC`, or a
    browser `<video>` on the source file) will be off by 1.34 s. Document this in ENVIRONMENT or
    SCHEMA.
    **FIXED** (doc): meta/ENVIRONMENT.md.

## What is solid
- Time base: proxy, source and Astra clip offsets are consistent. Hit times fall inside rallies and
  agree with ball.json to 0.16 s (median abs).
- End and team assignment from players.json (including the set-3 rotation) agrees with Astra on
  every hit. Serve side agrees with Astra's server on 192 of 195 rallies. players.json is
  physically plausible: max observed speed 7.6 m/s, wrong-half time ≤ 0.5 %.
- Cost safety: the cache lookup comes before any call, a quota error stops the loop (exit 3), and
  `run` skips chunks with a tag file even if the cache key changes.
