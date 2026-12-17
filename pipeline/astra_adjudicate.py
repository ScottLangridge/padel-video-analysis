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
  .venv/bin/python pipeline/astra_adjudicate.py plan|run|merge --round 2     # see round2_targets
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
    path = m.data / "adjudication.json"
    prev = json.loads(path.read_text()) if path.exists() else {}
    doc = {**prev, **doc}            # later rounds (round2, ...) are kept
    path.write_text(json.dumps(doc, indent=1))
    return doc


# ---------------------------------------------------------------------------- round 2
# Whole-rally re-check of the real points fusion is least sure of: winner confidence < R2_CONF, plus
# every point of the set-1 games whose outcome decides the set (R2_SET1_GAMES, from fuse_report.md),
# minus rallies already settled in round 1. The target list is frozen on first plan
# (work/<m>/astra/adjudication/round2_targets.json): match.json changes when fusion re-runs.
R2_VERSION = "r2v1"
R2_TEMPLATE, R2_SCHEMA = "adjudication_template_r2v1.txt", "adjudication_schema_r2v1.json"
R2_FPS = 2.5
R2_BACK_S = 7.0        # clip = [max(start - 0.5, end - R2_BACK_S), end + R2_POST_S]: long rallies
R2_POST_S = 2.0        # keep only their last 7 s (8 calls x ~185 frames under the exec cap)
R2_MAX_FRAMES = 185    # ~304 KB/frame measured (e01) -> ~56 MB raw, ~59 MB with the safety factor
R2_CONF = 0.85
R2_SET1_GAMES = [("R001", "R008"), ("R013", "R019"), ("R030", "R035"), ("R040", "R045"), ("R046", "R051")]


def _not_point(r: dict) -> bool:
    return "suspected_not_a_point" in r["ext"].get("flags", []) or bool(r["ext"].get("score", {}).get("map_not_a_point"))


def round2_targets(m: Match) -> list[dict]:
    p = m.work / "round2_targets.json"
    if p.exists():
        return json.loads(p.read_text())
    rs = list(m.fused.values())
    ids = [r["id"] for r in rs]
    r1 = json.loads((m.data / "adjudication.json").read_text())
    done = set(r1.get("q1_set1_game2_winners", {})) | set(r1.get("q3_real_points", {}))
    why = {}
    for r in rs:
        if r["winner_team"] and not _not_point(r) and (r.get("confidence") or 0) < R2_CONF:
            why.setdefault(r["id"], []).append(f"winner confidence {r['confidence']:.2f}")
    for a, b in R2_SET1_GAMES:
        for k in ids[ids.index(a):ids.index(b) + 1]:
            if not _not_point(m.fused[k]):
                why.setdefault(k, []).append(f"set-1 game {a}..{b}")
    out = [{"rally": k, "why": why[k], "winner_before": m.fused[k]["winner_team"],
            "confidence_before": m.fused[k].get("confidence"), "start_t": m.fused[k]["start_t"],
            "end_t": m.fused[k]["end_t"]} for k in ids if k in why and k not in done]
    m.work.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=1))
    return out


def plan_round2(m: Match) -> list[dict]:
    segs = []
    for tg in round2_targets(m):
        t1 = tg["end_t"] + R2_POST_S
        t0 = max(tg["start_t"] - 0.5, tg["end_t"] - R2_BACK_S)
        n = int(round((t1 - t0) * R2_FPS))
        lu = C.lineup_at(m.lus, (t0 + t1) / 2)
        near = lu["near"]
        far = "B" if near == "A" else "A"
        segs.append({"rally": tg["rally"].lower() + "_r2", "label": tg["rally"], "fusion_rally": tg["rally"],
                     "t0": round(t0, 3), "t1": round(t0 + n / R2_FPS, 3), "frames": n,
                     "cut": t0 > tg["start_t"] - 0.5, "near_team": near, "far_team": far,
                     "near": lu["teams"][near], "far": lu["teams"][far]})
    n_b = len(E._greedy([e["frames"] for e in segs], R2_MAX_FRAMES))
    cap = next(c for c in range(max(e["frames"] for e in segs), R2_MAX_FRAMES + 1)
               if len(E._greedy([e["frames"] for e in segs], c)) <= n_b)
    out = []
    for i, idx in enumerate(E._greedy([e["frames"] for e in segs], cap)):
        b, t = [segs[j] for j in idx], 0.0
        for j, e in enumerate(b):
            t += E.GAP_FRAMES / R2_FPS if j else 0.0
            e["clip_t0"] = round(t, 3)
            t += e["frames"] / R2_FPS
        out.append({"id": f"k{i + 1:02d}", "kind": "round2", "fps": R2_FPS, "dur_s": round(t, 3),
                    "frames": int(round(t * R2_FPS)), "endings": b})
    (m.work / "plan_round2.json").write_text(json.dumps(out, indent=1))
    return out


def render_round2(m: Match, b: dict) -> str:
    tpl = (m.data / "prompts" / R2_TEMPLATE).read_text()
    players = "\n".join(f"- {m.descriptor(p)}" for p in ("P1", "P2", "P3", "P4"))
    labels = "\n".join(f"- {e['label']} (clip {e['clip_t0']:.2f}-{e['clip_t0'] + e['frames'] / b['fps']:.2f} s"
                       f"{', joined mid-rally' if e['cut'] else ''}): near = {' + '.join(e['near'])}, "
                       f"far = {' + '.join(e['far'])}" for e in b["endings"])
    return tpl.format(fps=f"{b['fps']:g}", players=players, labels=labels)


def run_round2_batch(m: Match, b: dict, dry_run: bool = False) -> dict:
    clip = E.build_batch(m, b)
    est = E.payload_estimate(m, b, clip)
    prompt = render_round2(m, b)
    schema = json.loads((m.data / "prompts" / R2_SCHEMA).read_text())
    meta = {"batch": b["id"], "kind": "round2", "version": R2_VERSION,
            "segments": [e["label"] for e in b["endings"]], "payload_est_bytes": int(est),
            "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()[:16]}
    return astra.ask(m.id, prompt, schema, start=0.0, dur=b["dur_s"], clip=clip, payload_est=est,
                     fps=b["fps"], res=E.H, modalities=("frames",), effort="low",
                     purpose=f"adjudication round 2 {b['id']} ({len(b['endings'])} rallies)",
                     tag=f"adjudication_{b['id']}_{R2_VERSION}", meta=meta, dry_run=dry_run)


def result_round2(m: Match, b: dict) -> dict | None:
    p = C.work_dir(m.id) / "astra" / f"adjudication_{b['id']}_{R2_VERSION}.json"
    if not p.exists():
        return None
    r = json.loads(p.read_text())
    return r if (r.get("meta") or {}).get("segments") == [e["label"] for e in b["endings"]] else None


def merge_round2(m: Match, batches: list[dict]) -> dict:
    tg = {t["rally"]: t for t in round2_targets(m)}
    rallies, calls = {}, {}
    for b in batches:
        r = result_round2(m, b)
        if not (r and r.get("status") == "ok" and r.get("answer")):
            continue
        calls[b["id"]] = {"key": r["key"], "usage": r["usage"], "notes": r["answer"]["notes"],
                          "frames_complete": r["answer"]["frames_complete"]}
        got = {a["label"].strip().upper(): a for a in r["answer"]["segments"]}
        for e in b["endings"]:
            a = got.get(e["label"])
            if a is None:
                continue
            team = {"near": e["near_team"], "far": e["far_team"]}
            w = team.get(a["winner_end"], "unknown")
            t = tg[e["fusion_rally"]]
            rallies[e["fusion_rally"]] = {
                "window_s": [e["t0"], e["t1"]], "joined_mid_rally": e["cut"], "batch": b["id"], "raw_ref": r["key"],
                "is_real_point": a["is_real_point"], "winner_team": w, "winner_end": a["winner_end"],
                "last_hitter": a["last_hitter"], "how": a["how"], "error_type": a["error_type"],
                "t_end": round(e["t0"] + a["t_end"] - e["clip_t0"], 2) if a["t_end"] >= 0 else None,
                "evidence": a["evidence"], "confidence": a["confidence"],
                "why_asked": t["why"], "winner_before": t["winner_before"], "confidence_before": t["confidence_before"],
                "flipped": w in ("A", "B") and t["winner_before"] in ("A", "B") and w != t["winner_before"]}
    vals = list(rallies.values())
    decided = [x for x in vals if x["winner_team"] in ("A", "B")]
    summary = {"targets": len(tg), "answered": len(vals), "winner_decided": len(decided),
               "flipped": sorted(k for k, x in rallies.items() if x["flipped"]),
               "flipped_conf_ge_0.7": sorted(k for k, x in rallies.items() if x["flipped"] and x["confidence"] >= 0.7),
               "not_real_point": sorted(k for k, x in rallies.items() if x["is_real_point"] == "no"),
               "unclear_winner": sorted(k for k, x in rallies.items() if x["winner_team"] not in ("A", "B")),
               "tokens": {"input": sum(c["usage"]["input_tokens"] for c in calls.values()),
                          "output": sum(c["usage"]["output_tokens"] for c in calls.values())}}
    path = m.data / "adjudication.json"
    doc = json.loads(path.read_text())
    doc["round2"] = {"made": dt.datetime.now().isoformat(timespec="seconds"),
                     "source": (f"pipeline/astra_adjudicate.py round 2 ({R2_VERSION}): whole-rally clips at "
                                f"{R2_FPS:g} fps (last {R2_BACK_S:g} s of long rallies) + {R2_POST_S:g} s"),
                     "selection": (f"match.json real points with winner confidence < {R2_CONF}, plus the set-1 "
                                   f"games {R2_SET1_GAMES}, minus round 1"),
                     "conventions": {"winner_team": "from winner_end and the line-up; team A = the pair with P1",
                                     "flipped": "winner_team differs from match.json's winner when asked (winner_before)",
                                     "t_end": "match seconds"},
                     "summary": summary, "calls": calls, "rallies": rallies}
    path.write_text(json.dumps(doc, indent=1))
    return doc["round2"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("cmd", choices=["plan", "run", "merge"])
    ap.add_argument("--round", type=int, default=1)
    ap.add_argument("--match")
    ap.add_argument("--only")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    m = Match(a.match or C.default_match())
    if a.round == 2:
        return main_round2(m, a)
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


def main_round2(m: Match, a) -> int:
    batches = plan_round2(m)
    if a.cmd == "plan":
        for b in batches:
            print(b["id"], b["frames"], [e["label"] for e in b["endings"]])
        n = sum(b["frames"] for b in batches)
        print(f"{len(batches)} calls, {n} frames, est input ~{len(batches) * 23000 + n * 222:,}")
        return 0
    if a.cmd == "merge":
        print(json.dumps(merge_round2(m, batches)["summary"], indent=1))
        return 0
    for b in batches:
        if a.only and b["id"] not in a.only.split(","):
            continue
        r = result_round2(m, b)
        if r and r.get("status") == "ok":
            continue
        try:
            r = run_round2_batch(m, b, a.dry_run)
        except astra.AstraQuotaError as e:
            print("STOPPED: credits/rate limit", str(e)[-200:])
            return 3
        except astra.AstraRefused as e:
            print("STOPPED:", e)
            return 4
        if not a.dry_run:
            print(b["id"], r.get("status"), r["usage"]["input_tokens"], (r.get("answer") or {}).get("notes", "")[:150], flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
