"""Cached wrapper around GPT-6.3 Astra (`codex exec`) for video questions.

One call = one clip, one prompt, one JSON schema, one `video_view` window.
The wrapper:
  1. cuts the clip locally with ffmpeg (trim, scale, keep or drop audio) into
     work/<match>/astra/clips/<clip_hash>.mp4,
  2. hashes (clip bytes, prompt, schema, view params, model, effort) -> key,
  3. if work/<match>/astra/cache/<key>/answer.json exists, returns it: no call,
  4. otherwise runs `codex exec` from an empty temp dir containing only the clip
     and the schema, with a hard timeout, parses usage from the --json JSONL,
     caches everything, and appends a row to meta/ASTRA_USAGE.md.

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
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / "work/proxy/match_360p10.mp4"
LEDGER = ROOT / "meta/ASTRA_USAGE.md"
MODEL = "gpt-6.3-astra"
TIMEOUT_S = 600

# Context-trimming overrides. All accepted by codex-cli 0.178 (see ASTRA.md).
CODEX_FLAGS = [
    "-c", "skills.include_instructions=false",
    "-c", "include_permissions_instructions=false",
    "-c", "include_environment_context=false",
    "-c", "mcp_servers.local-video.enabled=false",
    # Code mode caps media forwarded by one exec (~20-35 frames, "session output limit
    # reached ... discarded N images"). Lift the cap so every requested frame reaches the model.
    "--disable", "code_mode_host_output_truncation",
    "-c", "tool_output_token_limit=200000",
    "--sandbox", "read-only",
    "--skip-git-repo-check",
    "--json",
]

EXEC_OUTPUT_CAP = 60e6     # bytes; codex refuses exec output above 64 MiB
# Measured base64 PNG size per frame: 230 KB at 427x240, 397 KB at 640x360 -> linear fit.
FRAME_B64_BYTES = (1.30, 97e3)   # bytes = a * pixels + b
AUDIO_B64_BYTES_PER_S = 64e3


def payload_bytes(dur: float, fps: float, res: int, audio: bool, aspect: float = 16 / 9) -> float:
    """Estimated base64 size of one video_view sweep, to stay under the exec output cap."""
    a, b = FRAME_B64_BYTES
    frame = a * res * res * aspect + b
    return dur * fps * frame + (AUDIO_B64_BYTES_PER_S * dur if audio else 0)


QUOTA_RE = re.compile(r"rate.?limit|quota|usage limit|credits?|429|insufficient", re.I)


class AstraQuotaError(RuntimeError):
    """Credits or rate limit exhausted: the caller must stop calling Astra."""


def _sha(*parts: bytes) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(hashlib.sha256(p).digest())
    return h.hexdigest()[:16]


def build_clip(match: str, start: float, dur: float, *, source: Path = DEFAULT_SOURCE,
               height: int | None = None, audio: bool = True) -> Path:
    """Cut [start, start+dur) from `source` (optionally rescaled). Idempotent."""
    name = f"s{start:g}_d{dur:g}_h{height or 'src'}_{'a' if audio else 'na'}.mp4"
    out = ROOT / "work" / match / "astra/clips" / name
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    vf = ["-vf", f"scale=-2:{height}"] if height else []
    aud = ["-c:a", "aac", "-b:a", "64k"] if audio else ["-an"]
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{start}", "-t", f"{dur}",
                    "-i", str(source), *vf, "-c:v", "libx264", "-crf", "26",
                    "-preset", "veryfast", *aud, str(out)], check=True)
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
        dry_run: bool = False) -> dict:
    """Ask Astra one question about match[start, start+dur). Returns a result dict.

    result keys: answer (parsed JSON), usage, key, cached (bool), offset_s, clip.
    keep_rollout=True drops --ephemeral so ~/.codex/sessions keeps the rollout, and adds the
    per-request token counts to result["requests"] (useful to measure fixed overhead).
    """
    audio = "audio" in modalities
    clip = build_clip(match, start, dur, height=clip_height, audio=audio)
    view = {"start": view_start, "end": view_end if view_end is not None else dur,
            "fps": fps, "res": res, "modalities": list(modalities)}
    est = payload_bytes(view["end"] - view["start"], fps, res, audio)
    if est > EXEC_OUTPUT_CAP:
        raise ValueError(f"~{est / 1e6:.0f} MB of frames/audio exceeds the exec output cap "
                         f"({EXEC_OUTPUT_CAP / 1e6:.0f} MB): shorten the window or lower fps/res")
    schema_b = json.dumps(schema, sort_keys=True).encode()
    key = _sha(clip.read_bytes(), task.encode(), schema_b,
               json.dumps(view, sort_keys=True).encode(), f"{MODEL}|{effort}|{' '.join(CODEX_FLAGS)}".encode(),
               _prompt("<CLIP>", "", view).encode())
    base = ROOT / "work" / match / "astra"
    cdir = base / "cache" / key
    if (cdir / "answer.json").exists():
        res_ = json.loads((cdir / "result.json").read_text())
        res_["cached"] = True
        return res_

    prompt = _prompt("<CLIP>", task, view)
    cmd = ["codex", "exec", "-m", MODEL, "-c", f"model_reasoning_effort={effort}", *CODEX_FLAGS,
           *([] if keep_rollout else ["--ephemeral"]),
           "--output-schema", "schema.json", "-o", "answer.json", prompt]
    if dry_run:
        print("key", key, "\nclip", clip, "\ncmd", " ".join(cmd[:-1]), "\nprompt:\n" + prompt)
        return {"key": key, "dry_run": True}

    with tempfile.TemporaryDirectory(prefix="astra_") as tmp:
        tmpd = Path(tmp)
        shutil.copy(clip, tmpd / clip.name)
        (tmpd / "schema.json").write_bytes(schema_b)
        cmd[-1] = _prompt(str(tmpd / clip.name), task, view)
        try:
            p = subprocess.run(cmd, cwd=tmpd, capture_output=True, text=True, timeout=TIMEOUT_S,
                               stdin=subprocess.DEVNULL)
            out, err, rc = p.stdout, p.stderr, p.returncode
        except subprocess.TimeoutExpired as e:
            out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
            err, rc = f"TIMEOUT after {TIMEOUT_S}s", -1
        answer_txt = (tmpd / "answer.json").read_text() if (tmpd / "answer.json").exists() else ""

    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "events.jsonl").write_text(_strip_media(out))
    (cdir / "stderr.txt").write_text(err)
    usage = parse_usage(out)
    clip_desc = (f"{dur:g}s @ {start:g}s, view {view['start']:g}-{view['end']:g}s, "
                 f"res {res}, fps {fps:g}, {'+'.join(modalities)}")
    failed = rc != 0 or not answer_txt.strip()
    if failed:
        errors = [l for l in out.splitlines() if '"error"' in l or "turn.failed" in l]
        blob = err[-2000:] + "\n".join(errors)
        _ledger(purpose or tag or "astra", clip_desc, usage, f"FAILED rc={rc}: {blob[-120:]!r}")
        if QUOTA_RE.search(blob):
            raise AstraQuotaError(blob[-500:])
        raise RuntimeError(f"codex exec failed rc={rc}: {blob[-800:]}")

    answer = json.loads(answer_txt)
    requests = _rollout_requests(out) if keep_rollout else None
    result = {"requests": requests,"key": key, "tag": tag, "purpose": purpose, "offset_s": start, "clip": clip.name,
              "view": view, "effort": effort, "usage": usage, "answer": answer,
              "created": dt.datetime.now().isoformat(timespec="seconds"), "cached": False}
    (cdir / "answer.json").write_text(answer_txt)
    (cdir / "result.json").write_text(json.dumps(result, indent=1))
    if tag:
        (base / f"{tag}.json").write_text(json.dumps(result, indent=1))
    _ledger(purpose or tag or "astra", clip_desc, usage, "ok (verdict: see ASTRA.md)")
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--match", required=True)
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
                dry_run=a.dry_run)
    except AstraQuotaError as e:
        print("ASTRA QUOTA/RATE LIMIT: stop.", e, file=sys.stderr)
        return 3
    print(json.dumps(r, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
