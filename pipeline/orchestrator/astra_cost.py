"""Astra bookkeeping for the orchestrator: what a stage's paid calls will cost (the recipe and the
cached answers), the confirmation before paying, and what was paid so far.

Standard library only.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys

import artefacts
import astra_job  # overview_usable (standard library only)
import config as C

# Astra cost recipe per call (meta/ASTRA.md, measured on court7). Cached answers cost nothing.
RECIPE = {
    "astra_overview": {"in": 54_000, "out": 1_100, "what": "overview, one call per <= 2700 s"},
    "astra_annotate": {"in": 49_000, "out": 3_000, "what": "chunks of ~157 s of play (fps 1, res 240, audio)"},
    "astra_endings": {"in": 61_000, "out": 1_400, "what": "rally endings, ~9.75 rallies per call (4 fps)"},
}
OVERVIEW_PART_S = 2700.0      # the overview is asked in parts of at most this long
CHUNK_PLAY_S = 157.0          # court7: 30 chunks over 4700 s of play segments (8 s overlaps)
RALLY_EVERY_S = 24.5          # court7: 195 rallies over 4790 s of match
ENDINGS_PER_CALL = 9.75
PLAY_FRACTION = 0.89          # court7: match (warm-up end -> match end) / video length
CACHED_SHARE = 0.23           # court7: share of the input tokens billed at the cached rate
API_PRICE = {"in": 8e-6, "cached": 0.4e-6, "out": 40e-6}   # $/token, gpt-6.3-astra list price


def _answers(m: str, prefix: str) -> list[dict]:
    out = []
    for p in sorted((artefacts.work_dir(m) / "astra").glob(f"{prefix}*.json")):
        try:
            out.append(json.loads(p.read_text()))
        except (OSError, ValueError):
            pass
    return out


def unanswered_chunks(m: str) -> list[dict] | None:
    """Planned chunks without an answer for their window (any version), or None without a plan.
    Window match as in astra_annotate.answer_path (start and duration).

    Deliberately NOT astra_annotate's rule (answer_path / answer_status over astra_job.AnswerIndex):
    that one matches the window within 1e-6 s per prompt version, checks the recorded near team and
    the delivery (frames seen), while this one rounds to 1 ms, accepts any version, and counts any
    answer whose status is "ok" (or absent). The two can disagree on an incomplete or rejected
    answer; `status` and the cost estimate have always used this one. Kept as is (standard library
    only: astra_annotate needs pandas)."""
    p = artefacts.artefact(m, "chunks")
    if not p.exists():
        return None
    answered = {(round(r.get("offset_s", -1), 3), round(r["view"]["end"] - r["view"]["start"], 3))
                for r in _answers(m, "chunk_") if r.get("view") and r.get("status", "ok") == "ok"}
    return [c for c in json.loads(p.read_text())["chunks"]
            if (round(c["start_s"], 3), round(c["dur_s"], 3)) not in answered]


def chunks_complete(m: str):
    todo = unanswered_chunks(m)
    if todo:
        return "incomplete", f"{len(todo)} planned chunks have no answer yet"
    return None


def play_seconds(m: str) -> tuple[float, str]:
    ov = artefacts.overview(m)
    if ov and ov.get("play_segments"):
        return sum(s["end_s"] - s["start_s"] for s in ov["play_segments"]), "overview play segments"
    dur = float(C.load(m)["video"]["source"]["duration"])
    return dur * PLAY_FRACTION, f"{PLAY_FRACTION:.0%} of the video (no overview yet)"


def _estimate_overview(m: str) -> tuple[int, str]:
    dur = float(C.load(m)["video"]["source"]["duration"])
    n_parts = max(1, math.ceil(dur / OVERVIEW_PART_S))
    calls = max(0, n_parts - sum(map(astra_job.overview_usable, _answers(m, "overview_"))))
    return calls, f"{n_parts} part{'s' if n_parts > 1 else ''} of {dur / n_parts:.0f} s"


def _estimate_annotate(m: str) -> tuple[int, str]:
    todo = unanswered_chunks(m)
    if todo is not None:
        return len(todo), "chunks.json: planned chunks without an answer"
    play, how = play_seconds(m)
    return math.ceil(play / CHUNK_PLAY_S), f"{play:.0f} s of play ({how}) / {CHUNK_PLAY_S:g} s"


def _estimate_endings(m: str) -> tuple[int, str]:
    if artefacts.artefact(m, "endings").exists():
        return 0, "endings.json exists; the exact count is asked after planning"
    a = artefacts.artefact(m, "annotations")
    if a.exists():
        n = len(json.loads(a.read_text())["rallies"])
        how = "annotations.json"
    else:
        play, how0 = play_seconds(m)
        n, how = math.ceil(play / RALLY_EVERY_S), f"~1 per {RALLY_EVERY_S:g} s of play, {how0}"
    return math.ceil(n / ENDINGS_PER_CALL), f"{n} rallies ({how}), {ENDINGS_PER_CALL:g} per call"


ESTIMATORS = {"astra_overview": _estimate_overview, "astra_annotate": _estimate_annotate,
              "astra_endings": _estimate_endings}     # one per RECIPE stage


def astra_estimate(m: str, name: str) -> dict:
    """Calls still to make for one Astra stage, from what exists (plans, cached answers), else
    from the match length and the recipe."""
    r = RECIPE[name]
    calls, basis = ESTIMATORS[name](m)
    return {"stage": name, "calls": calls, "input_tokens": calls * r["in"], "output_tokens": calls * r["out"],
            "basis": basis, "what": r["what"]}


def fmt_tokens(n: float) -> str:
    return f"{n / 1e6:.2f}M" if n >= 1e6 else f"{n / 1e3:.0f}k"


def usd(input_tokens: float, output_tokens: float) -> float:
    """Rough dollars at API list prices (the Codex plan pays in credits; meta/ASTRA.md)."""
    return round(input_tokens * ((1 - CACHED_SHARE) * API_PRICE["in"] + CACHED_SHARE * API_PRICE["cached"])
                 + output_tokens * API_PRICE["out"], 1)


def estimate(m: str, names: list[str]) -> dict:
    """The run's estimate over the Astra stages `names`: per-stage rows and totals (+ API-price dollars)."""
    rows = [astra_estimate(m, n) for n in names]
    tot = {k: sum(r[k] for r in rows) for k in ("calls", "input_tokens", "output_tokens")}
    return {"rows": rows, **tot, "usd_api_equivalent": usd(tot["input_tokens"], tot["output_tokens"])}


def print_estimate(m: str, names: list[str]) -> dict:
    e = estimate(m, names)
    rows, tot, usd = e["rows"], e, e["usd_api_equivalent"]
    print(f"\nAstra cost estimate for {m} (recipe: meta/ASTRA.md; cached answers cost nothing):")
    for r in rows:
        print(f"  {r['stage']:15} {r['calls']:3d} calls  ~{fmt_tokens(r['input_tokens']):>6} in  "
              f"~{fmt_tokens(r['output_tokens']):>5} out   ({r['basis']})")
    print(f"  {'total':15} {tot['calls']:3d} calls  ~{fmt_tokens(tot['input_tokens']):>6} in  "
          f"~{fmt_tokens(tot['output_tokens']):>5} out   (~{CACHED_SHARE:.0%} of the input cached; "
          f"~${usd:.0f} at API list prices; ~3-5 min wall per call)")
    print("  Credits refresh every 5 h; a quota stop (exit 3) is safe: rerun `all` to resume.")
    return e


def astra_usage(m: str) -> dict:
    """Totals over every paid answer cached for the match (work/<m>/astra/**/result.json)."""
    tot = {"calls": 0, "input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0}
    by_kind: dict = {}
    for p in (artefacts.work_dir(m) / "astra").glob("**/result.json"):
        try:
            r = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        u = r.get("usage") or {}
        kind = re.sub(r"[_ ].*", "", (r.get("tag") or r.get("purpose") or "other"))
        k = by_kind.setdefault(kind, {"calls": 0, "input_tokens": 0, "output_tokens": 0})
        tot["calls"] += 1
        k["calls"] += 1
        for f in ("input_tokens", "cached_input_tokens", "output_tokens"):
            tot[f] += int(u.get(f) or 0)
            if f in k:
                k[f] += int(u.get(f) or 0)
    return {**tot, "by_kind": by_kind}


def paid_usage(m: str) -> dict:
    """Paid calls and input tokens for the Astra approval budget (astra_approval): like astra_usage, but
    also every paid attempt that left no result.json. Per answer folder under work/<m>/astra/: the
    attempts in its attempts.json (astra.py records every attempt; "quota" refusals cost nothing), and at
    least the result.json's own call when the folder predates attempts.json. Read-only; it feeds no cache key."""
    calls = tokens = 0
    root = artefacts.work_dir(m) / "astra"
    folders = {p.parent for pat in ("**/attempts.json", "**/result.json") for p in root.glob(pat)}
    for d in folders:
        try:
            att = json.loads((d / "attempts.json").read_text()) if (d / "attempts.json").exists() else []
            res = json.loads((d / "result.json").read_text()) if (d / "result.json").exists() else None
        except (OSError, ValueError):
            continue
        paid = [a for a in att if isinstance(a, dict) and a.get("status") != "quota"]
        res_tokens = int(((res or {}).get("usage") or {}).get("input_tokens") or 0) if isinstance(res, dict) else 0
        calls += max(len(paid), 1 if res is not None else 0)
        tokens += max(sum(int(a.get("input_tokens") or 0) for a in paid), res_tokens)
    return {"calls": calls, "input_tokens": tokens}


def astra_todo(st: dict, m: str) -> dict:
    """The paid calls the stage's own runner would make now, asked from the runner itself after its
    free planning commands (exact), or from the recipe when it cannot say (overview)."""
    est = astra_estimate(m, st["name"])
    if not st["todo"]:
        return {**est, "exact": False}
    try:
        out = subprocess.run(st["todo"], capture_output=True, text=True, timeout=600, check=True).stdout
        n = int(json.loads(out.strip().splitlines()[-1])["calls"])
    except (subprocess.SubprocessError, ValueError, KeyError, IndexError) as e:
        print(f"  could not count the calls exactly ({e}); using the recipe estimate")
        return {**est, "exact": False}
    r = RECIPE[st["name"]]
    return {**est, "calls": n, "input_tokens": n * r["in"], "output_tokens": n * r["out"],
            "basis": f"{n} calls the runner would make now (cached answers excluded)", "exact": True}


def confirm_stage(st: dict, m: str, yes: bool, approval=None) -> bool:
    """Confirm one Astra stage's paid commands. Skipped only when the runner itself says it will
    make no call; any doubt (recipe estimate) asks. approval: astra_approval.check (unattended runs,
    `--use-approval`): the stored approval must cover the calls, nobody is asked."""
    e = astra_todo(st, m)
    print(f"  {st['name']}: {e['calls']} Astra calls, ~{fmt_tokens(e['input_tokens'])} in / "
          f"~{fmt_tokens(e['output_tokens'])} out ({e['basis']})")
    if e["exact"] and e["calls"] == 0:
        print("  every answer is cached: nothing to pay for")
        return True
    if approval is not None:
        ok, why = approval(m, e["calls"], e["input_tokens"])
        print(f"  {'approved' if ok else 'NOT approved'}: {why}")
        return ok
    if yes:
        print("  --yes-astra given: going ahead.")
        return True
    if sys.stdin.isatty():
        return input(f"Spend Astra credits on {st['name']}? [y/N] ").strip().lower() in ("y", "yes")
    print("  Not confirmed: rerun with --yes-astra to spend the credits, or --no-astra to skip Astra.")
    return False
