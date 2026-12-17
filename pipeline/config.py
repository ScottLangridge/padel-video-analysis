"""Per-match configuration and the facts every stage shares (one owner each).

`data/<match>/match_config.json` holds only what cannot be inferred from the data: file paths
(`video.source.path`, `video.proxy.path`, `astra.source`, `activity_csv`), title and recording
times, the Astra prompt descriptors that were actually sent (`players`), explicit overrides
(`detect`, `warmup_end_s`, `lineups`), facts about the match (`set_breaks_complete`: ends changed only
at set breaks, so a set that closes at one is complete; fuse's score model), the session's structure
(`phases`: warm-up / match / practice, from the players; see `phases()`), and the canonical changeover
record (see `changeovers`). Everything else is read from the stage that owns it:

  line-ups (who partners whom, who is near)  players.json `lineups`  (detected by players.py)
  changeovers                                players.json `changeovers`, recorded in match_config
  warm-up end                                Astra overview `warmup_end_s`

Usage from a stage:
    import config as C
    cfg = C.load(match)                       # dict, {} parts when absent
    C.lineups(match) -> [{"from_s", "to_s", "teams", "near", "evidence"}]
    C.lineup_at(lus, t), C.team_of(lus, "P2", t), C.team_in(teams, "P2")
    C.phases(match) -> [{"kind", "t0", "t1", ...}] | None;  C.phase_at(phs, t)

CLI:
    .venv/bin/python pipeline/config.py show [--match M]
    .venv/bin/python pipeline/config.py sync-changeovers [--match M]   # players.json -> config
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from functools import lru_cache
from pathlib import Path

import jsonio
from schema import PHASE_KINDS  # match_config phases use the schema's kinds (pipeline/schema.py)

ROOT = Path(__file__).resolve().parents[1]
CHANGEOVER_TOL_S = 2.0      # config record vs players.json: warn above this difference


def config_path(match: str) -> Path:
    return ROOT / "data" / match / "match_config.json"


def default_match() -> str:
    """$PADEL_MATCH, else the only data/<m>/match_config.json. Refuses to guess between several."""
    env = os.environ.get("PADEL_MATCH")
    if env:
        return env
    found = sorted(p.parent.name for p in (ROOT / "data").glob("*/match_config.json"))
    if len(found) == 1:
        return found[0]
    raise SystemExit(f"pass --match (or set PADEL_MATCH): match configs found: {found or 'none'}")


MATCH_HELP = "default: the only data/<m>/match_config.json, or $PADEL_MATCH"


def add_match_arg(ap: argparse.ArgumentParser, help: str | None = MATCH_HELP) -> None:
    """The `--match` option of a stage CLI (no parse-time default: see match_arg). `help` is the
    text that script has always shown."""
    ap.add_argument("--match", help=help)


def match_arg(a: argparse.Namespace) -> str:
    """The match a CLI works on: `--match`, else default_match() (resolved now, after parsing, so a
    second match config only matters when --match is left out)."""
    return a.match or default_match()


@lru_cache(maxsize=None)
def load(match: str) -> dict:
    p = config_path(match)
    cfg = json.loads(p.read_text()) if p.exists() else {}
    if cfg.get("match_id", match) != match:
        raise SystemExit(f"{p}: match_id {cfg['match_id']!r} != {match!r}")
    return {"match_id": match, **cfg}


def save(match: str, cfg: dict) -> Path:
    """Write data/<match>/match_config.json (indent 1) and drop load()'s cached copy, so this
    process reads what was written. Every writer of the config goes through here. The folder must
    exist (run.py new creates it; sync-changeovers never did)."""
    p = config_path(match)
    jsonio.write_json(p, cfg, newline=True)
    load.cache_clear()
    return p


def path(match: str, key: str, default: str | None = None) -> Path | None:
    """A repo-relative path from the config (`video.source.path`, `astra.source`, ...)."""
    v = load(match)
    for k in key.split("."):
        v = v.get(k) if isinstance(v, dict) else None
    v = v if v is not None else default
    return None if v is None else ROOT / v


def video(match: str) -> Path | None:
    """The source video (match_config `video.source.path`)."""
    return path(match, "video.source.path")


def media(match: str) -> dict[str, Path]:
    """The derived media of a match (`run.py new` makes them): {"p360", "p720", "audio"}.
    Defaults live under work/<m>/proxy/; match_config `video.proxy_360.path`, `video.proxy.path`
    and `audio.path` override them (court7 keeps its proxies in the shared work/proxy/)."""
    w = f"work/{match}/proxy"
    return {"p360": path(match, "video.proxy_360.path", f"{w}/match_360p10.mp4"),
            "p720": path(match, "video.proxy.path", f"{w}/match_720p25.mp4"),
            "audio": path(match, "audio.path", f"{w}/audio_16k.wav")}


def activity_paths(match: str) -> tuple[Path, Path]:
    """(activity.csv, rallies_candidates.csv): match_config `activity_csv`, default
    work/<m>/activity.csv; the candidates file sits next to it."""
    act = path(match, "activity_csv", f"work/{match}/activity.csv")
    return act, act.parent / "rallies_candidates.csv"


def data_dir(match: str) -> Path:
    return ROOT / "data" / match


def work_dir(match: str) -> Path:
    return ROOT / "work" / match


# Stage outputs shared between stages: name -> repo-relative path ({m} = the match id). The
# producing stage is in the comment; run.py's stage table and fuse read their paths from here.
ARTEFACTS = {
    "calibration_guides": "data/{m}/calibration_guides.json",  # calib_setup (or the clicks)
    "calibration_points": "data/{m}/calibration_points.json",  # web/calibrate.html
    "calibration": "data/{m}/calibration.json",                # calibrate
    "overview": "data/{m}/astra/overview.json",                # astra_merge overview
    "chunks": "data/{m}/astra/chunks.json",                    # astra_annotate plan
    "annotations": "data/{m}/astra/annotations.json",          # astra_merge all
    "endings": "data/{m}/astra/endings.json",                  # astra_endings merge
    "adjudication": "data/{m}/astra/adjudication.json",        # astra_adjudicate merge
    "match": "data/{m}/match.json",                            # fuse
    "tracks": "data/{m}/tracks.json",                          # fuse
    "players": "work/{m}/players.json",                        # players
    "rallies_local": "work/{m}/rallies_local.json",            # rallies_local
    "ball": "work/{m}/ball.json",                              # ball
    "shots": "work/{m}/shots.json",                            # shots
    "fuse_report": "work/{m}/fuse_report.md",                  # fuse
}


def artefact_rel(match: str, name: str) -> str:
    """The repo-relative path of a stage output (ARTEFACTS), e.g. "work/<m>/players.json"."""
    return ARTEFACTS[name].format(m=match)


def artefact(match: str, name: str) -> Path:
    """The absolute path of a stage output (ARTEFACTS)."""
    return ROOT / artefact_rel(match, name)


def _read(p: Path) -> dict | None:
    return json.loads(p.read_text()) if p.exists() else None


def overview(match: str) -> dict | None:
    return _read(artefact(match, "overview"))


def players_json(match: str) -> dict | None:
    return _read(artefact(match, "players"))


def warmup_end_s(match: str) -> float | None:
    """Config override, else the Astra overview's warm-up end, else None (unknown)."""
    cfg = load(match)
    if cfg.get("warmup_end_s") is not None:
        return float(cfg["warmup_end_s"])
    ov = overview(match)
    return float(ov["warmup_end_s"]) if ov and ov.get("warmup_end_s") is not None else None


def phases(match: str) -> list[dict] | None:
    """The session's phases from match_config `phases`, or None when the config has none (then
    every rally is treated as part of the match, as before phases existed).

    [{"kind": "warmup"|"match"|"practice", "t0", "t1", "format"?, "complete"?, "note"?}], ordered,
    not overlapping. Only the players know this (a casual session may stop counting the score
    and keep hitting): it is never inferred. `match` phases are scored; `format.best_of` (default
    3) and `complete: true` (the match was played to its end: the last set closes at the phase
    end and the winner took the deciding set) feed fuse's score model. Rallies in other phases
    are kept but are not points."""
    raw = load(match).get("phases")
    if not raw:
        return None
    out, prev = [], -float("inf")
    for i, ph in enumerate(raw):
        kind, t0, t1 = ph.get("kind"), ph.get("t0"), ph.get("t1")
        if kind not in PHASE_KINDS:
            raise SystemExit(f"match_config phases[{i}].kind {kind!r} not in {PHASE_KINDS}")
        if not (isinstance(t0, (int, float)) and isinstance(t1, (int, float)) and t0 < t1):
            raise SystemExit(f"match_config phases[{i}]: needs numbers t0 < t1, got {t0!r}, {t1!r}")
        if t0 < prev - 1e-6:
            raise SystemExit(f"match_config phases[{i}] starts at {t0} before the previous phase ends ({prev})")
        prev = t1
        out.append({**ph, "t0": float(t0), "t1": float(t1)})
    if not any(p["kind"] == "match" for p in out):
        raise SystemExit("match_config phases: no `match` phase")
    return out


def phase_at(phs: list[dict] | None, t: float) -> dict | None:
    """The phase containing time t (a time in a gap between phases or past the end: the phase
    that started last before it; before the first phase: the first). None without phases."""
    if not phs:
        return None
    before = [p for p in phs if p["t0"] <= t]
    return before[-1] if before else phs[0]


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
    rec = load(match).get("changeovers")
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
    cfg = load(match)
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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["show", "sync-changeovers"])
    add_match_arg(ap, help=None)
    a = ap.parse_args(argv)
    m = match_arg(a)
    if a.cmd == "show":
        print(json.dumps({"config": load(m), "warmup_end_s": warmup_end_s(m), "phases": phases(m),
                          "changeovers": changeovers(m), "lineups": lineups(m)}, indent=1))
        return 0
    pj = players_json(m)
    if not pj:
        raise SystemExit(f"no players.json for {m}: run pipeline/players.py first")
    p = config_path(m)
    cfg = json.loads(p.read_text()) if p.exists() else {"match_id": m}
    old = {round(c["t_to"], 1): c for c in cfg.get("changeovers", [])}
    new = []
    for c in players_changeovers(pj):
        prev = min(old.values(), key=lambda o: abs(o["t_to"] - c["t_to"]), default=None)
        if prev is not None and abs(prev["t_to"] - c["t_to"]) > 60:
            prev = None
        # a set break confirmed by hand (stills, scoreboard) survives a re-sync
        sb = c["set_break"] if c["set_break"] is not None else (prev or {}).get("set_break")
        new.append({**c, "set_break": sb, "source": "players.json changeovers (sync-changeovers)"})
    cfg["changeovers"] = new
    save(m, cfg)
    print(json.dumps(new, indent=1))
    return 0


# --------------------------------------------------------------------------- ball stage facts
def burned_in_masks(match: str) -> list[tuple[float, float, float, float]]:
    """Overlays burnt into the source video (broadcaster logos), where the ball tracker must not look:
    match_config `ball.burned_in_masks`, boxes [x0, y0, x1, y1] as fractions of the frame width and
    height. None configured: no mask."""
    return [tuple(b) for b in (load(match).get("ball") or {}).get("burned_in_masks") or []]


def ball_verifier_holdout(match: str) -> tuple[str, ...]:
    """Rally ids the ball verifier never trains or validates on (its eye-check rallies): match_config
    `ball.verifier_holdout_rallies`."""
    return tuple((load(match).get("ball") or {}).get("verifier_holdout_rallies") or ())


if __name__ == "__main__":
    sys.exit(main())
