"""Targeted Astra adjudication of the points fusion cannot settle (questions from fuse v2,
work/<m>/fuse_report.md). Same clip technique as astra_endings.py (whole view + magnified far
half, neighbouring courts matted out, burned-in labels, one black frame between segments), one
cached call per batch, at the fps each question needs:

  j1  whole rallies whose point winners decide a set (3 fps)
  j2  rallies that may be practice / feeds rather than points (3 fps)
  j3  gaps before rallies where a point may have been missed (1.25 fps)

Rally ids are fusion's (data/<m>/match.json `R###`; `ext.astra_id` is the annotations id). The
question list is QUESTIONS below; edit it (new batch ids) for another match or another round.

  .venv/bin/python pipeline/astra_adjudicate.py plan|run|merge [--only j1] [--dry-run]
Output: data/<m>/astra/adjudication.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import astra  # noqa: E402
import astra_endings as E  # noqa: E402
import config as C  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
VERSION = "v1"
TEMPLATE, SCHEMA = "adjudication_template_v1.txt", "adjudication_schema_v1.json"

# batch -> (fps, kind, [(label, fusion rally id or None, t0, t1)]); times in match seconds.
# Whole rallies: [start - ~0.5, end + ~1.5]. Gaps: previous rally's end -> this rally's serve
# (+0.5 s); the R126 gap spans the set-2/3 changeover, so it is cut into the play-able pieces
# before and after it (the changeover itself, 3872-3916 s, is skipped).
QUESTIONS = {
    "j1": (3.0, "winners", [("R009", "R009", 716.5, 722.5), ("R010", "R010", 727.5, 739.5),
                            ("R011", "R011", 749.5, 760.5), ("R012", "R012", 765.5, 783.5)]),
    "j2": (3.0, "real_point", [("R001", "R001", 547.5, 564.0), ("R121", "R121", 3691.5, 3705.5),
                               ("R134", "R134", 4117.5, 4127.0), ("R141", "R141", 4269.5, 4276.5),
                               ("R153", "R153", 4505.5, 4511.5)]),
    "j3": (1.25, "gap", [("G126A", "R126", 3836.0, 3873.2), ("G126B", "R126", 3916.0, 3952.4),
                         ("G132", "R132", 4077.6, 4097.6), ("G140", "R140", 4235.2, 4256.4),
                         ("G178", "R178", 4992.0, 5004.8)]),
}

ASK = {
    "winners": ("WHOLE RALLY: watch the entire segment. List every point played in it (normally "
                "exactly one; a first-serve fault followed by a second serve is still one point) "
                "with who served, which end won the point and how. is_real_point = yes unless it is "
                "clearly not a competitive point."),
    "real_point": ("REAL POINT OR NOT: decide whether this segment contains a real competitive "
                   "point (a proper serve from behind the service line, then play until a pair "
                   "loses it) or only practice, warm-up hits, feeding/returning balls between "
                   "points, or a replayed let. is_real_point = yes / no / unclear. If yes, list the "
                   "point(s) with the winner."),
    "gap": ("GAP BETWEEN RECORDED POINTS: this segment covers time where we have no point recorded. "
            "List every real point played in it (serve + play until a pair loses it), with clip "
            "times, server, winner and how; an empty list if no point was played (players "
            "collecting balls, walking, talking, changing ends). The segment may end just as the "
            "next recorded point's serve starts; do not list that serve. is_real_point: yes if at "
            "least one point was played, no if none, unclear otherwise."),
}


class Match(E.Match):
    def __init__(self, match: str):
        super().__init__(match)
        self.work = C.work_dir(match) / "astra" / "adjudication"
        self.fused = {r["id"]: r for r in json.loads((C.data_dir(match) / "match.json").read_text())["rallies"]}


def plan(m: Match) -> list[dict]:
    out = []
    for bid, (fps, kind, segs) in QUESTIONS.items():
        endings, t = [], 0.0
        for j, (lab, rid, t0, t1) in enumerate(segs):
            lu = C.lineup_at(m.lus, (t0 + t1) / 2)
            near = lu["near"]
            far = "B" if near == "A" else "A"
            n = int(round((t1 - t0) * fps))
            t += E.GAP_FRAMES / fps if j else 0.0
            endings.append({"rally": lab.lower(), "label": lab, "fusion_rally": rid, "t0": t0,
                            "t1": round(t0 + n / fps, 3), "frames": n, "clip_t0": round(t, 3),
                            "near_team": near, "far_team": far, "near": lu["teams"][near],
                            "far": lu["teams"][far]})
            t += n / fps
        out.append({"id": bid, "kind": kind, "fps": fps, "dur_s": round(t, 3),
                    "frames": int(round(t * fps)), "endings": endings})
    m.work.mkdir(parents=True, exist_ok=True)
    (m.work / "plan.json").write_text(json.dumps({"made": dt.datetime.now().isoformat(timespec="seconds"),
                                                  "batches": out}, indent=1))
    return out


def render(m: Match, b: dict) -> str:
    tpl = (m.data / "prompts" / TEMPLATE).read_text()
    players = "\n".join(f"- {m.descriptor(p)}" for p in ("P1", "P2", "P3", "P4"))
    labels = "\n".join(f"- {e['label']} (clip {e['clip_t0']:.2f}-{e['clip_t0'] + e['frames'] / b['fps']:.2f} s): "
                       f"near = {' + '.join(e['near'])}, far = {' + '.join(e['far'])}" for e in b["endings"])
    return tpl.format(fps=f"{b['fps']:g}", players=players, labels=labels, question=ASK[b["kind"]])


def run_batch(m: Match, b: dict, dry_run: bool = False) -> dict:
    clip = E.build_batch(m, b)
    est = E.payload_estimate(m, b, clip)
    prompt = render(m, b)
    schema = json.loads((m.data / "prompts" / SCHEMA).read_text())
    meta = {"batch": b["id"], "kind": b["kind"], "version": VERSION,
            "segments": [e["label"] for e in b["endings"]], "payload_est_bytes": int(est),
            "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()[:16]}
    return astra.ask(m.id, prompt, schema, start=0.0, dur=b["dur_s"], clip=clip, payload_est=est,
                     fps=b["fps"], res=E.H, modalities=("frames",), effort="low",
                     purpose=f"adjudication {b['id']} ({b['kind']}, {len(b['endings'])} segments)",
                     tag=f"adjudication_{b['id']}_{VERSION}", meta=meta, dry_run=dry_run)


def result(m: Match, b: dict) -> dict | None:
    p = C.work_dir(m.id) / "astra" / f"adjudication_{b['id']}_{VERSION}.json"
    if not p.exists():
        return None
    r = json.loads(p.read_text())
    return r if (r.get("meta") or {}).get("segments") == [e["label"] for e in b["endings"]] else None


def merge(m: Match, batches: list[dict]) -> dict:
    out = {"q1_set1_game2_winners": {}, "q2_missing_points": {}, "q3_real_points": {}}
    calls = {}
    for b in batches:
        r = result(m, b)
        if not (r and r.get("status") == "ok" and r.get("answer")):
            continue
        calls[b["id"]] = {"key": r["key"], "usage": r["usage"], "notes": r["answer"]["notes"],
                          "fps": b["fps"], "frames_complete": r["answer"]["frames_complete"]}
        got = {a["label"].strip().upper(): a for a in r["answer"]["segments"]}
        for e in b["endings"]:
            a = got.get(e["label"])
            if a is None:
                continue
            team = {"near": e["near_team"], "far": e["far_team"]}
            to_t = lambda t: round(e["t0"] + t - e["clip_t0"], 2) if t is not None and t >= 0 else None  # noqa: E731
            pts = [{"t_start": to_t(p["t_start"]), "t_end": to_t(p["t_end"]),
                    "server": p["server"], "server_team": C.team_of(m.lus, p["server"], e["t0"]) if p["server"] != "unclear" else "unknown",
                    "winner_team": team.get(p["winner_end"], "unknown"), "winner_end": p["winner_end"],
                    "how": p["how"], "confidence": p["confidence"]} for p in a["points"]]
            rec = {"segment": e["label"], "window_s": [e["t0"], e["t1"]], "batch": b["id"],
                   "raw_ref": r["key"], "is_real_point": a["is_real_point"], "points": pts,
                   "evidence": a["evidence"], "confidence": a["confidence"]}
            if b["kind"] == "winners":
                out["q1_set1_game2_winners"][e["fusion_rally"]] = rec
            elif b["kind"] == "real_point":
                out["q3_real_points"][e["fusion_rally"]] = rec
            else:
                q = out["q2_missing_points"].setdefault(e["fusion_rally"], {"segments": [], "points": []})
                q["segments"].append(rec)
                q["points"] += pts
                q["missing_point_played"] = bool(q["points"]) or q.get("missing_point_played", False)
    doc = {"match": m.id, "made": dt.datetime.now().isoformat(timespec="seconds"),
           "source": "pipeline/astra_adjudicate.py: Astra on labelled source clips (whole view + far-half zoom)",
           "conventions": {
               "rally ids": "fusion's (data/<m>/match.json R###)",
               "winner_team / server_team": "from the answer's near/far end and the line-up at that time",
               "t_start / t_end": "match seconds (clip times mapped back; +-1/fps)",
               "q2": "missing_point_played = at least one point listed in the gap segment(s) before that rally",
               "q3": "is_real_point yes/no/unclear",
               "confidence": "Astra's own 0-1"},
           "calls": calls, **out}
    (m.data / "adjudication.json").write_text(json.dumps(doc, indent=1))
    return doc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("cmd", choices=["plan", "run", "merge"])
    ap.add_argument("--match")
    ap.add_argument("--only")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    m = Match(a.match or C.default_match())
    batches = plan(m)
    if a.cmd == "plan":
        for b in batches:
            print(b["id"], b["kind"], b["fps"], b["frames"], [e["label"] for e in b["endings"]])
        return 0
    if a.cmd == "merge":
        d = merge(m, batches)
        print(json.dumps({k: d[k] for k in ("q1_set1_game2_winners", "q2_missing_points", "q3_real_points")}, indent=1)[:6000])
        return 0
    for b in batches:
        if a.only and b["id"] not in a.only.split(","):
            continue
        if result(m, b) and result(m, b).get("status") == "ok":
            continue
        try:
            r = run_batch(m, b, a.dry_run)
        except astra.AstraQuotaError as e:
            print("STOPPED: credits/rate limit", str(e)[-200:])
            return 3
        except astra.AstraRefused as e:
            print("STOPPED:", e)
            return 4
        if not a.dry_run:
            print(b["id"], r.get("status"), r["usage"]["input_tokens"], (r.get("answer") or {}).get("notes", "")[:150])
    return 0


if __name__ == "__main__":
    sys.exit(main())
