# The pipeline worker

`pipeline/worker.py` (code: `pipeline/jobs/`) drives matches through the pipeline unattended: upload,
`new`, calibration (same-camera reuse, else an AI first pass that Scott confirms), the free local stages, then, once Scott has confirmed the players and match facts
and approved the Astra spend, Astra + ball + shots + fuse. It runs **one phase of one match at a time**
(the 4-core home server is shared with Jellyfin), survives restarts of the web app and of the server
(a stopped phase resumes from the stages' own checkpoints), and pushes a phone notification when a
match needs Scott, waits for Astra credits, is done or failed.

It never runs stage code itself: every phase is a `run.py` subprocess (the AI calibration pass: `calib_ai.py`), so the stage table, caching,
fingerprints and the per-match lock (docs/PIPELINE.md) apply unchanged.

## Ops (homeserver)

```bash
docker compose --profile worker up -d worker            # start (restart: unless-stopped: survives reboots)
docker compose logs -f worker                           # its log (one line per state change / request)
docker compose stop worker                              # stop: the running run.py is stopped, the job queued again
docker compose run --rm pipeline python pipeline/worker.py status            # every job (or --match ID, --json)
docker compose run --rm pipeline python pipeline/worker.py submit run --match ID
docker compose run --rm pipeline python pipeline/worker.py submit approve --match ID     # the estimate it showed
docker compose run --rm pipeline python pipeline/worker.py submit confirm --match ID --item players --item facts
```

- Service `worker` in `compose.yaml`: the pipeline image, `cpu_shares: 64` like `pipeline`, the same mounts
  (repo at its host path, `~/.codex`, `~/.config/Ultralytics`) plus `~/.config/ntfy` read-only. Profile
  `worker`: a plain `docker compose up -d` (`~/scripts/docker/update-all.sh`) neither starts nor stops it.
- A phase's output goes to `work/<m>/logs/<time>-<phase>.log` (the job record names the current one).
- Without Docker: `python3 pipeline/worker.py serve` from the repo root (`--once`: stop when idle).
- Tests: `tests/pipeline/test_worker.py` (fake run.py, temp queue via `PADEL_QUEUE_DIR`, `PADEL_NOTIFY=0`).
  The live worker ignores `zz-test-*` matches.

## Requests

A request is a JSON file in `work/_queue/requests/`, named `<UTC time>-<random>-<kind>.json` so that name
order is submission order. Write it atomically: to a dot-named temp file in the same folder, then rename
(files starting with `.` are ignored). `jobs/requests.py submit()` does this for Python clients; the web app
writes the same files. The worker takes them in order between polls (every 2 s while a phase runs, every
5 s when idle), appends `{"request", "req", "ok", "error", "at"}` to `work/_queue/requests.jsonl` and deletes
the file. Every request may carry `"by"` (who asked; shown in the log).

| kind | fields | effect |
|---|---|---|
| `new` | `video` (path, absolute or repo-relative; must exist), optional `match_id`, `title`, `astra` (default true) | a job for the match `run.py new` would create (`match_id`, else an existing match with that source video, else from the file name: `court3_2026-12-19_1100`), starting with `run.py new --resume` (skipped when the match_config exists). An id never changes owner: when it belongs to another video (its match_config's source, or its job's video), an id from the file name gets the first free suffix (`court3_2026-12-19_1100_2`), a `match_id` that was asked for is refused. Refused while the id has a job that is not `done`, `failed` or `cancelled` (send `run` / `retry`) |
| `run` | `match`, optional `astra` | run / continue: queued at its current phase (from the start of the local phase when done or cancelled). A match with a match_config but no job gets one. On a job waiting on a poor calibration (`calibration` with `quality`): go on with it as it is (the next local phase runs without the quality gate) |
| `approve` | `match`, optional `calls`, `input_tokens` | only while the job is `needs_you` with an `astra_approval` need (else refused): store the approval (default and upper bound: that need's estimate; larger values are capped) and drop the need; queued once no need is left |
| `confirm` | `match`, `items` (list of `players`, `facts`) | record that Scott confirmed them (the web app writes the facts themselves, e.g. match_config, before sending this; recorded at any time). A `needs_you` job loses those needs and is queued once none is left; a job waiting on something else stays waiting |
| `retry` | `match`, optional `stage` (a local stage) | queued again at the failed phase; with `stage`, `run.py --match M --stage S` runs first (forced rerun). Astra stages resume by themselves: retry without `stage` |
| `cancel` | `match` | stops the match's running `run.py` (its process group) and marks the job `cancelled`; `run` restarts it |

An invalid request (unknown kind, missing field, a field of the wrong type or a match id that does not match
`MATCH_ID`: `jobs/requests.validate`, the same checks as the web's `src/lib/queue.js`; a running match for
`run`/`retry`/`new`) is logged with its error and dropped. A request whose handler raises is finished with the
error too; it never stops the worker or fails a running job.

## States

`work/<m>/job.json` `state`:

| state | meaning | leaves by |
|---|---|---|
| `queued` | runnable; the oldest queued job runs next (skipped while another `run.py` holds the match's lock) | the worker |
| `running` | a phase's `run.py` is running (`live` has the stage, % and ETA) | the phase ending |
| `needs_you` | `needs`: one or more of `calibration` (with `proposal`, or `error`; with `quality` and `at` when the fit failed the quality gate), `players`, `facts`, `astra_approval` (with `estimate`), `astra_login` | `confirm` / `approve` (each clears its own needs) / `run`; `calibration` when the points are confirmed, or for `quality` changed again (below); `astra_login` also when the free login check passes again (re-checked every 15 min) |
| `waiting_credits` | an Astra runner stopped on credits / rate limit (exit 3); `wait_until` = then + 5 h | the time passing, or `run` |
| `done` | every stage ran (or the free ones, with `astra: false`); the stored Astra approval is dropped | `run` |
| `failed` | `error`: `stage`, `rc`, `message` (log tail), `log` | `retry` / `run` |
| `cancelled` | stopped by `cancel`; the stored Astra approval is dropped | `run` |

Phases (`phase`): `new` (`run.py new --resume`: probe, match_config, prompts, proxies, stills, calibration reuse;
after a restart it finishes an interrupted `new` of the same video, keeping its match_config, and refuses a
match_config of another video) ->
`calib` (only when no calibration could be reused: `calib_ai.py propose`, below) ->
`local` (`run.py all --no-astra`; exit 2 from `calibrate` = no confirmed calibration: `calib` when there are no
points at all, else needs you `calibration`; exit 6 from `calibrate` = the fit failed the quality gate, needs you
`calibration` with `quality`) -> `gate` (no
subprocess: with `astra` true, `players` and `facts` must be confirmed, and when Astra calls are due the
stored approval must cover the estimate; else needs you) -> `astra` (`run.py all --use-approval`: the Astra
stages and the ones that need them; exit 3 = waiting for credits, exit 5 = the approval does not cover a
stage's exact call count, needs you `astra_approval` with the new estimate; an Astra stage failing while a
fresh login check fails = needs you `astra_login`) -> `end`. The decisions are `pipeline/jobs/outcome.py` (pure, tested).

### Calibration

One mechanism, the points file's status (`pipeline/calib_status.py`, read by the worker, the calibrate stage and
the web): `data/<m>/calibration_points.json` `"status"` is `proposed` (the AI's) or `confirmed` (a person pressed
Confirm points in `/calibrate.html`; a file without status was clicked or written by a person). There is no
`confirm` request for it.

1. `new` tries same-camera reuse (docs/CALIBRATION.md "New match"). Reused guides: on to `local`, no human step.
2. Otherwise phase `calib`: `python pipeline/calib_ai.py propose --match M` (one subscription Claude call,
   ~1 min; `claude` on the host, the seeded credential in Docker). It writes a proposal and exits 0: needs
   you `calibration` with `proposal` = `{ok, why, rms_px, points}` (its score; `ok` false means "check it
   closely", the person confirms either way). It fails (no login, timeout, no background, exit 2): needs you
   `calibration` with `error` (the log's last line); the person places the points on the same page.
3. The worker re-reads the status every poll; once the points are confirmed (or guides appear) the job is
   queued at `local`, whose `calibrate` stage builds the guides from the points (`calib_setup.py guides`
   refuses an unconfirmed proposal; the stage then exits 2 and the job waits again) and runs `calibrate.py`.
   A `run` request on a job without any points runs the AI pass again.
4. Quality gate (unattended only): the worker starts every `run.py` with `PADEL_CALIB_GATE=1`, and the calibrate
   stage then checks the fit calibrate.py wrote (`calib_status.quality_problems`: landmark RMS <= 2.5 px, every
   line's inlier fraction >= 0.3, drift median <= 2 px at every check time; the AI score's limits,
   docs/CALIBRATION.md). A poor fit (a same-camera reuse or confirmed points alike) exits 6 before players, ball
   or Astra use it: needs you `calibration` with `quality: true`, `error` (what is wrong) and `at`. It leaves when
   the points file changes after `at` (refined or confirmed again in `/calibrate.html`: the stage reruns and
   checks again), or on `run`: go on as it is (that one local phase runs with `PADEL_CALIB_GATE=0`). A person's
   `run.py` prints the same problems and goes on.

"Waiting for you" and "waiting for credits" are normal states, not failures. A phase that cannot start
because a person's `run.py` holds the match's lock stays queued.

## Status

The web app reads, per match, `work/<m>/job.json` (written only by the worker, atomically):

```json
{"match": "court3_2026-12-19_1100", "state": "running", "phase": "local", "astra": true,
 "needs": [], "wait_until": null, "error": null, "confirmed": {"players": "2026-12-22T10:00:00"},
 "live": {"stage": "players", "stage_started_at": "...", "percent": 41.7, "done": 25, "total": 60,
          "unit": "chunks", "eta_s": 2900, "updated_at": "..."},
 "log": "work/court3_2026-12-19_1100/logs/20261222-100000-local.log", "video_s": 3579.0,
 "queued_at": "...", "created_at": "...", "updated_at": "...", "history": [{"at", "state", "phase", "note"}],
 "notified": {"state": "needs_you", "needs": ["players"]}}
```

- `needs[]`: `{"id", "text"}` (+ `estimate` for `astra_approval`: `calls`, `input_tokens`, `output_tokens`,
  `usd_api_equivalent`: rough dollars at API list prices, `rows[]` per Astra stage; `proposal` or `error` for
  `calibration`, "Calibration" above). The texts are `jobs/contract.py` `NEEDS` (and `CALIBRATION_PROPOSED_TEXT`).
- `live` is rewritten every 10 s while running (null otherwise). `percent`/`done`/`total` only for stages
  that report progress; `eta_s` null when unknown.
- `error.log` / `log`: tail these for the log view.
- `work/_queue/worker.json`: the worker's heartbeat (`pid`, `started_at`, `heartbeat_at`, `running`); a
  heartbeat older than a minute means the worker is not running.
- `python pipeline/worker.py status --json`: all of it in one document.

## Progress

One convention (`pipeline/progress.py`): a stage that can count its work writes
`work/<m>/progress/<stage>.json` = `{"stage", "done", "total", "unit", "updated_at"}`. Today: `proxy`
(seconds of source encoded, from `ffmpeg -progress`; the three proxies are made in one decode since
2026-12-22), `players` (detection chunks), `ball` (rallies tracked). Other stages are indeterminate.
`run.py all` / `--stage` records which stage runs now in `work/<m>/progress/_run.json`
(`orchestrator/run_record.py`: stage, start times, exit codes, the failed stage, an uncovered approval).

ETA (`jobs/eta.py`): from the stage's progress since it started when it has advanced, else the stage's
rate (seconds of wall time per second of video) times the video length minus the time spent. Rates are
learnt per stage on this machine (`work/_queue/rates.json`, median of the last 5 runs of >= 60 s), seeded
from the bench numbers (`SEED_RATES`).

## Astra approval

The worker never pays for Astra without a stored approval: `work/<m>/astra_approval.json`
(`orchestrator/astra_approval.py`; written by the worker on an `approve` request): the approved `calls` and
`input_tokens`, the estimate shown, and the paid Astra usage at that moment (`astra_cost.paid_usage`: every
paid attempt in the attempts.json files, failed ones included, and every cached answer). `run.py all
--use-approval` checks the run's estimate (skipped when it is 0 calls, as in the gate) and then each Astra
stage's exact call count against what is left (approved minus what was paid since) and exits 5 before any
call when it does not fit. Without the flag nothing changed for people: an interactive "y" or `--yes-astra`,
never the file.

Every run asks again (Scott, 2026-12-22: "ask every time with one tap"): an approval is accepted only while
the job waits for one, is capped at the estimate it showed, and is dropped when the job reaches `done` or
`cancelled`, so a later `run` or a facts edit that re-dirties Astra stages asks again. A retry after a
failure or a credits wait keeps it. Limit: a call killed mid-flight (cancel, worker stop) leaves no
attempts.json entry and is not counted.

From the CLI: `python pipeline/worker.py submit approve --match ID` approves the estimate the job shows
(`worker.py status --match ID`), or pass smaller `--calls N --input-tokens N`.

## Astra login

Before the Astra phase the worker runs the free check `jobs/astra_login.py`: `codex login status` and
`codex plugin list`, which reports the 401 of a dead refresh token (2026-12-19). A failed check, or an
Astra-kind stage failing (the run record's `failed_stage`) while a fresh check fails too, is needs you
`astra_login` (any other failure is `failed`, even when its log mentions a 401; the note says so when codex
reported a login error but the check passes now); the heartbeat stays fresh during the check. Fix it with
`docker compose run --rm pipeline codex login --device-auth`, then `submit run` (or wait: re-checked every
15 min).

## Notifications

`jobs/notify.py`: a Pushover push on entering `needs_you` (and on a new reason while in it), `waiting_credits`,
`done` and `failed`, with a link to `http://homeserver:3000/?match=<m>&view=pipeline` (`PADEL_APP_URL`
overrides the base). One per change: `job.notified` remembers the last one and is cleared when the job runs
again. The user key comes from `~/.config/ntfy/ntfy.yml` (`pushover: user_key`, mounted read-only; never in
the repo); the app token from `pushover: api_token` there, else `$PUSHOVER_API_TOKEN`, else ntfy's public
default token (what the `ntfy` CLI itself uses). `PADEL_NOTIFY=0` turns them off.
