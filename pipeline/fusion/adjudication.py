"""Step 5b: adjudication, targeted Astra answers to the score model's open questions
(data/<m>/astra/adjudication.json, written by pipeline/astra_adjudicate.py merge).

`read_answers` turns the file into per-rally answers; `apply` folds them into the rallies'
winner evidence. The file's sections are named after the questions astra_adjudicate.py asked
(ADJ_* below); cached Astra answers are kept forever, so this reader keeps that format."""
from __future__ import annotations

import re

from .common import r3

# adjudication.json sections (astra_adjudicate.py): round 1 questions, round 2 re-checks
ADJ_WINNER_SECTIONS = (("q1_set1_game2_winners", "q1"), ("q3_real_points", "q3"))   # (key, note tag)
ADJ_ROUND2_SECTION = "round2"
ADJ_NO_MISSED_SECTION = "q2_missing_points"
# adjudication round 2 (whole-rally re-checks at 2.5 fps): an ordinary winner source, calibrated by EM
# like astra/endings/ball (round 1 keeps its stated confidence). A lob / glass ending stated below
# 0.75 is shrunk towards 0.5: at 2.5 fps a bounce-then-glass and a glass-first ending look the same.
ADJ_R2_WEAK_CONF = 0.75
ADJ_R2_WEAK_HOW = re.compile(r"\blob|glass", re.I)
ADJ_R2_WEAK_SHRINK = 0.5
ADJ_REAL_SKIP = 0.01    # an adjudicated real point: q_skip = 0.01 (1 - conf); not a point: 1 - that


def _empty():
    return {"winner": None, "real": None, "no_missed_before": None, "note": []}


def read_answers(adj, rallies):
    """Keys are fuse rally ids; each answer is matched to the rally its window overlaps most (ids
    can shift between runs), and the id is the tie-break. `rallies` are match.json rally dicts.
    Returns {rally id: {"winner": (team, conf) | None, "real": (bool, conf) | None,
    "no_missed_before": conf | None, "note": [str], "round2"?: {...}}}."""
    out = {}
    if not adj:
        return out

    def match(key, win):
        best, ov = None, 0.0
        if win:
            for r in rallies:
                o = min(win[1], r["end_t"]) - max(win[0], r["start_t"])
                if o > ov or (o == ov and o > 0 and r["id"] == key):
                    best, ov = r, o
        return best or next((r for r in rallies if r["id"] == key), None)

    def answer(key, a, src):
        r = match(key, a.get("window_s"))
        if r is None:
            return
        d = out.setdefault(r["id"], _empty())
        real = a.get("is_real_point")
        if real in ("yes", "no"):
            d["real"] = (real == "yes", float(a.get("confidence") or 0.5))
        pts = a.get("points") or []
        if real == "yes" and len(pts) == 1 and pts[0].get("winner_team") in ("A", "B"):
            d["winner"] = (pts[0]["winner_team"], float(pts[0].get("confidence") or a.get("confidence") or 0.5))
        d["note"].append(f"{src} {key}")

    for section, tag in ADJ_WINNER_SECTIONS:
        for k, a in sorted((adj.get(section) or {}).items()):
            answer(k, a, tag)
    r2 = (adj.get(ADJ_ROUND2_SECTION) or {}).get("rallies") or {}
    for k, a in sorted(r2.items()):
        r = match(k, a.get("window_s"))
        if r is None or a.get("is_real_point") != "yes" or a.get("winner_team") not in ("A", "B"):
            continue
        c = float(a.get("confidence") or 0.5)
        weak = c < ADJ_R2_WEAK_CONF and bool(ADJ_R2_WEAK_HOW.search(a.get("how") or ""))
        if weak:                           # bounce-then-glass and glass-first look alike at 2.5 fps
            c = 0.5 + (c - 0.5) * ADJ_R2_WEAK_SHRINK
        d = out.setdefault(r["id"], _empty())
        d["round2"] = {"winner": a["winner_team"], "confidence": r3(c), "stated": a.get("confidence"),
                       "weak_glass_or_lob": weak, "flipped": bool(a.get("flipped")),
                       "winner_before": a.get("winner_before"), "how": a.get("how")}
        d["note"].append(f"round2 {k}")
    for k, a in sorted((adj.get(ADJ_NO_MISSED_SECTION) or {}).items()):
        r = match(k, None)
        if r is None or a.get("missing_point_played") is not False:
            continue
        c = min(float(s.get("confidence") or 0.5) for s in a.get("segments") or [{}])
        out.setdefault(r["id"], _empty())
        out[r["id"]]["no_missed_before"] = c
        out[r["id"]]["note"].append(f"q2 {k}")
    return out


def apply(works, inp, stats):
    """Adjudicated answers are the highest-weight evidence: a winner enters as the source
    `adjudication` with its own confidence as reliability (not re-calibrated); a non-point sets
    q_skip = 1 - 0.01 (1 - conf) and drops the winner sources; a real point sets q_skip =
    0.01 (1 - conf); 'no point was missed' scales the gap's missed-point prior by 1 - conf."""
    st = stats.adjudication
    by_id = {w.id: w for w in works}
    for rid, d in sorted(read_answers(inp.adj, [w.out for w in works]).items()):
        w = by_id[rid]
        r = w.out
        r["ext"]["adjudication"] = {"winner": d["winner"][0] if d["winner"] else None,
                                    "winner_confidence": d["winner"][1] if d["winner"] else None,
                                    "is_real_point": d["real"][0] if d["real"] else None,
                                    "real_confidence": d["real"][1] if d["real"] else None,
                                    "no_missed_point_before": d["no_missed_before"],
                                    "answers": d["note"]}
        if d["real"] is not None:
            real, c = d["real"]
            if real:
                w.q_skip = min(w.q_skip, ADJ_REAL_SKIP * (1 - c))
                st["adjudicated_real_points"] += 1
            else:
                w.q_skip = 1 - ADJ_REAL_SKIP * (1 - c)
                w.sources = []
                st["adjudicated_not_points"] += 1
        if d["winner"] is not None and (d["real"] is None or d["real"][0]):
            team, c = d["winner"]
            w.sources = [x for x in w.sources if x[0] != "adjudication"] + [("adjudication", team, c)]
            r["prov"]["winner_team"]["candidates"]["adjudication"] = team
            st["adjudicated_winners"] += 1
            others = {x[1] for x in w.sources if x[0] != "adjudication"}
            if others and team not in others:
                st["adjudicated_winner_against_all_sources"] += 1
            elif len(others) > 1:
                st["adjudicated_winner_settles_conflict"] += 1
        if d.get("round2") and (d["real"] is None or d["real"][0]):
            a2 = d["round2"]
            r["ext"]["adjudication"]["round2"] = a2
            w.sources = [x for x in w.sources if x[0] != "adj_r2"] + [("adj_r2", a2["winner"], a2["confidence"])]
            r["prov"]["winner_team"]["candidates"]["adj_r2"] = a2["winner"]
            st["round2_winners"] += 1
            st["round2_weak_glass_or_lob"] += a2["weak_glass_or_lob"]
        if d["no_missed_before"] is not None:
            w.missed_scale = 1 - d["no_missed_before"]
            st["adjudicated_no_missed_gaps"] += 1
