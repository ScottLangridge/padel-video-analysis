"""Deterministic padel score tally: recompute rally.score_before from the rally winners.

Port of web/js/score.js (same algorithm, same outputs; tests/model/score.mjs checks parity and
tests/pipeline/test_score.py checks that it reproduces fuse's score). docs/SCHEMA.md §5
"Recomputed score" has the rules. In short:

* Padel scoring (golden point per set, tie-break at 6-6): `point`, `games_after`, `server_index`
  and `label` are the one Python implementation of the rules; score_model.Scoring delegates here.
* fuse's games are fixed boundaries; the points inside each game are recounted. A game fuse
  finished that the counted points do not finish goes to the pair ahead on points, else to fuse's
  winner; a game finished early lets the rest of fuse's game count as a new game only if it is
  finished too. Both are marked `reconciled`.
* fuse's phantom points (points nobody saw) are replayed from the jumps between its consecutive
  scores; a jump no <= 3 points explain re-anchors to fuse's score.
* Counted winner: a manual winner_team (None = not a point), else fuse's path winner
  (ext.score.map_winner), else winner_team.

Standard library only (model.py imports it for the loaders).
"""
from __future__ import annotations

import copy
import itertools
import json

DONE = "DONE"
POINT_NAMES = ("0", "15", "30", "40")
POINT_VALUES = {"0": 0, "15": 1, "30": 2, "40": 3}
MANUAL_GAME_CONFIDENCE = 0.9
RECONCILED_CONFIDENCE = 0.4
MAX_PHANTOMS = 3


def _is_team(t):
    return t in ("A", "B")


def _other(t):
    return {"A": "B", "B": "A"}.get(t)


def _is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def golden_for_set(fmt, set_no) -> bool:
    """Golden point in set set_no (1-based)? format.golden_point_by_set, then format.golden_point."""
    fmt = fmt or {}
    by = fmt.get("golden_point_by_set")
    if by is None:
        by = (fmt.get("ext") or {}).get("golden_point_by_set")
    v = (by or {}).get(str(set_no))
    return v if isinstance(v, bool) else bool(fmt.get("golden_point"))


def tiebreak(s):
    """A tie-break state (6-6 in games)?"""
    return s != DONE and s[0] == 6 and s[1] == 6


def _set_over(g):
    hi, lo = max(g), min(g)
    return (hi >= 6 and hi - lo >= 2) or hi == 7


def _add_game(g, w):
    return [g[0] + 1, g[1]] if w == "A" else [g[0], g[1] + 1]


def point(s, w, golden):
    """The state after point w from s = (gA, gB, pA, pB); DONE when the set ends."""
    gA, gB, pA, pB = s
    if w == "A":
        pA += 1
    else:
        pB += 1
    if tiebreak(s):
        if max(pA, pB) >= 7 and abs(pA - pB) >= 2:
            return DONE
        if pA >= 10 and pB >= 10:
            pA, pB = pA - 4, pB - 4
        return (gA, gB, pA, pB)
    hi, lo = max(pA, pB), min(pA, pB)
    if not (hi >= 4 and (hi - lo >= 2 or golden)):
        if pA >= 3 and pB >= 3:
            pA, pB = 3 + (pA > pB), 3 + (pB > pA)
        return (gA, gB, pA, pB)
    gA, gB = (gA + 1, gB) if pA > pB else (gA, gB + 1)
    return DONE if _set_over([gA, gB]) else (gA, gB, 0, 0)


def games_after(s, w, golden):
    s2 = point(s, w, golden)
    if s2 != DONE:
        return [s2[0], s2[1]]
    return _add_game([s[0], s[1]], w)


def server_index(s):
    g = s[0] + s[1]
    return (g + (s[2] + s[3] + 1) // 2) % 4 if tiebreak(s) else g % 4


def label(s):
    _, _, pA, pB = s
    if tiebreak(s):
        return [pA, pB]
    if pA >= 3 and pB >= 3:
        return ["AD", "40"] if pA > pB else ["40", "AD"] if pB > pA else ["40", "40"]
    return [POINT_NAMES[pA], POINT_NAMES[pB]]


def parse_score(sb):
    """score_before -> state, or None when it cannot be read."""
    if not isinstance(sb, dict):
        return None
    g, p = sb.get("games"), sb.get("points")
    if not isinstance(g, list) or len(g) != 2 or not isinstance(p, list) or len(p) != 2:
        return None
    if not all(_is_int(x) and x >= 0 for x in g):
        return None
    if g[0] == 6 and g[1] == 6:
        return (6, 6, p[0], p[1]) if all(_is_int(x) and x >= 0 for x in p) else None
    a, b = (str(x) for x in p)
    if a == "AD" or b == "AD":
        if a == "AD" and b == "40":
            return (g[0], g[1], 4, 3)
        if b == "AD" and a == "40":
            return (g[0], g[1], 3, 4)
        return None
    if a not in POINT_VALUES or b not in POINT_VALUES:
        return None
    return (g[0], g[1], POINT_VALUES[a], POINT_VALUES[b])


def phantom_points(frm, to, golden):
    """The shortest winner sequence (<= MAX_PHANTOMS, A before B) leading from state frm to to."""
    for k in range(1, MAX_PHANTOMS + 1):
        for seq in itertools.product("AB", repeat=k):
            cur = frm
            for w in seq:
                if cur == DONE:
                    break
                cur = point(cur, w, golden)
            if cur == to:
                return list(seq)
    return None


def _phantoms_to_games(frm, games, golden):
    if [frm[0], frm[1]] == list(games):
        return []
    for k in range(1, MAX_PHANTOMS + 1):
        for seq in itertools.product("AB", repeat=k):
            cur, g = frm, None
            for w in seq:
                if cur == DONE:
                    g = None
                    break
                g, cur = games_after(cur, w, golden), point(cur, w, golden)
            if g is not None and g == list(games):
                return list(seq)
    return None


def pipeline_act(r) -> str:
    """The winner the pipeline's score path counted for a rally: 'A' | 'B' | 'skip'."""
    s = (r.get("ext") or {}).get("score")
    if isinstance(s, dict) and "map_winner" in s:
        return s["map_winner"] if _is_team(s["map_winner"]) and not s.get("map_not_a_point") else "skip"
    return r.get("winner_team") if _is_team(r.get("winner_team")) else "skip"


def _manual_winner(r):
    return ((r.get("prov") or {}).get("winner_team") or {}).get("source") == "manual"


def tally_act(r, pipeline_act_of=None) -> str:
    """The winner the tally counts: a manual winner_team, else the pipeline's act."""
    if _manual_winner(r):
        return r.get("winner_team") if _is_team(r.get("winner_team")) else "skip"
    if pipeline_act_of:
        return pipeline_act_of
    return r.get("winner_team") if _is_team(r.get("winner_team")) else "skip"


def build_plan(items, fmt=None, set_finals=()):
    """fuse's score as a plan (see score.js buildPlan). items: [{id, score_before, act,
    serving_team?, set?}] in pipeline order."""
    groups, prev = [], 0
    for it in items:
        sb = it.get("score_before")
        if _is_int(it.get("set")):
            k = it["set"]
        elif isinstance(sb, dict) and isinstance(sb.get("sets"), list):
            k = len(sb["sets"])
        else:
            k = prev
        prev = k
        if not groups or groups[-1]["set"] != k:
            groups.append({"set": k, "items": []})
        groups[-1]["items"].append(it)
    finals = {}
    for it in items:
        for i, g in enumerate((it.get("score_before") or {}).get("sets") or []):
            if i not in finals and isinstance(g, list):
                finals[i] = [g[0], g[1]]
    for i, g in enumerate(set_finals or []):
        if i not in finals and isinstance(g, list):
            finals[i] = [g[0], g[1]]
    return [_plan_set(g, golden_for_set(fmt, g["set"] + 1), finals.get(g["set"])) for g in groups]


def _plan_set(group, golden, final):
    segments = []

    def fresh():
        return {"points": [], "closed": False, "winner": None}

    st = {"seg": fresh(), "F": (0, 0, 0, 0)}
    first_team = None

    def advance(w):
        F = st["F"]
        F2 = point(F, w, golden)
        ended = F2 == DONE or F2[0] != F[0] or F2[1] != F[1]
        st["F"] = F2
        if ended:
            st["seg"]["closed"], st["seg"]["winner"] = True, w
            segments.append(st["seg"])
            st["seg"] = fresh()

    for it in group["items"]:
        sb = it.get("score_before")
        T = parse_score(sb)
        if T is not None and first_team is None and _is_team(sb.get("serving_team")):
            first_team = sb["serving_team"] if server_index(T) % 2 == 0 else _other(sb["serving_team"])
        if T is not None and st["F"] != T:
            F = st["F"]
            seq = None if F == DONE else phantom_points(F, T, golden)
            if seq:
                for w in seq:
                    st["seg"]["points"].append({"phantom": w})
                    advance(w)
            else:
                if F == DONE or F[0] != T[0] or F[1] != T[1]:
                    if st["seg"]["points"]:
                        segments.append(st["seg"])
                    st["seg"] = fresh()
                st["seg"]["points"].append({"anchor": list(T)})
                st["F"] = T
        st["seg"]["points"].append({"rally": it["id"]})
        if st["F"] != DONE and _is_team(it.get("act")):
            advance(it["act"])
    if final and st["F"] != DONE:
        seq = _phantoms_to_games(st["F"], final, golden)
        for w in seq or []:
            st["seg"]["points"].append({"phantom": w})
            advance(w)
    if st["seg"]["points"]:
        segments.append(st["seg"])
    items = group["items"]
    if first_team is None and items and _is_team(items[0].get("serving_team")):
        first_team = items[0]["serving_team"]
    return {"set": group["set"], "golden": golden, "firstTeam": first_team, "segments": segments}


def _score_of(s, completed, first_team):
    team = None
    if first_team:
        team = first_team if server_index(s) % 2 == 0 else _other(first_team)
    return {"sets": [list(g) for g in completed], "games": [s[0], s[1]], "points": label(s), "serving_team": team}


def tally(plan, rallies):
    """Tally rallies [{id, act}] (current order) over a plan. Returns {"rallies": {id: {set, game,
    score_before, score_after, reconciled, reanchored}}, "sets": [{set, games, finished}]}."""
    acts = {r["id"]: r["act"] for r in rallies}
    planned = {p["rally"] for ps in plan for seg in ps["segments"] for p in seg["points"] if "rally" in p}
    extras, last = {}, "^"
    for r in rallies:
        if r["id"] in planned:
            last = r["id"]
        else:
            extras.setdefault(last, []).append(r["id"])

    def expand(points, first):
        out = [{"rally": i} for i in extras.get("^", [])] if first else []
        for p in points:
            if "rally" not in p:
                out.append(p)
                continue
            if p["rally"] in acts:
                out.append(p)
            out += [{"rally": i} for i in extras.get(p["rally"], [])]
        return out

    res, sets, completed = {}, [], []
    if not plan and rallies:
        plan = [{"set": 0, "golden": False, "firstTeam": None,
                 "segments": [{"points": [], "closed": False, "winner": None}]}]
    for si, ps in enumerate(plan):
        golden, first_team = ps["golden"], ps["firstTeam"]
        G, done, final = [0, 0], False, None
        for gi, seg in enumerate(ps["segments"]):
            game = f"{ps['set']}:{gi}"
            s = DONE if done else (G[0], G[1], 0, 0)
            won, reanchored, ids = 0, False, []
            for p in expand(seg["points"], si == 0 and gi == 0):
                if "anchor" in p:
                    if not done:
                        s = tuple(p["anchor"])
                        G = [s[0], s[1]]
                        reanchored = True
                    continue
                w = p["phantom"] if "phantom" in p else acts.get(p["rally"])
                before = s
                if not done and _is_team(w):
                    s2 = point(s, w, golden)
                    if s2 == DONE:
                        final, done = games_after(s, w, golden), True
                        won += 1
                    elif s2[0] != s[0] or s2[1] != s[1]:
                        won += 1
                        G = [s2[0], s2[1]]
                    s = s2
                if "rally" in p:
                    ids.append(p["rally"])
                    if s == DONE:
                        after = {"sets": [list(g) for g in completed + [final]], "games": [0, 0],
                                 "points": ["0", "0"], "serving_team": None}
                    else:
                        after = _score_of(s, completed, first_team)
                    res[p["rally"]] = {"set": ps["set"], "game": game,
                                       "score_before": None if before == DONE else _score_of(before, completed, first_team),
                                       "score_after": None if before == DONE else after,
                                       "reconciled": False, "reanchored": reanchored}
            reconciled = False
            if not done:
                if seg["closed"] and won == 0:
                    reconciled = True
                    w = "A" if s[2] > s[3] else "B" if s[3] > s[2] else seg["winner"]
                    if _is_team(w):
                        g2 = _add_game(G, w)
                        if _set_over(g2):
                            done, final = True, g2
                        else:
                            G = g2
                elif won > 1 or (won == 1 and s[2] + s[3] > 0):
                    reconciled = True
            for i in ids:
                res[i]["reconciled"], res[i]["reanchored"] = reconciled, reanchored
        fin = final if done else G
        sets.append({"set": ps["set"], "games": list(fin), "finished": done})
        completed.append(list(fin))
    return {"rallies": res, "sets": sets}


def is_scored(r) -> bool:
    """A rally of the scored match: no `phase`, or phase "match" (practice and warm-up rallies are
    never tallied and keep their score_before; SCHEMA.md §3.3). Same as model.py is_scored."""
    return (r or {}).get("phase") in (None, "match")


def pipeline_snapshot(m: dict) -> dict:
    """The pipeline's score inputs, from the (scored) rallies before any override is applied."""
    return {
        "rallies": [{"id": r.get("id"), "score_before": copy.deepcopy(r.get("score_before")),
                     "prov": copy.deepcopy((r.get("prov") or {}).get("score_before")),
                     "act": pipeline_act(r), "serving_team": r.get("serving_team")}
                    for r in m.get("rallies") or [] if is_scored(r)],
        "setFinals": [list(s["games"]) if isinstance((s or {}).get("games"), list) else None
                      for s in (((m.get("ext") or {}).get("fuse") or {}).get("score") or {}).get("sets") or []],
    }


def needs_rescore(m: dict, snap: dict) -> bool:
    rs = [r for r in m.get("rallies") or [] if is_scored(r)]
    if any(_manual_winner(r) for r in rs):
        return True
    ids = {r["id"] for r in snap.get("rallies") or []}
    return len(rs) != len(ids) or any(r.get("id") not in ids for r in rs)


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def rescore(m: dict, snap: dict):
    """Recompute rally.score_before in place after corrections (same rules as score.js rescore).
    Returns the tally, or None when nothing was recomputed."""
    if not snap:
        return None
    pipe = {r["id"]: r for r in snap["rallies"]}
    rallies = [r for r in m.get("rallies") or [] if is_scored(r)]
    if not needs_rescore(m, snap):
        for r in rallies:
            p = pipe.get(r.get("id"))
            if not p or ((r.get("prov") or {}).get("score_before") or {}).get("source") != "recomputed":
                continue
            r["score_before"] = copy.deepcopy(p["score_before"])
            r["prov"] = dict(r.get("prov") or {})
            if p["prov"]:
                r["prov"]["score_before"] = copy.deepcopy(p["prov"])
            else:
                r["prov"].pop("score_before", None)
        return None
    if "plan" not in snap:
        snap["plan"] = build_plan(snap["rallies"], m.get("format"), snap.get("setFinals"))
    result = tally(snap["plan"], [{"id": r["id"], "act": tally_act(r, (pipe.get(r["id"]) or {}).get("act"))}
                                  for r in rallies])
    by = result["rallies"]
    manual_games = {by[r["id"]]["game"] for r in rallies if _manual_winner(r) and r["id"] in by}
    for r in rallies:
        if ((r.get("prov") or {}).get("score_before") or {}).get("source") == "manual":
            continue
        x, p = by.get(r["id"]), pipe.get(r["id"])
        sb = x["score_before"] if x else None
        p_conf = (p.get("prov") or {}).get("confidence") if p else None
        p_conf = p_conf if _num(p_conf) else None
        manual_game = bool(x) and x["game"] in manual_games
        reconciled = bool(x) and x["reconciled"]
        r["prov"] = dict(r.get("prov") or {})
        if p and not manual_game and not reconciled and json.dumps(sb) == json.dumps(p["score_before"]):
            r["score_before"] = copy.deepcopy(p["score_before"])
            if p["prov"]:
                r["prov"]["score_before"] = copy.deepcopy(p["prov"])
            else:
                r["prov"].pop("score_before", None)
            continue
        r["score_before"] = sb
        if reconciled:
            conf = min(p_conf if p_conf is not None else RECONCILED_CONFIDENCE, RECONCILED_CONFIDENCE)
        elif manual_game:
            conf = max(p_conf if p_conf is not None else 0, MANUAL_GAME_CONFIDENCE)
        else:
            conf = p_conf
        r["prov"]["score_before"] = {
            "source": "recomputed", "confidence": conf,
            "note": "recomputed from the corrected winners; the game was reconciled with the pipeline's game boundaries"
            if reconciled else "recomputed from the corrected winners (padel scoring over the pipeline's games)"}
    return result
