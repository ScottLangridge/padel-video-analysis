"""Line-ups and changeovers: who partners whom, which team is near, when the ends changed, and the
team helpers built on them (one owner for these rules; fuse, the Astra jobs, shots and hits_audit
use them).

Sources (see lineups() and changeovers()): match_config `lineups` (explicit override) and
`changeovers` (the canonical record, written by `config.py sync-changeovers`), players.json
`lineups` / `changeovers` (detected by players.py), the Astra overview's starting teams.

Three "other team" rules exist on purpose, each with its consumers' historical semantics:
  opponent_or_none(t)     "A" <-> "B", anything else None       (fuse)
  opponent_or_unknown(t)  "A" <-> "B", anything else "unknown"  (Astra annotate / merge)
  far_team_of(near)       "B" for "A", anything else "A"        (Astra endings / adjudication plans)

Standard library only.
"""
from __future__ import annotations

import config
from artefacts import overview, players_json

CHANGEOVER_TOL_S = 2.0      # config record vs players.json: warn above this difference


def players_changeovers(pj: dict) -> list[dict]:
    """players.json changeovers with `set_break` inferred where the data shows it: partners only
    rotate between sets, so a changeover where the partnerships change is a set break. Otherwise
    unknown (None): ends also change within a set (after odd games under the standard rule)."""
    out, lus = [], pj.get("lineups", [])
    for i, c in enumerate(pj.get("changeovers", [])):
        # changeover i is the switch from line-up i to line-up i + 1 (players.py merges equal ones)
        rotated = None
        if i + 1 < len(lus):
            rotated = sorted(map(sorted, lus[i]["teams"].values())) != sorted(map(sorted, lus[i + 1]["teams"].values()))
        out.append({"t_from": c["t_from"], "t_to": c["t_to"], "near_before": c["near_before"],
                    "near_after": c["near_after"], "set_break": True if rotated else None})
    return out


def changeovers(match: str, warn=print) -> list[dict]:
    """Canonical changeovers [{t_from, t_to, near_before, near_after, set_break}]: the record in
    match_config.json (written by `config.py sync-changeovers` from players.json, the detector)
    when present, else players.json directly. `t_to` (the new near pair is in place) is THE time of
    a changeover for every consumer. A config record that disagrees with players.json by more than
    CHANGEOVER_TOL_S is reported (re-run sync-changeovers after re-running players.py)."""
    rec = config.load(match).get("changeovers")
    pj = players_json(match)
    det = players_changeovers(pj) if pj else None
    if rec is not None:
        if det is not None and (len(det) != len(rec) or any(
                abs(a["t_to"] - b["t_to"]) > CHANGEOVER_TOL_S for a, b in zip(det, rec))):
            warn(f"config: match_config changeovers {[c['t_to'] for c in rec]} differ from "
                 f"players.json {[c['t_to'] for c in det]}; run `pipeline/config.py sync-changeovers`")
        return rec
    return det or []


def set_break_changeovers(cos: list[dict], unknown_is_break: bool) -> list[dict]:
    """The changeovers of `cos` that are set breaks: `set_break` true always, unknown (None) only
    with unknown_is_break, false never. (fuse's score path counts unknown as a break, its no-Astra
    rally source does not: see meta/reviews/2026-12-17-tidy/PLAN.md, deferred P-6.)"""
    if unknown_is_break:
        return [c for c in cos if c.get("set_break") is not False]
    return [c for c in cos if c.get("set_break")]


def lineups(match: str) -> list[dict]:
    """Who partners whom and which team is near, per stretch of the match:
    [{"from_s", "to_s", "teams": {"A": [..], "B": [..]}, "near": "A"|"B"|None, "evidence"}].
    Team A is always the pair with P1. Source, in order: match_config `lineups` (explicit override),
    players.json line-ups with their boundaries moved to the canonical changeover ends, the
    overview's starting teams for the whole match (no end information)."""
    cfg = config.load(match)
    if cfg.get("lineups"):
        return [{"to_s": None, "near": None, "evidence": "match_config override", **x}
                for x in cfg["lineups"]]
    pj = players_json(match)
    if pj and pj.get("lineups"):
        cos = changeovers(match)
        out = []
        for i, lu in enumerate(pj["lineups"]):
            t0 = 0.0 if i == 0 else lu["t0"]
            if i:   # snap to the canonical changeover end nearest to the players.json boundary
                c = min(cos, key=lambda c: abs(c["t_to"] - lu["t0"]), default=None)
                if c is not None and abs(c["t_to"] - lu["t0"]) <= 60:
                    t0 = c["t_to"]
            out.append({"from_s": t0, "to_s": None, "teams": lu["teams"], "near": lu["near"],
                        "evidence": f"players.json lineups (pairing score {lu.get('pairing_score')})"})
        for a, b in zip(out, out[1:]):
            a["to_s"] = b["from_s"]
        return out
    ov = overview(match)
    teams = (ov or {}).get("teams") or {"A": ["P1", "P2"], "B": ["P3", "P4"]}
    return [{"from_s": 0.0, "to_s": None, "teams": teams, "near": None,
             "evidence": "Astra overview starting teams (no players.json)"}]


def lineup_at(lus: list[dict], t: float) -> dict:
    return [x for x in lus if t >= x["from_s"]][-1] if t >= lus[0]["from_s"] else lus[0]


def team_in(teams: dict, player: str | None) -> str | None:
    """The team of a line-up {"A": [pid, pid], "B": [...]} that holds player, or None."""
    return next((k for k, ps in teams.items() if player in ps), None)


def team_of(lus: list[dict], player: str, t: float) -> str:
    return team_in(lineup_at(lus, t)["teams"], player) or "unknown"


def straddles(lus: list[dict], t0: float, t1: float, cos: list[dict] | None = None) -> bool:
    """True if [t0, t1] holds play under two different line-ups: a line-up boundary lies inside it
    and the window starts before that changeover began (a window that starts while the players are
    still changing ends holds no play under the old line-up). `cos` defaults to the boundaries
    alone (no changeover intervals known)."""
    for x in lus[1:]:
        b = x["from_s"]
        if not t0 < b < t1:
            continue
        co = next((c for c in (cos or []) if abs(c["t_to"] - b) < 1.0), None)
        if co is not None and t0 >= co["t_from"]:
            continue
        return True
    return False


def opponent_or_none(team: str | None) -> str | None:
    """The other team of "A" / "B"; None for anything else (fuse)."""
    return {"A": "B", "B": "A"}.get(team)


def opponent_or_unknown(team: str | None) -> str:
    """The other team of "A" / "B"; "unknown" for anything else (Astra annotate and merge: the
    value goes into chunk plans and merged annotations)."""
    return {"A": "B", "B": "A"}.get(team, "unknown")


def far_team_of(near: str | None) -> str:
    """The far team of a near team: "B" for "A", else "A" (never unknown). The Astra endings and
    adjudication plans have always used this rule; the far team goes into plan files and prompts."""
    return "B" if near == "A" else "A"
