"""Deterministic merge of cached Astra answers into clean JSON (no Astra calls).

  overview     work/<m>/astra/overview_{1,2}.json            -> data/<m>/astra/overview.json
  annotations  work/<m>/astra/chunk_cNN.json + chunks.json    -> data/<m>/astra/annotations.json

Usage: .venv/bin/python pipeline/astra_merge.py [overview|annotations|all]

All output times are source-video seconds (the proxy shares the source timeline).
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import astra_annotate as annotate  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
MATCH = "court7_2026-12-16"
DATA = ROOT / "data" / MATCH / "astra"
WORK = ROOT / "work" / MATCH / "astra"

OVERVIEW_PARTS = ["overview_1", "overview_2"]
OVERVIEW_STEP = 12.5     # s between overview frames (fps 0.08): pad play segments by one step
TEAM_OF = {"P1": "A", "P2": "A", "P3": "B", "P4": "B"}


# ----------------------------------------------------------------------------- overview
def merge_overview() -> dict:
    parts = [json.loads((WORK / f"{p}.json").read_text()) for p in OVERVIEW_PARTS]
    first = parts[0]["answer"]
    periods, changeovers, notes, structure = [], [], [], []
    match_end = None
    for p in parts:
        off, ans = p["offset_s"], p["answer"]
        for q in ans["periods"]:
            periods.append({**q, "start_s": q["start_s"] + off, "end_s": q["end_s"] + off})
        for c in ans["changeovers"]:
            changeovers.append({**c, "t_s": c["t_s"] + off})
        if ans["match_end_s"] is not None:
            match_end = ans["match_end_s"] + off
        notes.append(f"[{p['tag']}] {ans['notes']}")
        structure.append(f"[{p['tag']}] {ans['structure']}")
    # Join a period cut by the part boundary with its continuation.
    merged = []
    for q in sorted(periods, key=lambda q: q["start_s"]):
        if merged and merged[-1]["kind"] == q["kind"] and merged[-1]["near_team"] == q["near_team"] \
                and abs(merged[-1]["end_s"] - q["start_s"]) < 1e-6:
            merged[-1]["end_s"] = q["end_s"]
            merged[-1]["notes"] += " | " + q["notes"]
        else:
            merged.append(dict(q))
    duration = parts[-1]["offset_s"] + parts[-1]["view"]["end"]
    play = [{"start_s": max(0.0, q["start_s"] - OVERVIEW_STEP),
             "end_s": min(duration, q["end_s"] + OVERVIEW_STEP), "near_team": q["near_team"]}
            for q in merged if q["kind"] == "play"]
    doc = {
        "match": MATCH,
        "source": "astra overview, 2 calls (0-2680 s, 2680-5354 s), fps 0.08, res 240, frames only",
        "time_basis": "source seconds; overview times are +-12.5 s (one frame step)",
        "players": first["players"],
        "teams": {"A": ["P1", "P2"], "B": ["P3", "P4"]},
        "warmup_end_s": first["warmup_end_s"],
        "match_start_s": first["match_start_s"],
        "match_end_s": match_end,
        "periods": merged,
        "changeovers": sorted(changeovers, key=lambda c: c["t_s"]),
        "play_segments": play,
        "structure": structure,
        "notes": notes,
    }
    (DATA / "overview.json").write_text(json.dumps(doc, indent=1))
    return doc


# ----------------------------------------------------------------------------- annotations
EDGE = 1.5     # s; a rally start/end this close to its chunk edge was probably cut by the edge
ERRORS = {"out", "net", "forced_error", "unforced_error", "double_fault"}


def other(team: str) -> str:
    return {"A": "B", "B": "A"}.get(team, "unknown")


def out_direction(wall: str, hitter_end: str) -> str | None:
    """Camera-relative wall -> wall from the hitter's point of view (docs/SCHEMA.md §2).
    A near-end hitter faces away from the camera (image left = their left); a far-end hitter faces
    the camera (image left = their right)."""
    if wall == "back_glass":
        return "back"
    if wall in ("side_left_of_image", "side_right_of_image") and hitter_end in ("near", "far"):
        img_left = wall == "side_left_of_image"
        return "left" if img_left == (hitter_end == "near") else "right"
    return None


def load_chunks() -> tuple[dict, list[dict]]:
    """Every planned chunk that has an answer, using the newest prompt version answered."""
    plan = json.loads((DATA / "chunks.json").read_text())
    done = []
    for c in plan["chunks"]:
        v = annotate.best_version(c)
        if v is None:
            continue
        r = json.loads(annotate.answer_path(c, v).read_text())
        done.append({**c, "end_s": c["start_s"] + c["dur_s"], "answer": r["answer"],
                     "usage": r["usage"], "version": v})
    return plan, done


def absolute_rallies(c: dict) -> list[dict]:
    off, out = c["start_s"], []
    for r in c["answer"]["rallies"]:
        hits = [{**h, "t": round(h["t"] + off, 2)} for h in r["hits"]]
        out.append({**r, "start_s": round(r["start_s"] + off, 2), "end_s": round(r["end_s"] + off, 2),
                    "serve_t": None if r["serve_t"] is None else round(r["serve_t"] + off, 2),
                    "hits": hits, "chunks": [c["id"]], "near_team": c["near_team"],
                    "_cut_start": r["start_s"] < EDGE and c["start_s"] > 0,
                    "_cut_end": r["end_s"] > c["dur_s"] - EDGE})
    return out


def stitch(a: dict, b: dict, mid: float) -> dict:
    """One rally seen by consecutive chunks a (earlier) and b. Hits are split at the middle of
    the overlap; the serve fields come from the chunk that saw the start uncut, the ending
    fields from the chunk that saw the end uncut."""
    head = a if not a["_cut_start"] or b["_cut_start"] else b
    tail = b if a["_cut_end"] or not b["_cut_end"] and b["end_s"] > a["end_s"] else a
    hits = [h for h in a["hits"] if h["t"] < mid] + [h for h in b["hits"] if h["t"] >= mid]
    r = dict(head)
    for k in ("end_s", "last_hitter", "end_reason", "out_wall", "winner_team", "end_confidence",
              "score"):
        r[k] = tail.get(k)
    r.update(hits=hits, start_s=min(a["start_s"], b["start_s"]), end_s=max(a["end_s"], b["end_s"]),
             chunks=a["chunks"] + b["chunks"], _cut_start=head["_cut_start"], _cut_end=tail["_cut_end"],
             notes=" | ".join(dict.fromkeys([a["notes"], b["notes"]])))
    return r


def merge_annotations() -> dict:
    plan, chunks = load_chunks()
    rallies: list[dict] = []
    prev = None
    for c in chunks:
        cur = absolute_rallies(c)
        if prev is not None and prev["end_s"] > c["start_s"]:       # consecutive, overlapping
            mid = (c["start_s"] + prev["end_s"]) / 2
            keep_prev, matched = [], set()
            for r in rallies:
                if r["end_s"] < c["start_s"] - 1:
                    keep_prev.append(r)
                    continue
                j = next((i for i, s in enumerate(cur) if i not in matched
                          and min(r["end_s"], s["end_s"]) - max(r["start_s"], s["start_s"]) > -1.0), None)
                if j is None:
                    keep_prev.append(r)
                else:
                    matched.add(j)
                    keep_prev.append(stitch(r, cur[j], mid))
            rallies = keep_prev + [s for i, s in enumerate(cur) if i not in matched]
        else:
            rallies += cur
        prev = c
    rallies.sort(key=lambda r: r["start_s"])

    ov = json.loads((DATA / "overview.json").read_text())
    set_starts = [ov["match_start_s"] or 0] + [x["t_s"] for x in ov["changeovers"]]
    out, flags_ct = [], Counter()
    game, last_server = 0, None
    for i, r in enumerate(rallies):
        flags = []
        near = r["near_team"]
        end_of = {near: "near", other(near): "far"}
        hits = [{"t": h["t"], "player": h["player"], "team": TEAM_OF.get(h["player"], "unknown"),
                 "shot_type": h["shot_type"], "serve_result": h["serve_result"],
                 "confidence": h["confidence"]} for h in sorted(r["hits"], key=lambda h: h["t"])]
        lh = r["last_hitter"]
        lh_team = TEAM_OF.get(lh, "unknown")
        reason, direction = r["end_reason"], None
        if reason == "out":
            direction = out_direction(r["out_wall"], end_of.get(lh_team, "unknown"))
            reason = f"out_{direction}" if direction else "unknown"
            if not direction:
                flags.append("out_wall_unresolved")
        expected = (other(lh_team) if r["end_reason"] in ERRORS
                    else lh_team if r["end_reason"] == "winner" else None)
        if expected and expected != "unknown" and r["winner_team"] != expected:
            flags.append("winner_inconsistent_with_end_reason")
        if hits and lh != "unknown" and hits[-1]["player"] != lh:
            flags.append("last_hitter_differs_from_last_hit")
        rally_hits = [h for h in hits if h["serve_result"] in ("in", "not_a_serve")]
        for h0, h1 in zip(rally_hits, rally_hits[1:]):
            if h0["team"] == h1["team"] != "unknown" and h1["serve_result"] == "not_a_serve":
                flags.append("same_team_consecutive_hits")
                break
        if any(h1["t"] - h0["t"] > 3.0 and h0["serve_result"] not in ("fault", "let")
               for h0, h1 in zip(hits, hits[1:])):
            flags.append("hit_gap_over_3s")
        if r["_cut_start"] or r["_cut_end"]:
            flags.append("cut_by_chunk_edge")
        if r["server"] != "unknown" and r["server"] != last_server:
            game += 1
            last_server = r["server"]
        flags_ct.update(flags)
        out.append({
            "id": f"r{i + 1:03d}", "start_s": r["start_s"], "end_s": r["end_s"], "serve_t": r["serve_t"],
            "set": sum(1 for s in set_starts if r["start_s"] >= s) or 1,
            "game_seq": game,
            "near_team": near, "server": r["server"], "serving_team": r["serving_team"],
            "serve_side_camera": r["serve_side"], "hits": hits, "last_hitter": lh,
            "end_reason": reason, "out_direction": direction, "out_wall_camera": r["out_wall"],
            "winner_team": r["winner_team"], "end_confidence": r.get("end_confidence"),
            "score": r["score"], "notes": r["notes"],
            "chunks": r["chunks"], "flags": flags,
        })

    changeovers, serves = [], []
    for c in chunks:
        changeovers += [{**x, "t": round(x["t"] + c["start_s"], 2), "chunk": c["id"]}
                        for x in c["answer"]["changeovers"]]
        for x in c["answer"]["serve_observations"]:
            t = round(x["t"] + c["start_s"], 2)
            if serves and serves[-1]["server"] == x["server"] and abs(serves[-1]["t"] - t) < 10:
                continue      # same observation reported by both chunks of an overlap
            serves.append({**x, "t": t, "chunk": c["id"]})
    serves.sort(key=lambda x: x["t"])

    m0 = ov["match_start_s"] or 0
    m1 = ov["match_end_s"] or max(c["end_s"] for c in chunks)
    covered = _union([(max(c["start_s"], m0), min(c["end_s"], m1)) for c in chunks])
    planned = _union([(c["start_s"], c["start_s"] + c["dur_s"]) for c in plan["chunks"]])
    usage = Counter()
    for c in chunks:
        usage.update({k: v for k, v in c["usage"].items() if k != "tool_calls"})
    summary = {
        "chunks_done": len(chunks), "chunks_planned": len(plan["chunks"]),
        "match_span_s": [m0, m1],
        "coverage_of_match_span": round(covered / (m1 - m0), 3),
        "coverage_of_planned_play": round(covered / planned, 3),
        "rallies": len(out), "hits": sum(len(r["hits"]) for r in out),
        "winners_by_team": dict(Counter(r["winner_team"] for r in out)),
        "end_reasons": dict(Counter(r["end_reason"] for r in out)),
        "flags": dict(flags_ct),
        "chunk_tokens": dict(usage),
        "frames_incomplete_chunks": [c["id"] for c in chunks if not c["answer"]["frames_complete"]],
    }
    doc = {
        "match": MATCH, "schema": "astra-annotations/1",
        "source": "GPT-6.3 Astra via pipeline/astra_annotate.py, fps 1, res 240, frames+audio; prompt "
                  "versions per chunk in chunk_versions (data/<m>/astra/prompts/)",
        "chunk_versions": {c["id"]: c["version"] for c in chunks},
        "time_basis": "source-video seconds; hit times +-0.1-0.25 s (Astra times hits from audio; "
                      "not yet snapped to onsets)",
        "conventions": {
            "players": {p["id"]: p["descriptor"].split(".")[0] for p in ov["players"]},
            "teams": {"A": ["P1", "P2"], "B": ["P3", "P4"]},
            "end_reason": "out_left/out_right/out_back = wall hit first, from the last hitter's view "
                          "(derived from the camera-relative out_wall_camera and the hitter's end)",
            "set": "ends swap only between sets in this match (overview changeovers)",
            "game_seq": "increments when the server changes; a heuristic game counter",
        },
        "summary": summary, "rallies": out, "changeovers": changeovers,
        "serve_observations": serves,
        "chunk_notes": {c["id"]: c["answer"]["notes"] for c in chunks},
    }
    (DATA / "annotations.json").write_text(json.dumps(doc, indent=1))
    return doc


def _union(spans: list[tuple[float, float]]) -> float:
    tot, cur = 0.0, None
    for a, b in sorted(s for s in spans if s[1] > s[0]):
        if cur and a <= cur[1]:
            cur[1] = max(cur[1], b)
        else:
            if cur:
                tot += cur[1] - cur[0]
            cur = [a, b]
    return tot + (cur[1] - cur[0] if cur else 0.0)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("what", nargs="?", default="all", choices=["overview", "annotations", "all"])
    a = ap.parse_args()
    if a.what in ("overview", "all"):
        d = merge_overview()
        print("overview:", [(round(s["start_s"]), round(s["end_s"]), s["near_team"])
                            for s in d["play_segments"]])
    if a.what in ("annotations", "all"):
        d = merge_annotations()
        print(json.dumps(d["summary"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
