"""Cached wrapper around GPT-6.3 Astra (`codex exec`) for video questions.

One call = one clip, one prompt, one JSON schema, one `video_view` window.
The wrapper:
  1. cuts the clip locally with ffmpeg (trim, scale, keep or drop audio) into
     work/<match>/astra/clips/<source tag>_s<start>_d<dur>_h<height>_<a|na>.mp4; the source is
     match_config.json `astra.source` unless given,
  2. hashes (clip bytes, prompt, schema, view params, model, effort, the frozen KEY_FLAGS string,
     source path) -> key,
  3. if work/<match>/astra/cache/<key>/result.json exists, returns it: no call. Every paid answer
     is cached, including malformed ones and ones whose frames did not all arrive
     (result["status"] says which), so nothing is ever paid for twice by accident. With a `tag`,
     the tag file work/<match>/astra/<tag>.json is (re)pointed at the cached answer,
  4. otherwise takes the per-match lock, runs `codex exec` from an empty temp dir containing only
     the clip and the schema, with a hard timeout, verifies from the JSONL event log that every
     frame was delivered (independently of the model's own `frames_complete`), caches
     everything, and appends a row to meta/ASTRA_USAGE.md.
  A cache dir counts its attempts; ask() refuses a key that already failed MAX_ATTEMPTS times.

Times in the model's answer are clip-relative (the clip starts at 0).
`result["offset_s"]` is the clip start in match time; add it yourself.

Usage (CLI):
  .venv/bin/python pipeline/astra.py --match court7_2026-12-16 \
      --start 1140 --dur 60 --fps 2 --res 240 --modalities frames \
      --prompt-file p.txt --schema s.json --tag exp_1 --purpose "rally list"
  Add --dry-run to print the command and cache key without calling Astra.

Exit code 3 means the call failed on credits / rate limits: stop all Astra work.
See meta/ASTRA.md ("Empirical findings") for the recommended parameters.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from artefacts import ROOT  # noqa: E402  (the repo root, one definition)
import config as C  # noqa: E402
import jsonio  # noqa: E402
import media  # noqa: E402

LEDGER = ROOT / "meta/ASTRA_USAGE.md"
MODEL = "gpt-6.3-astra"
TIMEOUT_S = 600
MAX_ATTEMPTS = 2           # paid attempts per cache key (the first call + 1 retry), never more
MIN_DELIVERED = 0.95       # fraction of the expected frames that must reach the model
FIXED_OVERHEAD_TOKENS = 20000   # per call, measured ~23k (2 requests x 11.6k)
TOKEN_FLOOR = 0.85         # input tokens above the overhead must cover this x the estimated image tokens
                           # (good answers here: 1.24-1.56; partial: exp 4 0.67, exp 2 0.39, rejected c16 0.31)

# Measured costs, for the estimators only (the delivery check above uses FIXED_OVERHEAD_TOKENS).
CALL_OVERHEAD_TOKENS = 23000   # fixed input per call: 2 model requests x ~11.6k, never cached across runs
PANEL_FRAME_TOKENS = 229       # one 838x240 panel frame (astra_clips), measured on e01: (61,495 - 23k) / 168
PANEL_FRAME_TOKENS_R2 = 222    # the per-frame figure adjudication round 2's plan estimate has always used

# Context-trimming overrides, passed to every `codex exec`. All accepted by codex-cli 0.178 (see ASTRA.md).
# Changing this list does NOT change cache keys: the key hashes KEY_FLAGS below instead.
CODEX_FLAGS = [
    "-c", "skills.include_instructions=false",
    "-c", "include_permissions_instructions=false",
    "-c", "include_environment_context=false",
    # Code mode caps media forwarded by one exec (~20-35 frames, "session output limit
    # reached ... discarded N images"). Lift the cap so every requested frame reaches the model.
    "--disable", "code_mode_host_output_truncation",
    "-c", "tool_output_token_limit=200000",
    "--sandbox", "read-only",
    "--skip-git-repo-check",
    "--json",
]

# FROZEN. The flag string hashed into every cache key: ' '.join() of CODEX_FLAGS as it was when
# the cached answers were made, including `-c mcp_servers.local-video.enabled=false`, which is no
# longer passed (that MCP server was removed from ~/.codex/config.toml, so codex rejects the
# flag). Changing one byte of this string re-keys every cached answer, so each one would be paid
# for again: never edit it, even when CODEX_FLAGS changes.
KEY_FLAGS = ("-c skills.include_instructions=false -c include_permissions_instructions=false "
             "-c include_environment_context=false -c mcp_servers.local-video.enabled=false "
             "--disable code_mode_host_output_truncation -c tool_output_token_limit=200000 "
             "--sandbox read-only --skip-git-repo-check --json")

EXEC_OUTPUT_CAP = 60e6     # bytes; codex refuses exec output above 64 MiB
# Measured base64 PNG size per frame: 230 KB at 427x240, 397 KB at 640x360 -> linear fit.
FRAME_B64_BYTES = (1.30, 97e3)   # bytes = a * pixels + b
AUDIO_B64_BYTES_PER_S = 64e3
DEFAULT_ASPECT = 16 / 9    # frame width / height, only when ffprobe cannot read the clip


def payload_bytes(dur: float, fps: float, res: int, audio: bool, aspect: float = DEFAULT_ASPECT) -> float:
    """Estimated base64 size of one video_view sweep, to stay under the exec output cap."""
    a, b = FRAME_B64_BYTES
    frame = a * res * res * aspect + b
    return dur * fps * frame + (AUDIO_B64_BYTES_PER_S * dur if audio else 0)


def clip_aspect(clip: Path) -> float:
    """Display aspect (width / height, with the sample aspect ratio) of a clip's video stream,
    from ffprobe. video_view scales frames to `res` px high, so per-frame pixels (and tokens and
    PNG bytes) are res^2 x aspect: a 16:10 or 838x240 clip is not 16:9. DEFAULT_ASPECT if
    ffprobe fails."""
    try:
        st = media.probe_json(clip, "stream=width,height,sample_aspect_ratio", select_streams="v:0",
                              timeout=30)["streams"][0]
        w, h = int(st["width"]), int(st["height"])
        sar = st.get("sample_aspect_ratio") or "1:1"
        n, d = (int(x) for x in sar.split(":")) if re.fullmatch(r"\d+:\d+", sar) else (1, 1)
        return w / h * (n / d if n and d else 1)
    except (subprocess.SubprocessError, OSError, KeyError, IndexError, ValueError, ZeroDivisionError):
        print(f"astra: ffprobe could not read {clip}; assuming 16:9", file=sys.stderr)
        return DEFAULT_ASPECT


QUOTA_RE = re.compile(r"rate.?limit|quota|usage limit|credits?|429|insufficient", re.I)


class AstraQuotaError(RuntimeError):
    """Credits or rate limit exhausted: the caller must stop calling Astra."""


class AstraRefused(RuntimeError):
    """ask() would not call: the key used up MAX_ATTEMPTS, or another call holds the lock."""


class AstraConfigError(RuntimeError):
    """The match is not set up for Astra calls (no clip source). CLIs exit with the message."""


def default_source(match: str) -> Path:
    src = C.path(match, "astra.source")
    if src is None:
        raise AstraConfigError(f"no Astra clip source for {match}: set `astra.source` in "
                               f"data/{match}/match_config.json or pass source=")
    return src


def _rel(p: Path) -> str:
    p = Path(p).resolve()
    return str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p)


def source_tag(source: Path) -> str:
    """Short, readable and unique per source path: '<stem>-<sha1(path)[:6]>'."""
    return f"{Path(source).stem}-{hashlib.sha1(_rel(source).encode()).hexdigest()[:6]}"


def _sha(*parts: bytes) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(hashlib.sha256(p).digest())
    return h.hexdigest()[:16]


def build_clip(match: str, start: float, dur: float, *, source: Path | None = None,
               height: int | None = None, audio: bool = True) -> Path:
    """Cut [start, start+dur) from `source` (optionally rescaled). Idempotent. The clip name
    carries the source tag, so two sources never share a clip."""
    source = Path(source) if source else default_source(match)
    base = f"s{start:g}_d{dur:g}_h{height or 'src'}_{'a' if audio else 'na'}.mp4"
    clips = ROOT / "work" / match / "astra/clips"
    out = clips / f"{source_tag(source)}_{base}"
    if out.exists():
        return out
    legacy = clips / base     # clips cut before the source was in the name: all from astra.source
    if legacy.exists() and source.resolve() == default_source(match).resolve():
        legacy.rename(out)
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    vf = ["-vf", f"scale=-2:{height}"] if height else []
    aud = ["-c:a", "aac", "-b:a", "64k"] if audio else ["-an"]
    media.ffmpeg("-ss", f"{start}", "-t", f"{dur}", "-i", source, *vf, "-c:v", "libx264", "-crf", "26",
                 "-preset", "veryfast", *aud, out)
    return out


# Codex 0.178 runs tools from JavaScript in one `exec` tool ("code mode"). MCP images do NOT
# reach the model unless the script forwards each block with image()/audio(). video_view
# returns at most 12 frames per page; the loop follows next_cursor (~3 s wall per page).
# exec defaults: max_output_tokens 10000 (frames beyond it are discarded) and yield_time_ms
# 30000 (a longer script returns "Script running" and the model may answer from partial
# output). The pragma line lifts both. Handing the model the exact script makes the whole
# run 2 model requests (exec, then the answer). A single exec output is also capped at
# 64 MiB; frames arrive as base64 PNG (~230 KB at res 240) and audio as WAV (~64 KB/s), so
# one call holds at most ~250 frames at res 240. The script stops cleanly before the cap and
# ask() refuses plans that would exceed it (split the window instead).
_JS = """// @exec: {"yield_time_ms": 420000, "max_output_tokens": 250000}
const m = await tools.mcp__codex_apps__video_understanding_get_metadata({path: %(path)s});
const ref = m.structuredContent?.source_ref ?? JSON.parse(m.content[0].text).source_ref;
let cursor = null, pages = 0, bytes = 0;
do {
  const args = {source_ref: ref, start: %(start)s, end: %(end)s, fps: %(fps)s, resolution: %(res)s, modalities: %(mods)s};
  if (cursor) args.cursor = cursor;
  const r = await tools.mcp__codex_apps__video_understanding_video_view(args);
  let blocks = r.content;
  if (blocks.length === 1 && blocks[0].type === "text" && blocks[0].text.startsWith('{"content"')) blocks = JSON.parse(blocks[0].text).content;
  cursor = JSON.parse(blocks[0].text).next_cursor; pages++;
  for (const b of blocks.slice(1)) {
    bytes += (b.data || b.text || "").length;
    if (bytes > 60e6) { text("STOPPED: 64 MiB exec output limit near; frames after this point are missing"); cursor = null; break; }
    if (b.type === "image") image(b); else if (b.type === "audio") audio(b); else text(b.text);
  }
} while (cursor && pages < 400);
text("pages=" + pages);"""


def _prompt(clip_path: str, task: str, view: dict) -> str:
    js = _JS % {"path": json.dumps(clip_path), "start": view["start"], "end": view["end"],
                "fps": view["fps"], "res": view["res"], "mods": json.dumps(view["modalities"])}
    return (
        "Make exactly ONE exec tool call running this script verbatim (keep the first pragma "
        "line). If it returns 'Script running', call wait on that cell until it completes; never "
        "answer before the output ends with 'pages=N'. Make no other tool call: no shell "
        "commands, no file reads, no skills.\n\n"
        f"```js\n{js}\n```\n\nEach image is preceded by its timestamp line. All times are seconds "
        f"from the start of this clip.\n\nTASK:\n{task}\n\nAnswer only with JSON matching the output schema."
    )


def _strip_media(jsonl: str) -> str:
    """Drop base64 image/audio payloads (~1 MB per page) from the event log before caching."""
    return re.sub(r"[A-Za-z0-9+/=]{400,}", "<b64 stripped>", jsonl)


def parse_usage(jsonl: str) -> dict:
    tot = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0,
           "reasoning_output_tokens": 0}
    tool_calls = 0
    for line in jsonl.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "turn.completed":
            for k in tot:
                tot[k] += int(ev.get("usage", {}).get(k, 0) or 0)
        item = ev.get("item") or {}
        if ev.get("type") == "item.completed" and item.get("type") in (
                "mcp_tool_call", "command_execution", "function_call"):
            tool_calls += 1
    tot["tool_calls"] = tool_calls
    return tot


def _rollout_requests(jsonl: str) -> list[dict] | None:
    """Per-model-request token usage from the session rollout of this run's thread."""
    tid = next((json.loads(l).get("thread_id") for l in jsonl.splitlines()
                if '"thread.started"' in l), None)
    if not tid:
        return None
    files = sorted(Path.home().glob(f".codex/sessions/*/*/*/*{tid}.jsonl"))
    if not files:
        return None
    reqs = []
    for line in files[-1].read_text().splitlines():
        if '"token_count"' not in line:
            continue
        info = (json.loads(line).get("payload") or {}).get("info") or {}
        if info.get("last_token_usage"):
            reqs.append(info["last_token_usage"])
    return reqs


def verify_delivery(jsonl: str, view: dict, usage: dict | None = None, aspect: float = DEFAULT_ASPECT) -> dict:
    """What reached the model, from the codex event log alone (the model's own `frames_complete`
    is not evidence). Two independent checks:
      fetch:  the video_view pages and the `frame_count` each page header reports; the last page
              has no next_cursor, no page failed, no STOPPED / 'Script running' marker.
      tokens: the log shows what the tool FETCHED, not what exec forwarded to the model (exp 4
              fetched 360/360 frames but the model saw 103 of 180 s). The input token count does
              show it: >= TOKEN_FLOOR x the expected image tokens on top of the fixed overhead.
              Measured: 156-170 tokens/frame on every good chunk; 77 on exp 4 and 22 on the
              rejected c16 answer (both partial). `aspect` is the clip's (clip_aspect): the
              expected tokens per frame scale with its pixels.
    ok = both pass and >= MIN_DELIVERED of dur x fps frames were fetched."""
    pages, frames, errors, last_cursor = 0, 0, 0, "missing"
    for line in jsonl.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        it = ev.get("item") or {}
        if ev.get("type") != "item.completed" or not str(it.get("tool", "")).endswith("video_view"):
            continue
        pages += 1
        if it.get("error") or it.get("status") not in (None, "completed"):
            errors += 1
        blob = json.dumps(it.get("result"))
        m = re.search(r'frame_count\\*":\s*(\d+)', blob)
        frames += int(m.group(1)) if m else 0
        c = re.search(r'next_cursor\\*":\s*(null|\\*"[^"\\]*)', blob)
        last_cursor = "missing" if not c else (None if c.group(1) == "null" else "more")
    want_frames = "frames" in view["modalities"]
    expected = int(round((view["end"] - view["start"]) * view["fps"])) if want_frames else 0
    stopped = "STOPPED:" in jsonl
    partial = "Script running" in jsonl and "pages=" not in jsonl
    usage = usage if usage is not None else parse_usage(jsonl)
    per_frame = view["res"] * view["res"] * aspect / 1000 + 25        # ASTRA.md estimate
    min_tokens = FIXED_OVERHEAD_TOKENS + TOKEN_FLOOR * expected * per_frame
    tokens_ok = not want_frames or usage.get("input_tokens", 0) >= min_tokens
    ok = (pages > 0 and errors == 0 and last_cursor is None and not stopped and not partial
          and tokens_ok and (not want_frames or frames >= MIN_DELIVERED * expected))
    return {"pages": pages, "frames": frames, "expected_frames": expected, "page_errors": errors,
            "last_page_final": last_cursor is None, "stopped_marker": stopped,
            "script_running_marker": partial, "input_tokens": usage.get("input_tokens", 0),
            "min_input_tokens": int(min_tokens), "aspect": round(aspect, 4), "ok": ok}


def _attempts(cdir: Path) -> list:
    p = cdir / "attempts.json"
    return json.loads(p.read_text()) if p.exists() else []


def _record_attempt(cdir: Path, status: str, usage: dict) -> None:
    att = _attempts(cdir) + [{"at": dt.datetime.now().isoformat(timespec="seconds"), "status": status,
                              "input_tokens": usage.get("input_tokens", 0)}]
    jsonio.write_json(cdir / "attempts.json", att)


def _cached(cdir: Path, view: dict, aspect: float = DEFAULT_ASPECT) -> dict | None:
    """The cached result of a key, or None. A dir with answer.json but no result.json (the process
    died between the two writes) is rebuilt, not re-paid. The rebuild runs the same delivery check
    as a fresh answer on the cached event log (events.jsonl is written before answer.json), so an
    incomplete answer is never rebuilt as "ok"; without an event log it cannot be verified and
    counts as incomplete."""
    if (cdir / "result.json").exists():
        r = json.loads((cdir / "result.json").read_text())
        r.setdefault("status", "ok")
        r["cached"] = True
        return r
    if (cdir / "answer.json").exists():
        txt = (cdir / "answer.json").read_text()
        try:
            ans = json.loads(txt)
        except json.JSONDecodeError:
            ans = None
        ev = cdir / "events.jsonl"
        usage = parse_usage(ev.read_text()) if ev.exists() else {}
        delivery = (verify_delivery(ev.read_text(), view, usage, aspect) if ev.exists()
                    else {"ok": False, "unverified": True})
        status = "malformed" if ans is None else "ok" if delivery["ok"] else "incomplete_delivery"
        return {"key": cdir.name, "status": status, "answer": ans, "answer_raw": txt, "delivery": delivery,
                "usage": usage, "rebuilt": True, "cached": True}
    return None


def _index_tag(base: Path, tag: str | None, cdir: Path) -> None:
    """Point the tag file <tag>.json at a cached answer, as a paid call does: write the cache dir's
    result.json there unless the tag file already holds this key. A cache hit thus restores a
    tag file that a later call with the same tag overwrote (e.g. after a re-plan gave a chunk id
    a new window, A-4), so the answer is found again instead of looking missing forever."""
    res = cdir / "result.json"
    if not tag or not res.exists():
        return
    p = base / f"{tag}.json"
    if p.exists():
        try:
            if json.loads(p.read_text()).get("key") == cdir.name:
                return
        except (json.JSONDecodeError, AttributeError):
            pass
    jsonio.write_text(p, res.read_text())


def _ledger(purpose: str, clip_desc: str, u: dict, verdict: str) -> None:
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    toks = (f"in {u['input_tokens']:,} (cached {u['cached_input_tokens']:,}) / "
            f"out {u['output_tokens']:,} (reasoning {u['reasoning_output_tokens']:,})")
    with LEDGER.open("a") as f:
        f.write(f"| {now} | {purpose} | {clip_desc} | {toks} | {verdict} |\n")


def ask(match: str, task: str, schema: dict, *, start: float, dur: float, fps: float,
        res: int, modalities: tuple[str, ...] = ("frames",), clip_height: int | None = None,
        view_start: float = 0.0, view_end: float | None = None, effort: str = "low",
        purpose: str = "", tag: str | None = None, keep_rollout: bool = False,
        dry_run: bool = False, source: Path | None = None, meta: dict | None = None,
        max_attempts: int = MAX_ATTEMPTS, clip: Path | None = None,
        payload_est: float | None = None) -> dict:
    """Ask Astra one question about match[start, start+dur). Returns a result dict.

    result keys: status ("ok" | "incomplete_delivery" | "malformed"), answer (parsed JSON, None
    when malformed; answer_raw keeps the text), delivery (verify_delivery), usage, key, cached
    (bool), offset_s, clip, source, meta. Only status "ok" answers should be used.
    `meta` (any JSON) is stored with the result, e.g. the chunk plan entry, so a cached answer can
    be checked against a re-plan.
    keep_rollout=True drops --ephemeral so ~/.codex/sessions keeps the rollout, and adds the
    per-request token counts to result["requests"] (useful to measure fixed overhead).
    clip: a ready-made clip (e.g. a concatenation of rally endings) used as-is instead of cutting
    one from `source`; `start` is then only recorded as offset_s and the clip is its own source.
    payload_est: the caller's measured base64 size of the sweep (e.g. summed local PNG frames of a
    masked clip, which compress far better than payload_bytes() assumes); checked against the cap.
    """
    audio = "audio" in modalities
    if clip is not None:
        clip = source = Path(clip)
    else:
        source = Path(source) if source else default_source(match)
        clip = build_clip(match, start, dur, source=source, height=clip_height, audio=audio)
    view = {"start": view_start, "end": view_end if view_end is not None else dur,
            "fps": fps, "res": res, "modalities": list(modalities)}
    aspect = clip_aspect(clip)
    est = payload_est if payload_est is not None else payload_bytes(view["end"] - view["start"], fps, res, audio, aspect)
    if est > EXEC_OUTPUT_CAP:
        raise ValueError(f"~{est / 1e6:.0f} MB of frames/audio exceeds the exec output cap "
                         f"({EXEC_OUTPUT_CAP / 1e6:.0f} MB): shorten the window or lower fps/res")
    schema_b = json.dumps(schema, sort_keys=True).encode()
    parts = [clip.read_bytes(), task.encode(), schema_b,
             json.dumps(view, sort_keys=True).encode(), f"{MODEL}|{effort}|{KEY_FLAGS}".encode(),
             _prompt("<CLIP>", "", view).encode()]
    key = _sha(*parts, f"source={_rel(source)}".encode())
    legacy_key = _sha(*parts)        # keys made before the source path was part of the key
    base = ROOT / "work" / match / "astra"
    cdir = base / "cache" / key
    for k in (key, legacy_key):      # the clip bytes are in both keys, so a legacy hit is the same clip
        hit = _cached(base / "cache" / k, view, aspect)
        if hit is not None:
            if not dry_run:
                _index_tag(base, tag, base / "cache" / k)
            return hit

    prompt = _prompt("<CLIP>", task, view)
    cmd = ["codex", "exec", "-m", MODEL, "-c", f"model_reasoning_effort={effort}", *CODEX_FLAGS,
           *([] if keep_rollout else ["--ephemeral"]),
           "--output-schema", "schema.json", "-o", "answer.json", prompt]
    if dry_run:
        print("key", key, "\nclip", clip, "\ncmd", " ".join(cmd[:-1]), "\nprompt:\n" + prompt)
        return {"key": key, "dry_run": True}

    if len([a for a in _attempts(cdir) if a["status"] != "quota"]) >= max_attempts:
        raise AstraRefused(f"key {key} already failed {max_attempts} paid attempts "
                           f"({cdir / 'attempts.json'}); not calling again")
    base.mkdir(parents=True, exist_ok=True)
    lock = (base / ".astra.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise AstraRefused(f"another Astra call holds {base / '.astra.lock'}; not calling") from None
    try:
        hit = _cached(cdir, view, aspect)   # a concurrent run may have just answered it
        if hit is not None:
            _index_tag(base, tag, cdir)
            return hit
        return _call(_Call(key=key, cdir=cdir, base=base, cmd=cmd, clip=clip, source=source, task=task,
                           schema_b=schema_b, view=view, aspect=aspect, start=start, dur=dur,
                           effort=effort, purpose=purpose, tag=tag, keep_rollout=keep_rollout, meta=meta))
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


@dataclass
class _Call:
    """One paid call as ask() prepared it."""
    key: str
    cdir: Path              # work/<m>/astra/cache/<key>
    base: Path              # work/<m>/astra (tag files, ledger lock)
    cmd: list[str]          # the codex argv; its last item (the prompt) gets the temp clip path
    clip: Path
    source: Path
    task: str
    schema_b: bytes
    view: dict              # video_view window: start, end, fps, res, modalities
    aspect: float
    start: float            # clip start in match time (offset_s)
    dur: float
    effort: str
    purpose: str
    tag: str | None
    keep_rollout: bool
    meta: dict | None


def _call(c: _Call) -> dict:
    cdir, view = c.cdir, c.view
    with tempfile.TemporaryDirectory(prefix="astra_") as tmp:
        tmpd = Path(tmp)
        shutil.copy(c.clip, tmpd / c.clip.name)
        (tmpd / "schema.json").write_bytes(c.schema_b)
        cmd = c.cmd
        cmd[-1] = _prompt(str(tmpd / c.clip.name), c.task, view)
        try:
            p = subprocess.run(cmd, cwd=tmpd, capture_output=True, text=True, timeout=TIMEOUT_S,
                               stdin=subprocess.DEVNULL)
            out, err, rc = p.stdout, p.stderr, p.returncode
        except subprocess.TimeoutExpired as e:
            out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
            err, rc = f"TIMEOUT after {TIMEOUT_S}s", -1
        answer_txt = (tmpd / "answer.json").read_text() if (tmpd / "answer.json").exists() else ""

    cdir.mkdir(parents=True, exist_ok=True)
    jsonio.write_text(cdir / "events.jsonl", _strip_media(out))
    jsonio.write_text(cdir / "stderr.txt", err)
    usage = parse_usage(out)
    clip_desc = (f"{c.dur:g}s @ {c.start:g}s, view {view['start']:g}-{view['end']:g}s, "
                 f"res {view['res']}, fps {view['fps']:g}, {'+'.join(view['modalities'])}")
    label = c.purpose or c.tag or "astra"
    failed = rc != 0 or not answer_txt.strip()
    if failed:
        errors = [l for l in out.splitlines() if '"error"' in l or "turn.failed" in l]
        blob = err[-2000:] + "\n".join(errors)
        quota = bool(QUOTA_RE.search(blob))
        _record_attempt(cdir, "quota" if quota else f"failed rc={rc}", usage)
        _ledger(label, clip_desc, usage, f"FAILED rc={rc}: {blob[-120:]!r}")
        if quota:
            raise AstraQuotaError(blob[-500:])
        raise RuntimeError(f"codex exec failed rc={rc}: {blob[-800:]}")

    # Paid for: cache it whatever it is. Raw text first, so a parse error loses nothing.
    jsonio.write_text(cdir / "answer.json", answer_txt)
    try:
        answer = json.loads(answer_txt)
    except json.JSONDecodeError:
        answer = None
    delivery = verify_delivery(out, view, usage, c.aspect)
    status = "malformed" if answer is None else "ok" if delivery["ok"] else "incomplete_delivery"
    requests = _rollout_requests(out) if c.keep_rollout else None
    result = {"status": status, "delivery": delivery, "requests": requests, "key": c.key, "tag": c.tag,
              "purpose": c.purpose, "offset_s": c.start, "clip": c.clip.name, "source": _rel(c.source),
              "view": view, "effort": c.effort, "usage": usage, "answer": answer,
              "answer_raw": answer_txt if answer is None else None, "meta": c.meta,
              "created": dt.datetime.now().isoformat(timespec="seconds"), "cached": False}
    jsonio.write_json(cdir / "result.json", result)
    _record_attempt(cdir, status, usage)
    if c.tag:
        jsonio.write_json(c.base / f"{c.tag}.json", result)
    verdict = "ok (verdict: see ASTRA.md)" if status == "ok" else (
        f"{status.upper()}: {delivery['frames']}/{delivery['expected_frames']} frames, "
        f"{delivery['pages']} pages, final page {delivery['last_page_final']} (cached, not re-asked)")
    _ledger(label, clip_desc, usage, verdict)
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--match", required=True)
    ap.add_argument("--source", help="video to cut the clip from (default: match_config astra.source)")
    ap.add_argument("--start", type=float, required=True, help="clip start, match seconds")
    ap.add_argument("--dur", type=float, required=True, help="clip duration, s")
    ap.add_argument("--fps", type=float, required=True)
    ap.add_argument("--res", type=int, required=True, help="video_view resolution (short side)")
    ap.add_argument("--modalities", default="frames", help="frames | audio | frames,audio")
    ap.add_argument("--view-start", type=float, default=0.0)
    ap.add_argument("--view-end", type=float)
    ap.add_argument("--clip-height", type=int)
    ap.add_argument("--effort", default="low")
    ap.add_argument("--prompt-file", required=True)
    ap.add_argument("--schema", required=True)
    ap.add_argument("--tag")
    ap.add_argument("--purpose", default="")
    ap.add_argument("--keep-rollout", action="store_true", help="per-request token breakdown")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    try:
        r = ask(a.match, Path(a.prompt_file).read_text(), json.loads(Path(a.schema).read_text()),
                start=a.start, dur=a.dur, fps=a.fps, res=a.res,
                modalities=tuple(a.modalities.split(",")), clip_height=a.clip_height,
                view_start=a.view_start, view_end=a.view_end, effort=a.effort,
                purpose=a.purpose, tag=a.tag, keep_rollout=a.keep_rollout,
                dry_run=a.dry_run, source=a.source)
    except AstraQuotaError as e:
        print("ASTRA QUOTA/RATE LIMIT: stop.", e, file=sys.stderr)
        return 3
    except AstraRefused as e:
        print("ASTRA REFUSED:", e, file=sys.stderr)
        return 4
    except AstraConfigError as e:
        raise SystemExit(str(e)) from e
    print(json.dumps(r, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
