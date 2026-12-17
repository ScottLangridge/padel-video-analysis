"""Per-match configuration: data/<match>/match_config.json (read, write) and the facts read from it.

`data/<match>/match_config.json` holds only what cannot be inferred from the data: file paths
(`video.source.path`, `video.proxy.path`, `astra.source`, `activity_csv`), title and recording
times, the Astra prompt descriptors that were actually sent (`players`), explicit overrides
(`detect`, `warmup_end_s`, `lineups`, `ball`), facts about the match (`set_breaks_complete`: ends changed only
at set breaks, so a set that closes at one is complete; fuse's score model), the session's structure
(`phases`: warm-up / match / practice, from the players; see `phases()`), and the canonical changeover
record (see lineup_rules.changeovers). Everything else is read from the stage that owns it:

  line-ups (who partners whom, who is near)  players.json `lineups`  (detected by players.py)
  changeovers                                players.json `changeovers`, recorded in match_config
  warm-up end                                Astra overview `warmup_end_s`

The shared facts are split by concern, one module each; a stage imports the module it needs (there
is no facade that re-exports them):
  config.py        this file: load / save the config, paths and media from it, warm-up end, phases
  artefacts.py     ROOT, data/ and work/ folders, the stage output table (ARTEFACTS), overview and
                   players.json readers
  match_cli.py     the `--match` option of every CLI and default_match()
  lineup_rules.py  line-ups, changeovers, set breaks, team helpers
  ball_config.py   ball facts with code defaults (burned-in masks, verifier holdout)

Usage from a stage:
    import config as C
    cfg = C.load(match)                       # dict, {} parts when absent
    C.phases(match) -> [{"kind", "t0", "t1", ...}] | None;  C.phase_at(phs, t)

CLI:
    .venv/bin/python pipeline/config.py show [--match M]
    .venv/bin/python pipeline/config.py sync-changeovers [--match M]   # players.json -> config
"""
from __future__ import annotations

import argparse
import json
import sys
from functools import lru_cache
from pathlib import Path

import jsonio
from artefacts import ROOT, overview, players_json
from match_cli import add_match_arg, match_arg
from schema import PHASE_KINDS  # match_config phases use the schema's kinds (pipeline/schema.py)


def config_path(match: str) -> Path:
    return ROOT / "data" / match / "match_config.json"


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


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["show", "sync-changeovers"])
    add_match_arg(ap, help=None)
    a = ap.parse_args(argv)
    m = match_arg(a)
    # The CLI shows and records line-up facts too. lineup_rules imports this module, so it is
    # imported here, inside the CLI, and never at module level.
    from lineup_rules import changeovers, lineups, players_changeovers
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


if __name__ == "__main__":
    sys.exit(main())
