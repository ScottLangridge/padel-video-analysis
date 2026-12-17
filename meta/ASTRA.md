# GPT-6.3 Astra video understanding: reference for this project

Researched 2026-12-17 for `codex-cli 0.178.0`, model `gpt-6.3-astra`. No model calls were made while writing this.

Legend:
- **[S]** sourced, with a URL.
- **[L]** observed locally: tool schemas cached in `~/.codex`, earlier session rollouts in `~/.codex/sessions/2026/12/16-17`, or `codex debug prompt-input`.
- **[I]** inferred by me. Not verified.

Public information is thin. OpenAI publishes no maximum duration, no per-frame token formula, and no spatial or timestamp accuracy figures for video. The most precise facts below come from the local tool schema and token counts in past sessions, not from public docs.

**Read "Empirical findings (2026-12-17)" at the end first.** It supersedes the template and estimates below where they differ. Call Astra only through `pipeline/astra.py`.

## Capabilities

### How it sees video
- Only `gpt-6.3-astra` supports video understanding. Video is not a direct input modality: the model inspects a recording through a tool and pulls frames and/or audio for the time windows it picks. [S] https://developers.openai.com/api/docs/models/gpt-6.3-astra.md , https://developers.openai.com/api/docs/guides/tools-video-understanding
- OpenAI says frames are "encoded jointly" (cheaper than encoding each frame alone) and that the model can re-examine a few seconds of a long video at a higher frame rate. Audio is perceived natively as tokens (tone, background sounds), not only as a transcript. [S] https://openai.com/index/introducing-gpt-6-3-astra/
- Model limits: 1,050,000-token context, 922k max input, 128k max output. Text output only. Structured outputs supported. Reasoning efforts low to max. [S] model page above. The local catalog also lists `ultra` and `persistent` efforts, and the default is `low`. [L] `~/.codex/models_cache.json`
- The only published video benchmark is LVBench (hour-long video QA): 90.6% with perception, at an estimated $0.26 per answer vs $5.11 for GPT-6.2 Astra. [S] https://apidog.com/blog/gpt-6-3-astra-video-understanding/ (quoting the launch post. The launch page as fetched did not show the number, so treat it as secondary.)

### Input limits
- Formats are MP4 or WebM, up to 512 MB per file (ChatGPT/Codex). Max duration: **not published**. [S] https://help.openai.com/articles/20001708
- Codex `video_view` accepts MP4/WebM. When `end` is omitted, a window defaults to "up to ten minutes after start, within the sample limit". The longer clip is reached by paging with `next_cursor`. [L] tool schema. The value of the "sample limit" (frames per page) is **unknown**.
- API audio limits are 64 MiB of decoded audio per request, including replayed clips (error `audio_too_large`), and under 512 MiB of inline media per request. [S] tools-video-understanding guide. Whether Codex enforces the same limits is unknown. [I]

### Sampling: fps and resolution
- In Codex you choose these per call. `fps` defaults to 1.0, must be >0 and ≤60. `resolution` defaults to 360, meaning max short side in px, or exact `{width,height}` with each side 16–2048. [L] schema
- Frames fall on an exact grid from `start` (`"timestamp_basis":"research_fps_grid"`). Each frame comes as the text "Frame at 1.666666667 seconds." followed by the image (`detail: "original"`). `end` is exclusive: a window of 1.9–2.1 s at 10 fps returned frames at 1.9 and 2.0. [L] rollout 2026-12-16T23-32
- The skill guidance suggests about 8–12 frames per overview page, at most 0.2 fps for windows over 5 minutes, one high-res frame for small text, and higher fps over a short interval for fast action. [L] `~/.codex/plugins/cache/openai-curated-remote/video-tool/0.3.6/skills/video-understanding/SKILL.md`

### Audio
- Request it with `modalities: ["frames","audio"]`. The response reports `audio_status` (`present`, `not_requested`). `get_metadata` reports `has_audio`. [L]
- The browser WebM recordings from `record_localhost` have **no audio track** (`has_audio:false`, 1280x800 @ 25 fps). [L]
- API audio costs about 20 tokens per second (2 s = 40 tokens). [S] tools-video-understanding guide
- The help center warns that transcriptions and speaker labels may be inaccurate. [S] help.openai.com/articles/20001708

### Temporal precision (can it give ~0.1 s timestamps?)
- The tool labels frames with exact timestamps. The model can only localize an event to the nearest sampled frame, so precision is bounded by 1/fps. A 0.1 s answer needs ≥10 fps over that window. [I], consistent with [S] Roboflow, which reports event times accurate "to within a sampling step" and 13 events all "within 0.3 s" at ~3 fps: https://roboflow.com/blog/gpt6-astra-video-understanding (tested GPT-6 Astra with pre-extracted frames, not 6.3 native).
- Roboflow's tennis test at 1–5 fps found all 7 serves and 17 hits at every rate. Below 4 fps it missed a point outcome because no frame showed the bounce. [S] Roboflow
- OpenAI states no timestamp accuracy guarantee, and the help center warns that timestamps may be inaccurate and brief events or fast motion can be missed. [S] help.openai.com/articles/20001708
- Audio could localize hits more finely than frames (the launch demo used racket-hit sounds). Whether timestamps from audio are sub-frame accurate is **untested**. [I]

### Spatial outputs (coordinates, bounding boxes)
- **No official support or accuracy figures** for boxes, points, or tracks from video. [S] Neither the API guides nor the launch post mention them.
- The launch demo reconstructed a tennis ball's 3D path and bounce location from one camera behind the server. This is a vendor demo, not a benchmark. [S] https://openai.com/index/introducing-gpt-6-3-astra/
- Roboflow: "Astra is not a per-frame tracker." They recommend a dedicated detector (e.g. RF-DETR) for per-frame boxes and keypoints, with Astra reasoning on top. [S] Roboflow
- Practical expectation: the model can probably return coarse pixel or normalized coordinates in JSON if asked, but accuracy is unknown and likely too loose for metric court positions. Use it for event labelling and a CV model for geometry. [I]

### Object tracking and counting
- Counting discrete events (hits, serves, ingredient additions) worked well in Roboflow's tests when the fps was adequate. Distinguishing similar actions (loading vs unloading) was "the hard part". [S] Roboflow
- Continuous identity tracking is not documented. [I] Expect it to be unreliable across occlusions or players in similar kit.

### Structured output
- The model supports structured outputs. [S] model page
- `codex exec --output-schema <file.json>` constrains the final message to a JSON Schema, and `-o <file>` writes the last message to a file. [S] https://learn.chatgpt.com/docs/non-interactive-mode , [L] `codex exec --help`

## How video reaches the model in Codex

The connector is **Video Understanding** (`connector_openai_video_tool`). It belongs to the curated plugin `video-tool@0.3.6`, which is internal-only and gated by `chatgpt_video_tool_mcp_internal`. It is exposed to the model as `mcp__codex_apps__video_understanding_*`. [L] plugin README and `~/.codex/cache/codex_apps_tools/*.json`. It needs the `apps` feature (on by default). Disabling `apps` removes it. [L]

Codex 0.178 runs in "code mode": the model calls tools from JavaScript inside a single `exec` tool, e.g. `tools.mcp__codex_apps__video_understanding_video_view({...})`, and forwards images with `image(c)`. [L] rollouts

1. **`get_metadata({path})`** takes an absolute local path, which **uploads** the file. It returns `duration_seconds, width, height, source_fps, has_audio, source_ref` (`sediment://file_…`). Call it once per file and reuse the ref. A 16 s WebM took about 3 s. [L]
2. **`video_view`** parameters, [L] schema:
   | param | type / default | notes |
   |---|---|---|
   | `source_ref` | required, `^sediment://file_…$` | from get_metadata, or an upload pointer |
   | `start` | number ≥0, default 0 | inclusive, seconds |
   | `end` | number >0, default start + up to 10 min | exclusive |
   | `fps` | (0, 60], default **1.0** | grid-sampled from `start` |
   | `resolution` | int (max short side) default **360**, or `{width,height}` 16–2048 | |
   | `modalities` | `[]`, `["frames"]`, `["audio"]`, `["frames","audio"]` | `[]` = metadata only |
   | `cursor` | string ≤96 | copy `next_cursor`. Keep all other args identical |

   The first text block is JSON: `duration_seconds, width, height, source_fps, has_audio, window_seconds, frame_count, audio_status, timestamp_basis, next_cursor`.
3. `video_tool_info` (health check) and `video_tool_mock_media` (synthetic two-frame test sample) also exist. [L]

The public Responses API equivalent is `video_read`, with `frames.fps`, `frames.size`, `frames.crop`, and a `compression` knob (example 0.05) that reduces context for similar frames. Codex `video_view` exposes **no crop and no compression** parameter. [S] tools-video-understanding guide. [L] schema. To get a crop, make a cropped proxy file with ffmpeg first. [I]

## Token and cost economics

### What a frame costs
- API example: four 768x432 frames ≈ 1,616 image tokens "before compression", so ~404 per frame. Audio is ~20 tokens/s. There is no per-read fee, and re-reading a segment is billed again. [S] tools-video-understanding guide
- Local measurements (input-token deltas between consecutive model requests in past Codex sessions, minus ~150 tokens of call and header text). [L]

  | call | frames | px/frame | Δ input tokens | ≈ tokens/frame |
  |---|---|---|---|---|
  | 1280x800 src, res 400 | 12 | 640x400 | +3534 | ~280 |
  | 1280x800 src, res 270 | 10 | 432x270 | +1632 | ~150 |
  | 1280x800 src, res 200 | 10 | 320x200 | +1072 | ~90 |
  | 320x240 src, res 120, + 4 s audio | 8 | 160x120 | +469 | ~45 incl. audio |

  Rough fit: **tokens/frame ≈ (w·h)/1000 + ~25**. [I] from 4 data points. For 16:9 at the default 360 (640x360) that is ~255 tokens/frame. At 240 (427x240) it is ~130.
- API price for gpt-6.3-astra: $8 per 1M input, $0.40 cached, $40 output. Requests over 272k input use the long tier at 2x for the whole request. [S] model page. In Codex the cost is drawn from ChatGPT plan limits or credits, not dollars. The exchange rate is not published. [I]

### Fixed overhead of a `codex exec` run
- The baseline model-visible prompt is ~59k chars, about **12–13k input tokens** per request: tool definitions ~21k chars, base instructions ~19k, skills list ~8k. The first request of past sessions was 12.2–12.8k input tokens, about 9.5k of them cached. [L] `codex debug prompt-input`, rollouts
- Every agent turn (tool call) re-sends the whole context. **Frames stay in context and are billed again, at the cached rate, on every later turn.** Long agent loops after big frame pulls multiply cost. [L] cumulative deltas in rollouts. [S] cached pricing on the model page
- Worked example [I]: a 10 s rally window at 10 fps, res 240, is 100 frames × ~130 = ~13k tokens, roughly $0.10 at API uncached rates, plus about 12k of overhead per turn. A 10-minute overview at 0.2 fps, res 240, is 120 frames, about 16k tokens.

## How to call it from this project

> Superseded: use `pipeline/astra.py` (see Empirical findings). The template below is missing the exec pragma, so it silently loses frames.

Recommended template [I], built only from documented flags. Run it from an empty scratch dir so no repo `AGENTS.md` is loaded and the model has nothing to explore:

```bash
WORK=$(mktemp -d)                      # empty dir: no AGENTS.md, nothing to read
cp schema.json "$WORK"/                 # JSON Schema for the answer
cd "$WORK"
codex exec \
  -m gpt-6.3-astra \
  -c model_reasoning_effort=low \
  -c skills.include_instructions=false \
  -c include_permissions_instructions=false \
  -c include_environment_context=false \
  --sandbox read-only \
  --skip-git-repo-check \
  --ephemeral \
  --json \
  --output-schema schema.json \
  -o answer.json \
  "Call mcp__codex_apps__video_understanding_get_metadata once with path=/abs/clip.mp4, \
then ONE video_view call: start=12.0 end=22.0 fps=10 resolution=240 modalities=[\"frames\"]. \
Do not run shell commands, read files, or load skills. Answer only with JSON matching the schema." \
  > events.jsonl
jq -c 'select(.type=="turn.completed").usage' events.jsonl   # input/cached/output/reasoning tokens
```

Notes on the flags:
- `-c` is marked "deprecated" in 0.178 help but still works for these keys. The three `-c include…=false` keys cut the prompt from ~58.7k to ~51.9k chars (about −1.7k tokens) in `codex debug prompt-input`. [L] Their effect on the real `exec` path is untested. `base_instructions` is rejected by `-c`.
- `--json` usage fields are `input_tokens, cached_input_tokens, output_tokens, reasoning_output_tokens` on `turn.completed`. [S] https://learn.chatgpt.com/docs/non-interactive-mode
- `--ephemeral` skips writing rollout files. Drop it when you want to mine `~/.codex/sessions` for per-request token deltas, which are finer-grained than `--json`. [L]
- `--ignore-user-config` would also drop `model` and the `local-video` MCP server from `~/.codex/config.toml`. Whether the apps connector survives it is untested. [L] Alternative: `-p astra` layers `~/.codex/astra.config.toml` for a dedicated lean profile.
- A pre-uploaded `sediment://` ref can be passed straight to `video_view`, skipping `get_metadata`. Refs from earlier runs may expire (the skill text says to call `get_metadata` again if a ref "becomes unavailable"). [L]
- Do **not** disable the `apps` feature, because that removes the video connector. [L]

## Cost-saving rules

1. **One `codex exec` per question, two tool calls max** (`get_metadata`, one `video_view`). Spell out the exact window, fps, resolution, and modalities in the prompt so the model doesn't explore. Each extra turn re-bills all prior frames plus ~12k overhead. [L]/[I]
2. **Resolution first.** Tokens scale with pixels. Use 240 (or lower) for event detection, and 360+ only for single frames that need detail. Never go above the default without a reason. [L]
3. **fps × window = frames.** Use a sparse overview (≤0.2 fps, the skill's 8–12 frames/page), then a dense pass (10 fps for 0.1 s precision) only on short windows of a few seconds around candidate events. [L]/[S] skill
4. **Pre-process locally with ffmpeg** (free): make a downscaled, trimmed, optionally cropped proxy before upload, because `video_view` has no crop. Detect candidate moments with cheap local CV (or audio onsets for ball hits) and send only those windows. [I]
5. **Frames only** unless audio is needed. Audio is cheap (~20 tok/s) but our browser recordings have none. For padel, audio may be worth it to time hits. [S]/[L]
6. **Empty working dir, skills and permission text off, `--sandbox read-only`, `reasoning_effort=low`** (the catalog default for Astra is `low`. Our `config.toml` sets `medium`). [L]
7. **JSON-only answers** via `--output-schema` keep output tokens ($40/M, 5x input) small. [S]
8. **Measure every run** with `--json` usage. Re-reading the same segment is billed again, so cache answers per (file, window, fps, res) locally. [S]

## Known limitations and failure modes
- Can miss brief events, fast motion, and small text, and may inspect only parts of a recording. Timestamps, transcription, and speaker labels can be wrong. [S] help center
- Precision is bounded by the sampling step. Outcomes that depend on a single moment (did the ball land in?) fail at low fps. [S] Roboflow
- Not a per-frame tracker. No documented boxes or coordinates. [S] Roboflow, API docs
- `get_metadata` uploads the file to OpenAI. Not usable offline or for sensitive footage. EKM-encrypted files are unsupported. [S]/[L]
- Pagination: a cursor is valid only with identical args. Missing or diagnostic output means coverage is unknown. [L]/[S]
- Audio claims: the skill tells the model not to claim it heard audio unless audio was returned. Check `audio_status`. [L]
- Connector is internal-only and feature-gated. Availability can change between Codex versions. [L]

## Open questions to test empirically (cheap experiments)
1. **Overhead baseline**: run the template with `modalities: []` on a 5 s clip and record `usage`. This measures the fixed cost per run with and without the `-c include…=false` keys.
2. **Per-frame cost curve**: on one 5 s clip, run fps=2 at res 120/240/360/720. Fit tokens/frame vs pixels and check the ≈ px/1000 + 25 estimate and the effect of joint encoding (identical vs changing frames).
3. **Sample limit per page**: request 60 s at fps=10, res 120 and read `frame_count` / `next_cursor`.
4. **Temporal precision**: clip with a known event (a synthetic flash at 2.37 s via ffmpeg). Ask for its timestamp at fps 5/10/25. Repeat with an audio click to test audio-based timing.
5. **Spatial accuracy**: synthetic clip with a moving dot of known coordinates. Ask for JSON `{t,x,y}` at fps 5, res 360 and compute pixel error.
6. **Counting**: a short real padel rally with a hand-counted number of shots. Compare at 2, 5, and 10 fps.
7. **Flag survival**: confirm the video tools still appear under `--ignore-user-config` and under the `-c skills/permissions` overrides (check `--json` items for MCP tool calls).
8. **fps above source fps**: check whether fps > `source_fps` returns duplicate frames billed at full price.
9. **Ref reuse**: check whether a `source_ref` from one run still works in a later run, which would allow skipping re-upload.

## Empirical findings (2026-12-17)

Six `codex exec` calls, 256k input tokens in total (94k of them cached) and 5k output. Clips come from `work/proxy/match_360p10.mp4` (640x360, 10 fps). The 3-minute window is match time 1140–1320 s (7 rallies). Raw answers are in `data/court7_2026-12-16/astra_experiments/exp_1..6.json`, with the prompts and schemas in `prompts/`. Ledger: `meta/ASTRA_USAGE.md`.

### How frames actually reach the model (the important part)
- Codex 0.178 runs tools from JavaScript inside one `exec` tool (code mode). **An MCP image reaches the model only if the script forwards it with `image(block)`** (`audio(block)` for audio). When the model writes its own script, it pages through and forwards only some of the frames: exp 1 used 4 requests and showed the model 35 of 120 frames.
- `video_view` returns **at most 12 frames per page** and follows `next_cursor`. Each page takes about 3 s of wall time.
- `exec` has three silent caps. Each one ruined an experiment:
  1. `max_output_tokens` defaults to **10,000**. Frames past it are discarded ("Code Mode session output limit reached ... discarded 99 images"). In exp 2 only 21 of 120 frames arrived.
  2. `yield_time_ms` defaults to **30,000**. A longer script returns "Script running with cell ID". The model then **answered from the partial output instead of calling `wait`** (exp 4: 103.5 s of a 180 s clip).
  3. **The output of one exec is capped at 64 MiB**, and the whole output is rejected if it goes over (exp 5: nothing delivered). Frames arrive as base64 PNG: about 230 KB per frame at res 240 and about 397 KB at res 360. Audio arrives as WAV at about 64 KB/s. One call therefore holds about 200 s at fps 1, res 240, with audio.
- Fix, as used in `pipeline/astra.py`: give the model a **verbatim script** whose first line is the pragma `// @exec: {"yield_time_ms": 420000, "max_output_tokens": 250000}`. The script forwards every block, counts bytes and stops cleanly before 60 MB. The wrapper also refuses any plan whose estimated payload is over the cap. The run is then exactly **2 model requests**: the exec call, then the answer. It also passes `--disable code_mode_host_output_truncation -c tool_output_token_limit=200000`. These flags are untested in isolation: they were added together with the fix for exp 3, so their separate effect is unknown.

### Flags
All of these were accepted by `codex exec` 0.178: `-m gpt-6.3-astra`, `-c model_reasoning_effort=low`, `-c skills.include_instructions=false`, `-c include_permissions_instructions=false`, `-c include_environment_context=false`, `-c mcp_servers.local-video.enabled=false` (no longer passed, see below), `--disable code_mode_host_output_truncation`, `-c tool_output_token_limit=200000`, `--sandbox read-only` (the MCP upload still works), `--skip-git-repo-check`, `--ephemeral`, `--json`, `--output-schema`, `-o`. None was rejected. stderr warns that "thread is configured to ask a human for approval", but the MCP calls ran anyway. Leave out `--ephemeral` (the wrapper option `keep_rollout`) to get per-request token counts from `~/.codex/sessions`.

The `local-video` MCP server was later removed from `~/.codex/config.toml`, and codex then refuses to start with `-c mcp_servers.local-video.enabled=false` ("invalid transport in `mcp_servers.local-video`", 2026-12-17), so `astra.py` no longer passes it. The cache key does not hash the flags codex is given (`CODEX_FLAGS`) but a frozen copy of the flag string the cached answers were made with (`KEY_FLAGS`, which still contains the local-video flag): dropping or adding an invocation flag keeps every key. Never edit `KEY_FLAGS`. To check that codex accepts a flag set without any model call, load the config with it: `codex features <the -c/--disable flags> list` (exit 0, or "failed to load ... configuration").

### Measured costs
- **Fixed overhead: 11.6–11.7k input tokens on the first request**, with the trims above and the run started from an empty temp dir. It was **never cached across runs**: `cached_input_tokens` was 0 on every first request. The second request re-reads it from cache (~11.6k cached). Expect **~23k input tokens per call** before any media, plus ~0.3k output for the exec script.
- **Tokens per frame, including the "Frame at t seconds." label**: about **120 at res 240** (427x240), measured as 121 from exp 4 and ~130 from exp 6, and about **205 at res 360** (640x360, from exp 3). Audio is about 20 tokens/s, consistent with the API docs.
- In exp 6 (180 s, fps 1, res 240, frames + audio) the payload was 27.1k tokens. With the overhead that gives **51k input and 1.8k output for 3 minutes of match**, about 17k tokens per minute. Wall time was about 2.5 min.

### Accuracy
Hit times were checked two ways. Stills were pulled at 10 fps around the claimed times and viewed. A local high-pass audio onset detector was run over 1140–1320 s. In this proxy the audio lags the picture by about 0.1 s: the serve contact is visible at 0.80–0.85 s and its onset is at 0.94 s. Every Astra time sat **0.135 s before** its matching onset.
| run | sampling | hits | matched an onset within 0.5 s | spread around the constant offset (MAD / p90) |
|---|---|---|---|---|
| exp 3 | 12 s, fps 10, res 360, + audio | 5 | 5 | ≤0.05 s. Stills confirm contact on the claimed frame (±1 frame) |
| exp 4 | 103 s, fps 2, res 240, + audio | 28 | 25 (89%) | 0.065 s / 0.23 s |
| exp 6 | 180 s, fps 1, res 240, + audio | 52 | 43 (83%) | 0.115 s / 0.26 s. A few hits were off by 0.5–0.7 s |
- **Timestamps:** about ±0.1 s at fps 2 and about ±0.15–0.25 s at fps 1, both with audio. The model says it times contacts from the audio "pock", which is why sparse frames still give sub-frame times. Snap each hit to the nearest local audio onset (minus the 0.1 s lag) to get ~0.01 s.
- **Hitter attribution:** near-team hitters were correct **7/7** against stills (2 in exp 3, 5 sampled from exp 6), by clothing and left/right. Far-team hitters could not be checked from stills at 360p, but they agree with exp 3. exp 4 and exp 6 agree on team+side for **24/24** shared hits, and near/far always alternates within a rally.
- **Shot type:** exp 4 and exp 6 agree on only **16/24** shared hits. Treat shot type as weak at fps ≤2.
- **Rally structure:** each rally's serve, server team and side, and the alternation of serve sides from point to point are consistent. The model recognised a first-serve fault followed by a second serve. Winner and end reason agree with the last hitter (for example, net with the near team hitting last gives a far-team win). Winners were not checked against ground truth (there is none yet).
- exp 1's free-form 60 s rally list was useless (1 rally, because most frames never arrived). It says nothing about the model, only about the plumbing.

### RECOMMENDED RECIPE (full-match semantic annotation)
1. **Chunk locally.** Cut the match into windows of **≤180 s** (hard limit ~200 s at these settings). Place each boundary in a dead-ball gap found in `work/activity.csv` (low motion), so no rally is split. Leave out long breaks (change of ends, ball pickup) when they last over 20 s.
2. **One call per chunk**, made with `pipeline/astra.ask(...)`: `fps=1`, `res=240`, `modalities=("frames","audio")`, `effort="low"`. Use the exp 6 prompt and schema (`data/court7_2026-12-16/astra_experiments/prompts/p6.txt` + `s4.json`). It returns rallies with serve, server team/side, winner, end reason and last hitter, plus every hit with t, team, side and shot. Describe the players by clothing in the prompt.
3. **Post-process locally:** snap hit times to audio onsets; add `offset_s`; check near/far alternation and serve-side alternation; flag rallies with gaps over 3 s between hits.
4. **Dense pass only where needed:** for rallies that need shot types or bounces, use 10–15 s windows at fps 10 and res 240. Cost is about 23k overhead + 12–18k payload per rally, so batch several rally windows into one clip (for example, concatenate them locally with ffmpeg), keeping the total under 60 MB.
5. **Estimated cost of the base pass:** ~80 min of match at ~17k input tokens per minute is about **27–30 calls, ~1.4–1.5M input tokens (~0.35M of them cached) and ~50k output**. At API list prices that is about $10–11. Expect 1–2 h of wall time if calls run one at a time. This is spread over credit windows, so run it in batches of about 5 chunks and stop on exit code 3 (quota).
6. Untested ideas that could cut cost further: fps 0.5 with audio, res 180, and dropping audio (it costs only ~7%, but it carries the hit timing, so keep it).


## Full-match run (2026-12-17): recipe refinements

Code: `pipeline/astra_annotate.py` (plan + resumable run loop), `pipeline/astra_merge.py` (deterministic merge from the cached answers, zero credits; regression test `tests/pipeline/test_merge.py`). The chunk, endings and adjudication jobs share `pipeline/astra_job.py` (match paths, the answer index over the tag files, STATUS.md log, the run loop with its per-job stop rules) and the endings/adjudication clips come from `pipeline/astra_clips.py`. Zero-credit gates: `tests/pipeline/test_astra_ask.py` (ask with a fake codex), `test_astra_job.py` (run loops), `test_astra_cache.py` (every cached answer re-keyed through the run loops' call paths; no call, nothing written; `--record`/`--check` snapshot for refactors). Per-match paths, prompt descriptors and the canonical changeovers: `data/<m>/match_config.json` via `pipeline/config.py`; every script takes `--match`. Prompts and schemas: `data/court7_2026-12-16/astra/prompts/`. Output: `data/court7_2026-12-16/astra/{overview,chunks,annotations}.json`. Progress log: `work/court7_2026-12-16/astra/STATUS.md`.

### Paying safely (pipeline/astra.py, astra_annotate.py run)
- Every paid answer is cached, also malformed ones (raw text in `answer.json`, `status: malformed`) and ones whose frames did not all arrive (`status: incomplete_delivery`). Nothing is paid twice by accident.
- **Delivery is verified from the event log, not from the model's `frames_complete`** (`astra.verify_delivery`): all `video_view` pages fetched (sum of the page headers' `frame_count` ≥ 95 % of dur × fps, last page without `next_cursor`, no page error, no STOPPED / Script running marker) **and** enough input tokens. The log shows what the tool fetched, not what exec forwarded: exp 4 fetched 360/360 frames but the model saw 103 of 180 s. Input tokens show it: good answers have 1.24–1.56 × the estimated image tokens (px/1000 + 25 per frame, px from the clip's real aspect via ffprobe: `astra.clip_aspect`, so a 16:10 or matted 838x240 clip is not scored as 16:9) above the 20k overhead; the partial exp 4, exp 2 and rejected c16 have 0.67, 0.39, 0.31. The floor is 0.85. Every cached answer of this match was re-checked this way: exactly those three fail.
- A cache key is tried at most twice (`attempts.json` in the cache dir; quota refusals do not count). A chunk window with an unusable answer is re-asked at most once (`rejected/`), then left as a gap the merge reports (`summary.chunks_missing`).
- `run` stops after a quota error (exit 3), after 2 non-quota failures or unusable answers in a row, or when another run holds `work/<m>/astra/.astra.lock` (exit 4). By default it only asks chunks with **no usable answer of any version**; re-asking chunks answered by an older prompt version needs `--upgrade`.
- Answers are found by their time window (start, duration, near team, prompt version), not by chunk id, so a re-plan that renumbers chunks reuses them. `ask` also re-points the tag file at the cached answer on a cache hit when the tag file holds another key (a re-plan's call with the same chunk id overwrote it), so such an answer is found again at no cost. The clip source (`match_config.json` `astra.source`) is part of the clip name and of the cache key (keys made before that are still found: the clip bytes are in both).

### Overview (stage A)
- 89 min of video in **2 calls** at fps 0.08 (one frame per 12.5 s), res 240, frames only, clip pre-scaled to 240p: 214 frames ≈ 49 MB of exec output per call, safely under the 64 MiB cap. One call at fps 0.1 would be ~123 MB, so it must be split anyway. Each call: ~54k input, ~1k output, ~2–4 min.
- Gave: warmup end (537.5 s), match start (550 s), match end (5342.5 s), the 4 player descriptors with ids, break/changeover periods and both changeovers. The changeover times were confirmed with a free local check: an orange-pixel mask in the near and far halves of the court shows the orange player's end over time (scratch script, 1 frame/s).
- **This match swaps ends only between sets** (at ~1837 s and ~3905 s), not after odd games. Do not hard-code the official rule.
- Call 2 got the descriptors from call 1 in its prompt, so ids stay consistent across calls.

### Chunks (stages B–D)
- Activity (`work/activity.csv`) does not show dead-ball gaps clearly (hall-wide audio, walking between points looks like play). Chunks are cut at the quietest 5 s of `motion_near + 3*motion_far` in [150, 180] s, and **consecutive chunks overlap by 8 s**. The merge pairs the two calls' rallies around the overlap (spans within 4 s: one call's times can be 6 s off), gives each pair one owner (the call that saw it furthest from its edges), matches hits by time (dynamic programming, 1.2 s, order kept), keeps both hitters where the calls disagree (lower confidence, `hits[].alternatives`), and drops a fragment cut by its chunk edge when the neighbour saw that time with margin. See the docstring of `astra_merge.py`. The first merge (midpoint split, stitching only spans within 1 s) left 5 junk rallies (r040, r066, r067, r150, r192) and lost hits; they are gone, and the other 195 rally ids are unchanged (ids are kept from the previous annotations.json by time).
- The tail of a play segment up to 190 s stays one chunk (190 s at fps 1, res 240, + audio ≈ 56 MB), so there are no tiny last chunks that pay 23k overhead for a few rallies.
- Tell the model **which team is on which end in this chunk** and list the near and far players by clothing. Ask for the out wall **camera-relative** (`side_left_of_image`, ...) and convert to the hitter's left/right in the merge: the model does not have to reason about which way a far player faces.
- Version prompts (`chunk_template_v2.txt`) instead of editing them: the prompt is part of the cache key. A version is (template, schema, player rendering). v1/v2 listed the overview's *starting* teams per end (`fixed_teams`); v3 lists the players of the line-up at the chunk (`lineup`, from players.json), so a partner rotation needs no relabel. `plan` refuses a chunk that holds play under two line-ups.

### Pilot (v1 prompt, 3 chunks) and the one tweak
- Far-court hitter ids checked against source-resolution crops at 12 claimed hit times: **10 correct, 1 wrong (P3 given for a P4 volley), 1 ambiguous** (both far players at the ball). Near hitters were already 7/7 in the experiments.
- Rally ends checked from frame grids at 5 rally ends: 4 plausible (net, winner, net, net), 1 undeterminable. Rally list matched exp 6 on the same window (1175–1320 s): same 5 serves.
- Problem: **9/18 rallies had `winner_team: unknown`** (the final bounce is usually between 1 fps frames). v2 asks for a best judgement from cues (swing-and-miss, who stops first, reactions, who collects the ball) plus `end_confidence`, and lists players per end.

### Full run results (v2 prompt, 30 chunks)
- **36 calls this run** (2 overview, 3 pilot v1, 31 chunk v2 including one re-ask): **1.76M input tokens (0.50M cached), 91k output**. Per chunk: 47–51k input, 2.3–3.4k output, 3–6 min wall (slower than exp 6). The 30 chunk answers in use cost 1.48M input / 81k output. Credits did not run out (02:16–03:20).
- Coverage: chunks span 99.6% of the planned play segments and 98.3% of the match (550–5342.5 s); the rest is the set breaks.
- Merged: 200 rallies, 1361 hits. end_reason: net 80, winner 71, forced_error 27, out_back 12, out_right 2, unforced_error 1, double_fault 1, unknown 6. winner_team unknown on only 2 rallies (v1: half).
- **One plumbing failure:** c16's exec script stopped after the first `video_view` page (12 frames, 11 s) and the model reported "pagination error" with `frames_complete=false`, exit code 0. The run loop now moves such answers to `work/<m>/astra/rejected/` and re-asks; the re-ask was complete. Always check `frames_complete`/notes.
- **v1 vs v2 on the 3 pilot chunks:** the same 18 rallies; winners agree 9/9 where v1 gave one (v2 filled the other 9); hit player ids agree 118/125 (94%) on hits matched within 0.5 s. Same model twice, so this measures stability, not accuracy.
- **Winners are the weak point.** Grouping rallies into games (one server per game) and testing the point winners against padel scoring: only **4 of 30 complete games fit** (3 valid, 1 golden-point 4-3); 11 have too few points for their winner, 12 too many. Causes: wrong winners (far-court endings are between 1 fps frames), some wrong far servers (P3/P4 at 240p), possibly missed short points. Two 7-point games ending 4-3 suggest golden-point scoring. `astra_merge.py` adds `winner_team_game_fit` (cheapest unique change of winners, cost = end_confidence) on 20 rallies, as a suggestion only. Stills could not settle most endings either (4 of 5 checked were undeterminable from frames).
- Far-court hitter ids (v1 pilot, 12 checked on source crops): 10 right, 1 wrong, 1 ambiguous. A random sample of 8 v2 hits (4 near, 4 far): all 8 showed the named player swinging at that moment, so no phantom hits from other courts' sounds were seen.
- **Partners rotate between sets in this match.** (Later correction from the players: this "set 3" was unscored practice after a 2-set match; see match_config `phases`.) Set 3 (from the changeover ending at 3917.2 s) is P1 + P4 vs P2 + P3. The overview missed it (it described "orange and a dark-shirted partner"). The set-3 prompts (v2, `fixed_teams`) named the near pair P1 + P2, and the model labels by end, so `astra_merge.answer_relabel` maps each answer's ids from what its prompt listed per end to the players.json line-up at that chunk (P2↔P4 for c22–c30; `summary.relabelled_chunks`), team letters included. Line-ups come from players.json (it agreed with Astra on the hitter's end and team for 1361/1361 hits), not from hand-set times.
- **One changeover time.** The overview (1837.5 / 3911.25 s, ±12.5 s), the old hand-set `LINEUPS` (3905 s) and players.json line-up bins (1830 / 3930 s) disagreed. The canonical times are players.json's changeover intervals (1822.4–1857.4 s, 3872.2–3917.2 s), recorded in `match_config.json` `changeovers`; `t_to` is the line-up boundary everywhere.
- **Overlap self-agreement** (the only repeat measurement): 24 hits reported by both calls in an overlap, the same player for 17 (71 %), the same team for 21 (88 %); 8 more reported by one call while the other saw the moment. `summary.overlap_self_agreement`. Treat hitter ids and winners as priors for fusion, not ground truth.
- **Hit times: keep Astra's own.** Do not snap them to local audio onsets (recipe step 3 above is withdrawn): the source audio is 8 kHz mono and hall-wide, ~1.4 onsets/s everywhere, r≈0.04 with on-court motion. Refine in fusion from visual ball direction changes.

### Next time
- Ask the overview to describe **each pair at every changeover** (who partners whom), not only which pair is near.
- For winners, a second cheap pass could help: per rally, the 3 s after the last hit at fps 4–5 (res 240, ~15–20 frames, many rallies batched into one clip), asking only "where did the last ball go and who won". Game-scoring consistency is a good free metric to tell whether such a pass helps.

## Rally-endings pass (2026-12-17): point winners from the source video

Code: `pipeline/astra_endings.py` (plan, build, run, merge, stills; resumable; the clip builder is `pipeline/astra_clips.py`). Prompts: `data/court7_2026-12-16/astra/prompts/endings_template_v{1,2}.txt` + `endings_schema_v{1,2}.json`. Output: `data/court7_2026-12-16/astra/endings.json`.

### Recipe
1. **Window per rally** from annotations.json: [last hit − 1.0 s, max(end_s, last hit + 1.0) + 1.5 s], ≤ 5.5 s, on the 0.25 s grid (e01 used +2.0 s / ≤ 6 s). Mean 4.3 s.
2. **Clip from the SOURCE video (1080p50), 4 fps, 838x240, two panels per frame:** left = the whole view at 426x240; right = the far half (net to far glass, rectangle projected from the calibrated camera) at 408x168, about 2.7x the left panel's scale. At a single 568x320 panel, far players were ~15 px tall and the far ball ~1.5 px. A matte from the camera (union of projected hulls of floor, walls and a lob corridor) blacks out the neighbouring courts and makes the PNG frames ~25 % smaller. A big "R123" label is drawn in the black corner. One black frame separates endings. The clip is encoded at exactly 4 fps, so `video_view` fps 4 returns every frame once.
3. **The binding limit is the 64 MiB exec cap, not tokens.** Frames at 838x240 arrive at ~320 KB each (measured as ffmpeg PNG; on the proxy, the tool's base64 matched ffmpeg's PNG size). So a call holds ≤ ~178 frames ≈ 9–10 endings, not 20. `astra.ask(clip=..., payload_est=...)` takes a ready-made clip and the measured payload.
4. **Prompt:** the 4 descriptors once, then per label the near and far pair; the padel rules (bounce first in the opponents' court, then glass is legal; glass first = out); per label `last_hitter`, `t_last_hit`, `t_end`, `end_type`, `error_kind`, `winner_end` (near/far, mapped to the team locally), `ended_in_clip`, `already_over_at_start` (v2), `evidence`, `confidence`. Frames only (the hall audio is shared with other courts).

### Real cost
- **20 calls, 1,234,780 input (274k cached) / 28k output** for 195 rallies (3,498 frames, 875 s of clip). Per call 53–64k input and ~1.4k output, 2–3 min wall. **~222 tokens per 838x240 frame** with its label (estimated 186 from the res-240/360 fit; the fit underestimates wide frames). Overhead 23k per call, as before.

### Accuracy
- **Validation (e01, 9 rallies, source stills viewed at the claimed moments):** winners were plausible on 7 of 7 checked endings. Two were clear: R007, near overhead into the net; R003, near lunge into the left glass. In R009 the old pass had the wrong last hit and winner: the stills show P2's overhead, then a far reply that sails behind the near pair, who do not play it. But in R008 the window began **after** the point was over (the ball was already lying by the net at 694.6 s; annotations.json had phantom hits up to 697.15 s), and v1 **invented** a lob ending with confidence 0.61. v2 adds `already_over_at_start`: judge from cues only, confidence ≤ 0.5.
- **Full run:** 195/195 answered, 0 answers inconsistent with themselves (end_type, last hitter and winner always agree). Winners agree with the full-match pass on **139/175 (79 %)**, and on 117/141 (83 %) at confidence ≥ 0.7. Game-scoring proxy (complete games whose winners form exactly one padel game): **3/29 with the old winners, 11/29 with these**. These winners are clearly better, but still not ground truth.
- end_type: net 60, unclear 34, double_bounce_missed 29, out_before_bounce_back 24, winner_bounce_in_then_unreturned 19, out_side_right 11, forced_error 9, out_side_left 8, unforced_error 1. winner_team: A 88, B 87, unknown 20.
- **33 windows (17 %) began after the point was over** (`summary.already_over_at_start`, mostly sets 2–3). The full-match pass at 1 fps adds phantom hits after the real end. Those 33 need a second look with windows that start earlier (e.g. from the 2nd–3rd last hit). That is ~4 calls, ~250k.

### Next time
- Start each window from the second-to-last Astra hit (or earlier when the gap is > 2 s), or detect the real end locally (ball tracker / player motion stops) before cutting.
- Try 3:1 wider zoom or drop the near half to 360x200 to fit more endings under the 64 MiB cap.

### Redo of the 33 "already over" windows (e21–e25)
- `plan-redo`: each new window is the **5 s just before the first window (ending 0.5 s into it)**, because the first answer showed the end lies before that point. It moves earlier only when `work/<m>/ball.json` shows a well-observed point-ending flight (net/out, quality ≥ 0.8, ≥ 30 inlier frames, no well-observed flight after it) that starts too early. That never triggered here. The "last well-observed flight" is not used, because balls fed between points are tracked well too and are often the phantom "hits". Prompt v3 says the end is most likely inside the clip, and asks for the shot that ended the point, not a feeding shot.
- **5 calls, 276,664 input / 5,790 output** (7 endings per call, ~57k each).
- Result: 27/33 now have a winner (before: 12 with confidence ≤ 0.5). These agree with annotations.json on only 13/27, and with the first endings answer on 7/12. **5 still look already over** (r057, r137, r140, r157, r186). **3 are not finished at the window end** (r036, r043, r089): 0.5 s into a window the first answer called already over, so one of the two answers is wrong. Spot checks: r104 is plausible (near P3's overhead, ball at the net, he turns away). r038 is doubtful: the near pair still look in play after the claimed net ball.
- Totals after the redo: winners agree with annotations.json on 144/188 (126/159 at confidence ≥ 0.7). Games fitting padel scoring: 10/29 (11/29 before the redo, 3/29 for annotations.json). end_type: net 71, double_bounce_missed 32, out_before_bounce_back 25, winner_bounce_in_then_unreturned 23, out_side_right 13, forced_error 11, out_side_left 10, unclear 9, unforced_error 1.
- Whole endings pass: 25 calls, 1,511,444 input (347k cached) / 33,870 output.

## Targeted adjudication (2026-12-17): questions from fuse v2

Code: `pipeline/astra_adjudicate.py` (questions in `QUESTIONS`, fusion rally ids; round 2 is a second configuration in `ROUNDS`). It uses the endings clip builder (`pipeline/astra_clips.py`) with a per-batch fps. Prompt/schema: `prompts/adjudication_{template,schema}_v1`. Output: `data/court7_2026-12-16/astra/adjudication.json`.
- **3 calls, 177k input** (j1: 4 whole rallies at 3 fps, 144 frames, 55k; j2: 5 possible non-points at 3 fps, 163 frames, 59k; j3: 5 gap segments, 127 s at 1.25 fps, 163 frames, 62k).
- Set 1, game 2: R009 A (0.77), R010 A (0.97), R011 B (0.82), R012 A (0.94). R009 agrees with the endings pass (far P4's ball lands behind the near pair).
- Missing points: **none** in any gap (R126: both pieces around the set-2/3 changeover; R132, R140, R178; confidence 0.98–0.99). The gaps show ball collecting and feeding.
- Non-points: R121, R134, R141 and R153 are **not points** (0.88–0.98): a lone fault or a feed. R001 **is** a real point (0.85), but its winner (B: P2's forehand hit the far glass, 0.68) contradicts the endings pass (A: P3 into the net, 0.96). That one is unsettled.

### Adjudication round 2 (whole-rally re-check)
- Targets (frozen in `work/<m>/astra/adjudication/round2_targets.json`): 39 real points with fusion winner confidence < 0.85, plus the 25 other points of the uncertain set-1 games, minus round 1. Total 64.
- Clips: 2.5 fps; long rallies show only their last 7 s, plus 2 s after the end; 8 rallies (~180 frames) per call. **8 calls, 515,890 input / 9,238 output.**
- Results (`adjudication.json` → `round2`): 63/64 have a winner (R031 unclear), and none is called a non-point. **19 flip fusion's winner**: 13 of the 39 low-confidence points and 6 of the 25 confident set-1 points. 10 of the flips have confidence ≥ 0.7. error_type: winner 24, forced 22, unforced 16, unclear 2.
- **Caution:** R004 and R006 flip A→B ("deep lob beats the near pair", 0.65/0.72). For R004, my own source stills (endings validation) show the near pair standing still and collecting the ball off the back glass, consistent with the lob going **out** (A). At 2.5 fps "bounced in, then glass" and "glass first" look alike. Weight round 2 below the 4 fps endings for lob/back-glass endings rather than above them.
