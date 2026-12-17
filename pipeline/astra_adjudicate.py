"""Targeted Astra adjudication of the points fusion cannot settle (questions from fuse v2,
work/<m>/fuse_report.md). Same clip technique as astra_endings.py (whole view + magnified far
half, neighbouring courts matted out, burned-in labels, one black frame between segments), one
cached call per batch, at the fps each question needs:

  j1  whole rallies whose point winners decide a set (3 fps)
  j2  rallies that may be practice / feeds rather than points (3 fps)
  j3  gaps before rallies where a point may have been missed (1.25 fps)

Rally ids are fusion's (data/<m>/match.json `R###`; `ext.astra_id` is the annotations id). The
question list is QUESTIONS below; edit it (new batch ids) for another match or another round.
Round 2 (whole-rally re-check, see round2_targets) is the same job with another configuration
(ROUNDS): its own prompt version, plan and merge.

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
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import astra  # noqa: E402
import astra_clips as K  # noqa: E402
import astra_endings as E  # noqa: E402
import astra_job as J  # noqa: E402
import artefacts  # noqa: E402
import lineup_rules  # noqa: E402
import match_cli  # noqa: E402
import jsonio  # noqa: E402
from schema import PLAYER_IDS  # noqa: E402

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
    """The adjudication job's view of a match: the endings job's (answers, source video,
    line-ups, player descriptors; annotations.json loaded up front) with its own scratch dir
    work/<m>/astra/adjudication and fusion's rallies (data/<m>/match.json)."""

    def __init__(self, match: str):
        super().__init__(match)
        self.job_dir = self.scratch("adjudication")
        self.clips = K.PanelClips(match, self.source, self.job_dir)
        self.fused = {r["id"]: r for r in json.loads(artefacts.artefact(match, "match").read_text())["rallies"]}


def plan(m: Match) -> list[dict]:
    out = []
    for bid, (fps, kind, segs) in QUESTIONS.items():
        endings = []
        for lab, rid, t0, t1 in segs:
            lu = lineup_rules.lineup_at(m.lus, (t0 + t1) / 2)
            near = lu["near"]
            far = lineup_rules.far_team_of(near)
            n = int(round((t1 - t0) * fps))
            endings.append({"rally": lab.lower(), "label": lab, "fusion_rally": rid, "t0": t0,
                            "t1": round(t0 + n / fps, 3), "frames": n, "clip_t0": None,   # set by layout
                            "near_team": near, "far_team": far, "near": lu["teams"][near],
                            "far": lu["teams"][far]})
        t = K.layout(endings, fps)
        out.append({"id": bid, "kind": kind, "fps": fps, "dur_s": round(t, 3),
                    "frames": int(round(t * fps)), "endings": endings})
    m.job_dir.mkdir(parents=True, exist_ok=True)
    jsonio.write_json(m.job_dir / "plan.json", {"made": dt.datetime.now().isoformat(timespec="seconds"),
                                               "batches": out})
    return out


def render(m: Match, b: dict, rnd: "Round") -> str:
    """The prompt of a batch. Round 1 asks the question of the batch's kind; round 2 marks the
    segments that join a long rally mid-way. The text is hashed into the cache key."""
    tpl = (m.data / "prompts" / rnd.template).read_text()
    players = "\n".join(f"- {m.descriptor(p)}" for p in PLAYER_IDS)
    labels = "\n".join(f"- {e['label']} (clip {e['clip_t0']:.2f}-{e['clip_t0'] + e['frames'] / b['fps']:.2f} s"
                       f"{', joined mid-rally' if e.get('cut') else ''}): near = {' + '.join(e['near'])}, "
                       f"far = {' + '.join(e['far'])}" for e in b["endings"])
    question = {"question": ASK[b["kind"]]} if b["kind"] in ASK else {}
    return tpl.format(fps=f"{b['fps']:g}", players=players, labels=labels, **question)


def run_batch(m: Match, b: dict, rnd: "Round", dry_run: bool = False) -> dict:
    clip = m.clips.batch(b)
    est = m.clips.payload_estimate(b, clip)
    prompt = render(m, b, rnd)
    schema = json.loads((m.data / "prompts" / rnd.schema).read_text())
    meta = {"batch": b["id"], "kind": b["kind"], "version": rnd.version,
            "segments": [e["label"] for e in b["endings"]], "payload_est_bytes": int(est),
            "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()[:16]}
    return astra.ask(m.id, prompt, schema, start=0.0, dur=b["dur_s"], clip=clip, payload_est=est,
                     fps=b["fps"], res=K.H, modalities=("frames",), effort="low",
                     purpose=rnd.purpose(b), tag=f"adjudication_{b['id']}_{rnd.version}", meta=meta,
                     dry_run=dry_run)


def result(m: Match, b: dict, version: str = VERSION) -> dict | None:
    """The cached answer of batch b for `version`, if it asked exactly b's segments."""
    r = m.index.tag(f"adjudication_{b['id']}_{version}")
    if r is None:
        return None
    return r if (r.get("meta") or {}).get("segments") == [e["label"] for e in b["endings"]] else None


def merged(r: dict | None) -> bool:
    """An answer the merges use: status ok, an answer, and frames_complete not false (the model
    said it saw every frame), as in the endings and chunk merges (A-5). Which answers `run` skips
    is unchanged (AdjudicationJob.answered)."""
    return bool(r and r.get("status") == "ok" and r.get("answer") and r["answer"].get("frames_complete", True))


def merge(m: Match, batches: list[dict]) -> dict:
    out = {"q1_set1_game2_winners": {}, "q2_missing_points": {}, "q3_real_points": {}}
    calls = {}
    for b in batches:
        r = result(m, b)
        if not merged(r):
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
                    "server": p["server"], "server_team": lineup_rules.team_of(m.lus, p["server"], e["t0"]) if p["server"] != "unclear" else "unknown",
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
    path = artefacts.artefact(m.id, "adjudication")
    prev = json.loads(path.read_text()) if path.exists() else {}
    doc = {**prev, **doc}            # later rounds (round2, ...) are kept
    jsonio.write_json(path, doc)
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
    p = m.job_dir / "round2_targets.json"
    if p.exists():
        return json.loads(p.read_text())
    rs = list(m.fused.values())
    ids = [r["id"] for r in rs]
    r1 = json.loads(artefacts.artefact(m.id, "adjudication").read_text())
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
    m.job_dir.mkdir(parents=True, exist_ok=True)
    jsonio.write_json(p, out)
    return out


def plan_round2(m: Match) -> list[dict]:
    segs = []
    for tg in round2_targets(m):
        t1 = tg["end_t"] + R2_POST_S
        t0 = max(tg["start_t"] - 0.5, tg["end_t"] - R2_BACK_S)
        n = int(round((t1 - t0) * R2_FPS))
        lu = lineup_rules.lineup_at(m.lus, (t0 + t1) / 2)
        near = lu["near"]
        far = lineup_rules.far_team_of(near)
        segs.append({"rally": tg["rally"].lower() + "_r2", "label": tg["rally"], "fusion_rally": tg["rally"],
                     "t0": round(t0, 3), "t1": round(t0 + n / R2_FPS, 3), "frames": n,
                     "cut": t0 > tg["start_t"] - 0.5, "near_team": near, "far_team": far,
                     "near": lu["teams"][near], "far": lu["teams"][far]})
    out = []
    for i, b in enumerate(K.pack([e["frames"] for e in segs], segs, cap=R2_MAX_FRAMES)):
        t = K.layout(b, R2_FPS)
        out.append({"id": f"k{i + 1:02d}", "kind": "round2", "fps": R2_FPS, "dur_s": round(t, 3),
                    "frames": int(round(t * R2_FPS)), "endings": b})
    jsonio.write_json(m.job_dir / "plan_round2.json", out)
    return out


def merge_round2(m: Match, batches: list[dict]) -> dict:
    tg = {t["rally"]: t for t in round2_targets(m)}
    rallies, calls = {}, {}
    for b in batches:
        r = result(m, b, R2_VERSION)
        if not merged(r):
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
    path = artefacts.artefact(m.id, "adjudication")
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
    jsonio.write_json(path, doc)
    return doc["round2"]


# ---------------------------------------------------------------------------- the job
def show_plan_round1(batches: list[dict]) -> None:
    for b in batches:
        print(b["id"], b["kind"], b["fps"], b["frames"], [e["label"] for e in b["endings"]])


def show_plan_round2(batches: list[dict]) -> None:
    for b in batches:
        print(b["id"], b["frames"], [e["label"] for e in b["endings"]])
    n = sum(b["frames"] for b in batches)
    print(f"{len(batches)} calls, {n} frames, est input "
          f"~{len(batches) * astra.CALL_OVERHEAD_TOKENS + n * astra.PANEL_FRAME_TOKENS_R2:,}")


def show_merge_round1(m: Match, batches: list[dict]) -> None:
    d = merge(m, batches)
    print(json.dumps({k: d[k] for k in ("q1_set1_game2_winners", "q2_missing_points", "q3_real_points")}, indent=1)[:6000])


def show_merge_round2(m: Match, batches: list[dict]) -> None:
    print(json.dumps(merge_round2(m, batches)["summary"], indent=1))


@dataclass(frozen=True)
class Round:
    """One adjudication round: its prompt version and how it plans, names, merges and reports."""
    version: str
    template: str
    schema: str
    plan: Callable[[Match], list[dict]]
    purpose: Callable[[dict], str]          # the ledger's purpose of a batch's call
    show_plan: Callable[[list[dict]], None]
    show_merge: Callable[[Match, list[dict]], None]
    flush: bool                             # progress lines flushed at once (round 2 did, round 1 not)


ROUNDS = {
    1: Round(VERSION, TEMPLATE, SCHEMA, plan,
             lambda b: f"adjudication {b['id']} ({b['kind']}, {len(b['endings'])} segments)",
             show_plan_round1, show_merge_round1, flush=False),
    2: Round(R2_VERSION, R2_TEMPLATE, R2_SCHEMA, plan_round2,
             lambda b: f"adjudication round 2 {b['id']} ({len(b['endings'])} rallies)",
             show_plan_round2, show_merge_round2, flush=True),
}


class AdjudicationJob(J.AstraJob):
    """The run loop of one round. Deliberately preserved (A-3): no failure cap, an error other
    than quota/refused propagates (traceback), progress is printed (not STATUS.md), and every
    fresh answer is reported as it is: none counts as unusable."""
    max_fails = None
    catch_errors = False

    def __init__(self, m: Match, rnd: Round):
        super().__init__(lambda msg: print(msg, flush=rnd.flush), m.index)
        self.m, self.rnd = m, rnd

    def answered(self, b: dict) -> bool:
        """Skipped by `run`: a cached answer with status ok (frames_complete is not checked)."""
        r = result(self.m, b, self.rnd.version)
        return bool(r and r.get("status") == "ok")

    def call(self, b: dict, dry_run: bool) -> dict:
        return run_batch(self.m, b, self.rnd, dry_run)

    def accept(self, b: dict, r: dict) -> bool:
        return True

    def report_ok(self, b: dict, r: dict) -> str:
        return f"{b['id']} {r.get('status')} {r['usage']['input_tokens']} {(r.get('answer') or {}).get('notes', '')[:150]}"

    def report_quota(self, b: dict, e: Exception) -> str:
        return f"STOPPED: credits/rate limit {str(e)[-200:]}"

    def report_refused(self, b: dict, e: Exception) -> str:
        return f"STOPPED: {e}"


@J.cli_errors
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("cmd", choices=["plan", "run", "merge"])
    ap.add_argument("--round", type=int, default=1)
    match_cli.add_match_arg(ap, help=None)
    ap.add_argument("--only")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    m = Match(match_cli.match_arg(a))
    rnd = ROUNDS[2] if a.round == 2 else ROUNDS[1]      # any other --round value means round 1
    batches = rnd.plan(m)
    if a.cmd == "plan":
        rnd.show_plan(batches)
        return 0
    if a.cmd == "merge":
        rnd.show_merge(m, batches)
        return 0
    job = AdjudicationJob(m, rnd)
    return job.run(batches, dry_run=a.dry_run,
                   skip=lambda b: bool(a.only and b["id"] not in a.only.split(",")) or job.answered(b))


if __name__ == "__main__":
    sys.exit(main())
