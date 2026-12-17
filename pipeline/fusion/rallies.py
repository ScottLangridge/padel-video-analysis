"""Steps 2-3: rallies from the source, with their line-up and ends, and their shots and hit events.

Per rally: the serve sequence is cleaned up, post-point hits are cut (`trim_tail`), phantom hits
are scored and dropped (`filter_phantoms`), each hit gets its best time (`hit_time`) and its shot
type (Astra's, or shots.py's when it is sure enough)."""
from __future__ import annotations

import math

import lineup_rules
import model

from .common import (BALL_MIN_CONF, ERROR_REASONS, FLIGHT_NEAR_TOL, FLIGHT_SAME_TOL, POINT_ENDING_OUTCOMES,
                     median, r3)
from .state import RallyWork

POST_POINT_S = 1.5      # s kept after the contact that ended a point (rally end trimming)
TRIM_ENDINGS_CONF = 0.7 # endings confidence needed to cut hits on the endings evidence alone
TRIM_PHANTOM_S = 1.5    # a hit counts as post-point if it is this long after endings' last hit
ENDINGS_FPS_LAG_S = 1.0  # endings' t_end is at 4 fps: the contact is taken this much earlier
ALREADY_OVER_PAD_S = 0.5  # endings "already over": the cut contact is this much before window_s[0] + POST_POINT_S
# phantom hits (filter_phantoms; fitted on data/<m>/labels/hits_audit.json by pipeline/hits_audit.py fit)
PHANTOM_MODEL = {"mu": {"astra_conf": -2.315, "ball_quality": 0.734, "to_end_s": 4.797, "post_endings": 0.317},
                 "sd": {"astra_conf": 0.813, "ball_quality": 0.272, "to_end_s": 3.499, "post_endings": 0.465},
                 "w": {"astra_conf": 0.682, "ball_quality": -0.599, "to_end_s": -0.534, "post_endings": 0.314},
                 "bias": -2.446}   # hits_audit.py fit: 82 labels, 28 phantoms, leave-one-out AUC 0.82
PHANTOM_DROP_SCORE = 1.01  # the score alone never drops a hit (no threshold beats 50 % precision on the audit)
PHANTOM_POST_S = 1.3       # a hit this long after the endings pass's last hit is dropped...
PHANTOM_POST_CONF = 0.6    # ...when endings is at least this sure
PHANTOM_AFTER_ENDINGS_S = 0.4  # feature post_endings: the hit is this long after endings' last hit
PHANTOM_TO_END_CAP_S = 10.0    # feature to_end_s is capped here
HIT_TIME_MIN_Q = 0.3       # ball flight quality needed to use its refined hit time
HIT_TIME_MAX_SHIFT_S = 0.55  # ...and its start must be this close to Astra's time
# prov confidences of the fused fields
ASTRA_TYPE_CONF = 0.5      # Astra's shot types (fps 1, res 240)
SERVE_FIXED_CONF = 0.6     # a serve Astra called in, followed by another serve: a fault
END_REASON_RECUT_CONF = 0.6  # end reason taken from endings / the ball after cutting hits
END_TRIM_CONF = 0.8        # a rally end moved earlier by trimming
SIDES_TRACKS_CONF, SIDES_OVERVIEW_CONF = 0.9, 0.8
SIDES_MIN_SAMPLES = 5      # player track samples needed for a median half
SIDES_NET_ZONE_M = 1.0     # a median |y| below this is at the net: no half


def sides_from_tracks(tr, lineup: dict, t0: float, t1: float):
    """{"A": side, "B": side} when every player's median half agrees with the line-up, else None.
    Returns (sides, reason)."""
    if not tr.ok:
        return None, "no tracks"
    half = {}
    for team, ps in lineup.items():
        for pid in ps:
            ys = tr.ys(pid, t0, t1)
            if len(ys) < SIDES_MIN_SAMPLES:
                return None, f"{pid} not tracked"
            m = median(ys)
            if abs(m) < SIDES_NET_ZONE_M:
                return None, f"{pid} at the net"
            half[pid] = "near" if m < 0 else "far"
    tside = {}
    for team, ps in lineup.items():
        hs = {half[p] for p in ps}
        if len(hs) != 1:
            return None, f"team {team} split across the net in the tracks"
        tside[team] = hs.pop()
    if tside["A"] == tside["B"]:
        return None, "both teams on one half in the tracks"
    return tside, "tracks"


def overview_sides(ov, t, astra_near):
    """Ends from the overview: the chunk's near team (Astra) or the changeovers."""
    near = astra_near if astra_near in ("A", "B") else None
    if near is None:
        near = "A"
        for c in ov.get("changeovers", []):
            if t >= c["t_s"]:
                near = c["near_team_after"]
    return {near: "near", lineup_rules.opponent_or_none(near): "far"}


def _lineup_at_strict(lineups, t):
    """The line-up teams at time t. Unlike lineup_rules.lineup_at it does not clamp: a time before the
    first line-up's from_s raises IndexError. This is fuse's historical behaviour, preserved
    deliberately (behaviour-preserving tidy-up); whether to clamp is listed for a later decision."""
    return [x for x in lineups if t >= x["from_s"]][-1]["teams"]


def build(inp, src, stats) -> list[RallyWork]:
    """The rallies of the source (src.ann), in time order, with their shots and hit events."""
    works = []
    prev_end = -1.0
    for idx, ar in enumerate(sorted(src.ann["rallies"], key=lambda r: r["start_s"]), start=1):
        rid = f"R{idx:03d}"
        flags = list(ar.get("flags", []))
        st, et = float(ar["start_s"]), float(ar["end_s"])
        if st < prev_end:
            flags.append("overlapped_previous_rally")
            st = prev_end + 0.01
            et = max(et, st)
        prev_end = et
        lineup = _lineup_at_strict(src.lineups, st)
        tl = inp.tr.lineup_at(st)
        if tl is not None:
            stats.checks["lineup_checked"] += 1
            if {frozenset(v) for v in tl.values()} != {frozenset(v) for v in lineup.values()}:
                flags.append("lineup_tracks_contradict_astra")
                stats.contradictions.append(f"{rid} ({st:.0f} s): tracker pairs {tl}, Astra line-up {lineup}")
            else:
                stats.checks["lineup_agrees_with_tracks"] += 1
        # sides
        ov_sides = overview_sides(src.ov, st, ar.get("near_team"))
        tr_sides, why = sides_from_tracks(inp.tr, lineup, st, et)
        if tr_sides is not None:
            sides, side_src = tr_sides, "cv"
            if tr_sides != ov_sides:
                flags.append("sides_tracks_contradict_overview")
                stats.contradictions.append(
                    f"{rid} ({st:.0f} s): tracks put team A {tr_sides['A']}, overview {ov_sides['A']}")
        else:
            sides, side_src = ov_sides, "astra"
        # hits -> shots; clean up the serve sequence
        hits = sorted(ar["hits"], key=lambda h: h["t"])
        dead_hits = []
        serve_idx = [i for i, h in enumerate(hits) if h["shot_type"] == "serve"]
        for a, b in zip(serve_idx, serve_idx[1:]):
            if hits[a]["serve_result"] == "in":
                # a serve followed by another serve was not the deciding one: a fault Astra missed
                hits[a] = {**hits[a], "serve_result": "fault", "_fixed": True}
                flags.append("serve_in_then_reserved_fixed_to_fault")
        keep = []
        for i, h in enumerate(hits):
            later_serve = any(j > i for j in serve_idx)
            if h["shot_type"] != "serve" and later_serve:
                dead_hits.append(h)       # e.g. the receiver playing back a faulted serve
                continue
            keep.append(h)
        if dead_hits:
            flags.append("dead_ball_hits_dropped")
        keep, et, trimmed, trim_note = trim_tail(inp, stats, ar, keep, st, et, lineup)
        keep, phantoms = filter_phantoms(inp, stats, ar, keep)
        if phantoms:
            flags.append("phantom_hits_dropped")
        # phantoms after the last kept hit: Astra's last hitter and end reason described them
        tail_ph = bool(keep) and any(h["t"] > keep[-1]["t"] for h in phantoms)
        if tail_ph:
            flags.append("phantom_tail_dropped")
        er_astra = ar["end_reason"]
        er_src = None
        if trimmed or tail_ph:
            if trimmed:
                flags.append("post_point_hits_trimmed")
            # Astra's end reason described the post-point hits: take the endings pass's, else
            # the ball's outcome of the new last flight, else unknown
            E = inp.ending_for(ar["id"])
            how = E.get("rule_how") if E and not E.get("already_over") else None
            fl = [f for f in inp.bt.flights.get(ar["id"], []) if abs(f["t_astra"] - keep[-1]["t"]) <= FLIGHT_NEAR_TOL]
            if how in model.END_REASONS or how in ("forced_error", "unforced_error"):
                er_astra, er_src = how, "endings"
            elif fl and fl[0]["outcome"] in ("net", "out_back"):
                er_astra, er_src = fl[0]["outcome"], "ball"
            else:
                er_astra, er_src = "unknown", "fused"
        if keep and keep[0]["shot_type"] != "serve":
            flags.append("starts_without_serve")
        rshots, revents = [], []
        for k, h in enumerate(keep, start=1):
            shot, event = _shot_and_hit(inp, stats, ar, rid, k, h, last=k == len(keep), er_astra=er_astra)
            rshots.append(shot)
            revents.append(event)
        er = er_astra
        end_reason = ("error" if er in ("forced_error", "unforced_error") else er
                      if er in model.END_REASONS else "unknown")
        if et < float(ar["end_s"]) - 1e-6:
            prov_end = {"source": "fused", "confidence": END_TRIM_CONF, "note": trim_note}
        else:
            prov_end = None
        rally = {
            "id": rid, "index": idx, "start_t": r3(st), "end_t": r3(et), "serve_t": None,
            "server": None, "serving_team": None, "sides": sides, "teams": lineup,
            "winner_team": None, "end_reason": end_reason, "last_hitter": None,
            "score_before": None, "confidence": None, "source": "fused",
            "prov": {"end_reason": {"source": "astra", "confidence": r3(ar.get("end_confidence"))} if not er_src else
                     {"source": "cv" if er_src == "ball" else "astra" if er_src == "endings" else "fused",
                      "confidence": END_REASON_RECUT_CONF,
                      "note": f"post-point or phantom hits cut; from {er_src} (Astra said {ar['end_reason']})"},
                     "sides": {"source": side_src, "confidence": SIDES_TRACKS_CONF if side_src == "cv" else SIDES_OVERVIEW_CONF,
                               "note": "player tracks" if side_src == "cv" else f"overview ({why})"},
                     "teams": {"source": "astra", "note": "line-up from the overview + stills (astra_merge)"},
                     **({"end_t": prov_end} if prov_end else {})},
            "ext": {"astra_id": ar["id"], "set": ar.get("set"), "astra_server": ar.get("server"),
                    "astra_last_hitter": ar.get("last_hitter"), "astra_end_reason": ar["end_reason"],
                    "astra_winner_team": ar.get("winner_team"),
                    "winner_team_game_fit": ar.get("winner_team_game_fit"),
                    "end_confidence": ar.get("end_confidence"), "notes": ar.get("notes"),
                    "chunks": ar.get("chunks"), "flags": flags,
                    "dead_ball_hits": [{"t": h["t"], "player": h["player"]} for h in dead_hits],
                    "dropped_hits": [{"t": h["t"], "player": h["player"], "type": h["shot_type"],
                                      "astra_confidence": h["confidence"], **h["_phantom"]}
                                     for h in phantoms],
                    "end_trim": {"astra_end_t": r3(float(ar["end_s"])), "note": trim_note,
                                 "hits": [{"t": h["t"], "player": h["player"], "type": h["shot_type"]}
                                          for h in trimmed]} if trim_note else None},
        }
        works.append(RallyWork(out=rally, ann=ar, hits=keep, shots=rshots, events=revents,
                               trimmed_end=et < float(ar["end_s"]) - 1e-6))
    return works


def _shot_and_hit(inp, stats, ar, rid, k, h, last, er_astra):
    """The match.json shot and hit event of the rally's k-th kept hit h."""
    sid = f"{rid}-S{k:02d}"
    is_serve = h["shot_type"] == "serve"
    if is_serve:
        sr = h["serve_result"]
        outcome = {"fault": "fault", "let": "let"}.get(sr, "in")
        if last and outcome == "in" and er_astra == "winner":
            outcome = "winner"
    else:
        outcome = "in"
    if last and not (is_serve and outcome in ("fault", "let")):
        er = er_astra
        outcome = ("winner" if er == "winner" else er if er in model.ERROR_OUTCOMES
                   else "unknown" if er in ERROR_REASONS or er == "unknown" else outcome)
        if is_serve and outcome in model.ERROR_OUTCOMES:
            outcome = "fault"
    # Astra's "return" and "off_the_glass" describe the situation, not the stroke: type unknown, kept in ext.
    stype = h["shot_type"] if h["shot_type"] in model.SHOT_TYPES else "unknown"
    prov_type = {"source": "astra", "confidence": ASTRA_TYPE_CONF,
                 "note": "Astra shot types are weak (fps 1, res 240)"}
    cv = None if is_serve else inp.shot_cv.get((ar["id"], round(float(h["t"]), 2)))
    if cv and cv["type"] not in ("unknown", "serve") and cv["confidence"] >= inp.shots_min_conf:
        stats.shot_types["cv" if cv["type"] != stype else "cv_agrees"] += 1
        prov_type = {"source": "cv", "confidence": cv["confidence"],
                     "note": f"shots.py ({cv['reason']}); Astra said {h['shot_type']}"}
        stype = cv["type"]
    elif not is_serve:
        stats.shot_types["astra" if cv else "astra_no_cv"] += 1
        if cv:
            prov_type["candidates"] = {"cv": {"type": cv["type"], "confidence": cv["confidence"]}}
    ph = h.get("_phantom")
    shot = {"id": sid, "rally_id": rid, "index": k, "type": stype, "outcome": outcome,
            "attempt": None, "fault_reason": "unknown" if outcome == "fault" else None,
            "confidence": r3(h["confidence"]), "source": "astra",
            "prov": {"type": prov_type, **({"phantom_score": ph["score"]} if ph else {})},
            "ext": {"astra_type": h["shot_type"]} if stype != h["shot_type"] else {}}
    if ph:
        shot["ext"]["phantom"] = ph
    if h.get("_fixed"):
        shot["ext"]["serve_result_astra"] = "in"
        shot["prov"]["outcome"] = {"source": "fused", "confidence": SERVE_FIXED_CONF,
                                   "note": "Astra said in, but the server served again"}
    t_hit, prov_time = hit_time(inp, stats, ar["id"], h)
    event = {"type": "hit", "t": t_hit, "px": None, "court": None, "z": None,
             "rally_id": rid, "shot_id": sid, "player": h["player"], "in": None,
             "pre_serve": None, "wall": None, "confidence": r3(h["confidence"]),
             "source": "astra", "prov": {"time": prov_time}, "ext": {}}
    return shot, event


# --- 1c. phantom hits (docs/PIPELINE.md "Phantom hits"; audit: data/<m>/labels/hits_audit.json)
def filter_phantoms(inp, stats, ar, keep):
    """Score every non-serve hit for being a phantom (no racket contact at all near Astra's
    time) and drop the ones the evidence condemns. Returns (kept hits, dropped hits); every
    scored hit gets h["_phantom"] = {score, terms, reason}.

    score: a logistic over four features, fitted on the hand audit (PHANTOM_MODEL; leave-one-out
    AUC ~0.85) and shifted to the audit's uniform phantom rate:
      astra_conf   log(1.02 - Astra's confidence): Astra is less sure of phantoms
      ball_quality the ball flight that starts at the hit (docs/BALL.md quality; 0.5 without one)
      to_end_s     seconds to Astra's rally end (capped at 10): phantoms crowd the end
      post_endings 1 when the hit is > 0.4 s after the endings pass's last hit
    The score is a weight for analyses, not a verdict: on the audit no threshold drops more
    phantoms than real hits, so the score alone drops nothing (PHANTOM_DROP_SCORE = 1).
    Drop rule (the one the audit supports): a hit at least PHANTOM_POST_S after the endings
    pass's last hit (endings confidence >= PHANTOM_POST_CONF, the point ended inside its clip).
    trim_tail already cuts such hits when they are > 1.5 s after it at confidence >= 0.7 and on
    the right team; this catches the rest (lower confidence, a team mismatch, 1.3-1.5 s)."""
    ts = stats.trim
    aid = ar["id"]
    E = inp.ending_for(aid)
    ok = bool(E) and not E.get("already_over") and E.get("ended_in_clip") is not False
    e_last = E.get("t_last_hit") if ok and isinstance(E.get("t_last_hit"), (int, float)) else None
    e_conf = (E.get("confidence") or 0) if e_last is not None else 0
    fl = inp.bt.flights_by_hit_key(aid)
    M = PHANTOM_MODEL
    out, dropped = [], []
    for h in keep:
        if h["shot_type"] == "serve":
            out.append(h)
            continue
        f = fl.get(round(float(h["t"]), 2))
        after = h["t"] - e_last if e_last is not None else None
        x = {"astra_conf": math.log(max(1e-3, 1.02 - float(h.get("confidence") or 0.5))),
             "ball_quality": float(f["quality"]) if f and f.get("quality") is not None else 0.5,
             "to_end_s": min(PHANTOM_TO_END_CAP_S, float(ar["end_s"]) - h["t"]),
             "post_endings": 1.0 if after is not None and after > PHANTOM_AFTER_ENDINGS_S else 0.0}
        z = M["bias"] + sum(M["w"][k] * (x[k] - M["mu"][k]) / M["sd"][k] for k in x)
        score = 1 / (1 + math.exp(-z))
        reason = None
        if after is not None and after >= PHANTOM_POST_S and e_conf >= PHANTOM_POST_CONF:
            reason = f"{after:.2f} s after the endings pass's last hit ({e_last} s, confidence {e_conf})"
        elif score >= PHANTOM_DROP_SCORE:
            reason = f"phantom score {score:.2f}"
        h["_phantom"] = {"score": r3(score), "terms": {k: r3(v) for k, v in x.items()}, "reason": reason}
        ts["phantom_scored"] += 1
        ts["phantom_score_ge_0.5"] += score >= 0.5
        if reason:
            dropped.append(h)
            ts["phantom_dropped"] += 1
        else:
            out.append(h)
    return out, dropped


def hit_time(inp, stats, aid, h):
    """The best hit time: the ball tracker's refined time (the start of the flight from this
    hit, docs/BALL.md) when that flight's quality is >= HIT_TIME_MIN_Q, else Astra's. On the
    audit the ball time is within 0.1 s of the visible contact for 59 % of real hits (Astra 35 %),
    median error 0.06 s (Astra 0.2 s). Returns (t, prov.time)."""
    f = next((f for f in inp.bt.flights.get(aid, []) if abs(float(f["t_astra"]) - h["t"]) <= FLIGHT_SAME_TOL), None)
    if f and (f.get("quality") or 0) >= HIT_TIME_MIN_Q and abs(f["t0"] - h["t"]) <= HIT_TIME_MAX_SHIFT_S:
        stats.trim["hit_time_ball"] += 1
        return r3(f["t0"]), {"source": "cv", "confidence": r3(f["quality"]), "astra_t": r3(h["t"]),
                             "note": f"ball flight {f['id']} start ({f['t0'] - h['t']:+.2f} s from Astra)"}
    stats.trim["hit_time_astra"] += 1
    return r3(h["t"]), {"source": "astra", "confidence": 0.5, "astra_t": r3(h["t"]),
                        "note": "Astra's time (no ball flight of quality >= %.1f)" % HIT_TIME_MIN_Q}


# --- 1b. post-point hits and the rally end
def trim_tail(inp, stats, ar, keep, st, et, lineup):
    """The full-match Astra pass often runs on past the end of the point (players knocking the
    ball back). Find where the point ended and cut the hits after it. The ball tracker's
    net/out outcomes mid-rally are often wrong (glass play read as out), so the ball alone
    only marks candidates; the endings pass decides:
      * endings has a last hit (confidence >= 0.7, ended in its clip): hits more than 1.5 s
        after it are post-point (the kept last hit must be on endings' last-hitter team). A
        ball net/out flight whose hit is within 1.5 s of endings' last hit pins the cut.
      * endings says the point was already over when its clip started (window_s[0]): hits
        from window_s[0] on are post-point; the cut is at the last ball net/out flight before
        it if there is one, else just before window_s[0].
    The rally end becomes the point-ending contact + 1.5 s (the ball's net/out contact, the
    terminal flight's fitted span, or endings' end time + 0.5 s), never later than Astra's end
    and never earlier than the last kept hit + 1.5 s. Returns (keep, end_t, trimmed hits, note)."""
    ts = stats.trim
    aid = ar["id"]
    E = inp.ending_for(aid)
    over = bool(E and E.get("already_over") and E.get("window_s"))
    win0 = E["window_s"][0] if over else None
    e_last = E.get("t_last_hit") if E and not over and E.get("ended_in_clip") is not False else None
    e_ok = isinstance(e_last, (int, float)) and (E.get("confidence") or 0) >= TRIM_ENDINGS_CONF
    flights = [f for f in inp.bt.flights.get(aid, []) if (f.get("quality") or 0) >= BALL_MIN_CONF]
    hit_t = [h["t"] for h in keep]
    cand = []                         # (hit index, flight): ball net/out flights with hits after
    for f in flights:
        if f["outcome"] not in POINT_ENDING_OUTCOMES or f.get("terminal") or f.get("shot_type") == "serve":
            continue
        j = next((i for i, t in enumerate(hit_t) if abs(t - f["t_astra"]) <= FLIGHT_NEAR_TOL), None)
        if j is not None and j < len(keep) - 1:
            cand.append((j, f))
    cut, how, end_contact = None, None, None
    chain_t1 = lambda f: ((f.get("chain") or {}).get("T") or [f["t0"], f["t1"]])[1]
    if e_ok:
        later = [i for i, t in enumerate(hit_t) if t > e_last + TRIM_PHANTOM_S]
        nearest = min(range(len(hit_t)), key=lambda i: abs(hit_t[i] - e_last)) if hit_t else None
        pin = [(j, f) for j, f in cand if j == nearest and abs(e_last - hit_t[j]) <= TRIM_PHANTOM_S
               and E.get("last_hitter_team") in (None, lineup_rules.team_in(lineup, keep[j]["player"]))]
        ts["ball_net_out_mid_rally_disputed_by_endings"] += len(cand) - len(pin)
        if pin:
            cut, f = pin[-1]
            how, end_contact = f"ball flight {f['id']} {f['outcome']}, endings' last hit at {e_last} s", chain_t1(f)
            ts["cut_by_ball_and_endings"] += 1
        elif later and later[0] > 0:
            j = later[0] - 1
            if E.get("last_hitter_team") in (None, lineup_rules.team_in(lineup, keep[j]["player"])):
                cut, how = j, f"endings' last hit at {e_last} s"
                ts["cut_by_endings"] += 1
            else:
                ts["endings_cut_team_mismatch"] += 1
    elif over:
        before = [(j, f) for j, f in cand if hit_t[j] < win0]
        ts["ball_net_out_mid_rally_disputed_by_endings"] += len(cand) - len(before)
        if before:
            cut, f = before[-1]
            how, end_contact = f"ball flight {f['id']} {f['outcome']}; endings: over before {win0} s", chain_t1(f)
            ts["cut_by_ball_and_endings"] += 1
        else:
            prior = [i for i, t in enumerate(hit_t) if t < win0]
            if prior and prior[-1] < len(keep) - 1:
                cut, how = prior[-1], f"endings: point over before its clip at {win0} s"
                end_contact = win0 - POST_POINT_S + ALREADY_OVER_PAD_S
                ts["cut_by_endings_already_over"] += 1
    elif cand:
        ts["ball_net_out_mid_rally_no_endings"] += 1
    trimmed = keep[cut + 1:] if cut is not None else []
    keep = keep[:cut + 1] if cut is not None else keep
    last_hit = keep[-1]["t"] if keep else st
    if end_contact is None:
        term = flights[-1] if flights and flights[-1].get("terminal") \
            and abs(flights[-1]["t_astra"] - last_hit) <= FLIGHT_NEAR_TOL else None
        if term is not None:
            end_contact = term["t1"]
            how = how or f"ball: terminal flight {term['id']} ({term['outcome']})"
        elif e_ok and isinstance(E.get("t"), (int, float)):
            end_contact = E["t"] - ENDINGS_FPS_LAG_S      # endings' t_end, at 4 fps: keep 0.5 s after it
            how = how or "endings: end time"
    new_et = et
    if end_contact is not None:
        new_et = min(et, max(end_contact + POST_POINT_S, last_hit + POST_POINT_S))
    if trimmed:
        ts["rallies_hits_trimmed"] += 1
        ts["hits_trimmed"] += len(trimmed)
    note = None
    if new_et < et - 0.05:
        ts["rallies_end_trimmed"] += 1
        ts["seconds_trimmed"] += et - new_et
        note = f"end {et:.2f} -> {new_et:.2f} s; {how}"
    if trimmed:
        note = f"{len(trimmed)} post-point hits cut; " + (note or how)
    return keep, (r3(new_et) if note else et), trimmed, note
