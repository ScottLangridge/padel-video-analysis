"""`run.py status`: per-stage state, output files, coverage, Astra usage and calibration, as text
or as JSON (GET /api/status, src/server.js).

Standard library only.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import artefacts
import config as C
import match_cli
from artefacts import ROOT

from .astra_cost import astra_usage, fmt_tokens, unanswered_chunks
from .common import expand, rel
from .stage_table import stages
from .staleness import explain


def file_info(p: Path) -> dict:
    if not p.exists():
        return {"path": rel(p), "exists": False}
    st = p.stat()
    return {"path": rel(p), "exists": True, "bytes": st.st_size,
            "mtime": dt.datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")}


def coverage(m: str) -> dict:
    out = {}
    cfg = C.load(m)
    dur = (cfg.get("video") or {}).get("source", {}).get("duration")
    out["video_s"] = dur
    pj = artefacts.players_json(m)
    if pj:
        mt = pj.get("metrics") or {}
        out["players"] = {"tracked_to_s": round(pj["t0"] + pj["n"] / pj["rate_hz"], 1),
                          "pct_all4_with_interp_when_on_court": mt.get("pct_all4_with_interp_when_on_court"),
                          "per_player_coverage_pct": mt.get("per_player_coverage_when_on_court_pct")}
    bj = artefacts.artefact(m, "ball")
    if bj.exists():
        try:
            b = json.loads(bj.read_text())
            wins = b.get("windows") or []
            out["ball"] = {"windows": len(wins), "seconds": round(sum(x["t1"] - x["t0"] for x in wins), 1),
                           "events": len(b.get("events") or [])}
        except (OSError, ValueError, KeyError, TypeError):
            out["ball"] = {"error": "unreadable"}
    rl = artefacts.artefact(m, "rallies_local")
    if rl.exists():
        r = json.loads(rl.read_text())["rallies"]
        out["rallies_local"] = {"windows": len(r), "seconds": round(sum(x["end_s"] - x["start_s"] for x in r), 1)}
    ch = artefacts.artefact(m, "chunks")
    if ch.exists():
        n = len(json.loads(ch.read_text())["chunks"])
        out["astra_chunks"] = {"planned": n, "answered": n - len(unanswered_chunks(m) or [])}
    mj = artefacts.artefact(m, "match")
    if mj.exists():
        try:
            mm = json.loads(mj.read_text())
            rs = mm.get("rallies") or []
            fz = (mm.get("ext") or {}).get("fuse") or {}
            out["match"] = {"rallies": len(rs), "shots": len(mm.get("shots") or []),
                            "rallies_with_winner": sum(1 for r in rs if r.get("winner_team")),
                            "play_s": round(sum(s["t1"] - s["t0"] for s in mm.get("segments") or []
                                                if s.get("kind") == "play"), 1),
                            "astra": not any("no_astra" in ((r.get("ext") or {}).get("flags") or []) for r in rs),
                            "sets": [{"set": s["set"], "games": s["games"]} for s in
                                     (fz.get("score") or {}).get("sets") or []]}
        except (OSError, ValueError, KeyError, TypeError):
            out["match"] = {"error": "unreadable"}
    return out


def report_summary(m: str) -> list[str]:
    p = artefacts.artefact(m, "fuse_report")
    if not p.exists():
        return []
    lines = p.read_text().splitlines()
    try:
        i = lines.index("## Counts")
    except ValueError:
        return []
    out = []
    for ln in lines[i + 1:]:
        if ln.startswith("## "):
            break
        if ln.startswith("- "):
            out.append(ln[2:])
    return out


def guarded(fn, m: str):
    """One unreadable file must not take the whole status page down."""
    try:
        return fn(m)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as e:
        return {"error": f"{type(e).__name__}: {e}"}


def status_doc(m: str) -> dict:
    sts = []
    for st in stages(m):
        e = explain(st, m)     # state, why (+ rule, changed: additive for /api/status)
        sts.append({"name": st["name"], "kind": st["kind"], **e,
                    "outputs": [file_info(p) for p in expand(st["outputs"])] or
                               [file_info(ROOT / p) for p in st["outputs"]]})
    cfg = C.load(m)
    return {"match": m, "title": cfg.get("title"), "generated": dt.datetime.now().isoformat(timespec="seconds"),
            "stages": sts, "coverage": guarded(coverage, m), "astra_usage": guarded(astra_usage, m),
            "fuse_report": {"path": artefacts.artefact_rel(m, "fuse_report"), "counts": guarded(report_summary, m)},
            "calibration": guarded(calibration_info, m)}


def calibration_info(m: str) -> dict:
    out = {"guides": artefacts.artefact(m, "calibration_guides").exists(),
           "points": artefacts.artefact(m, "calibration_points").exists(),
           "background": (artefacts.work_dir(m) / "calib" / "background.jpg").exists()}
    cal = artefacts.artefact(m, "calibration")
    if cal.exists():
        c = json.loads(cal.read_text())
        out.update(reprojection_error_px=c.get("reprojection_error_px"), confidence=c.get("confidence"),
                   drift_max_px=(c.get("ext") or {}).get("drift_max_px"))
    ru = artefacts.work_dir(m) / "calib" / "reuse.json"
    if ru.exists():
        r = json.loads(ru.read_text())
        ok = [t for t in r["tried"] if t["ok"]]
        out["reuse"] = ok[0]["why"] if ok else ("; ".join(t["why"] for t in r["tried"]) or "no earlier match")
    return out


def all_matches() -> list[dict]:
    out = []
    for p in sorted((ROOT / "data").glob("*/match_config.json")):
        m = p.parent.name
        cfg = C.load(m)
        out.append({"match": m, "title": cfg.get("title"), "has_match_json": (p.parent / "match.json").exists()})
    return out


def cmd_status(a) -> int:
    if a.json:
        doc = status_doc(a.match) if a.match else {"matches": all_matches()}
        print(json.dumps(doc))
        return 0
    m = match_cli.match_arg(a)
    for s in status_doc(m)["stages"]:
        print(f"{s['name']:15} {s['kind']:12} {s['state']:10} {s['why']}")
    u = astra_usage(m)
    print(f"Astra so far: {u['calls']} calls, {fmt_tokens(u['input_tokens'])} in "
          f"({fmt_tokens(u['cached_input_tokens'])} cached), {fmt_tokens(u['output_tokens'])} out")
    return 0
