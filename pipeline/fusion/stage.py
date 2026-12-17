"""The fusion stage as an explicit sequence of steps: `fuse` computes the match document,
`write` validates and saves it with tracks.json and fuse_report.md."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import config as C
import model
import score_model as SM

from . import adjudication, evidence, hitters, rallies, serve, sets
from .common import HIT_TRACK_TOL, VERSION, mtime_iso, r3, read_json
from .inputs import FuseInputs, load_inputs
from .output import (PLAY_PAD, ball_events, ensure_proxy_link, match_format, players, proxy_rel, segments,
                     tracks)
from .report import ReportContext, render
from .score_fit import EM_ITERS, P_FORMAT_SWITCH, phases_out, unscored_rallies
from .sources import rally_source
from .state import FuseStats

ROOT = Path(__file__).resolve().parents[2]
CODE = Path(__file__).resolve().parent
BALL_EXTEND_SLACK_S = 0.5   # a rally whose ball events run past its end by more than this is extended
BALL_EXTEND_PAD_S = 0.1     # ...to its last ball event + this


@dataclass
class FuseResult:
    match: dict             # the match.json document (tracks included; save_match splits them off)
    inp: FuseInputs
    source: object          # sources.AstraRallies | sources.LocalRallies
    stats: FuseStats
    score_info: dict
    ball_stats: object      # Counter


def fuse(match_id: str, use_endings: bool = True, read=read_json) -> FuseResult:
    """Fuse the cached stage outputs of a match into its match.json document (nothing written)."""
    inp = load_inputs(match_id, use_endings, read)
    src = rally_source(inp, read)
    stats = FuseStats()
    dur = inp.source["duration"]
    works = rallies.build(inp, src, stats)
    sets.assign_phases(works, inp, stats)
    scored = [w for w in works if model.is_scored(w.out)]
    hitters.choose_hitters(works, inp, stats)
    hitters.summaries_and_checks(works, inp, stats)     # reads the final hitters
    serve.serve_geometry(works, inp, stats)             # reads the summaries
    evidence.evidence(works, inp, stats)                # reads the serve and the hitters
    adjudication.apply(works, inp, stats)               # amends the evidence
    score_info = src.finish(works, scored, inp, stats)
    unscored_rallies(works)
    b_events, ball_stats = ball_events(works, inp.ball)
    # the ball sees the real end of a point; Astra's end time is approximate: extend the rally
    # window to cover its ball events (validate allows 0.5 s of slack)
    for w in works:
        r = w.out
        ts = [e["t"] for e in b_events if e["rally_id"] == r["id"]]
        if ts and max(ts) > r["end_t"] + BALL_EXTEND_SLACK_S and not w.trimmed_end:
            r["prov"]["end_t"] = {"source": "fused", "note": f"extended from {r['end_t']} s to the last ball event"}
            r["end_t"] = r3(max(ts) + BALL_EXTEND_PAD_S)
            ball_stats["rally_end_extended_to_ball"] += 1
    shots, events = [], []
    for w in works:
        shots += w.shots
        evs = sorted(w.events + [e for e in b_events if e["rally_id"] == w.id],
                     key=lambda e: (e["t"], e["type"] != "hit"))
        for k, e in enumerate(evs, start=1):
            e["id"] = f"{w.id}-E{k:03d}"
        events += evs
    loose = [e for e in b_events if e["rally_id"] is None]
    for k, e in enumerate(loose, start=1):
        e["id"] = f"X-E{k:05d}"
    events += loose
    events.sort(key=lambda e: (e["t"], e["id"]))
    for w in works:
        w.out["ext"]["flags"] = sorted(set(w.out["ext"]["flags"]))
        for f in w.out["ext"]["flags"]:
            stats.flags[f] += 1
    segs = segments(works, src.ov, dur)
    used = [p for k, p in inp.paths.items() if p.exists() and (k != "endings" or inp.endings)
            and (k != "rallies_local" or src.uses_rallies_local)]
    fmt = match_format(inp.phases)
    tr = inp.tr
    m = match_id
    match = {
        "schema": model.SCHEMA, "id": m, "title": inp.title,
        "recorded_at": inp.recorded[0], "recorded_end": inp.recorded[1],
        "format": {"golden_point": score_info["golden_point"], "sets": int(fmt.get("best_of") or 3),
                   "final_set": fmt.get("final_set") or "set",
                   "golden_point_by_set": score_info["golden_point_by_set"],
                   "ext": {"note": "golden_point_by_set: the scoring format that fits each set (fuse score model)"}},
        "video": {"source": dict(inp.source), "proxy": {"path": proxy_rel(inp), **inp.proxy},
                  "warmup_end": segs[0]["t1"]},
        **({"phases": phases_out(inp.phases, score_info)} if inp.phases else {}),
        "calibration": dict(inp.cal) if inp.cal else None,
        "teams": {"A": {"name": "Team A"}, "B": {"name": "Team B"}},
        "players": players(inp, src.ov, src.lineups),
        "rallies": [w.out for w in works], "shots": shots, "events": events, "segments": segs,
        "tracks": tracks(inp) or None,
        "sidecars": {"tracks": "tracks.json"},
        "provenance": {
            "pipeline_version": VERSION,
            "generated_at": mtime_iso(used + sorted(CODE.glob("*.py")) + [CODE.parent / "fuse.py", Path(SM.__file__)]),
            "stages": [
                {"name": "calibrate", "outputs": [C.artefact_rel(m, "calibration")], "produced": ["calibration"]},
                {"name": "players", "outputs": [C.artefact_rel(m, "players")],
                 "produced": ["tracks.players", "events[hit].court", "rallies.sides"],
                 "ran_at": ((tr.doc or {}).get("provenance") or {}).get("ran_at"),
                 "notes": f"tracked to {tr.t_end:.0f} s" if tr.ok and tr.t_end else "missing"},
                {"name": "ball", "outputs": [C.artefact_rel(m, "ball")],
                 "produced": ["tracks.ball", "events[bounce|wall|net]"],
                 "notes": f"{ball_stats.get('windows', 0)} windows, {ball_stats.get('seconds', 0)} s"},
                src.provenance_stage(m),
                {"name": "astra_endings", "outputs": [C.artefact_rel(m, "endings")],
                 "produced": ["rallies.winner_team (evidence)"],
                 "notes": f"{len(inp.endings)} rallies answered" if inp.endings else "not used"},
                {"name": "fuse", "version": VERSION, "outputs": [C.artefact_rel(m, "match"), C.artefact_rel(m, "tracks")],
                 "produced": ["rallies.winner_team", "rallies.score_before", "rallies.sides", "rallies.teams",
                              "segments", "format.golden_point"],
                 "params": {"play_pad_s": PLAY_PAD, "hit_track_tol_s": HIT_TRACK_TOL, "side_margin_m": hitters.SIDE_MARGIN,
                            "score_model": {"max_missed": SM.MAX_MISSED, "p_missed": SM.P_MISSED,
                                            "pause_s": SM.PAUSE_S, "game_break_s": SM.GAME_BREAK_S,
                                            "point_s": SM.POINT_S, "em_iters": EM_ITERS,
                                            "p_format_switch": P_FORMAT_SWITCH}}},
            ],
        },
        "ext": {"fuse": {"score": {k: v for k, v in score_info.items()},
                         "hitters": dict(stats.hitters),
                         "checks": dict(stats.checks), "ball": dict(ball_stats),
                         "lineups": src.lineups}},
    }
    return FuseResult(match=match, inp=inp, source=src, stats=stats, score_info=score_info, ball_stats=ball_stats)


def write(res: FuseResult, data_dir: Path | None = None, work_dir: Path | None = None,
          link_proxy: bool = True) -> str:
    """Validate the match and write data/<m>/match.json + tracks.json and work/<m>/fuse_report.md
    (or into the given directories). Refuses to write anything on a validation error. Returns the
    report text."""
    m = res.inp.match_id
    data_dir = data_dir or C.data_dir(m)
    work_dir = work_dir or C.work_dir(m)
    if link_proxy:
        ensure_proxy_link(res.inp, ROOT)
    issues = model.validate(res.match)
    errors = [msg for lv, msg in issues if lv == "error"]
    if errors:
        for e in errors[:30]:
            print("ERROR", e)
        raise SystemExit(f"fuse: {len(errors)} validation errors; nothing written")
    model.save_match(res.match, str(data_dir / "match.json"))
    sizes = {p: (data_dir / p).stat().st_size for p in ("match.json", "tracks.json") if (data_dir / p).exists()}
    text = render(ReportContext(match_id=m, m=res.match, issues=issues, ball_stats=res.ball_stats, sizes=sizes,
                                stats=res.stats, score_info=res.score_info, inp=res.inp, source=res.source))
    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / "fuse_report.md").write_text(text, encoding="utf-8")
    return text
