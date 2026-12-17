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
# Who partners whom. The Astra overview assumed fixed teams; stills checked by Claude show the
# partners rotate for set 3 (from the changeover at ~3905 s: orange P1 + black P4 near, pale P3 +
# charcoal P2 far; stills at 3960, 4300, 4650, 4876-4968, 5000, 5300 s). The set-3 chunk prompts
# described the near pair as P1+P2 and the far pair as P3+P4, and the model labels hitters by end,
# so in set 3 its "P2" (near, not orange) is P4 and its "P4" (far, not pale) is P2. Team letters
# keep "A = the team with P1", which is also the near team the prompts called A.
LINEUPS = [
    {"from_s": 0.0, "teams": {"A": ["P1", "P2"], "B": ["P3", "P4"]}, "relabel": {},
     "evidence": "overview call 1 (match start)"},
    {"from_s": 3905.0, "teams": {"A": ["P1", "P4"], "B": ["P2", "P3"]},
     "relabel": {"P2": "P4", "P4": "P2"},
     "evidence": "partners rotate for set 3: source stills at 3960/4300/4650/4900/5000/5300 s"},
]


def lineup_at(t: float) -> dict:
    return [x for x in LINEUPS if t >= x["from_s"]][-1]


def team_of(player: str, t: float) -> str:
    return next((k for k, ps in lineup_at(t)["teams"].items() if player in ps), "unknown")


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
        "lineups": LINEUPS,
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
    rl = lineup_at(off)["relabel"]
    for r in c["answer"]["rallies"]:
        hits = [{**h, "t": round(h["t"] + off, 2), "player": rl.get(h["player"], h["player"])}
                for h in r["hits"]]
        out.append({**r, "server": rl.get(r["server"], r["server"]),
                    "last_hitter": rl.get(r["last_hitter"], r["last_hitter"]),
                    "start_s": round(r["start_s"] + off, 2), "end_s": round(r["end_s"] + off, 2),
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


def _game_ends_exactly(seq: tuple[str, ...]) -> bool:
    """True if this point-winner sequence is one complete padel game ending on its last point.
    4-3 ends the game (golden point: two 7-point games in this match suggest it); a 2-point lead
    at >= 4 also ends it."""
    pts = {"A": 0, "B": 0}
    for j, w in enumerate(seq):
        pts[w] += 1
        hi, lo = max(pts.values()), min(pts.values())
        done = (hi >= 4 and hi - lo >= 2) or (hi == 4 and lo == 3)
        if done:
            return j == len(seq) - 1
    return False


def game_fit(rs: list[dict]) -> list[str] | None:
    """Cheapest change of point winners that makes the rallies one valid game. Cost of changing a
    point = its end_confidence (0.5 if missing; 0 if the winner is unknown). Returns the fitted
    winners, or None when two different fits tie (no unique answer) or n is out of range."""
    pts = [r for r in rs if r["end_reason"] != "let"]
    n = len(pts)
    if not 4 <= n <= 14:
        return None
    best, best_cost, tie = None, float("inf"), False
    for mask in range(1 << n):
        seq = tuple("A" if mask >> k & 1 else "B" for k in range(n))
        if not _game_ends_exactly(seq):
            continue
        cost = sum(0.0 if r["winner_team"] not in ("A", "B")
                   else (r.get("end_confidence") or 0.5) if r["winner_team"] != w else 0.0
                   for r, w in zip(pts, seq))
        if cost < best_cost - 1e-9:
            best, best_cost, tie = seq, cost, False
        elif abs(cost - best_cost) <= 1e-9:
            tie = True
    if best is None or tie:
        return None
    fitted = iter(best)
    return [next(fitted) if r["end_reason"] != "let" else r["winner_team"] for r in rs]


def game_check(rallies: list[dict], chunks: list[dict]) -> list[dict]:
    """Group rallies into games (one server per game) and test the point winners against padel
    scoring: the game ends on the first point where a team has >= 4 points and a 2-point lead
    (advantage scoring; `golden_ok` if instead it ends 4-3 under golden point). A game whose
    point winners do not fit is evidence of wrong winners, a missed rally, or a wrong server.
    Games touching a gap between answered chunks are `incomplete`."""
    spans = [(c["start_s"], c["end_s"]) for c in chunks]

    def covered(a: float, b: float) -> bool:
        return any(s <= a and b <= e for s, e in spans) or all(
            any(s <= t <= e for s, e in spans) for t in (a, (a + b) / 2, b))

    games, cur = [], None
    for r in rallies:
        if r["server"] == "unknown":
            if cur:
                cur["rallies"].append(r)
            continue
        if cur is None or r["server"] != cur["server"] or r["set"] != cur["rallies"][-1]["set"]:
            cur = {"server": r["server"], "rallies": []}
            games.append(cur)
        cur["rallies"].append(r)
    out = []
    for i, g in enumerate(games):
        rs = g["rallies"]
        pts = {"A": 0, "B": 0}
        verdict, ended_at = None, None
        for j, r in enumerate(rs):
            w = r["winner_team"]
            if r["end_reason"] == "let":
                continue
            if w not in pts:
                verdict = "unknown_winner"
                break
            pts[w] += 1
            hi, lo = max(pts.values()), min(pts.values())
            if hi >= 4 and hi - lo >= 2 and ended_at is None:
                ended_at = j
        n = len(rs)
        if verdict is None:
            hi, lo = max(pts.values()), min(pts.values())
            if ended_at == n - 1:
                verdict = "valid"
            elif ended_at is not None:
                verdict = "too_many_points"
            elif hi == 4 and lo == 3:
                verdict = "golden_ok"
            else:
                verdict = "too_few_points"
        team = team_of(g["server"], rs[0]["start_s"])
        prev_team = team_of(games[i - 1]["server"], games[i - 1]["rallies"][0]["start_s"]) if i else None
        complete = covered(rs[0]["start_s"] - 20, rs[-1]["end_s"] + 20) and 0 < i < len(games) - 1
        fit = game_fit(rs) if complete and verdict not in ("valid", "golden_ok") else None
        if fit:
            for r, w in zip(rs, fit):
                if w != r["winner_team"]:
                    r["winner_team_game_fit"] = w
                    r["flags"].append("winner_conflicts_game_scoring")
        out.append({
            "seq": i + 1, "server": g["server"], "serving_team": team,
            "start_s": rs[0]["start_s"], "end_s": rs[-1]["end_s"], "rallies": [r["id"] for r in rs],
            "points": pts, "last_point_winner": rs[-1]["winner_team"],
            "verdict": verdict if complete else f"incomplete ({verdict})",
            "fit_changes": sum(1 for r in rs if "winner_team_game_fit" in r),
            "same_team_served_previous_game": prev_team == team,
        })
    return out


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
    out = []
    for i, r in enumerate(rallies):
        flags = []
        near = r["near_team"]
        end_of = {near: "near", other(near): "far"}
        hits = [{"t": h["t"], "player": h["player"], "team": team_of(h["player"], r["start_s"]),
                 "shot_type": h["shot_type"], "serve_result": h["serve_result"],
                 "confidence": h["confidence"]} for h in sorted(r["hits"], key=lambda h: h["t"])]
        lh = r["last_hitter"]
        lh_team = team_of(lh, r["start_s"])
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
        out.append({
            "id": f"r{i + 1:03d}", "start_s": r["start_s"], "end_s": r["end_s"], "serve_t": r["serve_t"],
            "set": sum(1 for s in set_starts if r["start_s"] >= s) or 1,
            "game_seq": None,
            "near_team": near, "server": r["server"], "serving_team": r["serving_team"],
            "serve_side_camera": r["serve_side"], "hits": hits, "last_hitter": lh,
            "end_reason": reason, "out_direction": direction, "out_wall_camera": r["out_wall"],
            "winner_team": r["winner_team"], "end_confidence": r.get("end_confidence"),
            "score": r["score"], "notes": r["notes"],
            "chunks": r["chunks"], "flags": flags,
        })

    games = game_check(out, chunks)
    for g in games:
        for rid in g["rallies"]:
            next(r for r in out if r["id"] == rid)["game_seq"] = g["seq"]
    changeovers, serves = [], []
    for c in chunks:
        changeovers += [{**x, "t": round(x["t"] + c["start_s"], 2), "chunk": c["id"]}
                        for x in c["answer"]["changeovers"]]
        for x in c["answer"]["serve_observations"]:
            t = round(x["t"] + c["start_s"], 2)
            x = {**x, "server": lineup_at(c["start_s"])["relabel"].get(x["server"], x["server"])}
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
        "flags": dict(Counter(f for r in out for f in r["flags"])),
        "chunk_tokens": dict(usage),
        "frames_incomplete_chunks": [c["id"] for c in chunks if not c["answer"]["frames_complete"]],
        "games": len(games),
        "game_verdicts": dict(Counter(g["verdict"] for g in games)),
        "games_same_team_serving_twice": sum(g["same_team_served_previous_game"] for g in games),
        "winners_changed_by_game_fit": sum(g["fit_changes"] for g in games),
    }
    doc = {
        "match": MATCH, "schema": "astra-annotations/1",
        "source": "GPT-6.3 Astra via pipeline/astra_annotate.py, fps 1, res 240, frames+audio; prompt "
                  "versions per chunk in chunk_versions (data/<m>/astra/prompts/)",
        "chunk_versions": {c["id"]: c["version"] for c in chunks},
        "time_basis": "source-video seconds; hit times are Astra's own (+-0.1-0.25 s, fps 1 + audio), "
                      "deliberately NOT snapped to local audio onsets (hall-wide 8 kHz audio: "
                      "onsets do not track this court); refine later in fusion from visual ball "
                      "direction changes. hits[].confidence is Astra's confidence in the player id",
        "conventions": {
            "players": {p["id"]: p["descriptor"].split(".")[0] for p in ov["players"]},
            "teams": "per set, see lineups: A = the team with P1 (sets 1-2: P1+P2; set 3: P1+P4)",
            "end_reason": "out_left/out_right/out_back = wall hit first, from the last hitter's view "
                          "(derived from the camera-relative out_wall_camera and the hitter's end)",
            "set": "ends swap only between sets in this match (overview changeovers)",
            "game_seq": "index into games[]: a game = consecutive rallies with the same server",
            "games": "verdict = whether the point winners fit padel game scoring (a plausibility "
                     "check on winner_team); incomplete = touches unannotated time",
            "winner_team_game_fit": "present only where the cheapest unique change of point winners "
                                    "(cost = end_confidence) that makes the game valid differs from "
                                    "Astra's winner_team; a suggestion, not ground truth",
        },
        "lineups": LINEUPS,
        "summary": summary, "rallies": out, "changeovers": changeovers,
        "games": games,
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
