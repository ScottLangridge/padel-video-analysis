"""The fusion stage as an explicit sequence of steps: `fuse` computes the match document,
`write` validates and saves it with tracks.json and fuse_report.md."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import artefacts
import jsonio
import model

from . import adjudication, evidence, hitters, rallies, serve, sets
from .common import r3, read_json
from .inputs import FuseInputs, load_inputs
from .output import ball_events, ensure_proxy_link, match_document, segments
from .report import ReportContext, render
from .score_fit import unscored_rallies
from .sources import rally_source
from .state import FuseStats

ROOT = Path(__file__).resolve().parents[2]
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
    match = match_document(inp, src, works, shots, events, segs, score_info, stats, ball_stats)
    return FuseResult(match=match, inp=inp, source=src, stats=stats, score_info=score_info, ball_stats=ball_stats)


def write(res: FuseResult, data_dir: Path | None = None, work_dir: Path | None = None,
          link_proxy: bool = True) -> str:
    """Validate the match and write data/<m>/match.json + tracks.json and work/<m>/fuse_report.md
    (or into the given directories). Refuses to write anything on a validation error. Returns the
    report text."""
    m = res.inp.match_id
    data_dir = data_dir or artefacts.data_dir(m)
    work_dir = work_dir or artefacts.work_dir(m)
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
    jsonio.write_text(work_dir / "fuse_report.md", text, encoding="utf-8")
    return text
