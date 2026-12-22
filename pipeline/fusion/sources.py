"""Where the rallies come from: Astra's annotations (`AstraRallies`) or, without Astra, the local
in-play windows (`LocalRallies`).

A source supplies the rally documents every step reads (`ann`: annotation-shaped rallies,
`ov`: overview-shaped players / warm-up / periods, `lineups`), decides how the rallies are
finished (the score model, or "nothing known"), and its own provenance and report lines."""
from __future__ import annotations

import config as C
import artefacts
import lineup_rules

from . import report
from .score_fit import fit_score


class AstraRallies:
    """data/<m>/astra/annotations.json + overview.json (astra_merge)."""
    uses_rallies_local = False
    ball_rally_ids = True       # ball.json's ext.rally_id names these rallies (ball tracks Astra's)
    # where a rally's ends come from when the tracks cannot say: (prov source, prov note, report wording)
    sides_fallback = ("astra", "overview", "the overview")

    def __init__(self, inp):
        self.ann = inp.ann
        self.ov = inp.ov
        if not self.ov:
            raise SystemExit("fuse: annotations.json without overview.json (run astra_merge)")
        self.lineups = self.ann.get("lineups") or self.ov.get("lineups")

    def finish(self, works, scored, inp, stats):
        """The padel score model: winners, confidences and scores. Returns score_info."""
        return fit_score(works, scored, inp, self.ov, stats)

    def provenance_stage(self, match_id):
        return {"name": "astra_annotate", "outputs": [artefacts.artefact_rel(match_id, "annotations")],
                "produced": ["rallies.*", "shots.type", "events[hit].player", "events[hit].t"],
                "notes": self.ann.get("source")}

    def report_lines(self, ctx):
        return report.score_sections(ctx)


class LocalRallies:
    """No Astra: annotations- and overview-shaped stand-ins from the local stages.
    Rallies = work/<m>/rallies_local.json windows (no hits, servers or winners); line-ups,
    ends and changeovers from players.json via lineup_rules.lineups; players from players.json."""
    uses_rallies_local = True
    ball_rally_ids = False      # ball.json's rally ids are Astra's, not these windows': ball events by time

    def __init__(self, inp, read):
        loc = read(inp.paths["rallies_local"])
        if not loc or not inp.tr.ok:
            raise SystemExit("fuse: no Astra annotations, and no local fallback: needs work/<m>/players.json "
                             "and work/<m>/rallies_local.json (run.py all --no-astra runs both)")
        m = inp.match_id
        lus = lineup_rules.lineups(m)
        breaks = sorted(c["t_to"] for c in lineup_rules.set_break_changeovers(lineup_rules.changeovers(m), unknown_is_break=False))
        rallies = []
        for r in loc["rallies"]:
            lu = lineup_rules.lineup_at(lus, r["start_s"])
            rallies.append({"id": r["id"], "start_s": r["start_s"], "end_s": r["end_s"], "serve_t": None,
                            "set": 1 + sum(r["start_s"] >= b for b in breaks), "near_team": lu["near"],
                            "server": None, "serving_team": None, "serve_side_camera": None,
                            "last_hitter": None, "end_reason": "unknown", "winner_team": None,
                            "end_confidence": None, "score": None,
                            "notes": f"local in-play score: mean {r['p_mean']}, max {r['p_max']}",
                            "chunks": None, "flags": ["no_astra"], "hits": []})
        self.ann = {"source": loc.get("source"), "lineups": lus, "rallies": rallies}
        pj = inp.tr.doc
        first = lus[0]
        players = [{"id": pid, "team": lineup_rules.team_of(lus, pid, 0.0),
                    "descriptor": (pj["players"][pid].get("appearance") or pid) + ". (player tracker colours)",
                    "start_end": "near" if first["near"] == lineup_rules.team_of(lus, pid, 0.0) else "far" if first["near"] else None,
                    "start_position": None} for pid in sorted(pj["players"])]
        changeovers = [{"t_s": x["from_s"], "near_team_after": x["near"]} for x in lus[1:] if x.get("near")]
        ov = {"source": "local (players.json, match_config)", "players": players, "teams": first["teams"],
              "warmup_end_s": C.warmup_end_s(m), "match_end_s": None,
              "periods": [{"start_s": c["t_from"], "end_s": c["t_to"], "kind": "changeover"}
                          for c in lineup_rules.changeovers(m)],
              "changeovers": changeovers}
        self.ov = inp.ov or ov          # an overview without annotations is still used
        self.lineups = self.ann.get("lineups") or self.ov.get("lineups")
        # without an Astra overview, the fallback ends are players.json's line-ups (near_team above)
        self.sides_fallback = AstraRallies.sides_fallback if inp.ov else \
            ("fused", "players.json line-ups", "the players.json line-ups")

    def finish(self, works, scored, inp, stats):
        """Honest provenance for rallies built without Astra: times from the local in-play score,
        nothing else known. Returns score_info."""
        for w in works:
            r = w.out
            r["source"] = "cv"
            r["confidence"] = None
            r["prov"]["end_reason"] = {"source": "fused", "confidence": 0.0, "note": "no Astra: not known"}
            r["prov"]["teams"] = {"source": "cv", "note": "line-up from players.json (config.lineups)"}  # output text, kept as written before the split
            r["prov"]["start_t"] = {"source": "cv", "note": "rallies_local.py in-play score (players + activity)"}
            r["prov"]["winner_team"] = {"source": "fused", "confidence": 0.0, "rule": "no_astra",
                                        "note": "no Astra: winners not known"}
            for k in ("astra_id", "astra_server", "astra_last_hitter", "astra_end_reason", "astra_winner_team"):
                r["ext"].pop(k, None)
            r["ext"]["local_id"] = w.ann["id"]
        return {"golden_point": None, "golden_point_by_set": {}, "sets": [], "games": [],
                "reliability": {}, "format_log_evidence": [],
                "note": "no Astra: score model not run (no hits, servers or winners)"}

    def provenance_stage(self, match_id):
        return {"name": "rallies_local", "outputs": [artefacts.artefact_rel(match_id, "rallies_local")],
                "produced": ["rallies.start_t", "rallies.end_t"], "notes": self.ann.get("source")}

    def report_lines(self, ctx):
        return ["## Winners and score", "", "- no Astra annotations: rallies are the local in-play windows "
                "(work/<m>/rallies_local.json); no hits, servers, winners or scores (score model not run)", ""]


def rally_source(inp, read):
    """Astra's rallies when annotations.json exists, else the local windows."""
    return AstraRallies(inp) if inp.ann is not None else LocalRallies(inp, read)
