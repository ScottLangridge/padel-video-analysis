# Match data model (`padel-match/3`)

This is the one contract between the Python pipeline (`pipeline/`) and the
browser app (`web/`). The pipeline writes it; the browser and every analysis
plugin reads only it. A new analysis should never need to go back to the video
or to `work/`: if it does, the data it needs belongs here.

Reference implementations:

| File | Role |
|---|---|
| `pipeline/model.py` | dataclasses, `load_match`, `save_match`, `validate`, `apply_overrides`, `normalise`, and the **canonical projection** (`court_from_px`, `px_from_court`, `px_from_court3d`, `court_from_px_at_height`); the facade over `schema.py` (constants), `geometry.py` (projection), `overrides.py` (overrides, `normalise`) and `validation.py` |
| `web/js/model.js` | `loadMatch()`: fetch + sidecars + overrides + `normalise` + hydration + indexes |
| `web/js/geometry.js` | the JS port of the projection in `geometry.py` (`tests/geometry` checks they agree within 0.5 px) |
| `web/js/config.js` | court geometry constants, zone boundaries, colours |
| `pipeline/synth.py` | writes a plausible synthetic match to `data/synthetic/` |

`apply_overrides`/`applyOverrides` and `normalise` exist in both languages and must give the same
result. `tests/model/run.mjs` applies the same override fixtures (`tests/model/cases.json`) with both
and compares the output.

## 1. Files

```
data/<match_id>/
  match.json        canonical model (this document)            REQUIRED
  tracks.json       dense time series (players, ball)          optional sidecar
  overrides.json    human corrections, applied at load time    optional, hand/UI-edited
```

* `match_id` matches `[a-z0-9][a-z0-9_-]*` and equals the folder name.
* The pipeline overwrites `match.json` and `tracks.json` freely. It **never**
  writes `overrides.json`: that file belongs to the user.
* Paths inside `match.json` are relative to the repo root (for example
  `work/<id>/proxy/match_720p25.mp4`). URLs are the same path with a leading `/`.
  **Server requirement:** `src/server.js` must serve `/data/**` and `/work/**/proxy/*.mp4`
  from the repo root, and must support HTTP `Range` requests, or `<video>` cannot seek.

### Conventions used everywhere

| Thing | Convention |
|---|---|
| Time `t` | seconds (float) on the **source video** timeline. The proxy has the same timeline (same start, other fps). |
| Pixel coords `px` | `[x, y]` in **source video pixels** (1920×1080 here), origin top-left. The overlay scales to the displayed size. |
| Court coords `court` | `[x, y]` in metres (see §2). Optional height `z` (metres) only where known. |
| Missing value | `null` (or key absent). Never `NaN`, never `-1`. |
| `confidence` | float 0..1, where 1 is certain. `null` if unknown. |
| `source` | `"astra"` \| `"cv"` \| `"audio"` \| `"fused"` \| `"manual"` \| `"synthetic"` |
| Ids | Unique strings within their collection. See §9 on stable ids. |
| Unknown keys | Loaders **keep** them, and validators ignore them. Put experimental data under `ext: {}` on any record. |

## 2. Court coordinates

```
            far back glass  (y = +10)
   +-----------------------------------+
   |                 |                 |   far half: team B at start
   |    far left     |    far right    |
   |   service box   |   service box   |
   +-----------------+-----------------+   far service line  y = +6.95
   |                                   |
   |                                   |
 ==+===================================+== NET   y = 0   (origin at net centre)
   |                                   |
   |                                   |
   +-----------------+-----------------+   near service line y = -6.95
   |   near left     |   near right    |
   |   service box   |   service box   |   near half: team A at start
   |                 |                 |
   +-----------------------------------+
   x=-5         near back glass (y = -10)        x=+5
                    [ CAMERA ]
```

* Units are metres. The origin is the court centre, which is the centre of the net on the ground.
* **x** runs across the width, −5 to +5. +x is to the **right as seen from the camera**.
* **y** runs along the length, −10 to +10. −y is the **near** half (closer to the camera) and +y is the **far** half.
* **z** is height above the ground. The homography only maps the ground plane (z = 0).
* Lines: the service lines are 6.95 m from the net (y = ±6.95). The centre service line is x = 0
  for |y| ≤ 6.95. There is no line at the back: the back glass at y = ±10 is the boundary.
* The net is 0.88 m high at the centre and 0.92 m at the posts.
* Walls: the back walls are glass, 3 m high, across the full width at y = ±10.
  The side walls are glass for the 4 m nearest each back wall (|y| 6..10). The first 2 m (|y| 8..10)
  are 3 m high, and the next 2 m (|y| 6..8) step down to 2 m high. The rest of each side (|y| < 6)
  is metal mesh, 3 m high, with a door gap in it. Above the glass there is mesh up to 4 m.
  All of these constants are in `web/js/config.js` (`COURT`) and `pipeline/schema.py` (`COURT`, re-exported by `model.py`).
* **Depth zones**, used for "court-zone time", are measured from the net with `d = |y|`:
  net zone `0 ≤ d < 4.5`, no-man's-land `4.5 ≤ d < 7`, back `d ≥ 7`. The boundaries are configurable in
  `config.js` (`ZONES`; `schema.py` `ZONES` matches; rationale in docs/ANALYSES.md). Zones are **derived** at load time and are not stored, so changing the config
  changes every stat.
* Teams switch ends during a match (in competition after odd games: 1, 3, 5, ...; in court7_2026-12-16 only between sets). Court coordinates are fixed to the
  court, not to the team. Each rally records which end each team occupied (`rally.sides`).
* **Left and right in outcomes** (`out_left`, `out_right`) are from the **hitter's point of view**,
  facing the opponent. A near-side hitter's left is −x. A far-side hitter's left is +x. The raw
  court coordinates are stored as well, so a camera-relative view can always be derived.

### 2.1 Padel rules the data encodes

These rules decide how shots, events and rallies are written. They differ from tennis.

* **In or out.** After the ball crosses the net it must bounce first on the floor of the
  opponents' half. The shot is an **error** if it does not: it hits the net and stays on the
  hitter's side (`net`), or its first contact after the net is a wall, glass or the mesh fence
  (`out_left`, `out_right`, `out_back`: the wall it hit, from the hitter's point of view, see §2), or
  it bounces outside the court (through a door gap). The ball may hit the hitter's **own** walls
  before it crosses the net.
* **After a valid bounce** the ball may hit any glass or mesh and play continues. Those wall
  contacts are `wall` events of the same shot. They are not errors.
* **Bounce in, then out of the court.** A ball that bounced validly and then leaves the court (over
  a wall, through a door) is a **winner for the hitter**, unless the opponents play it back (playing
  outside the court is allowed where the venue permits it).
* **Serve.** The server bounces the ball on their own side behind the service line, then serves
  underhand diagonally. The serve must bounce first in the **diagonally opposite service box**.
  After that bounce it may hit the glass but not the mesh fence before its second bounce. The server
  has two attempts. A fault on the first attempt gives a second; a fault on the second is a
  **double fault** and the receivers win the point.
* **Service let.** A serve that touches the net and then lands in the correct box (and does not hit
  the fence after the bounce) is a let. **Only that serve is replayed, with the same attempt number.**
  It is a serve shot with `outcome: "let"` inside the same rally (§6), not a separate rally.
* **Point let.** An interruption (a ball from another court, for example) replays the whole point
  from the first serve. That is the only case where a rally has `end_reason: "let"`.

## 3. `match.json`: top level

```jsonc
{
  "schema": "padel-match/3",          // bump the major number on breaking changes; model.py upgrade() converts old files
  "id": "court7_2026-12-16",
  "title": "Court 7, Tue 16 Dec 2026, 20:00",
  "recorded_at": "2026-12-16T20:00:46",     // local wall-clock ISO 8601 (offset optional)
  "recorded_end": "2026-12-16T21:30:17",
  "format": { "golden_point": false, "golden_point_by_set": {"1": true, "2": false},
              "sets": 3, "final_set": "set" },   // optional: scoring rules (§5)
  "phases":      [ ... ],   // §3.3, optional: warm-up / match / practice
  "video":       { ... },   // §3.1
  "calibration": { ... },   // §3.2  (null until calibrated)
  "teams":       { "A": {"name": "Team A"}, "B": {"name": "Team B"} },
  "players":     [ ... ],   // §4
  "rallies":     [ ... ],   // §5
  "shots":       [ ... ],   // §6
  "events":      [ ... ],   // §7
  "segments":    [ ... ],   // §8
  "tracks":      null,      // §10: inline track groups, or null when they live in the sidecar
  "sidecars":    { "tracks": "tracks.json" },   // relative to match.json
  "provenance":  { ... },   // §11
  "ext":         {}
}
```

### 3.1 `video`

```jsonc
"video": {
  "source": { "path": "assets/Court7___....mp4", "width": 1920, "height": 1080, "fps": 50, "duration": 5354.04 },
  "proxy":  { "path": "work/court7_2026-12-16/proxy/match_720p25.mp4", "width": 1280, "height": 720, "fps": 25 },
  "warmup_end": 480.0     // optional: the first play starts after this time
}
```

The browser plays `proxy.path` (as the URL `/` + path). `source.duration` is the match duration. All
`t` values lie in `[0, source.duration]`.

### 3.2 `calibration`

```jsonc
"calibration": {
  "image_size": [1920, 1080],                       // pixel space every px value and matrix refers to
  "H_px_to_court": [[..3..],[..3..],[..3..]],       // row-major 3x3, raw image px -> court metres (ground plane)
  "H_court_to_px": [[..],[..],[..]],                // its inverse (stored for convenience; must agree)
  "keypoints": [ {"name": "near_service_line_left", "px": [300, 738], "court": [-5, -6.95]} ],
  "reprojection_error_px": 3.1,
  "distortion": {                                   // lens model, or null (then the plain H is used)
    "model": "opencv5",                             // OpenCV's [k1, k2, p1, p2, k3] on normalised coords
    "K": [[590.5, 0, 942.3], [0, 590.5, 598.6], [0, 0, 1]],
    "dist": [0.049, -0.0466, 0, 0, 0.0085],
    "fold_radius": 5.0,                             // normalised radius where the polynomial folds
    "H_undistorted_px_to_court": [[..],[..],[..]],  // undistorted px -> court (ground plane)
    "H_court_to_undistorted_px": [[..],[..],[..]]   // its inverse
  },
  "camera": { "rvec": [2.2757, 0.0234, 0.0106], "tvec": [0.0728, -3.3184, 9.9333] },   // or null
  "source": "cv", "confidence": 0.8
}
```

**Use the helpers, never the matrices directly.** `court_from_px`, `px_from_court`, `px_from_court3d`
and `court_from_px_at_height` in `pipeline/geometry.py` (re-exported by `pipeline/model.py`; and `courtFromPx`, `pxFromCourt`,
`pxFromCourt3d`, `courtFromPxAtHeight` in `web/js/geometry.js`) are the only projection code. They
take an optional `image_size` for pixels in another resolution.

* Without `distortion`: `[u, v, w] = H · [x, y, 1]`, then `(u/w, v/w)`. The camera is wide-angle, so
  the plain H is off by up to tens of pixels near the bottom corners of the frame.
* With `distortion`: px → court undistorts the pixel (Newton's method on the OpenCV model, 20 steps)
  and applies `H_undistorted_px_to_court`. court → px applies `H_court_to_undistorted_px` and then the
  distortion. Points beyond `0.95 · fold_radius` (far outside the frame) are left undistorted.
* `camera` is the 3D pose for points above the ground (the ball, a player's head): court metres
  (x, y, z up) go to camera coordinates by `R(rvec) · X + tvec`, then through `distortion.K` and the
  lens. It needs `distortion` (for `K`). `px_from_court3d` returns null behind the camera.
* The top-level `H_px_to_court` stays the raw-pixel homography: an approximation for consumers that
  cannot use the helpers.

### 3.3 `phases` (optional)

The structure of the session, as the players describe it (match_config `phases`; it is never
inferred). Absent or null: every rally belongs to the match (what `padel-match/2` meant).

```jsonc
"phases": [
  { "kind": "warmup",   "t0": 0.0,    "t1": 537.5 },
  { "kind": "match",    "t0": 537.5,  "t1": 3872.2, "format": { "best_of": 3, "final_set": "set" },
    "complete": true,                                   // played to its end
    "result_given": { "winner_team": "A", "sets_won": [2, 0] },   // the players' result, if given
    "sets": [ { "set": 1, "t0": 537.5, "t1": 1822.4, "games": [6, 3], "finished": true }, ... ],  // fuse
    "result": { "winner": "A", "sets": [[6, 3], [7, 5]], "p": 1.0 } },                           // fuse
  { "kind": "practice", "t0": 3872.2, "t1": 5354.04, "note": "partners swapped, no score kept" }
]
```

* `kind`: `warmup` | `match` | `practice`. Ordered by `t0`, not overlapping, inside `[0, duration]`.
* `rally.phase` (optional, same enum; absent = `match`) is the phase the rally starts in. Only
  match-phase rallies are points: a practice or warm-up rally has `winner_team: null` and
  `score_before: null` (its winner evidence stays in `prov.winner_team.candidates` / `sources`),
  `isPoint` / `model.is_scored` are false for it whatever its winner (a manual winner included),
  and the score tally (`score.js` / `score.py`) skips it. Views may still play it.
* `sets` and `result` are fuse outputs (score model); `result_given` echoes match_config.

## 4. `players`

Exactly 4 entries:

```jsonc
{ "id": "P1", "team": "A", "name": "Player 1", "colour": "#e6553a",
  "appearance": "white t-shirt, grey shorts, cap", "handedness": null, "ext": {} }
```

`P1` and `P2` are team A (near end at the start). `P3` and `P4` are team B. `name` defaults to `"Player N"`.
`team` is the line-up at the start of the match. Partners can rotate later (for example a new pairing
for the last set): a rally that has `teams` (§5) uses that line-up instead.
The UI edits names through overrides or localStorage. `handedness` (`"right"|"left"|null`) is optional.

## 5. `rallies`

One entry per point, plus point lets (§2.1). They are ordered by `start_t` and do not overlap.

```jsonc
{
  "id": "R012", "index": 12,               // index: 1-based, chronological
  "start_t": 1234.2, "end_t": 1249.8,      // source-video seconds; the play window
  "serve_t": 1234.6,                       // summary: contact time of the deciding serve
  "server": "P3", "serving_team": "B",
  "sides": { "A": "far", "B": "near" },    // the end each team occupies in this rally; null = unknown
  "teams": { "A": ["P1", "P4"], "B": ["P2", "P3"] },   // optional line-up of this rally; absent/null = players[].team
  "winner_team": "A",                      // "A" | "B" | null (point let, or unknown)
  "end_reason": "out_back",                // winner|error|out_left|out_right|out_back|net|double_fault|let|unknown
  "last_hitter": "P4",                     // summary
  "score_before": { "sets": [[6, 4]], "games": [2, 1], "points": ["30", "15"], "serving_team": "B" },
  "confidence": 0.85, "source": "fused",
  "prov": { "winner_team": {"source": "astra", "confidence": 0.9} },   // optional per-field provenance (§11)
  "ext": {}
}
```

* `start_t` and `end_t` are required.
* `teams` (optional) is the line-up for this rally when partners rotate during the match. Team letters
  then mean "the pair called A in this rally". Every per-rally team lookup (`serving_team`,
  `shot.team`, the side of a player) uses `rally.teams` first and `players[].team` otherwise
  (`model.rally_team_of` / `rallyTeamOf`). Whole-match team totals that group by `players[].team`
  are only meaningful while the line-up is fixed.
* `score_before` is optional. `points` uses `"0"|"15"|"30"|"40"|"AD"`, or integers in a tie-break
  (`[5, 4]`). `games` and `sets` list team A first. Completed sets go in `sets`, and the current set's
  games go in `games`. The top-level `format` (optional) says how the match is scored: `golden_point`
  (true = no advantage: the receivers choose the side at 40-40 and the next point wins),
  `golden_point_by_set` (optional: set number as a string, `"1"`, `"2"`, ... -> `golden_point` for that
  set; a set not listed uses `golden_point`; older files have it in `format.ext`, which readers still
  accept), `sets` (best of), and `final_set` (`"set"` or `"super_tiebreak"`; the score tally below only
  knows `"set"`).
* **Recomputed score.** When an override sets a rally's `winner_team` by hand (or adds or deletes a
  rally), both loaders recompute `score_before` from the winners (`web/js/score.js rescore`, port
  `pipeline/score.py`; run by `buildModel` / `load_match_dict` after `normalise`, and by the UI after
  each in-place correction). Without such overrides the stored score is kept as it is. Rules:
  * Padel scoring: games to 4 points by 2 or, with golden point, the deciding point at 40-40;
    tie-break at 6-6, first to 7 by 2 (golden point does not apply); a set at 6 by 2, 7-5 or 7-6.
  * The counted winner of a rally: the manual `winner_team` (null = not a point); otherwise the
    winner on the pipeline's score path, `ext.score.map_winner` (`map_not_a_point` or null = not a
    point), which differs from `winner_team` where the posterior is near 0.5; otherwise `winner_team`.
  * The pipeline's games are fixed: a game is a run of rallies with the same pipeline `games`
    (a new server). The tally recounts the points inside each game and carries the games won
    forward, so one corrected point never shifts the rest of the set. If the counted points do not
    finish a game the pipeline finished, the game goes to the pair ahead on points, else to the
    pipeline's winner; if they finish it early, the rest of that game is played as a new game that
    counts only if it is finished too. Both cases mark the game *reconciled*.
  * Points the pipeline inserted as missed (`suspected_missing_point_before`) show as a jump
    between its consecutive scores. The tally replays them as phantom points: the shortest winner
    sequence (A before B, the order `score_model.final_games` uses) that explains the jump, so they
    stay counted after corrections. A jump no 3 points explain re-anchors the tally to the
    pipeline's score at that rally. Points missed after a set's last rally come from the next set's
    `sets` (or `ext.fuse.score.sets[].games` for the last set).
  * `prov.score_before` is kept where the score and its game are unchanged; otherwise it becomes
    `{"source": "recomputed", "confidence": c}`: c = max(pipeline, 0.9) in a game with a manual winner,
    min(pipeline, 0.4) in a reconciled game (this rule wins), else the pipeline's confidence.
* **Summary fields** (`serve_t`, `server`, `serving_team`, `last_hitter`) are **derived** from the shots
  by `normalise` (both loaders, the same rule). Per field, the first of these that exists wins:
  1. a manual override of that field (`prov.<field>.source == "manual"`);
  2. the value derived from the shots: `serve_t` and `server` from the hit of the **deciding serve**
     (the rally's last serve shot), `serving_team` from the server's team, `last_hitter` from the hit of
     the last shot;
  3. the stored value (the pipeline's guess, for rallies without shots or hitters).
  So correcting a hitter (`shots: {"R012-S01": {"player": "P2"}}`) also corrects `server`. The pipeline
  may store summaries; `validate` warns when a stored value disagrees with the derived one.
* `end_reason` describes how the point ended:
  * `winner`: `last_hitter`'s shot was not returned (including a ball that bounced in and then left the court).
  * `out_left`, `out_right`, `out_back`, `net`, `error`: an error by `last_hitter` (§2.1). `error` is an
    error of unknown kind.
  * `double_fault`: the server's second attempt was a fault; the receivers won.
  * `let`: a point let (§2.1). The point is replayed and `winner_team` is null. A service let does **not**
    end the rally.
  * `unknown`.
* **Hand-checked results.** The web app's Review queue (docs/WEB.md) writes these rally fields
  through `overrides.json` (§12), so they are marked manual like any patched field. The pipeline never
  writes them, and `model.py` keeps them as unknown keys.
  * `verified: true`: a person watched the rally and confirmed its result. Analyses give every field of
    a verified rally confidence 1.0, except `score_before`, which stays derived
    (`confidence.js fieldConfidence`). A verified rally is never tentative.
  * `not_a_point: true`: the rally is not a point, for example a feed, a warm-up ball or a false
    detection. It is always written together with `winner_team: null` (a manual null winner means
    "not a point" to the score tally and to `isPoint`). `validate` warns when `not_a_point` has a winner.
  * `error_type`: `"forced"` | `"unforced"`, how the error that ended the rally came about. It is only
    meaningful with an error `end_reason` (`error`, `net`, `out_*`, `double_fault`). An answer "error"
    keeps the specific kind already stored (`net`, `out_back`, ...) and only replaces a non-error
    reason with `error`.
  * `last_hitter`, `winner_team` and `end_reason` use their normal meaning. A manual `last_hitter`
    wins over the one derived from the shots (rule 1 above), even when the pipeline missed the last hit.

  ```jsonc
  "rallies": { "R031": { "winner_team": "B", "end_reason": "net", "error_type": "unforced",
                         "last_hitter": "P1", "verified": true },
               "R121": { "not_a_point": true, "winner_team": null, "verified": true } }
  ```
  `validate` checks the types: `error_type` must be in `ERROR_TYPES`, and `not_a_point` and `verified`
  must be booleans. Parity: the case "review answers" in `tests/model/cases.json`.
* A rally's shots are **not stored inside it**. Each shot points to its rally (§9). The loader builds
  `rally.shots`.

## 6. `shots`

A shot is one player's hit, with what happened to the ball until the next hit or until the rally ended.
Shots are **semantic groupings over events**. A shot stores only semantics (type, outcome). Every
physical fact (time, position, who hit it, where it bounced) lives on its events.

Stored:

```jsonc
{ "id": "R012-S03", "rally_id": "R012", "index": 3,       // index: 1-based within the rally
  "type": "volley",          // serve|forehand|backhand|volley|smash|bandeja|vibora|lob|other|unknown
  "outcome": "in",           // in|winner|net|out_left|out_right|out_back|fault|let|unknown
  "attempt": null,           // serves only: 1 or 2 (null = derive, see below)
  "fault_reason": null,      // serves with outcome "fault" only (below)
  "confidence": 0.7, "source": "astra", "prov": {}, "ext": {} }
```

After loading, each shot is hydrated as follows. These are derived fields. Do not store them.

```jsonc
{ ...stored,
  "t": 1240.12,                       // = hit event t
  "player": "P2",                     // = hit event player
  "team": "A",
  "contact_px": [812, 640], "contact_court": [-1.2, -4.0],
  "bounce": { "t": 1240.9, "px": [...], "court": [1.5, 7.9], "in": true, "zone": "back", "event_id": "R012-E011" },
  "wall_contacts": [ { "t": ..., "px": ..., "court": ..., "wall": "back_glass", "event_id": "..." } ],
  "net_event": null,
  "events": [ ...all events whose shot_id is this shot, by time... ] }
```

`shot.prov.phantom_score` (pipeline output, non-serve shots; a number, not a provenance object) is
P(the hit is a phantom: no racket contact near its time), with its inputs in `shot.ext.phantom`
(`score`, `terms`, `reason`). Analyses may weight a shot by `1 - phantom_score`. Hits the pipeline
dropped as phantoms are not shots; they are listed in `rally.ext.dropped_hits` (`t` = Astra's time,
`player`, `type`, `astra_confidence`, `score`, `terms`, `reason`). docs/PIPELINE.md "Phantom hits".

`bounce` is the **first** bounce after the hit, or null if there was none. `bounce`, `wall_contacts`
and `net_event` are taken only from the shot's events with `t >= hit.t` (never from a pre-serve
bounce, §7). Later bounces (for example the second bounce that ends a point) are in `events`. The JS
loader also adds `fault` (bool), `let` (bool) and, on rallies, `n_shots` (every shot) and
`rally_length` (shots excluding faulted and let serves; a double fault is 0).

Outcomes (rules in §2.1):

| Shot | `outcome` | Meaning |
|---|---|---|
| any | `in` | bounced validly in the opponents' half; they got a chance to play it |
| any | `winner` | valid and not returned (for a serve: an ace) |
| rally shot | `net` | hit the net and did not cross |
| rally shot | `out_left` / `out_right` / `out_back` | first contact after the net was that wall, glass or fence (hitter's view), or it bounced outside the court |
| serve | `fault` | a fault; `fault_reason` says which: `net` (did not cross), `long` (bounced beyond the service line), `wrong_box` (other box), `wall_first` (hit glass or fence before bouncing), `mesh` (hit the fence after the bounce), `foot_fault`, `other`, `unknown` |
| serve | `let` | service let: replayed with the same attempt number |
| any | `unknown` | |

Older files wrote serve faults as `net` or `out_*`. Loaders and analyses still treat those as faults;
`validate` warns.

**Serve attempts.** Every serve of a rally is its own shot, in order: faults, lets and the serve that
started the point (the **deciding serve**, the last one). `attempt` is 1 for the first serve and 2 after
a fault; a let keeps the attempt of the serve it replays. When `attempt` is null, `normalise` derives it
in this way.

## 7. `events`: the canonical physical timeline

This is the flat list of everything that happened at a time and place. **Events are the source of truth**
for time, position and hitter. Shots and rallies only reference them.

```jsonc
{ "id": "R012-E010", "type": "hit", "t": 1240.12,
  "px": [812, 640], "court": [-1.2, -4.0], "z": null,
  "rally_id": "R012", "shot_id": "R012-S03",
  "player": "P2",              // hit only
  "in": null,                  // bounce only: true/false/null (below)
  "pre_serve": null,           // bounce only: true for the server's bounce before serving
  "wall": null,                // wall only: back_glass|side_glass|side_mesh|unknown
  "confidence": 0.8, "source": "fused", "prov": {}, "ext": {} }
```

| Stored `type` | Meaning | Type-specific fields |
|---|---|---|
| `hit` | racket contact, including serves (a serve is the hit of a shot whose `type` is `"serve"`) | `player` |
| `bounce` | ball touches the ground | `in` |
| `wall` | ball touches glass or mesh | `wall` |
| `net` | ball touches the net | none |
| `out` | ball leaves the court (over a wall, through a door gap) or hits something that is not part of the court (ceiling, lights) | none |

* `hit.t` is the best contact time; `hit.prov.time` = {`source` (`cv`: the ball tracker's refined
  time, `astra`), `confidence`, `astra_t` (the annotator's time, the join key of the pipeline's own
  inputs), `note`}.
* `hit.prov.player` (fuse output) says how the hitter was chosen: `source`, `confidence`, `method`
  (`serve_depth`, `ball_contact`, `return_diagonal`, `astra` or `astra_higher_confidence`; docs/PIPELINE.md
  fuse step 3), `astra_player` and `astra_confidence` (what the Astra call said), `note`, and two
  optional keys: `alternatives` (`[{player, confidence, chunk}]`: the player another Astra call named
  for the same hit, `chunk` = that call's chunk id or `"endings"`) and `team_note` (why the team was
  chosen when the candidates are on both teams).
* `bounce.in`: for the first bounce after a serve, true when it is inside the correct service box. For
  any other first bounce, true when it is on the floor of the opponents' half. `false` otherwise, `null`
  when unknown. Later bounces of a shot are usually `null`.
* `wall` events are any contact with the glass or the mesh fence, in or out of play. Whether a wall
  contact is an error follows from §2.1 (before or after the valid bounce), not from the event.
* The server's bounce before the serve is a `bounce` with `pre_serve: true`, `shot_id: null` and the
  rally's `rally_id`. It is never part of the serve shot.

The loaders add these **derived** event types to the time index. They are never stored:
`rally_start` and `rally_end` (from `rally.start_t/end_t`), plus `is_serve: true` on the hits of serve
shots. Any detection that does not belong to a rally can still be stored with `rally_id: null`
(for example a raw audio onset with `source: "audio"`).

`event.rally_id` is required only when `shot_id` is null. When `shot_id` is set, the loaders take the
rally from the shot (`normalise`), so moving a shot to another rally moves its events too.

## 8. `segments`

A contiguous, non-overlapping cover of `[0, duration]`, used for condensed playback and the timeline.

```jsonc
{ "t0": 0.0, "t1": 480.0, "kind": "warmup" }
{ "t0": 1234.2, "t1": 1249.8, "kind": "play", "rally_id": "R012" }
{ "t0": 1249.8, "t1": 1268.0, "kind": "dead" }
{ "t0": 1300.0, "t1": 1390.0, "kind": "changeover" }
```

`kind` is one of `warmup|play|dead|changeover|break|unknown`. A `play` segment's window should match
its rally's `start_t`/`end_t`. Times are stored with at most 3 decimals (milliseconds). Condensed
playback plays the `play` segments, extended by the `PLAYBACK.pad_before/pad_after` values in `config.js`.

## 9. Relations and ids (single storage rule)

**Every relation is stored once, on the child, as the parent's id.** The loaders build the reverse lists.

```
event.shot_id -> shot      event.rally_id -> rally (only when shot_id is null)      shot.rally_id -> rally      player.team -> team
```

Derived at load: `rally.shots`, `shot.events`, `shot.player/t/contact/bounce/...`, `event.rally_id` of
events with a shot, serve `attempt` when null, rally summary fields (§5), `rally_start`/`rally_end`
events, and zones.

**Stable ids.** Overrides are keyed by id, so ids should survive pipeline re-runs:

* rallies: `R` + 3-digit chronological index (`R012`)
* shots: `<rally_id>-S<nn>` (`R012-S03`)
* events: `<rally_id>-E<nnn>`, or `X-E<nnnnn>` for events outside rallies

If a re-run changes the rally list, the fusion stage should match new rallies to old ones by time
overlap and reuse the old ids. The loaders do not re-key overrides: a patch whose id matches nothing
is reported as a warning (§12) so that a stale correction is visible, never silently applied to the
wrong record. Annotations such as `"_t"` (an anchor time) may be kept on patches for humans and tools.

## 10. Tracks (dense time series)

These are stored in `tracks.json`, or inline in `match.tracks` with the same structure. The format is
columnar, sampled at a fixed rate, split into spans, and holds quantised integers.

```jsonc
{
  "schema": "padel-tracks/1",
  "match_id": "court7_2026-12-16",
  "groups": {
    "players": {
      "rate_hz": 5,
      "columns": {                         // value = stored integer * scale; null = missing
        "x":    {"unit": "m",  "scale": 0.01},   // court x of the feet (bbox bottom-centre projected)
        "y":    {"unit": "m",  "scale": 0.01},
        "bx":   {"unit": "px", "scale": 1},      // bbox top-left x (source px)
        "by":   {"unit": "px", "scale": 1},
        "bw":   {"unit": "px", "scale": 1},
        "bh":   {"unit": "px", "scale": 1},
        "conf": {"unit": "",   "scale": 0.01}
      },
      "spans": [
        { "t0": 1231.2, "n": 96,
          "data": { "P1": {"x": [-120, -118, null, ...], "y": [...], ...},  "P2": {...}, "P3": {...}, "P4": {...} } }
      ],
      "source": "cv"
    },
    "ball": {
      "rate_hz": 25,
      "columns": { "u": {"unit": "px", "scale": 1}, "v": {"unit": "px", "scale": 1},
                   "x": {"unit": "m", "scale": 0.01}, "y": {"unit": "m", "scale": 0.01},
                   "z": {"unit": "m", "scale": 0.01}, "conf": {"unit": "", "scale": 0.01} },
      "spans": [ { "t0": 1234.0, "n": 400, "data": { "ball": {"u": [...], "v": [...], "x": [...], "y": [...], "z": [...], "conf": [...]} } } ],
      "source": "cv"
    }
  }
}
```

* Sample `i` of a span is at `t = t0 + i / rate_hz`. Every column of every entity in a span has length `n`.
* Spans let the pipeline skip time it did not track (warmup, changeovers) without writing long runs of
  `null`. Spans of a group must not overlap. Gaps between spans count as missing data.
* Entities are the keys of `data`. These are `P1..P4` for players and `"ball"` for the ball. New groups
  (for example `rackets` or `pose`) use the same structure.
* For the ball, `u,v` is the image position. Court `x,y` is the ground projection, and it is only valid
  at bounces or when the height is known. The v4 overlay estimates `u,v` independently of
  `x,y,z`. Use `image_conf` and `image_run` for the video marker and trail continuity within
  a span. Older exports use `conf` and `flight` instead. Court analyses still use `conf` and `flight`.
* Quantisation keeps the file small and fast to parse. `model.js` decodes each column into a
  `Float32Array` with `NaN` for missing values.
* Rates: players ≥ 5 Hz, ball at video proxy fps (25) or the detector rate.

## 11. Provenance

Every rally, shot and event carries a record-level `source` and `confidence`. If a single field
came from somewhere else, `prov` records that field's exception:

```jsonc
"prov": { "winner_team": {"source": "manual", "confidence": 1.0, "note": "override"} }
```

`apply_overrides` writes these `prov` entries automatically. Pipeline-written entries can hold more
keys. On a scored rally, `prov.winner_team` from fuse has `rule: "score_model"`, `candidates` (each
source's winner and the posterior), `confidence` (P(point won by `winner_team`)) and `p_point`
(the score model's probability that the rally was a point at all: P(A) + P(B); null on practice
rallies). `hit.prov.player` and `hit.prov.time` are described in §7.

Pipeline-level provenance:

```jsonc
"provenance": {
  "pipeline_version": "0.1.0",
  "generated_at": "2026-12-17T03:12:00Z",
  "stages": [
    { "name": "calibrate", "version": "0.1", "ran_at": "...", "outputs": ["work/<id>/calibration.json"],
      "produced": ["calibration"], "params": {} },
    { "name": "astra_annotate", "produced": ["rallies.*", "shots.type", "events[hit].player"], "notes": "36 chunks" },
    { "name": "fuse", "produced": ["events.px", "events.court", "segments"] }
  ]
}
```

`stages[].params` holds the stage's tunables, free-form per stage. fuse writes `play_pad_s` (seconds
added to each side of a rally window for its play segment), `hit_track_tol_s` (how close in time the
nearest player sample must be to a hit), `side_margin_m` (how far past the net a hitter may stand on
the wrong half before it is flagged) and `score_model` (the HMM's settings).

## 12. `overrides.json`: human corrections

The format is a JSON-merge-patch ([RFC 7386](https://www.rfc-editor.org/rfc/rfc7386)) applied to
**collections keyed by id**:

```jsonc
{
  "schema": "padel-overrides/1",
  "match_id": "court7_2026-12-16",
  "match":   { "title": "Tuesday league", "teams": { "A": {"name": "Us"} } },   // merge-patch on top-level keys
  "players": { "P1": {"name": "Scott"}, "P3": {"name": "Dave", "colour": "#33aaff"} },
  "rallies": { "R007": {"winner_team": "B", "end_reason": "out_back", "_t": 1102.5},
               "R040": null },                                     // null deletes the rally (with its shots and events)
  "shots":   { "R012-S03": {"type": "bandeja"},
               "R012-S04": {"player": "P4"} },                     // shot reassignment (see below)
  "events":  { "R012-E011": {"in": false, "court": [5.3, 7.1]} },
  "segments": { "1268": {"kind": "changeover"},                    // other segments: keyed by t0 (below)
                "R012": {"kind": "dead"} }                         // play segments: keyed by their rally_id
}
```

Merge rules (`apply_overrides` in Python and `applyOverrides` in JS implement the same steps):

1. For each collection (`players`, `rallies`, `shots`, `events`, `segments`) and each `id → patch`:
   * If the record exists, deep-merge `patch` into it. Object values merge recursively. A `null`
     value deletes that key. Arrays and scalars replace the old value.
   * If `patch` is `null`, delete the record. Deleting a rally also deletes its shots and events, and turns its `play` segment into `dead`.
     Deleting a shot also deletes its events.
   * If the record does not exist, create it with `id` set, but only if the patch has the keys a
     record needs: players `team`; rallies `start_t`, `end_t`; shots `rally_id`; events `type`, `t`;
     segments `t0`, `t1`, `kind`. Otherwise skip the patch and report it (this is how stale ids from
     an older pipeline run show up).
   * **Segment keys**: a `play` segment is keyed by its `rally_id`. Any other segment is keyed by its
     `t0` as the shortest decimal that reads back as the same number, without a trailing `.0`
     (`1268`, `1290.671`). This is JS `String(t0)` and Python `model.num_key(t0)`.
2. **Shot sugar**: a `player` key in a shot patch moves to the shot's hit event, because the hitter
   is stored on the event (§9).
3. Every patched field is recorded in the record's `prov` as `{"source": "manual", "confidence": 1}`.
4. `match` is merge-patched onto the top level last (it cannot replace the collections or tracks).
   Keys starting with `_` (such as `_t`) are annotations and are not applied.
5. Bad input never stops the load. A layer that is not an object, a collection that is not an object
   keyed by id, a patch that is not an object or null, a delete of an unknown id, a `player` patch on a
   shot without a hit event: each is skipped and reported (`warnings` in Python, `match.warnings` in
   the browser, which shows them). An `overrides.json` that is not valid JSON is skipped the same way.
6. Override layers never touch `tracks`; the loaders do not copy track arrays.

Several override layers can be applied in order. For example, the browser applies `overrides.json`
and then its localStorage layer, so the last layer wins. The localStorage layer only holds edits that
could not be saved to the server yet; it is cleared after a successful save (see `docs/WEB.md`).

## 13. Validation

`python3 pipeline/model.py validate data/<id>/match.json [--overrides]` checks the following: schema
tag, required keys (including rally `start_t`/`end_t`), enum values, id uniqueness, dangling
references, time ranges inside `[0, duration]`, rally ordering and overlap, play segments against their
rally windows, segment coverage, homography and lens inverse consistency, track span lengths, serve
`attempt`/`fault_reason`/`outcome` rules, score points, and agreement between stored summary fields and
the derived ones. Shots without a hit event and rallies with unknown `sides` are warnings (partial
detections are allowed). With `--overrides` it also reports override problems. It prints errors and
warnings, and its exit code is non-zero if there are errors.

## 14. Extending

* Add a field: add it to the record (or to `ext` while it is experimental), then document it here.
  Old loaders keep it untouched.
* Add an event type or a track group: no loader changes are needed. Indexes are built generically
  by `type` and group.
* Add an analysis: create `web/js/analyses/<id>.js` as a pure function of the loaded match. It uses
  `match.index.*` and the track sampler.
* Breaking change: bump the `schema` major number and extend `upgrade()` in `model.py` and `model.js`.

### Changes from `padel-match/2`

* `phases` (§3.3) and `rally.phase`: practice / warm-up rallies are kept but are not points.
  `upgrade()` only re-tags a v2 file (no phases: every rally is the match).
  `data/synthetic/match.json` is deliberately left at `padel-match/2`, so the loaders' upgrade path
  stays exercised by the tests and the app.

### Changes from `padel-match/1`

* Service lets live inside the rally (serve shot `outcome: "let"`); serve `attempt` and `fault_reason`;
  serve faults use `outcome: "fault"`. `end_reason: "let"` now only means a point let.
* `calibration.distortion` (the lens) and `calibration.camera` (3D pose) are defined and used by the
  projection helpers.
* Rally summaries are derived from shots (manual overrides win); `event.rally_id` follows the shot.
* Pre-serve bounces (`pre_serve: true`); bounce `in` is defined; `format` and tie-break points.
* Override segment keys (`rally_id` for play segments, `num_key(t0)` otherwise), creation rules and
  warnings.
