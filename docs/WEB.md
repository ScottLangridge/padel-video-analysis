# Web app

A static, build-free app in `web/` (vanilla ES modules), served by `src/server.js`. It reads
one match (`data/<id>/match.json` + sidecars, see `docs/SCHEMA.md`) and plays the proxy video
with overlays, a court minimap, a rally ribbon and analysis views.

```
node src/server.js            # http://localhost:3000   (PORT, HOST env vars optional)
HOST=0.0.0.0 node src/server.js   # opt in to the LAN: anyone on the network can read data/ and work/
```

The server binds to `127.0.0.1` by default.

URL parameters: `?match=<id>` (default: first entry of `/api/matches`, real matches before
synthetic), `?view=<id>` (open a tab), `?video=<url>` (play a different file; a dev aid).

## Server (`src/server.js`, no dependencies)

| Route | What |
|---|---|
| `GET /` | `web/` |
| `GET /data/**` | `data/` (match.json, tracks.json, overrides.json) |
| `GET /work/**` | `work/` (proxy videos), read-only |
| `GET /api/matches` | `[{id, title, recorded_at, rallies, synthetic}]` for each `data/<id>/match.json` |
| `PUT /data/<id>/overrides.json` | replace user corrections; optional `If-Match: <ETag>` (412 if the file changed) |
| `PATCH /data/<id>/overrides.json` | merge a patch into them on the server (RFC 7386, nulls kept as delete instructions) |

All static routes support `HEAD`, `Range` (206/416; a multi-range request gets the whole file
with 200) and `If-Modified-Since` (304), which `<video>` needs to seek. `overrides.json` also gets
a content `ETag`. Paths are resolved inside their mount and symlinks escaping the repo are refused.
`/api/matches` lists only folders that contain a readable `match.json`: real matches first
(newest first), synthetic last.

Security: a request whose `Host` header is not `localhost`, `127.0.0.1` or `[::1]` (any port)
gets 403 unless `HOST` opts in to the LAN. This blocks DNS-rebinding pages. Writes (PUT/PATCH)
also need a loopback client address, a loopback `Host`, an `Origin` (if sent) equal to that host,
`Content-Type: application/json`, and a JSON object of at most 4 MB. Writes to one match are
serialised under an in-process lock and use a unique temp file, so PATCHes never lose updates.
Tests: `node tests/server/run.mjs` (server), `node tests/viewer/run.mjs` (playlist logic).

## Architecture

```
app.js ── loadMatch(id) (model.js) ── createStore() (ui/store.js)
   │
   ├─ Player (viewer/player.js) ── MediaClock (viewer/clock.js) ── <video> | simulated clock
   │     one requestAnimationFrame loop: read t once → enforce playlist → emit "frame"(t)
   │
   ├─ Viewer (viewer/viewer.js): builds the Viewer tab and subscribes to "frame"
   │     Overlay (canvas) · Minimap (SVG) · Timeline (rally ribbon) · Controls · side panels
   │
   └─ views from views/registry.js, mounted into their own tab panes with ctx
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
  `filters` and `view` do not. The app also emits the signal `"players"` after a rename.
* **Overlay coordinates.** Layers draw in source-video pixels (`match.video.source`, 1920×1080).
  The overlay computes the letterboxed rect of the `object-fit: contain` video inside the stage and
  sets one canvas transform, so a layer never scales anything itself. `f.px(court)` and
  `f.px3([x, y, z])` use the model's lens-aware projection, so court lines are drawn as densified
  polylines (they curve like the picture). Events with only `court` (no `px`) are projected.
* **Corrections.** Renaming a player writes the localStorage override layer (`model.js`
  `saveLocalOverride`), then PATCHes that whole layer into `overrides.json` on the server. On
  success the local layer is cleared (otherwise it would mask later hand edits forever); on
  failure it stays as the fallback and a toast says why. "Reset local edits" in the Players panel
  drops it. Load problems the model survives (`match.warnings`: bad override layers, keys that
  match nothing) show as a toast, with the full list in the console.
* **Rally results.** `winner_team: null` is a let only when `end_reason` is `"let"`; otherwise
  the ribbon, tooltip and rally card show it as "Result unknown". "Min shots" counts shots the
  way the Rallies view does (`rally.rally_length`: no faulted or let serves).

## Module map

| File | Role |
|---|---|
| `web/index.html` | the only page; loads `css/app.css` and `js/app.js` |
| `web/css/app.css` | all shell + viewer styles; design tokens at the top (`--team-a`, `--ball`, ...) |
| `web/js/app.js` | boot: match list, load, header (match picker, tabs, scoreboard), view registry, ctx |
| `web/js/model.js`, `config.js` | data model loader and central config (owned by the data model, see SCHEMA.md) |
| `web/js/viewer/clock.js` | `MediaClock`: video or simulated time; play/pause/seek/rate/step |
| `web/js/viewer/player.js` | `Player`: rAF loop, playlist enforcement, rally navigation, `facade()` for views |
| `web/js/viewer/playlist.js` | pure: `rallyPasses`, `clipsForRallies`, `clipsForSegments`, `clipIndexAt`, ... |
| `web/js/viewer/overlay.js` | overlay canvas and the `LAYERS` registry |
| `web/js/viewer/minimap.js` | top-down court SVG (geometry from `COURT`/`ZONES`) |
| `web/js/viewer/timeline.js` | rally ribbon: layout, playhead, game ticks, hover tooltip, click/drag seek |
| `web/js/viewer/controls.js` | transport bar, icons, speeds |
| `web/js/viewer/keyboard.js` | global shortcuts |
| `web/js/viewer/viewer.js` | Viewer tab: assembles the parts above plus the side panels |
| `web/js/ui/*.js` | `dom` (h/svg/format helpers), `emitter`, `store`, `filters`, `scoreboard`, `players` (rename), `tooltip`, `toast`, `help` |
| `web/js/views/*`, `web/js/analyses/*` | analysis views and pure stat functions (separate doc/owner) |

## Adding a view

Create a module in `web/js/views/` and list it in `web/js/views/registry.js`:

```js
export const views = [{ id: "serves", title: "Serves", mount(el, ctx) { ... }, unmount() { ... } }];
```

The shell adds a tab per entry, creates a pane for it, and calls `mount(el, ctx)` when the tab
opens and `unmount()` when it closes (the pane is emptied afterwards). The registry import is
dynamic and wrapped in a catch, so the app works without it. `ctx`:

| Key | What |
|---|---|
| `match` | the loaded, hydrated model (`model.js`); player renames mutate `match.players[i].name` |
| `config` | `web/js/config.js` as a namespace |
| `state` | the store: `get/set/patch/on`; `state.on("players", fn)` to react to renames |
| `player.seek(t)`, `play()`, `pause()`, `toggle()`, `currentTime()`, `paused` | transport |
| `player.on(evt, cb)` | `frame`(t), `rally`(rally or null), `playlist`, `play`, `pause`, `seek`, `rate`, `source`; returns an unsubscribe function (call it in `unmount`) |
| `player.playlist(items, {label, autoplay = true, showViewer = true})` | play clips: rally ids (`["R003", "R017"]`, padded like condensed mode) or segments (`[{t0, t1, rally_id?}]`, played as given). Switches to the Viewer tab. |
| `player.clearPlaylist()`, `seekRally(id)`, `nextRally()`, `prevRally()`, `rallyNow()` | |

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
| ↑ / ↓ | faster / slower (0.5×, 0.75×, 1×, 1.25×, 1.5×, 2×) |
| N / P | next / previous rally (in the current playlist) |
| C | condensed / full video |
| 1–6 | toggle overlay layers (court lines, player boxes, player labels, ball trail, bounces, hits) |
| M | mute |
| F | fullscreen (video + transport) |
| Esc | close the help sheet; clear a view's clip playlist |
| ? | show the shortcut sheet |

Shortcuts are ignored while typing in a text field. Transport keys only act on the Viewer tab.

## QA notes

* Headless Chromium (Playwright) has no H.264, so it always shows the simulated-clock path. Use
  a WebM for headless checks: `?video=/work/<file>.webm` (e.g. a still frame looped with
  `ffmpeg -loop 1 -framerate 0.1 -i frame.jpg -t 5400 -c:v libvpx -r 0.1 out.webm`).
* `window.padel` exposes `{match, player, state, ctx, viewer}` in the console.
