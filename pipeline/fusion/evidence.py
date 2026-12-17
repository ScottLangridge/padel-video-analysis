"""Step 5a: the winner evidence per rally (chunk answer, endings pass, ball track) and the prior
that a rally is not a point. The score model (score_fit.py) weighs the sources."""
from __future__ import annotations

import lineup_rules

from .common import BALL_MIN_CONF, ERROR_REASONS, FLIGHT_NEAR_TOL, POINT_ENDING_OUTCOMES, r3

# outcome of the rally's last flight -> does the last hitter win? (docs/BALL.md flights[].outcome)
FLIGHT_HITTER_WINS = {"in": True, "net": False, "out_back": False, "out_left": False,
                      "out_right": False, "fault_long": False, "fault_box": False}
BALL_ENDING_MAX_CONF = 0.85     # ball-ending confidence: 0.5 + 0.35 * quality * min(1, margin / 50), capped
BALL_ENDING_MARGIN_FULL = 50.0
ENDING_DEFAULT_CONF = 0.6       # an endings answer without a stated confidence
ENDING_INCONSISTENT_SCALE = 0.6  # endings whose end type, last hitter and winner disagree
ASTRA_DOUBTFUL_SCALE = 0.85     # the chunk answer after cutting post-point hits / a changed last hitter
ENDING_MATCH_BEFORE_S, ENDING_MATCH_AFTER_S = 1.0, 3.0   # match_ending by time: rally start - 1 s .. end + 3 s
# q_skip: the prior that a rally is not a point
Q_SKIP_DEFAULT = 0.03
Q_SKIP_LET = 0.9                # a let, or endings says it was no point
Q_SKIP_SHORT = 0.25             # at most one live-ball shot, no winner or double fault
Q_SKIP_NO_EVIDENCE = 0.1        # no winner source at all
Q_SKIP_FRAGMENT = 0.12          # cut by a chunk edge, or starts without a serve


def match_ending(inp, r):
    """The endings.json record for a rally: by Astra rally id, else by time near the rally end."""
    if not inp.endings:
        return None
    aid = r["ext"]["astra_id"]
    for e in inp.endings:
        if e["id"] == aid:
            return e
    c = [e for e in inp.endings if isinstance(e["t"], (int, float))
         and r["start_t"] - ENDING_MATCH_BEFORE_S <= e["t"] <= r["end_t"] + ENDING_MATCH_AFTER_S]
    return min(c, key=lambda e: abs(e["t"] - r["end_t"])) if c else None


def rule_winner(lineup, last_hitter, end_reason, serving_team):
    """The winner implied by (last hitter, end reason): winner -> the hitter's team; net, out,
    forced or unforced error -> the other team; double fault -> the receivers."""
    lt = lineup_rules.team_in(lineup, last_hitter) if last_hitter else None
    if end_reason == "winner":
        return lt
    if end_reason in ERROR_REASONS or (end_reason or "").startswith("out"):
        return lineup_rules.opponent_or_none(lt)
    if end_reason == "double_fault":
        return lineup_rules.opponent_or_none(serving_team)
    return None


def ball_ending(inp, w):
    """Winner evidence from the ball tracker's last flight of the rally: `in` on a terminal
    flight (first bounce in, not returned) -> the hitter's team won; net, out or a serve fault
    -> the other team. Only when the flight starts at the rally's last hit (within 0.5 s) and
    its quality is >= 0.5. Returns (team, stated confidence, note) or None."""
    r = w.out
    fl = inp.bt.flights.get(r["ext"]["astra_id"])
    if not fl or not w.events:
        return None
    last = w.events[-1]
    f = min(fl, key=lambda f: abs(f["t_astra"] - last["t"]))
    wins = FLIGHT_HITTER_WINS.get(f["outcome"])
    # the flight from the last kept hit: terminal, or a net/out flight whose later hits were cut
    ends = f.get("terminal") or (w.trimmed_end and f["outcome"] in POINT_ENDING_OUTCOMES)
    if wins is None or not ends or (f.get("quality") or 0) < BALL_MIN_CONF \
            or abs(f["t_astra"] - last["t"]) > FLIGHT_NEAR_TOL:
        return None
    team = lineup_rules.team_in(r["teams"], last["prov"].get("player", {}).get("astra_player") or last["player"])
    if team is None:
        return None
    # stated confidence from the fit: quality, and the margin over the next contact sequence
    c = min(BALL_ENDING_MAX_CONF, 0.5 + 0.35 * f["quality"] * min(1.0, (f.get("margin") or 0) / BALL_ENDING_MARGIN_FULL))
    return (team if wins else lineup_rules.opponent_or_none(team)), c, f"last flight {f['id']}: {f['outcome']} (quality {f['quality']:.2f})"


def evidence(works, inp, stats):
    """Per rally the winner evidence sources RallyWork.sources = [(source, pick, stated confidence)]:
      astra    the chunk answer: the (last hitter, end reason) rule, else its winner_team; when
               the two disagree the source is dropped (it contradicts itself)
      endings  the targeted endings pass (endings.json): its winner, else its own rule
      ball     the ball tracker's outcome of the rally's last flight (ball_ending)
    and the prior that the rally is not a point (q_skip). Source reliabilities are calibrated
    against the score model (score_fit)."""
    st = stats.evidence
    for w in works:
        r = w.out
        lineup, flags = r["teams"], r["ext"]["flags"]
        # the chunk answer's own last hitter (the endings pass may have changed the player)
        astra_last = w.events[-1]["prov"].get("player", {}).get("astra_player") if w.events else None
        post_point = "post_point_hits_trimmed" in flags or "phantom_tail_dropped" in flags
        # after cutting post-point hits Astra's last hitter and end reason describe those hits:
        # only its winner_team is kept, with less weight
        rule = None if post_point else rule_winner(
            lineup, astra_last or r["last_hitter"], r["ext"]["astra_end_reason"], r["serving_team"])
        astra = r["ext"]["astra_winner_team"] if r["ext"]["astra_winner_team"] in ("A", "B") else None
        conf = r["ext"]["end_confidence"] or 0.5
        if "last_hitter_differs_from_last_hit" in flags or post_point:
            conf *= ASTRA_DOUBTFUL_SCALE
        src = []
        if rule is not None and astra is not None and rule != astra:
            flags.append("astra_winner_contradicts_end_reason")
        elif rule or astra:
            src.append(("astra", rule or astra, conf))
        astra_pick = src[0][1] if src else None
        be = ball_ending(inp, w)
        if be is not None:
            src.append(("ball", be[0], be[1]))
            r["ext"]["ball_ending"] = {"winner": be[0], "confidence": r3(be[1]), "note": be[2]}
            st["ball_endings"] += 1
            if astra_pick and astra_pick != be[0]:
                st["ball_disagree_astra"] += 1
        end = match_ending(inp, r)
        e_pick = None
        if end is not None:
            st["endings_matched"] += 1
            e_pick = end["winner"]
            if e_pick is None and end["last_hitter"]:
                e_pick = rule_winner(lineup, end["last_hitter"], end["rule_how"], r["serving_team"])
            usable = end["ended_in_clip"] is not False and end["already_over"] is not True
            if e_pick and usable:
                c = end["confidence"] if end["confidence"] is not None else ENDING_DEFAULT_CONF
                if end["consistent"] is False:      # its end type, last hitter and winner disagree
                    c *= ENDING_INCONSISTENT_SCALE
                    st["endings_self_inconsistent"] += 1
                src.append(("endings", e_pick, c))
                st["endings_with_winner"] += 1
                if astra_pick and astra_pick != e_pick:
                    st["endings_disagree_astra"] += 1
            r["ext"]["ending"] = {k: end[k] for k in ("winner", "last_hitter", "how", "confidence",
                                                      "consistent", "evidence")}
        q = Q_SKIP_DEFAULT
        n_live = sum(1 for sh in w.shots if sh["outcome"] not in ("fault", "let"))
        end_ok = end is not None and end["ended_in_clip"] is not False and end["already_over"] is not True
        if r["end_reason"] == "let" or (end_ok and (end["how"] or "").lower() in ("let", "not_a_point", "no_point")):
            q, src = Q_SKIP_LET, []
        elif n_live <= 1 and r["end_reason"] not in ("winner", "double_fault"):
            q = Q_SKIP_SHORT
        elif not src:
            q = Q_SKIP_NO_EVIDENCE
        if "cut_by_chunk_edge" in flags or "starts_without_serve" in flags:
            q = max(q, Q_SKIP_FRAGMENT)
        w.sources = src
        w.q_skip = q
        r["prov"]["winner_team"] = {"source": "fused", "candidates": {
            "rule": rule, "astra": astra, "endings": e_pick, "game_fit": r["ext"]["winner_team_game_fit"]}}
