"""Deterministic merge of cached Astra answers into clean JSON (no Astra calls, zero credits).

  overview     work/<m>/astra/overview_*.json                -> data/<m>/astra/overview.json
  annotations  work/<m>/astra/chunk_cNN_vV.json + chunks.json -> data/<m>/astra/annotations.json

Usage: .venv/bin/python pipeline/astra_merge.py [overview|annotations|all] [--match M]

All output times are source-video seconds (the proxy shares the source timeline).

Chunk boundaries (consecutive chunks overlap by a few seconds, so a rally near a cut is seen by
two calls, often differently):
  1. Rallies of the two chunks near the overlap are paired when their spans overlap or lie within
     RALLY_TOL of each other (one call's times can be off by several seconds), best pairs first
     (span overlap + time-matched hits).
  2. A pair becomes ONE rally with a single owner: the call that saw it furthest from its own
     chunk edges. Its fields and hits are used; serve fields come from the other call only when
     the owner's start was cut by its edge, ending fields only when its end was.
  3. Hits of the two calls are matched by TIME (within HIT_TOL, order kept, by dynamic
     programming), not split at the middle of the overlap. Agreeing pairs keep both chunks as sources. Disagreeing pairs keep the
     better-placed call's player and list the other as an alternative, both with lower
     confidence. A hit that only one call reports while the other call also saw that moment
     reliably is kept with lower confidence; one in the other call's edge zone is dropped, and so
     is any hit before the rally's serve.
  4. An unpaired rally that touches its chunk edge (a fragment) is dropped when the neighbouring
     chunk saw that time with margin, whether or not the neighbour reports anything there.
Rally ids are kept from the previous annotations.json where a rally still exists (matched by
time), so downstream references and overrides stay valid; dropped ids are not reused.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import astra_annotate as annotate  # noqa: E402
import astra_job as J  # noqa: E402
import config as C  # noqa: E402
import artefacts  # noqa: E402
import lineup_rules  # noqa: E402
import match_cli  # noqa: E402
import jsonio  # noqa: E402


OVERVIEW_STEP = 12.5     # s between overview frames (fps 0.08): pad play segments by one step

EDGE = 1.5         # s; a rally start/end or hit this close to a chunk cut was probably cut by it
RALLY_TOL = 4.0    # s; two calls' rallies this far apart (or overlapping) may be the same rally
HIT_TOL = 1.2      # s; two calls' hits this close in time may be the same contact
SERVE_TOL = 0.6    # s; a hit this much before the serve contact (a two-call mean) still counts
PLAYER_PENALTY = 0.3  # s-equivalent cost of pairing two hits whose calls name different hitters
COVER_MARGIN = 2.0  # s; a neighbour "saw" a fragment if its window extends this far beyond it
DISAGREE_FACTOR = 0.5   # confidence multiplier when two calls name different hitters
SINGLE_FACTOR = 0.7     # ... when only one of two calls that saw the moment reports the hit
ERRORS = {"out", "net", "forced_error", "unforced_error", "double_fault"}
SERVE_FIELDS = ("start_s", "serve_t", "server", "serving_team", "serve_side")
END_FIELDS = ("end_s", "last_hitter", "end_reason", "out_wall", "winner_team", "end_confidence", "score")


# ----------------------------------------------------------------------------- overview
def merge_overview(m: annotate.Match, write: bool = True) -> dict:
    tags = C.load(m.id).get("astra", {}).get("overview_parts") or \
        sorted(p.stem for p in m.answers.glob("overview_*.json"))
    parts = [json.loads((m.answers / f"{p}.json").read_text()) for p in tags]
    bad = [f"{t} ({p.get('status')})" for t, p in zip(tags, parts) if not annotate.overview_usable(p)]
    if bad:
        raise J.AstraJobError(f"overview: unusable answers, not merged: {', '.join(bad)}. Check them by hand.")
    parts.sort(key=lambda p: p["offset_s"])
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
    v = parts[0]["view"]
    spans = ", ".join(f"{p['offset_s'] + p['view']['start']:g}-{p['offset_s'] + p['view']['end']:g} s" for p in parts)
    teams: dict = {}
    for p in first["players"]:
        teams.setdefault(p["team"], []).append(p["id"])
    doc = {
        "match": m.id,
        "source": f"astra overview, {len(parts)} calls ({spans}), fps {v['fps']:g}, res {v['res']}, "
                  f"{'+'.join(v['modalities'])}{' only' if len(v['modalities']) == 1 else ''}",
        "time_basis": f"source seconds; overview times are +-{1 / v['fps']:g} s (one frame step)",
        "players": first["players"],
        "teams": {k: sorted(x) for k, x in sorted(teams.items())},
        "lineups": lineup_rules.lineups(m.id),
        "lineups_source": "pipeline/config.py lineups(): players.json line-ups, boundaries at the "
                          "canonical changeover ends (match_config.json changeovers)",
        "warmup_end_s": first["warmup_end_s"],
        "match_start_s": first["match_start_s"],
        "match_end_s": match_end,
        "periods": merged,
        "changeovers": sorted(changeovers, key=lambda c: c["t_s"]),
        "play_segments": play,
        "structure": structure,
        "notes": notes,
    }
    if write:
        jsonio.write_json(artefacts.artefact(m.id, "overview"), doc)
    return doc


# ----------------------------------------------------------------------------- annotations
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


def answer_relabel(m: annotate.Match, c: dict, version: str, lus: list[dict]) -> dict:
    """How to read one chunk answer's ids. The model names hitters with the ids its prompt listed
    for each end. If the prompt's lists differ from the real line-up at that chunk (fixed_teams
    prompts after a partner rotation), map them: per end, a player listed and really there keeps
    the id; the one remaining listed id maps to the one remaining real player. Team letters map
    prompt near/far team -> real near/far team. Returns {"players", "teams", "near_team",
    "issues"}."""
    pp = annotate.prompt_players(m, c, version)
    mid = c["start_s"] + c["dur_s"] / 2
    lu = lineup_rules.lineup_at(lus, mid)
    near = lu["near"] or c["near_team"]
    real = {"near": list(lu["teams"].get(near, [])), "far": list(lu["teams"].get(lineup_rules.opponent_or_unknown(near), []))}
    players, issues = {}, []
    for end in ("near", "far"):
        said, there = pp[end], real[end]
        for p in said:
            if p in there:
                players[p] = p
        rest_s = [p for p in said if p not in there]
        rest_t = [p for p in there if p not in said]
        if len(rest_s) == 1 and len(rest_t) == 1:
            players[rest_s[0]] = rest_t[0]
        elif rest_s:
            issues.append(f"{end}: prompt listed {said}, line-up has {there}: ids not mapped")
    if lineup_rules.straddles(lus, c["start_s"], c["start_s"] + c["dur_s"], lineup_rules.changeovers(m.id)):
        issues.append("chunk straddles a line-up change: ids after the change are unreliable")
    teams = {pp["near_team"]: near, pp["far_team"]: lineup_rules.opponent_or_unknown(near)}
    return {"players": {k: v for k, v in players.items() if k != v}, "teams": teams, "near_team": near,
            "issues": issues}


def load_chunks(m: annotate.Match, lus: list[dict]) -> tuple[dict, list[dict]]:
    """Every planned chunk with a usable answer (newest prompt version), with its id relabel."""
    plan = json.loads(artefacts.artefact(m.id, "chunks").read_text())
    done = []
    for c in plan["chunks"]:
        v = annotate.best_version(m, c)
        if v is None:
            continue
        r = m.index.read(annotate.answer_path(m, c, v))
        done.append({**c, "end_s": c["start_s"] + c["dur_s"], "answer": r["answer"],
                     "usage": r["usage"], "version": v, "relabel": answer_relabel(m, c, v, lus)})
    # which edges are cuts (an overlapping neighbour exists): a chunk start at a play-segment start
    # is not a cut
    for a, b in zip(done, done[1:]):
        if a["end_s"] > b["start_s"]:
            a["cut_after"], b["cut_before"] = True, True
    return plan, done


def edge_margin(t0: float, t1: float, c: dict) -> float:
    """Distance of [t0, t1] from the cut edges of chunk c (inf when neither edge is a cut)."""
    d = [t0 - c["start_s"]] if c.get("cut_before") else []
    d += [c["end_s"] - t1] if c.get("cut_after") else []
    return min(d) if d else float("inf")


def reliable(t: float, c: dict) -> bool:
    """True if chunk c saw time t away from its cut edges (EDGE)."""
    return c["start_s"] <= t <= c["end_s"] and edge_margin(t, t, c) >= EDGE


def absolute_rallies(c: dict) -> list[dict]:
    off, out = c["start_s"], []
    rl = c["relabel"]
    pm, tm = rl["players"], rl["teams"]

    def P(p):
        return pm.get(p, p)

    def T(t):
        return tm.get(t, t)
    for r in c["answer"]["rallies"]:
        hits = [{**h, "t": round(h["t"] + off, 2), "player": P(h["player"]), "chunk": c["id"]}
                for h in r["hits"]]
        a = {**r, "server": P(r["server"]), "last_hitter": P(r["last_hitter"]),
             "serving_team": T(r["serving_team"]), "winner_team": T(r["winner_team"]),
             "start_s": round(r["start_s"] + off, 2), "end_s": round(r["end_s"] + off, 2),
             "serve_t": None if r["serve_t"] is None else round(r["serve_t"] + off, 2),
             "hits": hits, "chunks": [c["id"]], "near_team": rl["near_team"], "owner": c["id"],
             "_chunk": c, "overlap": None}
        a["_cut_start"] = r["start_s"] < EDGE and bool(c.get("cut_before"))
        a["_cut_end"] = r["end_s"] > c["dur_s"] - EDGE and bool(c.get("cut_after"))
        out.append(a)
    return out


def match_hits(ha: list[dict], hb: list[dict]) -> list[tuple[int, int]]:
    """Order-preserving alignment of two calls' hits (both sorted by time): pairs within HIT_TOL,
    maximising the sum of (HIT_TOL - |dt| - PLAYER_PENALTY if the hitters differ). Dynamic
    programming, so one call's systematic offset (0.5-1 s between calls here) cannot make a
    greedy closest-first choice steal the neighbour's partner."""
    n, k = len(ha), len(hb)
    best = [[0.0] * (k + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(k - 1, -1, -1):
            v = max(best[i + 1][j], best[i][j + 1])
            dt = abs(ha[i]["t"] - hb[j]["t"])
            if dt <= HIT_TOL:
                gain = HIT_TOL - dt - (PLAYER_PENALTY if ha[i]["player"] != hb[j]["player"] else 0.0)
                if gain > 0:
                    v = max(v, gain + best[i + 1][j + 1])
            best[i][j] = v
    pairs, i, j = [], 0, 0
    while i < n and j < k:
        dt = abs(ha[i]["t"] - hb[j]["t"])
        gain = HIT_TOL - dt - (PLAYER_PENALTY if ha[i]["player"] != hb[j]["player"] else 0.0)
        if dt <= HIT_TOL and gain > 0 and abs(best[i][j] - (gain + best[i + 1][j + 1])) < 1e-9:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif abs(best[i][j] - best[i + 1][j]) < 1e-9:
            i += 1
        else:
            j += 1
    return pairs


def _span_gap(r: dict, s: dict) -> float:
    return max(r["start_s"], s["start_s"]) - min(r["end_s"], s["end_s"])


def merge_hits(own: dict, oth: dict, span: tuple[float, float]) -> tuple[list[dict], dict]:
    """Hits of one rally seen by two calls (see the module docstring, step 3)."""
    co, cx = own["_chunk"], oth["_chunk"]
    ho = sorted(own["hits"], key=lambda h: h["t"])
    hx = sorted(oth["hits"], key=lambda h: h["t"])
    pairs = match_hits(ho, hx)
    stats = Counter()
    out = []
    mo, mx = {i for i, _ in pairs}, {j for _, j in pairs}
    for i, j in pairs:
        a, b = ho[i], hx[j]
        # the better-placed call names the hitter
        pa, pb = edge_margin(a["t"], a["t"], co), edge_margin(b["t"], b["t"], cx)
        first, second = (a, b) if pa >= pb else (b, a)
        h = {**first, "t": round((a["t"] + b["t"]) / 2, 2), "sources": [a["chunk"], b["chunk"]]}
        if a["player"] == b["player"]:
            h["confidence"] = max(a["confidence"], b["confidence"])
            h["overlap"] = "agree"
            stats["agree"] += 1
        else:
            h["confidence"] = round(first["confidence"] * DISAGREE_FACTOR, 2)
            h["alternatives"] = [{"player": second["player"], "shot_type": second["shot_type"],
                                  "serve_result": second["serve_result"], "chunk": second["chunk"],
                                  "confidence": round(second["confidence"] * DISAGREE_FACTOR, 2)}]
            h["overlap"] = "disagree"
            stats["disagree"] += 1
        out.append(h)
    for hits, matched, mine, theirs, owner in ((ho, mo, co, cx, True), (hx, mx, cx, co, False)):
        for i, h in enumerate(hits):
            if i in matched:
                continue
            if not owner and (not reliable(h["t"], mine) or not span[0] - 0.5 <= h["t"] <= span[1] + 0.5):
                stats["dropped_edge"] += 1
                continue
            if reliable(h["t"], theirs):     # the other call saw this moment too and reports no contact
                h = {**h, "confidence": round(h["confidence"] * SINGLE_FACTOR, 2), "overlap": "single"}
                stats["single"] += 1
            out.append({**h, "sources": [h["chunk"]]})
    out.sort(key=lambda h: h["t"])
    return out, dict(stats)


def merge_pair(r: dict, s: dict) -> dict:
    """One rally seen by two calls -> one rally (module docstring, step 2)."""
    mr = edge_margin(r["start_s"], r["end_s"], r["_chunk"])
    ms = edge_margin(s["start_s"], s["end_s"], s["_chunk"])
    own, oth = (r, s) if (mr, len(r["hits"])) >= (ms, len(s["hits"])) else (s, r)
    out = dict(own)
    if own["_cut_start"] and not oth["_cut_start"]:
        out.update({k: oth.get(k) for k in SERVE_FIELDS})
        out["_cut_start"] = False
    if own["_cut_end"] and not oth["_cut_end"]:
        out.update({k: oth.get(k) for k in END_FIELDS})
        out["_cut_end"] = False
    hits, stats = merge_hits(own, oth, (out["start_s"], out["end_s"]))
    if out["serve_t"] is not None:        # nothing before the serve belongs to the point
        n0 = len(hits)
        hits = [h for h in hits if h["t"] >= out["serve_t"] - SERVE_TOL]
        if len(hits) < n0:
            stats["dropped_before_serve"] = n0 - len(hits)
    if hits:
        out["start_s"] = min(out["start_s"], hits[0]["t"])
        out["end_s"] = max(out["end_s"], hits[-1]["t"])
    out.update(hits=hits, chunks=sorted({*r["chunks"], *s["chunks"]}), owner=own["owner"],
               notes=" | ".join(dict.fromkeys([own["notes"], oth["notes"]])),
               overlap={"chunks": sorted({*r["chunks"], *s["chunks"]}), "owner": own["owner"],
                        "other_span": [oth["start_s"], oth["end_s"]], **stats})
    return out


def stitch_boundary(prev: list[dict], cur: list[dict], ca: dict, cb: dict, dropped: list) -> tuple[list, list]:
    """Rallies of chunk ca (already merged list `prev`) and of the next chunk cb (`cur`) around
    their overlap -> (prev, cur) with pairs merged into prev and fragments removed."""
    near_a = [i for i, r in enumerate(prev) if ca["id"] in r["chunks"] and r["end_s"] > cb["start_s"] - RALLY_TOL]
    near_b = [j for j, s in enumerate(cur) if s["start_s"] < ca["end_s"] + RALLY_TOL]
    cand = []
    for i in near_a:
        for j in near_b:
            r, s = prev[i], cur[j]
            gap = _span_gap(r, s)
            if gap > RALLY_TOL:
                continue
            nm = len(match_hits(sorted(r["hits"], key=lambda h: h["t"]), sorted(s["hits"], key=lambda h: h["t"])))
            cand.append((-gap + nm, i, j))
    used_a, used_b = set(), set()
    for _, i, j in sorted(cand, reverse=True):
        if i in used_a or j in used_b:
            continue
        used_a.add(i)
        used_b.add(j)
        prev[i] = merge_pair(prev[i], cur[j])
    keep_prev = []
    for i, r in enumerate(prev):
        if i in near_a and i not in used_a and r["_cut_end"] and ca["id"] in r["chunks"] \
                and cb["start_s"] <= r["start_s"] - COVER_MARGIN:
            dropped.append(_dropped(r, f"fragment cut by the end of {ca['id']}; {cb['id']} saw "
                                       f"{r['start_s']:.1f}-{r['end_s']:.1f} s and reports no rally there"))
            continue
        keep_prev.append(r)
    keep_cur = []
    for j, s in enumerate(cur):
        if j in used_b:
            continue
        if j in near_b and s["_cut_start"] and ca["end_s"] >= s["end_s"] + COVER_MARGIN:
            dropped.append(_dropped(s, f"fragment cut by the start of {cb['id']}; {ca['id']} saw "
                                       f"{s['start_s']:.1f}-{s['end_s']:.1f} s and reports no rally there"))
            continue
        keep_cur.append(s)
    return keep_prev, keep_cur


def _dropped(r: dict, why: str) -> dict:
    return {"chunk": r["owner"], "start_s": r["start_s"], "end_s": r["end_s"],
            "hits": [{"t": h["t"], "player": h["player"]} for h in r["hits"]],
            "winner_team": r["winner_team"], "reason": why}


def stable_ids(rallies: list[dict], previous: dict | None) -> tuple[list[str], dict]:
    """Ids from the previous annotations.json for rallies that still exist (best time overlap,
    one to one); new rallies get ids after the highest one ever used. Without a previous file:
    r001.. in time order."""
    if not previous or not previous.get("rallies"):
        return [f"r{i + 1:03d}" for i in range(len(rallies))], {"reused": len(rallies), "dropped": [], "new": []}
    old = previous["rallies"]
    cand = []
    for i, r in enumerate(rallies):
        for o in old:
            ov = min(r["end_s"], o["end_s"]) - max(r["start_s"], o["start_s"])
            if ov > -0.5:
                cand.append((ov, i, o["id"]))
    ids: dict[int, str] = {}
    taken = set()
    for ov, i, oid in sorted(cand, reverse=True):
        if i in ids or oid in taken:
            continue
        ids[i] = oid
        taken.add(oid)
    used = [int(o["id"][1:]) for o in old] + [int(x[1:]) for x in previous.get("summary", {}).get("ids", {}).get("retired", [])]
    nxt = max(used, default=0) + 1
    new = []
    for i in range(len(rallies)):
        if i not in ids:
            ids[i] = f"r{nxt:03d}"
            new.append(ids[i])
            nxt += 1
    dropped = sorted(o["id"] for o in old if o["id"] not in taken)
    retired = sorted(set(previous.get("summary", {}).get("ids", {}).get("retired", [])) | set(dropped))
    return [ids[i] for i in range(len(rallies))], {"dropped": dropped, "new": new, "retired": retired}


def game_ends_exactly(seq: tuple[str, ...]) -> bool:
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
        if not game_ends_exactly(seq):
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



def game_check(rallies: list[dict], chunks: list[dict], lus: list[dict]) -> list[dict]:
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
        team = lineup_rules.team_of(lus, g["server"], rs[0]["start_s"])
        prev_team = lineup_rules.team_of(lus, games[i - 1]["server"], games[i - 1]["rallies"][0]["start_s"]) if i else None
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



def set_starts(m: annotate.Match, ov: dict) -> list[float]:
    """Set start times: match start, then each canonical changeover flagged as a set break
    (match_config.json changeovers; ends also change within sets, so not every changeover is one)."""
    cos = lineup_rules.changeovers(m.id)
    return [ov.get("match_start_s") or 0.0] + [c["t_from"] for c in cos if c.get("set_break")]


def merge_annotations(m: annotate.Match, write: bool = True, previous: dict | None = None) -> dict:
    """Merge every usable chunk answer. `previous` (default: the current annotations.json) only
    supplies rally ids; pass {} for fresh ids."""
    lus = lineup_rules.lineups(m.id)
    plan, chunks = load_chunks(m, lus)
    if previous is None:
        p = artefacts.artefact(m.id, "annotations")
        previous = json.loads(p.read_text()) if p.exists() else {}
    rallies: list[dict] = []
    dropped: list[dict] = []
    prev = None
    for c in chunks:
        cur = absolute_rallies(c)
        if prev is not None and prev["end_s"] > c["start_s"]:       # consecutive, overlapping
            rallies, cur = stitch_boundary(rallies, cur, prev, c, dropped)
        rallies += cur
        prev = c
    rallies.sort(key=lambda r: r["start_s"])

    ov = json.loads(artefacts.artefact(m.id, "overview").read_text())
    sets = set_starts(m, ov)
    ids, id_info = stable_ids(rallies, previous)
    out = []
    for rid, r in zip(ids, rallies):
        flags = []
        near = r["near_team"]
        end_of = {near: "near", lineup_rules.opponent_or_unknown(near): "far"}
        hits = []
        for h in sorted(r["hits"], key=lambda h: h["t"]):
            team = lineup_rules.team_of(lus, h["player"], r["start_s"])
            x = {"t": h["t"], "player": h["player"], "team": team, "shot_type": h["shot_type"],
                 "serve_result": h["serve_result"], "confidence": h["confidence"],
                 "sources": h.get("sources", [h["chunk"]])}
            if h.get("overlap"):
                x["overlap"] = h["overlap"]
            if h.get("alternatives"):
                x["alternatives"] = [{**a, "team": lineup_rules.team_of(lus, a["player"], r["start_s"])}
                                     for a in h["alternatives"]]
            hits.append(x)
        lh = r["last_hitter"]
        lh_team = lineup_rules.team_of(lus, lh, r["start_s"])
        reason, direction = r["end_reason"], None
        if reason == "out":
            direction = out_direction(r["out_wall"], end_of.get(lh_team, "unknown"))
            reason = f"out_{direction}" if direction else "unknown"
            if not direction:
                flags.append("out_wall_unresolved")
        expected = (lineup_rules.opponent_or_unknown(lh_team) if r["end_reason"] in ERRORS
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
        if any(h.get("overlap") == "disagree" for h in hits):
            flags.append("chunks_disagree_on_hitter")
        if r["_chunk"]["relabel"]["issues"]:
            flags.append("ids_unmapped")
        rec = {
            "id": rid, "start_s": r["start_s"], "end_s": r["end_s"], "serve_t": r["serve_t"],
            "set": sum(1 for s in sets if r["start_s"] >= s) or 1,
            "game_seq": None,
            "near_team": near, "server": r["server"], "serving_team": r["serving_team"],
            "serve_side_camera": r["serve_side"], "hits": hits, "last_hitter": lh,
            "end_reason": reason, "out_direction": direction, "out_wall_camera": r["out_wall"],
            "winner_team": r["winner_team"], "end_confidence": r.get("end_confidence"),
            "score": r["score"], "notes": r["notes"],
            "chunks": r["chunks"], "flags": flags,
        }
        if r.get("overlap"):
            rec["overlap"] = r["overlap"]
        out.append(rec)

    games = game_check(out, chunks, lus)
    by_id = {r["id"]: r for r in out}
    for g in games:
        for rid in g["rallies"]:
            by_id[rid]["game_seq"] = g["seq"]
    changeovers, serves = [], []
    for c in chunks:
        pm = c["relabel"]["players"]
        tm = c["relabel"]["teams"]
        changeovers += [{**x, "near_team_after": tm.get(x.get("near_team_after"), x.get("near_team_after")),
                         "t": round(x["t"] + c["start_s"], 2), "chunk": c["id"]}
                        for x in c["answer"]["changeovers"]]
        for x in c["answer"]["serve_observations"]:
            t = round(x["t"] + c["start_s"], 2)
            x = {**x, "server": pm.get(x["server"], x["server"])}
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
    ovl = Counter()
    for r in out:
        for h in r["hits"]:
            if h.get("overlap") in ("agree", "disagree"):
                ovl["pairs"] += 1
                ovl["same_player"] += h["overlap"] == "agree"
                ovl["same_team"] += h["overlap"] == "agree" or h["alternatives"][0]["team"] == h["team"]
            elif h.get("overlap") == "single":
                ovl["one_call_only"] += 1
    summary = {
        "chunks_done": len(chunks), "chunks_planned": len(plan["chunks"]),
        "chunks_missing": [c["id"] for c in plan["chunks"] if c["id"] not in {x["id"] for x in chunks}],
        "match_span_s": [m0, m1],
        "coverage_of_match_span": round(covered / (m1 - m0), 3),
        "coverage_of_planned_play": round(covered / planned, 3),
        "rallies": len(out), "hits": sum(len(r["hits"]) for r in out),
        "winners_by_team": dict(Counter(r["winner_team"] for r in out)),
        "end_reasons": dict(Counter(r["end_reason"] for r in out)),
        "flags": dict(Counter(f for r in out for f in r["flags"])),
        "chunk_tokens": dict(usage),
        "frames_incomplete_chunks": [c["id"] for c in chunks if not c["answer"]["frames_complete"]],
        "overlap_self_agreement": {
            **dict(ovl), "player_agreement": round(ovl["same_player"] / ovl["pairs"], 3) if ovl["pairs"] else None,
            "team_agreement": round(ovl["same_team"] / ovl["pairs"], 3) if ovl["pairs"] else None,
            "note": "the only repeat measurement of Astra: hits in chunk overlaps reported by both "
                    "calls (pairs), by one call while the other saw the moment (one_call_only)"},
        "rallies_merged_across_chunks": sum(1 for r in out if r.get("overlap")),
        "fragments_dropped": len(dropped),
        "ids": id_info,
        "relabelled_chunks": {c["id"]: c["relabel"]["players"] for c in chunks if c["relabel"]["players"]},
        "games": len(games),
        "game_verdicts": dict(Counter(g["verdict"] for g in games)),
        "games_same_team_serving_twice": sum(g["same_team_served_previous_game"] for g in games),
        "winners_changed_by_game_fit": sum(g["fit_changes"] for g in games),
    }
    doc = {
        "match": m.id, "schema": "astra-annotations/1",
        "source": "GPT-6.3 Astra via pipeline/astra_annotate.py, fps 1, res 240, frames+audio; prompt "
                  "versions per chunk in chunk_versions (data/<m>/astra/prompts/); merged by "
                  "pipeline/astra_merge.py",
        "chunk_versions": {c["id"]: c["version"] for c in chunks},
        "time_basis": "source-video seconds; hit times are Astra's own (+-0.1-0.25 s, fps 1 + audio), "
                      "deliberately NOT snapped to local audio onsets (hall-wide 8 kHz audio: "
                      "onsets do not track this court); refine later in fusion from visual ball "
                      "direction changes. A hit seen by two calls has the mean of their times",
        "conventions": {
            "players": {p["id"]: p["descriptor"].split(".")[0] for p in ov["players"]},
            "teams": "per line-up (see lineups, from players.json): A = the team with P1",
            "ids": "player ids are the real players: answers from prompts that listed the wrong "
                   "players for an end (fixed_teams prompts after a partner rotation) are relabelled "
                   "(summary.relabelled_chunks)",
            "end_reason": "out_left/out_right/out_back = wall hit first, from the last hitter's view "
                          "(derived from the camera-relative out_wall_camera and the hitter's end)",
            "set": "1 + set-break changeovers before the rally (match_config.json changeovers)",
            "hits[].confidence": "Astra's confidence in the player id, lowered x0.5 where two calls "
                                 "disagree (hits[].alternatives holds the other call's hitter) and "
                                 "x0.7 where only one of two calls that saw the moment reports it",
            "hits[].sources": "chunk ids that reported this contact; hits[].overlap = agree | "
                              "disagree | single for contacts inside a chunk overlap",
            "overlap": "rallies seen by two calls: owner = the call whose fields are used, counts of "
                       "agreeing/disagreeing/single hits",
            "game_seq": "index into games[]: a game = consecutive rallies with the same server",
            "games": "verdict = whether the point winners fit padel game scoring (a plausibility "
                     "check on winner_team); incomplete = touches unannotated time",
            "winner_team_game_fit": "present only where the cheapest unique change of point winners "
                                    "(cost = end_confidence) that makes the game valid differs from "
                                    "Astra's winner_team; a suggestion, not ground truth",
        },
        "lineups": [{**lu, "relabel": _lineup_relabel(lu, chunks)} for lu in lus],
        "summary": summary, "rallies": out, "changeovers": changeovers,
        "games": games,
        "serve_observations": serves,
        "dropped_fragments": dropped,
        "chunk_notes": {c["id"]: c["answer"]["notes"] for c in chunks},
    }
    if write:
        jsonio.write_json(artefacts.artefact(m.id, "annotations"), doc)
    return doc


def _lineup_relabel(lu: dict, chunks: list[dict]) -> dict:
    """The id map applied to the answers of the chunks in this line-up (kept for readers of the
    older format, where the relabel was a property of the line-up)."""
    out: dict = {}
    for c in chunks:
        mid = c["start_s"] + c["dur_s"] / 2
        if lu["from_s"] <= mid and (lu.get("to_s") is None or mid < lu["to_s"]):
            out.update(c["relabel"]["players"])
    return out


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


@J.cli_errors
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", nargs="?", default="all", choices=["overview", "annotations", "all"])
    match_cli.add_match_arg(ap)
    a = ap.parse_args()
    m = annotate.Match(match_cli.match_arg(a))
    if a.what in ("overview", "all"):
        d = merge_overview(m)
        print("overview:", [(round(s["start_s"]), round(s["end_s"]), s["near_team"])
                            for s in d["play_segments"]])
    if a.what in ("annotations", "all"):
        d = merge_annotations(m)
        print(json.dumps(d["summary"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
