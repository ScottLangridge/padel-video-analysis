# Environment

Machine: `homeserver` (Ubuntu 24.04, 4 cores, 15 GB RAM, no GPU): the app and the pipeline run in Docker
("Docker" below); Node 24 (via mise), ffmpeg, `uv` at `~/.local/bin/uv` and the `.venv` on the host for development.
Secondary dev machine: a WSL2 laptop (8 cores, 11 GB RAM, no GPU); the CPU measurements further down are from it.

## Setup

| Need | For | How |
|---|---|---|
| Node >= 22 (tested with 24.14) | the app server and the node tests | The tests import `web/js/*.js` ES modules without a package.json, which relies on Node's module syntax detection (on by default from Node 22). No `npm install`: the app has no dependencies. |
| Python 3.12 + `.venv` | the CV stages and the Python tests | see "Python CV env" below. `run.py`, `model.py` and `fuse.py` need only the standard library (`python3`). |
| ffmpeg / ffprobe | proxies, clips, frame reads | system package |
| Playwright + its Chromium in `~/browser-tools` | browser QA (`scripts/browser.cjs`) and UI snapshots (`scripts/ui-snapshots.mjs`) only | both load Playwright from the project or from `~/browser-tools` (tested with 1.66.0) |

Run the app with `node src/server.js` (http://localhost:3000; README "Quick start" has the
options) and every test with `scripts/test.sh` (`-v` for output). The regression gates are listed
in AGENTS.md "Regression gates".

Git hooks (once per clone; worktrees share it): `git config core.hooksPath scripts/git-hooks`. They refuse
direct commits on main and run `scripts/gate.sh` on a push to main (AGENTS.md "Branches and review"); they run
on the host, not in Docker. When `node` is not on PATH (a non-interactive shell on homeserver: mise activates it
only in interactive shells), pre-push appends `~/.local/share/mise/shims` to PATH. Merge checks need git >= 2.38.

## Docker (homeserver, since 2026-12-19)

On `homeserver` the app runs in Docker; the host `.venv` (below) still works for development. The pipeline,
`scripts/test.sh` and `scripts/golden.sh` work in both; `scripts/gate.sh`, `scripts/ui-snapshots.mjs`,
`scripts/ball-bench.mjs` are host-only (Playwright). `Dockerfile` + `compose.yaml` live in the repo; `~/docker/padel-video/compose.yaml`
only `include`s it, so `~/scripts/docker` (update-all, up-all) finds the stack (project `padel-video`).

```bash
docker compose build                                    # image padel-video:latest (after a requirements change)
docker compose up -d web                                # the app on :3000, restart: unless-stopped
docker compose run --rm pipeline scripts/test.sh        # tests / pipeline, at low CPU priority
docker compose run --rm pipeline python pipeline/run.py status --match <id>
docker compose run --rm pipeline bash                   # a shell
docker compose --profile worker up -d worker            # the unattended pipeline worker (docs/WORKER.md)
```

- Image: ubuntu:24.04 (the host's ffmpeg 6.1.1 and Python 3.12.3), Node 24.14.1, the requirements in
  `/opt/venv` (first on PATH), `codex-cli 0.178.0` (the version `meta/ASTRA.md` was written for), `claude` 2.1.353,
  host locale and time zone (en_GB.UTF-8, Europe/London). No code is copied in.
- The repo is bind-mounted at its **host path** (`PADEL_REPO`, default `~/repositories/padel-video-analysis`),
  so Astra cache keys, match_config paths and golden inputs are unchanged; `data/`, `work/`, `assets/` are the
  live host folders. compose sets `PYTHON=/opt/venv/bin/python`, which every Python lookup honours first
  (`scripts/lib/python.sh` for test/gate/golden.sh, `orchestrator/common.py` `PY`, `golden.py`, `npm run lint`, the server's
  `/api/status`), so the host `.venv` in the mounted repo is not used. Runs as uid 1000 with the host's `HOME`.
  Only the `pipeline` service mounts `~/.codex` (login, sessions), `~/.config/Ultralytics` (read-write) and
  `~/.claude` (read-only, below); `web` needs none. Create them on the host before the first run: Docker would
  create a missing one root-owned.
- Never run compose with sudo: the mount paths and `HOME` come from `${HOME}` (root's would be used).
- `network_mode: host` and `HOST=0.0.0.0`: the server listens on every interface, as the old systemd unit did.
  LAN and tailnet clients can read (`data/`, `work/`) and write (corrections, the Add match wizard's uploads
  and worker requests) under `src/lib/policy.js` (docs/WEB.md "Who may write"). With published ports every
  client would arrive from the bridge IP.
- `worker` (profile `worker`, `restart: unless-stopped`): `python pipeline/worker.py serve`, the unattended
  pipeline worker (docs/WORKER.md). Same image, mounts and `cpu_shares` as `pipeline`, plus `~/.config/ntfy`
  read-only (the Pushover user key for its phone pushes). `docker compose up -d` without the profile
  (update-all) leaves it alone; `docker compose stop worker` queues the running job again (it resumes on start).
- `pipeline` has `cpu_shares: 64` (cgroup cpu.weight 12 vs 100 for the other containers): idle-time speed
  is the host's, under load Jellyfin & co. win. Threads are unchanged (4 CPUs, torch/OpenVINO as on the host).
- Playwright/Chromium are **host-only** (`~/browser-tools`): UI snapshot baselines are screenshots from the
  host's Chromium and fonts, so `scripts/ui-snapshots.mjs`, `scripts/ball-bench.mjs` and `scripts/gate.sh`
  run on the host. The baselines were recorded on homeserver (2026-12-19); on another machine the ui gate fails
  on font pixels only.
- Astra runs in the `pipeline` container (`docker compose run --rm pipeline python pipeline/astra.py ...`; codex is
  not on the host PATH). Its login is the host's `~/.codex/auth.json` (mounted). The one on homeserver dates from
  2026-05-28 and its refresh token is dead: the 2026-12-19 smoke test failed before any model request, 0 tokens
  ("Your access token could not be refreshed"; `codex plugin list` / `codex doctor` show the same 401 for free).
  Fix: `docker compose run --rm pipeline codex login --device-auth` (Scott, interactive), then the free check
  `codex plugin list` must not warn 401, then one smoke call (TASKS "Infrastructure").
- codex's bubblewrap sandbox (`--sandbox read-only`) cannot create its namespaces on this host (Ubuntu's
  AppArmor userns restriction: `codex sandbox -- true` fails with "loopback: Failed RTM_NEWADDR") nor in the
  container ("No permissions to create a new namespace"). It wraps only shell commands, which the Astra script
  never runs (code-mode JS + MCP calls); the smoke test's codex start-up showed no sandbox error. Not yet
  confirmed on a call that reaches the model.
- The `claude` CLI (Claude Code `2.1.353`, npm `@anthropic-ai/claude-code`, pinned in the Dockerfile,
  `DISABLE_AUTOUPDATER=1`) is in the image for the AI calibration first pass (`pipeline/calib_ai.py`, which calls
  it only through `pipeline/claude_cli.py`; one subscription call per new camera position). Login: the `pipeline`
  service mounts the host's `~/.claude` **read-only** at `/seed/claude` (the folder, not the file: the CLI renames
  `.credentials.json` when it refreshes the token, so a single-file mount goes stale) and sets
  `PADEL_CLAUDE_SEED=/seed/claude/.credentials.json`, `CLAUDE_CONFIG_DIR=/tmp/padel-claude`; `claude_cli.py`
  copies only the credential into that private dir before a call, and only when the host's copy is newer (its
  `claudeAiOauth.expiresAt`) than the private one, so a token the container CLI refreshed is not overwritten by
  the host's older copy; the container never writes the host's `~/.claude` and its CLI sees none of its
  settings (the scottcast stack on homeserver does the same). Caveat: if refresh tokens are single-use, a
  refresh inside the container may invalidate the host's refresh token (host CLI: `claude /login`); not seen
  yet. Exposure: the mount is the whole `~/.claude` (transcripts, memory, settings), readable by the
  container's processes, because the credential file sits directly in it and is replaced by rename on refresh
  (a single-file mount goes stale); narrowing it would need a host-side copy of the credential into its own
  folder (another moving part), so it is left as is. The call runs with
  `--safe-mode --tools "" --no-session-persistence` (images in, JSON-schema answer out, no tools). On the host the
  CLI is `~/.local/bin/claude` (native installer; `CLAUDE_BIN` overrides) with the normal `~/.claude` login.
  Not exercised in the container against the real stack yet (checked on 2026-12-22 with a throwaway image:
  the pinned npm install runs and a seeded credential answers).
- A throwaway Astra test needs no code change: `--match astra-smoke --source work/proxy/match_360p10.mp4` caches
  under `work/astra-smoke/astra/` (any match id; with `--source`, no match_config is read), away from court7's cache.
- Rollback to the systemd user service (unit `~/.config/systemd/user/padel-video.service` kept, disabled):
  1. `docker compose -f ~/docker/padel-video/compose.yaml down`
  2. `mv ~/docker/padel-video ~/docker-disabled/` (else `~/scripts/docker/compose-all/up-all.sh` starts it again on :3000)
  3. `systemctl --user enable --now padel-video.service`

## Python CV env

```bash
# create (once)
~/.local/bin/uv venv --python 3.12 .venv
VIRTUAL_ENV=.venv ~/.local/bin/uv pip install -r requirements.txt
VIRTUAL_ENV=.venv ~/.local/bin/uv pip install -r requirements-dev.txt   # dev tools: the ruff linter
# use
source .venv/bin/activate        # or call .venv/bin/python directly
```

`requirements.txt` pins every package (CPU wheels of torch and torchvision from
https://download.pytorch.org/whl/cpu, OpenCV, ultralytics, OpenVINO, ...). `torch.cuda.is_available()`
is False, as expected. `requirements-dev.txt` pins the development tools: ruff, the Python linter
(`.venv/bin/ruff check .` or `npm run lint`; config in `ruff.toml`, lint only, no `ruff format`; `scripts/test.sh` runs it).
YOLO weights (`yolo11n.pt`, `yolov8n.pt`) download automatically to whatever folder you run in. Keep them in
`work/models/` (`*.pt` is gitignored).

## Proxies (`work/proxy/`, gitignored, made from the untouched source in `assets/`)

| file | spec | size | use |
|---|---|---|---|
| `match_360p10.mp4` | 640x360, 10 fps, H.264 crf 28 veryfast, AAC mono 64k, faststart, 5354.0 s | ~102 MB (152 kb/s) | local CV workhorse, Astra overviews |
| `match_720p25.mp4` | 1280x720, 25 fps, H.264 crf 26 veryfast, GOP 50, AAC 96k, faststart | ~794 MB (1.19 Mb/s), 5354.0 s | web viewer, finer ball CV |
| `audio_16k.wav` | 16 kHz mono PCM s16, 5354 s | 171 MB | audio analysis |

Proxy times line up 1:1 with source times (t=0 is the first source frame).
Stills: `work/frames/f_SSSSS.jpg`, one every 300 s, 1280x720.

Encode cost: decoding the 1080p50 source is the bottleneck. The 360p encode took about 50 min and the 720p about 1 h 50 min, because they ran
alongside each other and other agents. Run long encodes in the background. To check progress, read
`pos` in `/proc/<ffmpeg pid>/fdinfo/<fd of the source>` and compare it with the file size.

## YOLO person detection, CPU speed (measured)

Frame `work/frames/f_01800.jpg` (1280x720), class 0 only. Measured while a 720p ffmpeg encode and other agents
were running (load average ~10), so treat these as conservative numbers.

| model | threads | imgsz 640 | imgsz 960 | imgsz 1280 |
|---|---|---|---|---|
| yolo11n | 4 | 173 ms (5.8 fps), 2 persons | 286 ms (3.5 fps), 4 persons | 408 ms (2.4 fps), 4 persons |
| yolov8n | 4 | 158 ms (6.3 fps), 3 persons | 308 ms (3.2 fps), 3 persons | 506 ms (2.0 fps), 4 persons |
| yolo11n | 8 (torch default) | 2826 ms (0.4 fps) | 5487 ms | 6523 ms |

Takeaways:
- **Call `torch.set_num_threads(4)`** (or fewer when running jobs in parallel). With the default of 8 threads on
  a busy machine, oversubscription made inference about 15x slower.
- **At imgsz 640 the far-court players are missed**: they are only ~25-40 px tall in a 1280-wide frame.
  imgsz 960 finds all 4 with yolo11n. Options: imgsz 960 on the full frame, or crop the court region (roughly
  x 230-1050, y 150-720 in 1280x720) and run at 640.
- Budget: 1 detection/s over 89 min = 5354 frames, which is about 25 min at imgsz 960 with 4 threads.
  5 fps sampling is about 2 h.

## Camera view

- Fixed, elevated camera behind and above the **near** back glass, looking down the length of court 7.
  The wide-angle lens bends straight lines towards the frame edges.
- The near court fills the lower two thirds of the frame. The near service line runs across at y≈495 (of 720).
  The near baseline and back glass are **below the bottom edge**: players at the near back wall go partly out
  of frame, so the full court is **not** visible.
- Net at y≈230-265 (of 720), centred in x≈420-845. The far court is strongly compressed: the far baseline is at
  y≈175, x≈500-770, and the far back glass and fence are visible behind it.
- Glass side walls with black mesh fencing and posts. The neighbouring courts on both sides are visible through
  the glass, with their players. **Expect person detections from other courts**: filter by a court polygon
  in image or court coordinates.
- Lighting: indoor LED, even and bright. Some haze and glare at the top left. Blue court surface, white lines,
  clear shadows under the players.
- Players (they swap ends during the session): one in an **orange/coral** shirt with black shorts, one in a
  **dark grey/charcoal** t-shirt with black shorts, one in a **white/light** shirt, one in **black/navy** with
  dark shorts.
- Burned-in overlays, all static: "playsight" logo top right; "Nuffield Health / Leeds Hospital" bottom left;
  "optimum padel" bottom right. There is no clock or scoreboard overlay. The bottom-corner logos sit over the
  near-court corners.

## Activity signal (`pipeline/activity.py` → `work/activity.csv`)

Run: `.venv/bin/python pipeline/activity.py [--match M]`. It takes about 5 min: audio ~1.5 min, motion ~3.5 min.
Add `--summary` to re-summarise the existing CSV only.
Columns per second: `rms_db`, `onsets` (peaks in high-pass spectral flux, which are ball-hit candidates),
`onset_peak`, `motion` / `motion_near` / `motion_far` (share of court-polygon pixels that changed by more than
18 grey levels, from the 360p proxy). It also writes `work/rallies_candidates.csv`, where a burst is a run of
seconds with onsets and above-median motion, gaps of 3 s or less bridged, at least 4 s long and at least 3 onsets.

Findings:
- Play runs for **the whole 89 min**. No block is quiet, and every 5-minute block has 7-14 candidate bursts.
  Neither signal separates warmup from match. The stills at 2 and 5 min already show both pairs hitting.
  Reviewing video around 0-10 min (for example with Astra) is needed to place the warmup/match boundary.
- **Motion lulls** (15 s mean below 0.007): **30:20-30:54**, **37:38-38:12** and **64:09-65:15**. At 64:30
  all four players stand together at the net, which looks like a set break or changeover. The near pair at
  30:00 (orange + charcoal) differs from the near pair at 37:30 (white + navy), so the teams changed ends
  between those times.
- 218 candidate bursts, 2366 s in total. Median 9 s with 14 onsets; the longest is 49 s. Treat these as rough
  only: the onset counts include hits from other courts.
- Motion is busiest at 0-25 min and 75-85 min (30 s mean ≈0.02) and quietest at 35-60 min (≈0.012-0.015).

## Gotchas

- **The source audio is 8 kHz mono AAC at 36 kb/s.** `audio_16k.wav` is upsampled, so there is no content
  above 4 kHz. Ball "pops" are band-limited, so the onset band is in effect 1.5-4 kHz.
- **The audio picks up the whole hall.** About 1.4 onsets/s happen everywhere, and the audio has essentially
  no correlation with on-court motion (r≈0.04). Audio cannot detect hits on this court by itself. Gate it with
  vision, for example ball or player motion near the hit time.
- `motion_far` has spikes up to 0.45, possibly from glare or lighting flicker, or from fence motion that falls
  inside the far polygon. `motion_near` (r=0.99 with total) is the more trustworthy signal.
- The court region of `activity.py` is projected from the calibration (court floor + margin, net line), or
  taken from match_config `activity.court_poly` / `activity.net_y` (640x360 proxy pixels) when set.
- Faststart MP4s keep their moov atom only at the end of encoding: `ffprobe` fails on a partial file.
- In ffmpeg, `-ss` before `-i` with `drawtext %{pts}` labels the frames with their true times, but the first
  frame can start up to 0.5 s after the requested time. Trust the burned-in label, not the requested `-ss`.
- Thread oversubscription (see YOLO above) also applies to OpenCV and numpy when several jobs run at once.

## Player tracking (pipeline/players.py + pipeline/player_tracking/, 2026-12-17)

- `openvino==2026.5.1` is installed in .venv (uv) and listed in requirements.txt. The OpenVINO export of
  yolo11n (`work/models/yolo11n_openvino_model`, `dynamic=True`, created on first use) is ~10x faster than
  torch on this CPU: ~0.09 s for the far tile (800 px) and ~0.14 s for the near tile (768 px) per frame.
- Ultralytics keeps the imgsz of a predictor's first call, so use one YOLO object per tile size.
- OpenVINO sizes its thread pool to the CPU affinity mask: pin each worker with `os.sched_setaffinity`.
- Full-match detection at 5 Hz: 97 min wall with 2 workers x 2 threads while other jobs held the load at
  15 to 20 (4.6 frames/s). ffmpeg decoding of the 1080p source costs ~0.1 CPU-s per frame.
- Detection cache contract (the ball stage reads it through `pipeline/ball_cache.py`): `work/<match>/players/det/c*.npz`, key `det`,
  columns t, x0, y0, x1, y1 (source px), conf, court x, court y, truncated.
- **Source timeline offset:** the source video stream has `start_time = 1.342 s` (audio at 0). ffmpeg
  `-ss` and the proxies agree with each other (checked by pixel diff at 5, 1500, 4000 s: offset 0.0 s),
  and every time in this project is on that ffmpeg timeline. A reader that uses container PTS directly
  (OpenCV `CAP_PROP_POS_MSEC`, a browser `<video>` on the SOURCE file) is 1.34 s off; the proxies are fine.
