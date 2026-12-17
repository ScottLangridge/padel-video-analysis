# Match data model (`padel-match/1`)

This is the one contract between the Python pipeline (`pipeline/`) and the
browser app (`web/`). The pipeline writes it; the browser and every analysis
plugin reads only it. A new analysis should never need to go back to the video
or to `work/`: if it does, the data it needs belongs here.

Reference implementations:

| File | Role |
|---|---|
| `pipeline/model.py` | dataclasses, `load_match`, `save_match`, `validate`, `apply_overrides`, `court_from_px`/`px_from_court` |
| `web/js/model.js` | `loadMatch()`: fetch + sidecars + overrides + hydration + indexes |
| `web/js/config.js` | court geometry constants, zone boundaries, colours |
| `pipeline/synth.py` | writes a plausible synthetic match to `data/synthetic/` |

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
  All of these constants are in `web/js/config.js` (`COURT`) and `pipeline/model.py` (`COURT`).
* **Depth zones**, used for "court-zone time", are measured from the net with `d = |y|`:
  net zone `0 ≤ d < 3`, no-man's-land `3 ≤ d < 7`, back `d ≥ 7`. The boundaries are configurable in
  `config.js` (`ZONES`). Zones are **derived** at load time and are not stored, so changing the config
  changes every stat.
* Teams switch ends during a match (after odd games: 1, 3, 5, ...). Court coordinates are fixed to the
  court, not to the team. Each rally records which end each team occupied (`rally.sides`).
* **Left and right in outcomes** (`out_left`, `out_right`) are from the **hitter's point of view**,
  facing the opponent. A near-side hitter's left is −x. A far-side hitter's left is +x. The raw
  court coordinates are stored as well, so a camera-relative view can always be derived.

## 3. `match.json`: top level

```jsonc
{
  "schema": "padel-match/1",          // bump the major number on breaking changes
  "id": "court7_2026-12-16",
  "title": "Court 7, Tue 16 Dec 2026, 20:00",
  "recorded_at": "2026-12-16T20:00:46",     // local wall-clock ISO 8601 (offset optional)
  "recorded_end": "2026-12-16T21:30:17",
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
  "image_size": [1920, 1080],                       // pixel space the matrices apply to
  "H_px_to_court": [[..3..],[..3..],[..3..]],       // row-major 3x3, image px -> court metres (ground plane)
  "H_court_to_px": [[..],[..],[..]],                // its inverse (stored for convenience; must agree)
  "keypoints": [ {"name": "near_service_line_left", "px": [300, 738], "court": [-5, -6.95]} ],
  "reprojection_error_px": 3.1,
  "distortion": null,                               // reserved: lens model if we ever undistort
  "source": "cv", "confidence": 0.8
}
```

Projection: `[u, v, w] = H · [x, y, 1]`, then the result is `(u/w, v/w)`. If `px` values are in another
resolution, scale them to `image_size` first. The helpers do this when given `image_size`. The camera
lens is wide-angle, so expect errors of a few pixels to tens of pixels near the image edges until
`distortion` is used.

## 4. `players`

Exactly 4 entries:

```jsonc
{ "id": "P1", "team": "A", "name": "Player 1", "colour": "#e6553a",
  "appearance": "white t-shirt, grey shorts, cap", "handedness": null, "ext": {} }
```

`P1` and `P2` are team A (near end at the start). `P3` and `P4` are team B. `name` defaults to `"Player N"`.
The UI edits names through overrides or localStorage. `handedness` (`"right"|"left"|null`) is optional.

## 5. `rallies`

One entry per point, including lets. They are ordered by `start_t`.

```jsonc
{
  "id": "R012", "index": 12,               // index: 1-based, chronological
  "start_t": 1234.2, "end_t": 1249.8,      // source-video seconds; the play window
  "serve_t": 1234.6,                       // summary: contact time of the deciding serve
  "server": "P3", "serving_team": "B",
  "sides": { "A": "far", "B": "near" },    // the end each team occupies in this rally
  "winner_team": "A",                      // "A" | "B" | null (let, or unknown)
  "end_reason": "out_back",                // winner|error|out_left|out_right|out_back|net|double_fault|let|unknown
  "last_hitter": "P4",                     // summary
  "score_before": { "sets": [[6, 4]], "games": [2, 1], "points": ["30", "15"], "serving_team": "B" },
  "confidence": 0.85, "source": "fused",
  "prov": { "winner_team": {"source": "astra", "confidence": 0.9} },   // optional per-field provenance (§11)
  "ext": {}
}
```

* `score_before` is optional. `points` uses `"0"|"15"|"30"|"40"|"AD"`. `games` and `sets` list team A first.
  Completed sets go in `sets`, and the current set's games go in `games`.
* **Summary fields** (`serve_t`, `server`, `serving_team`, `last_hitter`) may be `null`. The loaders fill
  null summary fields from the rally's shots. If both exist, the stored value wins, and `validate` warns
  when they disagree.
* `end_reason` describes the **last shot**: `out_*`, `net` and `error` are errors by `last_hitter`.
  `winner` means `last_hitter`'s team won outright. `double_fault` means the server lost the point.
  `let` means the point is replayed and `winner_team` is null.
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
  "outcome": "in",           // in|out_left|out_right|out_back|net|winner|unknown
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

`bounce` is the **first** bounce after the hit, or null if there was none. Later bounces (for example
the second bounce that ends a point) are in `events`. `outcome = "in"` means the ball stayed in play
and the opponents got a chance to play it. `winner` means it was in and not returned.

## 7. `events`: the canonical physical timeline

This is the flat list of everything that happened at a time and place. **Events are the source of truth**
for time, position and hitter. Shots and rallies only reference them.

```jsonc
{ "id": "R012-E010", "type": "hit", "t": 1240.12,
  "px": [812, 640], "court": [-1.2, -4.0], "z": null,
  "rally_id": "R012", "shot_id": "R012-S03",
  "player": "P2",              // hit only
  "in": null,                  // bounce only: true/false/null
  "wall": null,                // wall only: back_glass|side_glass|side_mesh|unknown
  "confidence": 0.8, "source": "fused", "prov": {}, "ext": {} }
```

| Stored `type` | Meaning | Type-specific fields |
|---|---|---|
| `hit` | racket contact, including serves (a serve is the hit of a shot whose `type` is `"serve"`) | `player` |
| `bounce` | ball touches the ground | `in` |
| `wall` | ball touches glass or mesh | `wall` |
| `net` | ball touches the net | none |
| `out` | ball leaves the enclosure or hits something out of play (fence, ceiling, door) | none |

The loaders add these **derived** event types to the time index. They are never stored:
`rally_start` and `rally_end` (from `rally.start_t/end_t`), plus `is_serve: true` on the hits of serve
shots. Any detection that does not belong to a rally can still be stored with `rally_id: null`
(for example a raw audio onset with `source: "audio"`).

## 8. `segments`

A contiguous, non-overlapping cover of `[0, duration]`, used for condensed playback and the timeline.

```jsonc
{ "t0": 0.0, "t1": 480.0, "kind": "warmup" }
{ "t0": 1234.2, "t1": 1249.8, "kind": "play", "rally_id": "R012" }
{ "t0": 1249.8, "t1": 1268.0, "kind": "dead" }
{ "t0": 1300.0, "t1": 1390.0, "kind": "changeover" }
```

`kind` is one of `warmup|play|dead|changeover|break|unknown`. Condensed playback plays the `play`
segments, extended by the `PLAYBACK.pad_before/pad_after` values in `config.js`.

## 9. Relations and ids (single storage rule)

**Every relation is stored once, on the child, as the parent's id.** The loaders build the reverse lists.

```
event.rally_id -> rally      event.shot_id -> shot      shot.rally_id -> rally      player.team -> team
```

Derived at load: `rally.shots`, `shot.events`, `shot.player/t/contact/bounce/...`, rally summary fields
when they are null, `rally_start`/`rally_end` events, and zones.

**Stable ids.** Overrides are keyed by id, so ids should survive pipeline re-runs:

* rallies: `R` + 3-digit chronological index (`R012`)
* shots: `<rally_id>-S<nn>` (`R012-S03`)
* events: `<rally_id>-E<nnn>`, or `X-E<nnnnn>` for events outside rallies

If a re-run changes the rally list, the fusion stage should match new rallies to old ones by time
overlap and reuse the old ids. To support re-keying, overrides may carry `"_t"` (an anchor time) on
each patch.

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
  at bounces or when the height is known. `z` is usually all null.
* Quantisation keeps the file small and fast to parse. `model.js` decodes each column into a
  `Float32Array` with `NaN` for missing values.
* Rates: players ≥ 5 Hz, ball at video proxy fps (25) or the detector rate.

## 11. Provenance

Every rally, shot and event carries a record-level `source` and `confidence`. If a single field
came from somewhere else, `prov` records that field's exception:

```jsonc
"prov": { "winner_team": {"source": "manual", "confidence": 1.0, "note": "override"} }
```

`apply_overrides` writes these `prov` entries automatically. Pipeline-level provenance:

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
  "segments": { "1234.2": {"kind": "dead"} }                        // segments are keyed by t0 (as a string)
}
```

Merge rules (`apply_overrides` in Python and `applyOverrides` in JS implement the same steps):

1. For each collection (`players`, `rallies`, `shots`, `events`, `segments`) and each `id → patch`:
   * If the record exists, deep-merge `patch` into it. Object values merge recursively. A `null`
     value deletes that key. Arrays and scalars replace the old value.
   * If `patch` is `null`, delete the record. Deleting a rally also deletes its shots and events, and turns its `play` segment into `dead`.
     Deleting a shot also deletes its events.
   * If the record does not exist, create it with `id` set. It must be a complete record.
2. **Shot sugar**: a `player` key in a shot patch moves to the shot's hit event, because the hitter
   is stored on the event (§9).
3. Every patched field is recorded in the record's `prov` as `{"source": "manual", "confidence": 1}`.
4. `match` is merge-patched onto the top level last. Keys starting with `_` (such as `_t`) are
   annotations and are not applied.

Several override layers can be applied in order. For example, the browser applies `overrides.json`
and then its localStorage layer, so the last layer wins.

## 13. Validation

`python3 pipeline/model.py validate data/<id>/match.json` checks the following: schema tag, required
keys, enum values, id uniqueness, dangling references, time ranges inside `[0, duration]`, rally
ordering, segment coverage, homography inverse consistency, track span lengths, and agreement between
summary fields and shots. It prints errors and warnings, and its exit code is non-zero if there are
errors.

## 14. Extending

* Add a field: add it to the record (or to `ext` while it is experimental), then document it here.
  Old loaders keep it untouched.
* Add an event type or a track group: no loader changes are needed. Indexes are built generically
  by `type` and group.
* Add an analysis: create `web/js/analyses/<id>.js` as a pure function of the loaded match. It uses
  `match.index.*` and the track sampler.
* Breaking change: bump `schema` to `padel-match/2` and add a converter in `model.py`.
