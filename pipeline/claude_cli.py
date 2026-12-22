"""One headless Claude call through the `claude` CLI (Claude Code, the subscription login), with
images and a JSON-schema answer. The only place the pipeline runs `claude`; Claude only looks at
still images here (video is Astra's job, meta/ASTRA.md).

  ask(prompt_blocks, schema, model=...) -> (answer dict, meta dict)

prompt_blocks: a list of {"text": str} and {"jpeg": bytes} in order (the user message). The CLI
gets them as one stream-json user message (no tool, no file access, no session saved) and returns
the answer validated against `schema` (`structured_output`).

Credentials: on the host the CLI uses ~/.claude. In Docker (compose.yaml `pipeline`), the host's
~/.claude is mounted read-only at /seed/claude and CLAUDE_CONFIG_DIR points at a private folder:
before each call, seed_credential() copies only the credential file from $PADEL_CLAUDE_SEED into
it (the CLI rotates the token by atomic rename, so a mounted single file would go stale; the
scottcast stack on homeserver does the same). meta/ENVIRONMENT.md "Docker".
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

DEFAULT_MODEL = "opus"
TIMEOUT_S = 600
SYSTEM = ("You locate features in still images of a padel court for a computer-vision pipeline. "
          "Answer only through the structured output; never guess a point you cannot see.")


class ClaudeError(RuntimeError):
    """The CLI is missing, failed, or gave no structured answer."""


def claude_bin() -> str:
    """$CLAUDE_BIN, else `claude` on PATH, else the native installer's ~/.local/bin/claude."""
    for c in (os.environ.get("CLAUDE_BIN"), shutil.which("claude"), str(Path.home() / ".local/bin/claude")):
        if c and Path(c).exists():
            return c
    raise ClaudeError("no `claude` CLI found (set CLAUDE_BIN; meta/ENVIRONMENT.md \"Docker\" for the image)")


def expires_at(p: Path) -> int | None:
    """claudeAiOauth.expiresAt (ms) of a .credentials.json, or None (missing, unreadable, no such field)."""
    try:
        v = json.loads(p.read_text())["claudeAiOauth"]["expiresAt"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return int(v) if isinstance(v, (int, float)) else None


def seed_credential() -> str | None:
    """Copy $PADEL_CLAUDE_SEED (the host's .credentials.json, mounted read-only) into $CLAUDE_CONFIG_DIR,
    atomically, unless the private copy is at least as new (its expiresAt): the container CLI refreshes
    the token in its private copy, and copying the host's older one back over it would undo that. No-op
    on the host (variable unset). Returns what it did.

    Caveat: if the OAuth refresh token is single-use, a refresh inside the container may leave the host's
    copy holding a refresh token that no longer works; the host CLI then needs `claude /login` (and the
    next host refresh is seeded again from there). Not observed yet; meta/ENVIRONMENT.md "Docker"."""
    seed, cfg = os.environ.get("PADEL_CLAUDE_SEED"), os.environ.get("CLAUDE_CONFIG_DIR")
    if not seed or not cfg:
        return None
    if not Path(seed).is_file():
        return f"no credential at {seed}: using the existing login in {cfg}"
    mine = Path(cfg) / ".credentials.json"
    theirs, ours = expires_at(Path(seed)), expires_at(mine)
    if mine.exists() and ours is not None and (theirs is None or ours >= theirs):
        return f"kept the private credential in {cfg} (as new as {seed} or newer)"
    Path(cfg).mkdir(parents=True, exist_ok=True)
    tmp = Path(cfg) / ".credentials.json.tmp"
    tmp.write_bytes(Path(seed).read_bytes())
    tmp.chmod(0o600)
    tmp.replace(mine)
    return f"credential seeded from {seed}"


def user_message(blocks: list[dict]) -> dict:
    """The stream-json user message for prompt blocks ({"text"} / {"jpeg"})."""
    content = []
    for b in blocks:
        if "jpeg" in b:
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                        "data": base64.b64encode(b["jpeg"]).decode()}})
        else:
            content.append({"type": "text", "text": b["text"]})
    return {"type": "user", "message": {"role": "user", "content": content}}


def command(schema: dict, model: str) -> list[str]:
    return [claude_bin(), "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--json-schema", json.dumps(schema), "--tools", "", "--no-session-persistence", "--safe-mode",
            "--model", model, "--system-prompt", SYSTEM]


def result_of(stdout: str) -> dict:
    """The final `result` event of a stream-json run (ClaudeError when missing or an error)."""
    res = None
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(ev, dict) and ev.get("type") == "result":
            res = ev
    if res is None:
        raise ClaudeError("claude gave no result event")
    if res.get("is_error") or res.get("subtype") != "success":
        raise ClaudeError(f"claude failed: {res.get('subtype')}: {str(res.get('result'))[:300]}")
    if not isinstance(res.get("structured_output"), dict):
        raise ClaudeError(f"claude gave no structured answer: {str(res.get('result'))[:300]}")
    return res


def ask(blocks: list[dict], schema: dict, model: str = DEFAULT_MODEL, timeout: float = TIMEOUT_S) -> tuple[dict, dict]:
    """One call: (structured answer, meta {model, cost_usd, duration_s, input/output tokens, auth})."""
    auth = seed_credential()
    t0 = time.time()
    try:
        p = subprocess.run(command(schema, model), input=json.dumps(user_message(blocks)) + "\n",
                           capture_output=True, text=True, timeout=timeout, cwd=os.environ.get("TMPDIR", "/tmp"))
    except subprocess.TimeoutExpired as e:
        raise ClaudeError(f"claude timed out after {timeout:.0f} s") from e
    if p.returncode != 0 and '"type":"result"' not in p.stdout:
        raise ClaudeError(f"claude exited {p.returncode}: {(p.stderr or p.stdout)[-400:]}")
    res = result_of(p.stdout)
    usage = res.get("usage") or {}
    meta = {"model": next(iter(res.get("modelUsage") or {}), model), "cost_usd": res.get("total_cost_usd"),
            "duration_s": round(time.time() - t0, 1),
            "input_tokens": sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens",
                                                                  "cache_read_input_tokens")),
            "output_tokens": usage.get("output_tokens"), "auth": auth}
    return res["structured_output"], meta
