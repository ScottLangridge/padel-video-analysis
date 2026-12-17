# GPT-6.3 Astra video understanding: reference for this project

Researched 2026-12-17 for `codex-cli 0.178.0`, model `gpt-6.3-astra`. No model calls were made while writing this.

Legend:
- **[S]** sourced, with a URL.
- **[L]** observed locally: tool schemas cached in `~/.codex`, earlier session rollouts in `~/.codex/sessions/2026/12/16-17`, or `codex debug prompt-input`.
- **[I]** inferred by me. Not verified.

Public information is thin. OpenAI publishes no maximum duration, no per-frame token formula, and no spatial or timestamp accuracy figures for video. The most precise facts below come from the local tool schema and token counts in past sessions, not from public docs.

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
