# Web app

A static, build-free app in `web/` (vanilla ES modules), served by `src/server.js`. It reads
one match (`data/<id>/match.json` + sidecars, see `docs/SCHEMA.md`) and plays the proxy video
with overlays, a court minimap, a rally ribbon and analysis views.

```
node src/server.js            # http://localhost:3000   (PORT, HOST env vars optional)
HOST=0.0.0.0 node src/server.js   # opt in to the LAN: anyone on the network can read data/ and work/, LAN / tailnet devices can save ("Who may write")
```

The server binds to `127.0.0.1` by default.

URL parameters: `?match=<id>` (default: the match opened last time if it still exists, else the
first entry of `/api/matches`, real matches before synthetic), `?view=<id>` (open a tab),
`?t=<s>` (seek to a match time), `?rally=<id>` (seek to a rally's start when there is no `t`),
`?playlist=<id>` (install a named playlist, a Highlights reel such as `best` or `winners-P2`,
paused), `?video=<url>` (play a different file; a dev aid), `?video_offset=<s>` (match time of
that file's first frame, so a short excerpt lines up with the data; a dev aid for headless QA) and
`?worker=0` (load the match and compute the analyses on the page instead of the analysis worker;
a QA aid).

**Deep links** (`ui/urlstate.js`, pure: `parseUrlState`, `buildUrl`, `momentUrl`). `app.js`
restores `playlist`, then `t` or `rally`, after the views mount; an unknown rally or playlist is a
toast, and malformed values are ignored (ids must match `[\w.+:-]{1,80}`, `t` a number ≥ 0).
Afterwards the address bar keeps `match` and `view`, plus `playlist` while that named playlist is
installed (the Player keeps `custom.id`). "Copy link to this moment" (Viewer, rally panel) copies
`match`, `t` (0.1 s), the rally on screen and the playlist playing; each Highlights reel has a
"Copy link" too. Clipboard: `ui/share.js copyLink` (Clipboard API, else a hidden textarea, else
the link in a toast).

**CSV export** (`ui/csv.js`, pure; `ui/share.js download`). Stats: per-player stats (one row per
comparison metric, a column per player and per team column, raw values with a unit column and
num / den for percentages), rallies and shots; Rallies: rallies and shots. Values are raw
(seconds, metres, fractions), names are the current ones, cells starting with `= + - @` get a `'`
prefix (CSV injection), files are UTF-8 with a BOM, named `<match id>_<table>.csv`.

The app opens on the Viewer in condensed mode at the first rally (condensed is remembered).

## Server (`src/server.js`, no dependencies)

`src/server.js` holds the static routes, overrides, calibration points and `/api/status`; the access
policy is `src/lib/policy.js`, shared helpers `src/lib/{http,files}.js`, and the Add match API lives in
`src/api/` (`matches.js`, `uploads.js`, `jobs.js`) over `src/lib/{queue,phases,playerstill}.js`.

| Route | What |
|---|---|
| `GET /` | `web/` |
| `GET /data/**` | `data/` (match.json, tracks.json, overrides.json); `overrides.json` of a match nobody corrected yet answers 204 (no body: no override layer), so a clean match loads without a failed request |
| `GET /work/**` | `work/` (proxy videos), read-only |
| `GET /api/matches` | `[{id, title, recorded_at, rallies, synthetic, pipeline, ready, job}]`: each `data/<id>/match.json` (`ready: true`), plus matches still being added (`ready: false`: a worker job in `work/<id>/job.json` or a `match_config.json` without `match.json`); `pipeline`: it has a `match_config.json`; `job`: `{state, phase, needs, updated_at}` or null. Being added first, then real matches (newest first), synthetic last |
| `PUT /data/<id>/overrides.json` | replace user corrections; optional `If-Match: <ETag>` (412 if the file changed) |
| `PATCH /data/<id>/overrides.json` | merge a patch into them on the server (RFC 7386, nulls kept as delete instructions) |
| `GET /api/status[?match=<id>]` | pipeline state from `pipeline/run.py status --json` (stages, outputs, coverage, Astra usage, calibration; the server adds `calibration.points_status`, `proposed` / `confirmed`, from `calibration_points.json`); without `match`: the matches that have a `match_config.json` |
| `POST /api/uploads` | start or resume an upload: `{name, size, title?, astra?}` (a video extension, at most 40 GB; free disk for it, for what the unfinished uploads still have to receive and 2 GB, else 507); the same name and size returns the existing upload |
| `GET /api/uploads[/<id>]` | uploads: `{id, name, size, received, complete, video, request, match, pending, error}` (`match`: the job whose video is this file; `error`: the worker's refusal) |
| `PUT /api/uploads/<id>?offset=N` | one chunk (`application/octet-stream`, at most 64 MB), appended only at `offset` = `received` (else 409 with `received`; 507 when the disk would keep less than 2 GB free) |
| `POST /api/uploads/<id>/submit` | a complete upload -> one `new` request (`{video, title, astra}`); after the worker refused it (`error`, e.g. "X is running") a fresh one (the refused names under `refused` in its `upload.json`) |
| `GET /api/jobs[/<id>]` | the worker's heartbeat and job records; per match `{job, worker, pending, outcomes, config, files, lineup, log}` (`lineup`: who partners whom at the match start, `{teams: {A, B}, near}`, below) |
| `POST /api/jobs/<id>/requests` | `{kind: run \| approve \| confirm \| retry \| cancel, ...}` -> a request file (docs/WORKER.md "Requests"). `approve` only while the job needs you `astra_approval` (else 409), and it passes no amount: the worker approves the estimate in that need; `calls` / `input_tokens` the page sends must equal that estimate (else 409: it changed, reload). `confirm` while the job needs you: only items among its needs (409 otherwise); in any other state it is a confirmation ahead of the gate, which the worker records |
| `PUT /api/jobs/<id>/facts` | `{phases}` -> `match_config.json` `phases` (validated), then `confirm facts` (not while the job needs you for something else: `deferred: true`, the wizard asks again when the worker does) |
| `GET /api/jobs/<id>/players?k=0..5` | the player check: a frame with all four players and their boxes (`work/<id>/wizard/players_*.jpg`) |
| `PUT /data/<id>/calibration_points.json` | court landmarks clicked or confirmed in `/calibrate.html` (`{image_size, points: {name: [u, v]}, status?}`, status `proposed` / `confirmed`; an existing `ai` record is kept, names from `pipeline/calib_setup.py`, inside the image); needs `data/<id>/match_config.json` |

All static routes support `HEAD`, `Range` (206/416; a multi-range request gets the whole file
with 200) and `If-Modified-Since` (304), which `<video>` needs to seek. `overrides.json` also gets
a content `ETag`. Paths are resolved inside their mount and symlinks escaping the repo are refused.
`overrides.json` can be written for a match that has `match.json` or, while it is being added,
`match_config.json` (the wizard names the players before fusion).

### Who may write

One policy, `src/lib/policy.js` (Scott, 2026-12-22: everything a match needs happens in the web app,
from any device that reaches it, LAN or tailnet, phone included). Reads: a request whose `Host` is not
`localhost`, `127.0.0.1` or `[::1]` gets 403 unless `HOST` opts in to the LAN (the Docker `web` service
does). Every write (overrides, calibration points, match facts, worker requests, uploads) needs:

* no `Tailscale-Funnel-Request` header: a request through a Tailscale Funnel came from the internet;
* a client on a private network: loopback, 10/8, 172.16/12, 192.168/16, the tailnet's 100.64/10,
  link-local, IPv6 ULA / link-local (until 2026-12-22: loopback only). A reverse proxy on this machine
  connects from loopback for every client, so a request with `X-Forwarded-For`, `Forwarded` or
  `X-Real-IP` is refused unless `$WRITE_TRUST_PROXY=1`; then a private peer counts as the proxy and the
  client is the last `X-Forwarded-For` entry (what the proxy saw), which must be private;
* a `Host` a DNS-rebinding page cannot have: a loopback name, an IP literal, a single-label name
  (`homeserver`) or a name under `.homeserver`, `.local`, `.lan`, `.home.arpa`, `.internal`;
  `$WRITE_HOSTS` adds names (comma-separated, `.suffix` entries match subdomains). `*.ts.net` is not
  trusted by default (a Funnel makes such a name public): add the node's own name only if it is never
  funnelled;
* an `Origin` (if sent) equal to that host, and no `Sec-Fetch-Site: cross-site`;
* the route's `Content-Type` (`application/json`; an upload chunk `application/octet-stream`), and a
  JSON body of at most 4 MB (an upload chunk: 64 MB).

**Behind Caddy later.** The app has no Caddy route today (it is reached at `homeserver:3000` / the LAN
address). To add one (`padel.homeserver { tls internal; reverse_proxy localhost:3000 }` in the Caddyfile):
Caddy passes the original `Host` (`padel.homeserver`, a trusted suffix) and the browser's `Origin`
matches it, but Caddy adds `X-Forwarded-For`, so writes are refused until the `web` service gets
`WRITE_TRUST_PROXY=1`. Set it only while every way into the app's port goes through that proxy or
comes from a private address: Caddy here is reached only over the tailnet (dnsmasq answers
`*.homeserver` with the Tailscale IP), and the app must never be put on a Tailscale Funnel (as
`filebrowser` is); the Funnel header is refused either way.

No other file under `data/` can be written; match ids and upload ids are checked against their patterns,
upload file names are reduced to a safe base name, and `/work/` stays read-only. `/api/status` runs `python3` (or `$PYTHON`) with an argument list (no shell), the
match id checked against the folder-name pattern, a 20 s timeout. Writes to one match are
serialised under an in-process lock and use a unique temp file, so PATCHes never lose updates.
Tests: `scripts/test.sh` runs every `tests/**/*.mjs`, every `tests/**/test_*.py` and
`model.py validate` on each match. The app's suites are under `tests/server/`, `tests/viewer/`,
`tests/views/`, `tests/review/`, `tests/analyses/`, `tests/model/` and `tests/geometry/`; run one with
`node tests/<area>/<file>.mjs`. `tests/structure/` checks the web code's layering (analyses pure, tabs
independent), file sizes and that every import is tracked (docs/PIPELINE.md "Structural fitness tests").

## Architecture

```
app.js ── openMatch(id) (analyses/client.js) ── createStore() (ui/store.js)
   │        the analysis worker loads the match and computes the analyses (docs/ANALYSES.md
   │        "Where the analyses run"); without module workers: loadMatch (model.js) on the page
   │
   ├─ Player (viewer/player.js) ── MediaClock (viewer/clock.js) ── <video> | simulated clock
   │     one requestAnimationFrame loop: read t once → enforce playlist → emit "frame"(t)
   │
   ├─ Viewer (viewer/viewer.js): builds the Viewer tab and subscribes to "frame"
   │     Overlay (canvas) · Minimap (SVG) · Timeline (rally ribbon) · Controls · side panels
   │
   └─ views from views/registry.js, mounted into their own tab panes with ctx (ui/viewhost.js)
```

* **One clock.** Nothing reads `video.currentTime` except `MediaClock`. If the proxy is missing
  (HEAD 404) or will not decode, the clock runs on `performance.now()` instead, the stage shows a
  "No video yet" note with the court lines projected through the calibration, and everything else
  works the same.
* **One loop.** `Player` emits `frame(t)` on every animation frame. Each consumer redraws only
  when `t` (or its own dirty flag) changed.
* **Playlists.** A playlist is a sorted list of clips `{t0, t1, rallyIds}` (`viewer/playlist.js`,
  pure functions). Condensed mode = the play windows of the rallies passing the filter bar, padded
  by the pre/post-roll settings and merged when gaps are short (`PLAYBACK` in config.js). Raw mode
  = no playlist. A view can install a custom playlist; a banner on the video shows it and Esc or
  "Back to all rallies" clears it. While playing, any time outside the playlist is skipped.
  When paused, you can still seek anywhere (inspect a gap); pressing play jumps to the next clip.
  An empty clip list is never installed: if no rally passes the filters (or the match has no
  rallies yet), condensed mode plays the whole video and the banner says why; a view's playlist
  that resolves to no clip (e.g. stale rally ids) is refused with a toast. At the end of a
  playlist the player pauses and the banner offers "Play again". After a skip seek, a time up
  to 0.25 s from the clip start counts as arrived, so frame-snapping seeks cannot loop.
* **State** (`ui/store.js`): a flat key/value store with change events. `condensed`, `rate`,
  `muted`, `padBefore`, `padAfter` and `layers` persist in localStorage (`padel.ui.v1`);
  `filters` does not. The app also emits the signals `"players"` after a rename and `"results"`
  after a corrected rally. The filter semantics (defaults, `rallyPasses`, `filtersActive`) are in
  `ui/rallyfilter.js`.
* **Overlay coordinates.** Layers draw in source-video pixels (`match.video.source`, 1920×1080).
  The overlay computes the letterboxed rect of the `object-fit: contain` video inside the stage and
  sets one canvas transform, so a layer never scales anything itself. `f.px(court)` and
  `f.px3([x, y, z])` use the model's lens-aware projection, so court lines are drawn as densified
  polylines (they curve like the picture). Events with only `court` (no `px`) are projected.
* **Corrections.** Every edit (a rename, a result, a review answer) is saved by
  `corrections.js persist`, the app's only writer of `overrides.json`: one queue per match, the
  localStorage override layer first, then the server (a rename is the change
  `{patch: {players: {P1: {name}}}}`). On success the local layer is cleared (otherwise it would mask later hand edits forever); on
  failure it stays as the fallback and a toast says why. "Reset local edits" in the Players panel
  drops it. Load problems the model survives (`match.warnings`: bad override layers, keys that
  match nothing) show as a toast, with the full list in the console.
* **Rally results.** `winner_team: null` is a let only when `end_reason` is `"let"`; otherwise
  the ribbon, tooltip and rally card show it as "Result unknown". All rally result text
  (result, "Ended" with the last hitter, "NN% sure", the one-line summary of toasts and the review
  queue, the score line) comes from `ui/rallytext.js`: a missing end reason reads "?", and a last
  hitter id that names no player is left out. "Min shots" counts shots the
  way the Rallies view does (`rally.rally_length`: no faulted or let serves; `model.js rallyShotCount`).
* **Confidence** (`confidence.js`, thresholds `CONFIDENCE` in config.js). A rally is *unsure*
  when its winner confidence (`prov.winner_team.confidence`, else `rally.confidence`) is below
  `CONFIDENCE.tentative` (0.5), or it has no winner and is not a let; a manual result is never
  unsure. Unsure rallies are hatched and paler on the ribbon, their tooltip lists the methods'
  answers (`prov.winner_team.candidates`: last hitter + end rule, video model, game / score fit)
  and the rally card frames the result editor with a dashed border. `score_before` below
  `CONFIDENCE.score` (0.6) is drawn muted with a "?" in the scoreboard, tooltip and Rallies table.
* **Correcting results** (`corrections.js` pure, `ui/results.js` UI). The rally card's "Who
  won?" box sets the winner (the pair buttons, Let, ?) and the end reason; the keys A and B set
  (or confirm) the winner of the rally on screen. A correction is applied to the loaded match in
  place (`prov.<field> = manual`, the ribbon gets a white cap), the analyses are recomputed
  (`analyses/client.js rallyChanged`, in the analysis worker) and the state signal `"results"` redraws the ribbon, scoreboard, filters and card
  (open analysis views re-render when their recomputed results arrive). It is saved by `persist` (local layer, then PATCH of the whole
  layer). Undo (in the toast) and "Back to the detected result" must *remove* override keys:
  in an override a null deletes the field, and the server's PATCH keeps nulls. So a change is
  `{rallyId, set, remove}`; a removal reads `overrides.json`, applies the local layer and the
  change, and PUTs it back with `If-Match` (one retry on 412). A removal the server did not get stays in the local layer as `_pending_remove`, even when the layer holds nothing else (loadMatch strips those keys from `overrides.json`; the next save of any kind, a rename too, replays them). Saves of one match run one at a time; a held A / B key does not repeat. The pipeline values for revert
  are kept at load in `match.pipelineResults`. A fast review loop: filter bar "Result: Unsure
  only" (condensed playback then plays only those), watch, press A or B; the corrected rally
  leaves the playlist and playback moves on. The score follows the corrections: `commit` runs
  `score.js rescore(match, match.pipelineScore)` before the `"results"` signal, so the scoreboard,
  momentum, pressure points and Insights show the re-tallied `score_before` at once (rules:
  SCHEMA.md §5 "Recomputed score"; a reload gives the same result through `buildModel`).
* **Line-ups.** Partners can rotate (`rally.teams`, SCHEMA.md §5). When they do, team labels
  in rally contexts (ribbon, card, scoreboard, tooltip, Rallies table) are the pair's names, the
  roster lists the line-ups per set, and stats use partnership columns (ANALYSES.md).
* **Ball trail honesty.** The trail layer draws samples with `conf < 0.5` (physics fill,
  docs/BALL.md) dashed and paler and the ball as a ring instead of a glowing dot, and it does not
  join two flights at a hit. The track's `u, v` agree with the lens-aware `pxFromCourt3d` of its
  `x, y, z` (median 0.5 px on the real match), so the trail uses them directly.
* **Ball coverage.** The ball tracker may cover only some rallies (`viewer/balltrack.js
  hasBallTrack`, cached per rally). Without it the stage shows a small "No ball track" chip
  (when the ball layers are on), the rally card says so, and the minimap's ball (interpolated
  between hit positions) is drawn hollow.
* **When the ball is drawn.** One rule for the video overlay's trail, the minimap (ball, shot path,
  marks) and the Rally replay ball: only inside a rally's play window plus a short post-roll,
  `[start_t, end_t + BALL_POST_ROLL]` (1 s), from `ballpath.js ballWindow` / `inBallWindow`.
  Between rallies the track still sees the ball being fed or picked up, which is not play.

## Module map

| File | Role |
|---|---|
| `web/index.html` | the app; loads `css/app.css` and `js/app.js` |
| `web/calibrate.html`, `js/calibrate.js`, `css/calibrate.css` | court calibration for a new match: confirm / refine the AI proposal (`pipeline/calib_ai.py`) or click landmarks on `work/<id>/calib/background.jpg` (drag to move), live homography preview with the projected out-of-frame near corners in a margin, confirm (docs/CALIBRATION.md "New match") |
| `web/js/views/pipeline.js`, `pipeline-job.js` | Pipeline tab: the worker's job (state, stage %, ETA, needs-you links into the wizard, error + log, retry / run / cancel; `pipeline-job.js`), stage states, coverage, Astra usage, calibration, fuse report counts (`/api/status`); a match with `pipeline: false` in `/api/matches` (no `match_config.json`, e.g. synthetic) gets a note instead |
| `web/wizard.html`, `js/wizard/*.js`, `css/wizard.css` | the Add match wizard ("Add match wizard" below): `main.js` (screens, step cards, polling), `upload.js` (chunked resumable upload), `facts.js` (form <-> phases), `players.js` (player stills, names) |
| `web/js/jobs/status.js`, `api.js` | pure: what a worker job means (state texts, live progress, the wizard's step cards, the Astra estimate); the fetch calls of the worker API |
| `web/js/ui/matchswitch.js` | the header's match switcher (matches being added open the wizard) and "+ Add match" |
| `web/css/app.css` | all shell + viewer styles; design tokens at the top (`--team-a`, `--ball`, ...) |
| `web/js/app.js` | boot: match list, load, header (match picker, tabs, scoreboard), view registry, ctx, deep-link restore |
| `web/js/ui/viewhost.js` | tab panes: unmount, "Computing …" note, wait for `needs`, mount on the next frame, `?view` |
| `web/js/ui/tabs.js` | tab bar: groups, overflow into a "More" menu |
| `web/js/model.js`, `config.js` | data model loader and central config (owned by the data model, see SCHEMA.md) |
| `web/js/viewer/clock.js` | `MediaClock`: video or simulated time; play/pause/seek/rate/step |
| `web/js/viewer/player.js` | `Player`: rAF loop, playlist enforcement, rally navigation, `facade()` for views |
| `web/js/viewer/playlist.js` | pure: `clipsForRallies`, `clipsForSegments`, `clipIndexAt`, `nextClip`, ... |
| `web/js/viewer/overlay.js` | overlay canvas and the `LAYERS` registry |
| `web/js/balltrail.js` | pure: the ball in image space as the overlay draws it, `ballTrail` and `ballMarker(match, t)` |
| `web/js/viewer/minimap.js` | top-down court SVG (geometry from `COURT`/`ZONES`) |
| `web/js/viewer/timeline.js` | rally ribbon: layout, playhead, game ticks (labels thinned to fit), unsure / corrected styling, hover tooltip, click/drag seek |
| `web/js/viewer/balltrack.js` | `hasBallTrack(match, rally)`: does the ball track cover this rally |
| `web/js/confidence.js` | pure: winner / score confidence, `isTentative`, `isCorrected`, the methods' candidates |
| `web/js/score.js` | pure: padel score tally (`rescore` after corrections, `goldenForSet`); port `pipeline/score.py` |
| `web/js/corrections.js` | pure: result fields, apply / revert / restore in place, override-layer changes, `persist` |
| `web/js/viewer/controls.js` | transport bar, icons |
| `web/js/ui/speed.js` | playback speeds, step faster / slower, slow motion (Viewer and Rally replay) |
| `web/js/viewer/keyboard.js` | global shortcuts |
| `web/js/viewer/viewer.js` | Viewer tab: assembles the parts above plus the side panels |
| `web/js/viewer/rallycard.js`, `banner.js` | the "On court" rally card (shot list, result editor, review link); the playlist banner on the picture |
| `web/js/ui/*.js` | `dom` (the shell's h/svg, format helpers, `ensureStylesheet`), `emitter`, `store`, `rallyfilter`, `filters`, `scoreboard`, `rallytext` (pure: every text about a rally's result, the same in the card, tooltip, toasts, review and tables), `players` (rename), `results` (correct a rally result), `names` (short names), `tooltip`, `toast` (with an optional action), `help`, `keys` (shared shortcut-handler pieces), `urlstate` (deep links, `videoUrl`), `viewhost`, `tabs`, `share` (clipboard, file download), `csv` (CSV tables) |
| `web/js/views/kit/*.js` | the views' building blocks: `dom` (`hAttr`, `s`: attribute-setting, unlike ui/dom.js `h`), `format`, `labels`, `tooltip` (`.pv-tip`), `play`, `controls` (chips, sections, tiles), `export` (export bar), `court` (SVG court, markers, heat ramp), `outcomes`, `lifecycle`, `uncertainty` |
| `web/js/ballpath.js` | pure: ball samples, runs (break at gaps and flight changes), confidence pieces (`CONFIDENT` = 0.5), net crossing, a shot's own flight |
| `web/js/views/camera3d.js` | pure: orbit perspective camera, near-plane clipping, the orbit view of the calibrated video camera |
| `web/js/views/replay.js`, `replayscene.js`, `videoinset.js` | Rally Replay view; scene data and the canvas renderer; the synced video inset |
| `web/js/views/framegrab.js` | video frame thumbnails (hidden video + canvas, queue, memory cache; `cropRect`) for the Serves gallery |
| `web/js/views/explorer.js`, `shotdata.js` | Shot Explorer view; per-shot records (flight, phase, contact zone, depth, net height), filter, summary |
| `web/js/views/review.js`, `review-data.js`, `review-deck.js` | Review queue view; pure queue / answer logic; double-buffered clip player |
| `web/js/views/*`, `web/js/analyses/*` | analysis views and pure stat functions (separate doc/owner) |

## Add match wizard

`/wizard.html` (`web/js/wizard/`), its own page because the app shell needs a finished `match.json`.
Phone-sized screens work (one column; the facts video sticks to the top while scrolling the form).

1. **Upload** (`/wizard.html`): pick the file, optional title, "Use Astra". `upload.js` sends 8 MB
   chunks; after a failure (Wi-Fi drop, phone asleep, server restart) it asks the server how much it holds
   and goes on (backoff 1 to 30 s, forever until paused). The server keeps a `.part` file whose size is
   what it has, under `assets/uploads/<upload id>/` (a source video must live under the repo). Picking the
   same file again (same name and size) resumes, from any device. A screen wake lock keeps a phone awake.
   When complete: a `new` request, then `?upload=<id>` waits until the worker's job names the match (the
   job's `video` is this file) or shows the worker's refusal (e.g. ffprobe cannot read it, or another
   match with that id is running) with "Send it to the worker again" (a fresh `new` request; picking
   the same file again does the same). The server checks free disk for the new upload plus what the
   unfinished ones still need (2 GB margin), and per chunk; an unfinished upload with no chunk for 7 days
   (`$PADEL_UPLOAD_EXPIRE_DAYS`) is deleted at server start and on the next create. Finished uploads are
   the matches' source videos and stay.
2. **The match** (`?match=<id>`, `#<step>` opens a step): polled every 3 s (15 s in a background tab; one loop, `wizard/poll.js`: a refresh during a poll only
   asks for one more).
   The header says whether the worker is alive (heartbeat < 1 min), the job's state, requests not yet
   taken and the last refused one. Step cards from `jobs/status.js steps()`: upload, prepare (`new`
   phase), **calibration** (running during the worker's AI pass, phase `calib`; needs `calibration` -> the
   proposal's score or the AI's error, and a link to `/calibrate.html?match=<id>`; a fit that failed the
   worker's quality gate (`quality`: `jobs/status.js CALIBRATION_QUALITY_TEXT`, mirrored from
   `pipeline/jobs/contract.py`, plus the reason) adds "Go on as it is" (`run`) and is "sent" once points are
   saved after the need's `at` or a `run` waits; otherwise "sent" once
   `calibration_points.json` is confirmed and the worker has not noticed yet, then "done"; docs/WORKER.md
   "Calibration"), **match facts** (available once the
   proxy exists; changing them later makes stages that read `match_config.json` stale), **players**
   (after the players stage), **Astra approval** (the estimate in the job's need: calls, tokens, rough $ at
   API prices; one tap approves exactly what was shown: the server accepts `approve` only while the job
   asks and only for that estimate; the page says "Each run asks again: this approval covers this run only, up
   to the estimate shown. It ends when the run finishes or is cancelled. A retry after a failure or a credits
   wait uses what is left of it."), **analysis** (stage, %, ETA, error, log, retry / run again / cancel) and **open the match**.
   A card is "Needs you", "You can do this now", "Sent" (answered, the worker has not taken it yet),
   "Running", "Later", "Done", "Failed" or "Skipped".
3. **Facts** (`facts.js`): warm-up end (empty = none), match start, match end, best of 1/3/5, final set
   (set / super tie-break), played to the end, result (winner, sets won; the teams are named from the
   line-up at the match start, `lineup` of `GET /api/jobs/<m>`: match_config `lineups`, else players.json
   `lineups`, team A = the pair with P1, as `pipeline/lineup_rules.py lineups()` and fuse count
   `winner_team`; before player tracking only "P1's pair"), practice after (from the match
   end to the end of the video), note. "Use video time" fills a field from the 720p proxy's position,
   "Show" seeks to it. Written as `phases` (docs/SCHEMA.md §3.3): `warmup` 0..end, `match` with
   `format {best_of, final_set}`, `complete`, `result {winner_team, sets_won, source}`, `practice`. The
   server validates the shape `pipeline/config.py phases()` and fuse read (kinds, ordered, inside the
   video, best-of, a consistent result), rounds times to 0.1 s, writes `match_config.json` atomically
   under a per-match lock (the web's only writer of it), then sends `confirm facts`.
4. **Players** (`players.js`): one frame (from the source video, else the proxy) in which all four are
   detected, confident and apart (`src/lib/playerstill.js`: the match phase in 6 parts, "Another frame"
   walks through them), the boxes drawn on it and a crop per player with its appearance, colour and team
   at the match start (the same line-up as the facts).
   Names are saved through `corrections.js persist` (the app's one writer of `overrides.json`,
   `players.<id>.name`), then `confirm players`. A mix-up of identities cannot be fixed here: do not
   confirm.

The Pipeline tab shows the same job (`views/pipeline-job.js`) with links into the wizard's steps; the
worker's phone pushes link to `/?match=<id>&view=pipeline`, which opens the wizard while the match has
no `match.json`. Tests: `node tests/server/wizard-api.mjs` (API against a temp queue and upload folder:
request files and their shape, approve / confirm against the job's needs, the Python validator, phases,
line-ups, chunk / resume / submit / resubmit, disk sum and expiry, the policy incl. Funnel and proxies),
`node tests/views/wizard.mjs` (step cards, facts <-> phases, team names, crops, the upload against a stub
server, the polling loop, the switcher).

## Rally Replay and Shot Explorer

**Rally Replay** (`?view=replay`) is an animated 3D replay of the rally at the video's playhead,
drawn on a canvas with a hand-rolled perspective camera (`camera3d.js`; no 3D library).

* **Scene**: the court and lines from `COURT`, translucent glass (back walls, 3 m and 2 m side
  glass) and mesh (posts every 2 m), the net with its tape; players as capsules in their colours
  at their tracked positions (5 Hz, interpolated) with name labels (lifted when they would overlap,
  `ui/dom.js stackLabels`, as in the Viewer), the hitter's feet pulse at a
  hit; the ball as a sphere with a floor shadow and a drop line, its last 1.4 s as a tube whose
  width follows depth and fades with age, and (with "Whole path") the rest of the rally faint.
  Contacts from the rally's events: bounces on the floor (green in, red out, grey unknown),
  glass/fence contacts in the plane of the wall they hit (blue), net contacts on the net
  (orange), `out` events as a red cross; each pops with a ripple when it happens.
* **Honesty**: samples with `conf < 0.5` are the tracker's physics fill between detections
  (docs/BALL.md); a track without `conf` counts as seen, with the chip saying "confidence
  unknown". Filled samples are dashed and paler, the ball is drawn ringed and the corner chip says
  "Ball inferred (physics)". The scrubber's yellow strip shows seen (solid) vs filled (pale) vs
  no position (empty), and the note under the legend gives the rally's seen share. The path is
  broken at gaps and at every flight change (each flight is fitted on its own).
* **Sync**: the replay has no clock. It draws the time of the Player's `frame` event, so
  play / pause / speed are the video's (`ctx.player.toggle`, `state.rate`); the scrubber
  (rally window ± 1 s, hits on top in player colours, contacts below) seeks the video; the rally
  shown is the one in play; between rallies the one shown stays while the video is within 2.5 s of
  it (a pre-roll can overlap the previous rally's post-roll). The rally picker and ◀ ▶ / N / P
  step through the match's rallies one by one (`seekRally`), not through the Viewer's playlist
  clips, which merge rallies with short gaps. Opening the tab when the video is outside
  every rally seeks to the next rally.
* **Camera**: presets Video camera (the calibrated camera's centre, axis and vertical field of
  view, roll dropped; only with `calibration.camera`), Broadcast (behind and above the near
  baseline, the default), Side and Top-down, with a short tween between them. Drag to orbit,
  shift-drag or right-drag to pan, wheel to zoom, double-click to go back to the preset.
* **Video inset** (`views/videoinset.js`, "Video inset" checkbox or V; on by default, off without a
  video): a small picture of the real footage over the stage, bottom right, draggable (its position is
  kept between mounts), × hides it. It is a second muted `<video>` on the same URL as the Player
  (`ctx.player.videoSource()`); the Player stays the clock and the inset follows its `frame` events
  (`syncStep`, pure: paused = pause and seek to the same frame; playing = play at the Player's rate,
  seek when more than 0.35 s off, nudge the rate by up to 12 % between 0.06 and 0.35 s, since seeking a
  playing video stalls it). Measured in headless Chromium on the real proxy: 0.05 s apart after 2 s of play.
* **Keys** (only while the tab is open; the Viewer's shortcuts are off then): Space / K play-pause,
  N / P next / previous rally, ← / → ±2 s, , / . ±1 frame (pauses), ↑ / ↓ speed, S slow motion, 1–4 presets, V video inset.

**Shot Explorer** (`?view=explorer`; the retired `?view=shots` opens it too) filters the shots and
draws every matching ball flight on a top-down court. It replaced the Shots (placement) tab.

* **Filters** (chips, multi-select): hitter, phase (serve = every serve attempt; return = the
  first shot after the deciding serve; rally = the rest), zone of contact (the depth zone of the
  hitter's position at the hit, `ZONES`; "No position" when the hit has none), shot type, outcome group (in play,
  winner, out / fault, net, unknown).
* **Flights**: the ball samples of the shot's own flight (the tracker's `flight` that starts
  nearest the stored hit time and goes on at least 0.2 s past it, so never the incoming ball;
  without a flight column, hit to next hit), up to the first bounce
  ("After the bounce" adds the rest, faint). Colour (chips): by hitter, by height (0–5 m ramp), or
  by outcome: the flight in the outcome colour and the landing point (the first bounce, or for a
  direct out the first glass / fence contact) with the outcome's shape and colour. Seen
  segments are solid, physics-filled ones paler. A shot without a flight is a dashed straight
  line from the contact to the bounce. Bounce points: green in, red out, grey unknown. "Hitter at
  near end" rotates far-end shots by 180° so every shot travels up the court.
* **Interaction**: hover a flight (nearest within 8 px) or a row of the list for the details card
  (rally, phase, contact zone, outcome, bounce depth, height and clearance over the net, share
  seen); click plays that shot (hit − 1 s .. bounce + 1 s; without a bounce the first contact,
  else the next hit, + 1 s) in the Viewer; "Play all" plays the filtered set as a playlist. The
  list shows the first 300 shots by time.
* **Summary tiles**: count (and how many have a flight); % in = in or winner among the shots with a
  known outcome; average depth = distance of the first bounce from the net, over bounces in the
  opponents' half that are not called out; over the net = average height where the flight crosses y = 0 before its first
  bounce and its clearance over the tape (0.88–0.92 m), with how many crossings lie between two
  seen samples.
* **Breakdown** (under the court, for the filtered shots; `shotdata.js breakdown`, the numbers of
  the `placement` analysis): outcome counts and shares, depth (`ZONES`) and lane (left / middle /
  right thirds, hitter's view) of the rally shots (not serves) that bounced in the opponents' half
  and were not called out, and depth per hitter. Every count plays its shots.
* Cost on the real match (1323 shots when measured; 1307 now): building the records takes ~0.2 s once per match (cached).

## Review queue

**Review** (`?view=review`, after Insights) is a fast, keyboard-driven way to hand-check the
points that matter. It turns the weakest data (winners, end reasons, who erred, non-points) into
human-checked data. Files: `views/review.js` (UI), `views/review-data.js` (pure: queues, clips,
answers, progress, session), `views/review-deck.js` (double-buffered video), `css/review.css`.

* **Queues** (chips at the top): Points I lost (pick a player: points their pair lost, chronological),
  My errors (points that ended with an error by that player as the last hitter), Unsure winners
  (winner confidence below 0.9, or no winner and not a let; lowest first), All rallies in order,
  Flagged by the pipeline (not a point by the pipeline's own fields: adjudicated, score model,
  suspected, no winner; already over when its clip starts or ending unclear; contradictions:
  `ext.flags` such as `winner_conflicts_game_scoring` and `ext.ending.consistent === false`). Non-points
  (`model.js isPoint`) are left out of the two player queues. A queue is a snapshot: answers do not
  reorder or shrink it. "Rebuild" builds it again from the current data.
* **Clip**: the last 6 s of the rally (from its start if it is shorter) plus 1.5 s after its end,
  or the whole rally ("Whole rally", R). It loops. The scrubber marks the rally end.
* **Data card**: winner (pair, confidence), end reason and error type, last hitter, server, shots,
  score before, why the item is in the queue, the pipeline's flags, the methods' winners, and a
  warning when the data contradicts itself (an error by the winner's pair, a winner by the losers).
* **Keys** (the buttons do the same): 1 / 2 won by the pair called A / B in this rally; E / F
  unforced / forced error by the last hitter (their opponents win; the stored error kind such as
  `net` is kept, a non-error reason becomes `error`); W winner by the last hitter; X not a point;
  U unsure, skip; H then 1-4 set the last hitter (players in roster order, no advance; Esc cancels);
  ← / → previous / next; Z undo (a stack of this session's answers); Space play / pause; S half
  speed; , / . ±2 s. A held key does not repeat. Every answer except H and U sets `verified: true`.
* **Saving**: each answer is applied in place and saved at once (`ui/results.js writeRallyFields`:
  the fields of SCHEMA.md §5 "Hand-checked results", through `corrections.js persist`, so the local
  layer, PATCH and PUT-on-removal rules above apply). Then the score is re-tallied, the analysis
  caches are dropped and `"results"` is signalled, so the scoreboard, Stats, Insights, the ribbon
  and the Rallies table update at once. Undo restores the snapshot taken before the answer
  (override keys that were not manual are removed, not set to null).
* **Progress**: a bar and counts: checked (verified), changed against the pipeline (winner,
  end reason, a manual last hitter that differs from the shots, or not a point where the pipeline
  had a winner), skipped. Below the clip, a strip of cells (one per item: checked, changed,
  skipped, current) to jump to any item. After an answer the queue moves to the next item that is
  neither checked nor skipped. When none is left it says "Queue done".
* **Speed**: two `<video>` elements on the proxy, each behind its own `MediaClock`. The hidden one
  waits paused at the start of the clip an answer will go to, so the next clip starts from a
  buffered frame: about 20-200 ms from the key to a moving picture on the real match, of which
  about 20 ms is the answer itself (save, re-tally). The Viewer's Player is not used (the
  app pauses it when the tab changes). Without a proxy, the clocks fall back to simulated time.
* **Session**: `localStorage["padel.review.v1.<match id>"]` keeps the queue chosen, the player, the
  whole-rally toggle and, per queue, its rally ids, position and skips. A reload resumes the same
  item. Ids that no longer exist are dropped.
* **Verified badges**: the ribbon draws a green foot under verified rallies (the white cap still
  marks a manual result), and the tooltip says "Verified by you". The Rallies table shows
  "✓ verified" next to the winner, or "not a point" for a rally marked not a point.
* Tests: `node tests/review/run.mjs` (queues on synthetic and real data, answers, the override
  writes and their undo through stubbed fetch / localStorage, the reload path, confidence,
  session). Python parity: `tests/model/cases.json` case "review answers" and
  `tests/pipeline/test_review_fields.py`.

## Adding a view

Create a module in `web/js/views/` and list it in `web/js/views/registry.js`:

```js
export const views = [{ id: "serves", title: "Serves", mount(el, ctx) { ... }, unmount() { ... } }];
```

The shell adds a tab per entry, creates a pane for it, and calls `mount(el, ctx)` when the tab
opens and `unmount()` when it closes (the pane is emptied afterwards). A view that shows analyses
declares the keys it reads, `needs: ["comparison", "insights"]` (or a function of the match;
docs/ANALYSES.md "Where the analyses run"). The pane first shows a "Computing …" spinner; the
shell waits for `ctx.analyses.ready(needs)` (the analysis worker computes them, so the page stays
responsive) and mounts on the next frame (a tab switch meanwhile cancels it). `ctx.analyses` is
the client of `analyses/client.js`. The registry import is dynamic and wrapped in a catch, so the
app works without it.

**Tab order and groups.** The registry's order is the tab order: Viewer (built in) | Insights,
Review, Stats, Player card | Rally replay, Shot explorer, Serves, Heatmaps | Rallies, Momentum,
Highlights | Pipeline. `tabGroupStarts` marks the first tab of each group (a thin divider), and
`viewAliases` maps retired ids to their replacement (`shots` -> `explorer`), so old `?view=`
links still open. `ui/tabs.js` fits the row: when it is too narrow (all thirteen tabs fit at
1440 px; below that they may not) the last tabs move into a "More ▾" menu, whose button
shows the active tab's title when that tab is in the menu.

`ctx`:

| Key | What |
|---|---|
| `match` | the loaded, hydrated model (`model.js`); player renames mutate `match.players[i].name` |
| `config` | `web/js/config.js` as a namespace |
| `state` | the store: `get/set/patch/on`; `state.on("players", fn)` to react to renames |
| `player.seek(t)`, `play()`, `pause()`, `toggle()`, `currentTime()`, `paused` | transport |
| `player.on(evt, cb)` | `frame`(t), `rally`(rally or null), `playlist`, `play`, `pause`, `seek`, `rate`, `source`; returns an unsubscribe function (call it in `unmount`) |
| `player.playlist(items, {label, autoplay = true, showViewer = true, id?})` | play clips: rally ids (`["R003", "R017"]`, padded like condensed mode) or segments (`[{t0, t1, rally_id?}]`, played as given). Switches to the Viewer tab. `id` names the playlist for deep links (`?playlist=`); only ids that `analyses/highlights.js` resolves are restorable. |
| `player.clearPlaylist()`, `seekRally(id)`, `nextRally()`, `prevRally()`, `rallyNow()` | |
| `player.videoSource()` | `{ url, offset }` of the video the clock plays, or null on the simulated clock (a second element on the same file: Rally replay inset, Serves gallery frames) |

The Viewer pauses when another tab opens.

## Adding an overlay layer

Add an object to `LAYERS` in `web/js/viewer/overlay.js` (or call `registerLayer(layer)`):

```js
{ id: "contacts", label: "Contact heights", key: "7", default: false,
  draw(g, f) {            // g: 2D context already scaled to SOURCE pixels
    // f = { t, rally, match, scale, px(courtXY) -> source px, px3([x, y, z]) -> source px | null }
    for (const e of eventsBetween(f.match, f.t - 1, f.t, ["hit"])) { ... }
  } }
```

Use `1 / f.scale` to convert screen pixels to source pixels for line widths and font sizes. The
layer gets a checkbox in the Overlay panel automatically, and `key` (if any) toggles it.

## Keyboard shortcuts

| Key | Action |
|---|---|
| Space, K | play / pause |
| ← / → | back / forward 5 s |
| J / L | back / forward 10 s |
| , / . | previous / next frame (pauses) |
| ↑ / ↓ | faster / slower (0.25×, 0.5×, 0.75×, 1×, 1.25×, 1.5×, 2×) |
| S | slow motion on / off (0.25×, then back to the previous speed; also in Rally replay) |
| N / P | next / previous rally (in the current playlist) |
| A / B | set (or confirm) the winner of the rally on screen: the pair called A / B in that rally |
| C | condensed / full video |
| 1–6 | toggle overlay layers (court lines, player boxes, player labels, ball trail, bounces, hits) |
| M | mute |
| F | fullscreen (video + transport) |
| Esc | close the help sheet; clear a view's clip playlist |
| ? | show the shortcut sheet |

Shortcuts are ignored while typing in a text field. Transport keys only act on the Viewer tab;
the Rally Replay tab has its own (see above).

## Performance

Measured on the real match (195 rallies; then 1.3 MB match.json + 3 MB tracks.json, now 2.0 + 5.5 MB, not re-measured) in headless
Chromium on localhost: the ribbon is on screen about 0.45 s after navigation (0.6 s cold). That
needs: `match.json`, `tracks.json` (the usual sidecar name, fetched speculatively) and
`overrides.json` in parallel (`loadMatch`); the views' modules and the likely match started
before `/api/matches` answers (`app.js`); `<link rel="modulepreload">` for the Viewer's whole
static import graph in `index.html` (tests/viewer checks that list against the imports; update
it when the Viewer imports a new module). The analyses load lazily with the tabs.
Per-frame cost of the `frame` handlers while playing: median 0.6 ms, p95 1.1 ms.

**Main-thread long tasks.** The analyses and the Insights report (2–5 s of CPU on the real
match) run in the analysis worker, and so does parsing and preparing the match (the page only
fetches the bytes and transfers them); the page reads the match in six messages and each view's
results as one message per key. `app.js` opens the match before importing the views, so the
worker starts before the views' modules keep the page busy. Start-up yields between
building the Viewer, the scoreboard and the tabs (`app.js nextTask`), and nothing measures the
layout while the page is being built: the Overlay canvas, the ribbon's game labels and the tab
overflow are sized by their ResizeObservers, and the ribbon's shot ticks are one background
image per shot on one element per rally (a node per shot was 1,300 of the page's 1,900 nodes).
Measured 2026-12-17 (Playwright, headless Chromium, real match, no video, a machine at load
average ~25 on 8 cores, so absolute times are inflated): see meta/LOGBOOK.md for the before /
after numbers. What remains above 200 ms there is the first style + layout + paint of the page
and the first layout of a big view (Insights, Stats), not script.

## QA notes

* Playwright's bundled Chromium (chromium-1259, checked 2026-12-17) plays the H.264 proxy:
  `canPlayType('video/mp4; codecs="avc1.42E01E"')` is "probably" and the proxy plays (readyState
  4). Builds without proprietary codecs show the simulated-clock path; then use a WebM excerpt: `ffmpeg -ss 1245 -i work/<id>/proxy/match_720p25.mp4 -t 40
  -an -c:v libvpx -b:v 2M -deadline realtime -cpu-used 8 work/qa/excerpt_1245.webm`, then open
  `?video=/work/qa/excerpt_1245.webm&video_offset=1245`. Let ffmpeg finish first: a WebM still
  being written has no cues and seeks land on the wrong frame (overlays then look misaligned).
* To exercise corrections without writing `data/`, intercept `**/data/*/overrides.json` in the
  test browser (Playwright `page.route`) and answer GET / PATCH / PUT there.
* To check long names without touching `overrides.json`, put a players layer in localStorage
  (`padel.overrides.<match id>`) before load.
* `window.padel` exposes `{match, player, state, ctx, viewer}` in the console.

## Browser video inspection

To have the app's playback checked by eye (overlay timing, condensed jumps), Claude records the
browser and GPT 6.3 Astra watches the recording. Claude never watches the video itself.

**Claude's part (Playwright).** Start `node src/server.js` if needed. In a persistent `node -i`
terminal from the repo root, run the following one command at a time. The optional helper loads
Playwright from the project or `~/browser-tools` (tested with 1.66.0 and its Chromium).

```js
const { page, record, close } = await require('./scripts/browser.cjs').openBrowser()
await page.waitForFunction(() => document.querySelector('video')?.readyState >= 3)
const clip = () => record(async p => { await p.getByTitle('Play (space)', {exact:true}).click(); await p.waitForTimeout(10000); await p.getByTitle('Pause (space)', {exact:true}).click() })
await clip()
// Inspect the returned WebM before deciding what to do next.
await page.getByTitle('Next rally (N)', {exact:true}).click()
await clip()
await close()
```

- `openBrowser({ url, viewport: { width, height }, dir })` defaults to localhost:3000, 1280×800
  and `work/qa/browser/`. Use any Playwright actions inside or between recordings. Each `record`
  returns an absolute path to a silent WebM and keeps the page open. Pause playback explicitly
  during review. For exact playback durations use the media clock. The example waits ten seconds
  of wall time.

**Astra's part (Video Understanding, via codex).** Pass each WebM path once to Video
Understanding's `get_metadata` (uploads the clip), then reuse its `source_ref` with `video_view`.
Forward frames with `image(block)`, follow pagination and check coverage. Describe visible
evidence separately from browser telemetry. Delegate this to Astra as described in
`meta/ASTRA.md`; cache the observations under `work/<match>/astra/browser/` and log the usage in
`meta/ASTRA_USAGE.md`. This route bypasses `pipeline/astra.py`, so its token counts are not
logged automatically.

## UI regression snapshots

`scripts/ui-snapshots.mjs` checks that a change to `web/js/**` or `web/css/**` leaves what the
user sees unchanged. It uses Playwright from the project or `~/browser-tools` (like
`scripts/browser.cjs`) and starts its own server on a free port (`--url <base>` reuses a running one).

```
node scripts/ui-snapshots.mjs record     # before the change: work/golden/ui/baseline/
node scripts/ui-snapshots.mjs check      # after it: work/golden/ui/current/, exit 1 on any difference
```

`scripts/gate.sh` runs `check` with `UI_OUT` in a temp dir and `UI_REF` defaulting to this repo's
`work/golden/ui/baseline`, alongside the other gates (AGENTS.md "Regression gates").

* **Worktrees and parallel checks**:
  * `UI_REF` is the baseline to read. It defaults to `<repo>/work/golden/ui/baseline`.
  * `UI_OUT` holds `current/` and `diff/`. It defaults to `<repo>/work/golden/ui`.
  * From a git worktree, run
    `UI_REF=<main>/work/golden/ui/baseline UI_OUT=<own dir> node scripts/ui-snapshots.mjs check`.
    Copy in the untracked `data/court7_2026-12-16/overrides.json`, because the baseline was
    recorded with it.
  * `check` writes nothing outside `UI_OUT`. It replays the saved `/api/status` answer from `UI_REF`.
  * Each run starts the worktree's own `src/server.js` on a free port, so it serves that worktree's
    `web/` and `data/`. A small front server on another free port forwards to it.
  * The front server serves `GET`/`HEAD /work/**` itself (read-only, with Range) from `work/`'s real
    directory. The repo's server refuses a `work/` symlink that leads to the main checkout, so
    without this the worktree would have no video.
  * `record` refuses when the baseline resolves outside its own repo. This includes the default
    in a worktree whose `work/` is a symlink.

* **Coverage**, for `synthetic` and `court7_2026-12-16` at 1280×800 and 1920×1080 (full-page
  screenshots): the Viewer at a fixed time in rally 3 with every overlay layer on, plus the overlay
  canvas and the minimap on their own. Next rally (N). Every registry tab, opened by clicking it. The
  second player's Player card. The Review queue's first item. The Rally replay canvas at the same
  time. Back to the Viewer. At 1280 the window then narrows to 1024 px, so tabs overflow: the
  More menu opens and its last tab is selected, so the More button shows that tab's title.
* **Compared exactly**: each screenshot's DOM text (`<case>.txt`: URL, the tab row and what
  overflowed into More, header, visible panes, open menus). Per session `log.json`: console
  errors and warnings, uncaught exceptions, failed requests (aborted `<video>` range requests are
  ignored), HTTP ≥ 400, and toast texts. **Pixel-wise**: PNGs. A pixel differs when a channel
  differs by more than `--tolerance` (default 0). An image fails above `--max-diff-pixels`
  (default 0). Diff images (red on a dimmed baseline) go to `work/golden/ui/diff/`.
* **Determinism hooks**, injected from Playwright. No app code changes:
  * a fresh context per match and size, so localStorage starts empty
  * a fixed `Date`, a seeded `Math.random`, and a no-op `HTMLMediaElement.play`, so nothing plays
  * seeks through `padel.player.seek` to the middle of a 25 fps frame; the run waits until that picture is presented
  * every `<video>` painted black with `filter: brightness(0)`; it is still decoded, so
    `requestVideoFrameCallback` keeps the overlay on the frame time
  * animations, transitions and the caret off, and toasts hidden from the pixels
  * dotted underlines drawn solid; sticky elements made `relative` during each screenshot (the
    page is not scrolled, so they stay in place). In both cases Chromium sometimes moves a dot or
    a fractional border edge by a pixel between runs.
  * Chromium flags `--disable-gpu --disable-partial-raster --num-raster-threads=1`
  * the mouse parked in a corner
  * a wait for fonts, the views' "Computing…" spinner, network idle and stable DOM text
  * each screenshot repeated until two in a row are identical
* **Fixtures and safety**: `/api/status` reads the pipeline's files on disk. `record` keeps its
  answer as `baseline/<match>/<size>/api-status.json`, and `check` replays it. Writes to `data/`
  are blocked and logged.
* **Flakiness**: if a check finds differences, it re-runs the sessions that differ once. A
  difference that the re-run does not repeat is printed under "flakiness seen", and the check
  passes. `--no-retry` turns this off. Checks with different `UI_OUT`s can run at the same time; two runs must not share a `UI_OUT`. Do not run them while another process edits `web/`: a check catches that
  edit.
* `--only <substring>` limits the run to matching sessions and cases, for example
  `--only court7_2026-12-16/1280x800/view-stats`.
* Re-record after a deliberate UI change, or when `data/` changes. Runtime is about 1.5–2 minutes.
