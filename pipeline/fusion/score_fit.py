"""Step 5c: the padel score model over the match (docs/PIPELINE.md "fuse" step 5).

`fit_score` fits score_model.py per set window: scoring format per set, source reliabilities
calibrated by EM (Dawid-Skene M-step), and for a `complete` match phase the set-winner sequences
of a finished match. `apply_fit` writes winner_team, confidence, score_before and ext.score onto
the rallies and returns the per-game and per-set summaries (ext.fuse.score)."""
from __future__ import annotations

import itertools
import math
import sys
from collections import Counter
from dataclasses import dataclass

import lineup_rules
import model
import score_model as SM

from .common import r3
from .sets import set_windows

P_UNFINISHED = 0.02     # a set before a set break ends unfinished in the score model
P_UNFINISHED_LAST = 0.3 # the last set may stop at the end of the court booking
P_UNFINISHED_COMPLETE = 1e-6  # match_config set_breaks_complete: a set that closes at a set break is complete
EM_ITERS = 2            # source-reliability calibration rounds
REL_PRIOR_N = 8.0       # pseudo-counts towards the stated confidence
REL_MIN, REL_MAX = 0.52, 0.95
SERVER_REL = 0.85       # prior P(observed server = the real one)
SERVER_PARTNER = 0.12   # prior P(observed server = the real server's partner)
OBS_PRIOR_N = 20.0      # pseudo-counts for the server / side accuracies
P_FORMAT_SWITCH = 0.1   # prior that the scoring format (advantage / golden point) changes between sets
ADJ_MAX_REL = 0.97      # cap on an adjudicated winner's reliability (its own confidence)
SERVER_REL_RANGE = (0.5, 0.95)      # calibrated P(observed server = the real one) is clamped here
SERVER_PARTNER_MIN = 0.02           # ...and P(= the partner) to [this, 1 - server_right - 0.005]
SIDE_REL_RANGE = (0.55, 0.99)       # calibrated serve-side accuracies are clamped here
ORDER_MIN_WEIGHT = 1e-3             # EM calibrates with the service orders above this weight
CONF_BINS = ((0.6, "lo"), (0.75, "mid"))    # stated confidence < bound -> bin; else "hi"


def conf_bin(c):
    return "lo" if c < CONF_BINS[0][0] else "mid" if c < CONF_BINS[1][0] else "hi"


def p_a(w, rel):
    """P(winner = A | evidence): independent sources combined as log-odds."""
    llr = 0.0
    for name, pick, c in w.sources:
        a = min(ADJ_MAX_REL, c) if name == "adjudication" else rel[(name, conf_bin(c))]
        llr += (1 if pick == "A" else -1) * math.log(a / (1 - a))
    return 1 / (1 + math.exp(-llr))


def assemble(windows, fits):
    chosen, weights, total = SM.combine_sets(fits, [w["lineup"] for w in windows])
    post = [SM.mixed_posterior(f, wt) for f, wt in zip(fits, weights)]
    return {"fits": fits, "chosen": chosen, "weights": weights, "log_evidence": total, "post": post}


@dataclass
class ScoreFit:
    windows: list           # set windows (sets.set_windows)
    rel_prior: dict         # reliability priors per source key
    stated: dict            # stated confidences per source key (the `n` of the report)
    rel: dict               # the calibrated reliabilities
    goldens: list           # scoring format per set (True = golden point)
    set_ev: dict            # {golden: [log evidence per set]} of the first fit (format choice)
    res: dict               # the final fit (assemble + outcomes for complete match phases)
    alt: dict               # the other format per set, for comparison


class ScoreModelFit:
    """The score model over the set windows of one match. `uncovered(a, b)` is the seconds of
    [a, b] no Astra chunk covered; `notes` collects report notes."""

    def __init__(self, cfg, uncovered, notes):
        self.cfg = cfg
        self.uncovered = uncovered
        self.notes = notes

    def set_end_prior(self, w):
        """(P(set ends unfinished), closing gap informative) for one set window. With match_config
        `set_breaks_complete: true` the players changed ends at a set break because the set was over:
        a set that closes at a set break must be complete, and its closing dead time (last rally ->
        changeover) is evidence about missed points like any other gap."""
        if w["at_break"] and self.cfg.get("set_breaks_complete"):
            return P_UNFINISHED_COMPLETE, True
        if w.get("ends_match"):
            # the match phase is `complete`: the match was played to its end, so its last set is finished
            return P_UNFINISHED_COMPLETE, bool(self.cfg.get("set_breaks_complete"))
        return (P_UNFINISHED_LAST if w["last"] else P_UNFINISHED), False

    def observations(self, rs, rel):
        obs = []
        for j, w in enumerate(rs):
            r, g = w.out, w.serve
            prev_end = rs[j - 1].out["end_t"] if j else r["start_t"]
            obs.append(SM.Obs(p_a=p_a(w, rel), server=g["server_obs"],
                              server_rel=rel["server:right"], server_mate=rel["server:partner"],
                              side=g["side"], side_rel=rel["side:" + g["side_cat"]] if g["side"] else 0.5,
                              q_skip=w.q_skip, missed_scale=w.missed_scale,
                              gap_s=r["start_t"] - prev_end, uncovered_s=self.uncovered(prev_end, r["start_t"])))
        return obs

    def fit_match(self, windows, goldens, rel, orders=None):
        """The score model over every set (goldens: the scoring format per set); `orders` (one list
        per set) restricts the service orders. A match phase that is `complete` (match_config
        phases) constrains who won its sets: each set is fitted conditioned on either winner and
        only the set-winner sequences of a finished best-of-N match are combined
        (score_model.match_outcomes); the most probable one is used, the others are reported."""
        def fit(i, w, ew=None):
            p_unf, close_inf = self.set_end_prior(w)
            return SM.fit_set(self.observations(w["rallies"], rel), w["lineup"], goldens[i], w["open"], w["close"],
                              p_unf, orders[i] if orders else None, close_informative=close_inf, end_weights=ew)

        groups = {}         # id(match phase) -> window indices, for complete match phases
        for i, w in enumerate(windows):
            if w.get("phase") is not None and w["phase"].get("complete"):
                groups.setdefault(id(w["phase"]), []).append(i)
        if not groups:
            return assemble(windows, [fit(i, w) for i, w in enumerate(windows)])
        cond = {}           # window index -> {"A": fits, "B": fits}
        fits = [None] * len(windows)
        for i, w in enumerate(windows):
            if any(i in g for g in groups.values()):
                cond[i] = {"A": fit(i, w, (1.0, 0.0)), "B": fit(i, w, (0.0, 1.0))}
            else:
                fits[i] = fit(i, w)
        options = []        # per group: [(window indices, outcome)]
        for idx in groups.values():
            ph = windows[idx[0]]["phase"]
            best_of = int(((ph.get("format") or {}).get("best_of")) or 3)
            outs = SM.match_outcomes(len(idx), best_of)
            known = ph.get("result")
            if known and outs:
                # the players' own result (match_config phases[].result) is a hard constraint
                outs = [o for o in outs if SM.outcome_matches(o, known)]
                if not outs:
                    raise SystemExit(f"fuse: match_config result {known} is not possible for {len(idx)} sets "
                                     f"of a finished best-of-{best_of} match")
            if not outs:    # the phase holds more or fewer sets than a finished match can: no constraint
                note = (f"match phase at {ph['t0']} s: {len(idx)} sets cannot be a finished "
                        f"best-of-{best_of} match; set winners left unconstrained")
                if note not in self.notes:
                    self.notes.append(note)
                outs = [tuple(x) for x in itertools.product("AB", repeat=len(idx))]
            options.append([(idx, o) for o in outs])
        results = []
        for combo in itertools.product(*options):
            fl = list(fits)
            for idx, o in combo:
                for i, team in zip(idx, o):
                    fl[i] = cond[i][team]
            results.append((combo, assemble(windows, fl)))
        z = SM.lse([r["log_evidence"] for _, r in results])
        best_combo, res = max(results, key=lambda cr: cr[1]["log_evidence"])
        res["log_evidence"] = z         # the evidence of the match, summed over its possible outcomes
        res["outcomes"] = sorted(({"sets": [t for _, o in combo for t in o],
                                   "p": math.exp(r["log_evidence"] - z)} for combo, r in results),
                                 key=lambda d: -d["p"])

        def lz(f):
            return SM.lse([x.log_z for x in f.values()])
        # each set on its own (no match constraint): P(A won it | that set's evidence, finished)
        res["independent_p_won_a"] = {windows[i]["set"]: 1 / (1 + math.exp(min(700, lz(c["B"]) - lz(c["A"]))))
                                      for i, c in cond.items()}
        return res

    @staticmethod
    def calibrate(windows, res, goldens, rel_prior, rel_n):
        """One EM step (Dawid-Skene style): every observation type's accuracy = its expected
        agreement with the model's posterior, shrunk towards its prior (rel_prior with rel_n
        pseudo-counts). This is the maximum-likelihood M-step: the posterior includes the
        observation itself. (A leave-one-out variant was tried: where the score structure
        cannot predict a rally it pulls every accuracy towards 0.5, e.g. Astra's winners 0.66 ->
        0.52, whatever their true accuracy, and it flattened every posterior.) Winner sources per
        stated-confidence bin; server: P(observed = the state's server), P(= its partner); serve
        side per category."""
        num, den = Counter(), Counter()
        for si, (w, post) in enumerate(zip(windows, res["post"])):
            sc, fits, wts = SM.Scoring(goldens[si]), res["fits"][si], res["weights"][si]
            ss = SM.StateSpace.get(goldens[si])
            orders = [o for o in sorted(fits) if fits[o].post is not None]
            wsum = sum(wts[o] for o in orders)
            team_of = {p: t for t, ps in w["lineup"].items() for p in ps}
            for i, (rw, p) in enumerate(zip(w["rallies"], post)):
                pp = p["A"] + p["B"]
                for name, pick, c in rw.sources:
                    if name == "adjudication":          # stated reliability, not calibrated
                        continue
                    key = (name, conf_bin(c))
                    num[key] += p[pick]                 # P(point and pick won)
                    den[key] += pp
                g = rw.serve
                srv, side = g["server_obs"], g["side"]
                acc = Counter()
                for o in orders:
                    wo = wts[o] / wsum
                    for st, q in fits[o].post[i]["state_p"].items():
                        if st == SM.DONE:
                            continue
                        e = o[sc.server_index(st)]
                        if srv:
                            acc["right"] += wo * q * (e == srv)
                            acc["mate"] += wo * q * (e != srv and team_of.get(e) == team_of.get(srv))
                        sd = ss.side[ss.idx[st]]
                        if side and sd is not None:
                            acc["side_z"] += wo * q
                            acc["side_ok"] += wo * q * (sd == side)
                if srv:
                    num["server:right"] += acc["right"]
                    num["server:partner"] += acc["mate"]
                    den["server:right"] += 1
                    den["server:partner"] += 1
                if side and acc["side_z"] > 0:
                    num["side:" + g["side_cat"]] += acc["side_ok"] / acc["side_z"]
                    den["side:" + g["side_cat"]] += 1
        new = {}
        for key, pr in rel_prior.items():
            n0 = rel_n[key]
            new[key] = (num[key] + n0 * pr) / (den[key] + n0)
        for key in new:
            if isinstance(key, tuple):
                new[key] = min(REL_MAX, max(REL_MIN, new[key]))
        new["server:right"] = min(SERVER_REL_RANGE[1], max(SERVER_REL_RANGE[0], new["server:right"]))
        new["server:partner"] = min(1 - new["server:right"] - 0.005, max(SERVER_PARTNER_MIN, new["server:partner"]))
        for key in [k for k in new if isinstance(k, str) and k.startswith("side:")]:
            new[key] = min(SIDE_REL_RANGE[1], max(SIDE_REL_RANGE[0], new[key]))
        return new

    def fit(self, windows, scored) -> ScoreFit:
        # reliability per (source, bin): prior = the mean stated confidence in the bin
        stated = {}
        for w in scored:
            for name, _, c in w.sources:
                if name == "adjudication":
                    continue
                stated.setdefault((name, conf_bin(c)), []).append(c)
        rel_prior = {k: min(REL_MAX, max(REL_MIN, sum(v) / len(v))) for k, v in stated.items()}
        rel_n = {k: REL_PRIOR_N for k in rel_prior}
        # server and serve-side observation accuracies (priors; calibrated below like the sources)
        rel_prior.update({"server:right": SERVER_REL, "server:partner": SERVER_PARTNER})
        rel_n.update({"server:right": OBS_PRIOR_N, "server:partner": OBS_PRIOR_N})
        side_prior = {}
        for w in scored:
            if w.serve["side"]:
                side_prior.setdefault("side:" + w.serve["side_cat"], []).append(w.serve["side_rel"])
                stated.setdefault("side:" + w.serve["side_cat"], []).append(1)
            if w.serve["server_obs"]:
                stated.setdefault("server:right", []).append(1)
                stated.setdefault("server:partner", []).append(1)
        for k, v in side_prior.items():
            rel_prior[k], rel_n[k] = sum(v) / len(v), OBS_PRIOR_N
        rel = dict(rel_prior)
        n = len(windows)
        first = {g: self.fit_match(windows, [g] * n, rel) for g in (False, True)}
        # scoring format per set (advantage / golden point), switching between sets is a priori rare
        set_ev = {g: [SM.lse([x.log_z for x in f.values()]) - math.log(len(f)) for f in first[g]["fits"]]
                  for g in (False, True)}
        goldens = SM.choose_formats(set_ev[False], set_ev[True], P_FORMAT_SWITCH)
        res = assemble(windows, [first[g]["fits"][i] for i, g in enumerate(goldens)])
        if EM_ITERS:
            # calibrate with the service orders that carry weight, then refit every order
            keep = [[o for o, wt in sorted(ws.items()) if wt > ORDER_MIN_WEIGHT] for ws in res["weights"]]
            for _ in range(EM_ITERS):
                rel = self.calibrate(windows, res, goldens, rel_prior, rel_n)
                res = self.fit_match(windows, goldens, rel, keep)
            res = self.fit_match(windows, goldens, rel)
        # the other format per set, refitted with the final reliabilities (for comparison only)
        alt = self.fit_match(windows, [not g for g in goldens], rel)
        return ScoreFit(windows=windows, rel_prior=rel_prior, stated=stated, rel=rel, goldens=goldens,
                        set_ev=set_ev, res=res, alt=alt)


def fit_score(works, scored, inp, ov, stats) -> dict:
    """Fit the score model and write its results onto the rallies. Returns score_info
    (ext.fuse.score)."""
    windows = set_windows(works, scored, inp, ov)
    model_fit = ScoreModelFit(inp.cfg, inp.uncovered_s, stats.notes)
    sf = model_fit.fit(windows, scored)
    info = score_info_head(sf)
    sets_summary, games = apply_fit(sf, model_fit)
    info["sets"] = sets_summary
    info["games"] = games
    if sf.res.get("outcomes"):
        info["match"] = match_summary(sf.res, sets_summary)
        if not info["match"]["independent_consistent"]:
            alone, best_o = info["match"]["independent_set_winners"], sf.res["outcomes"][0]
            msg = (f"set winners from each set's evidence alone ({''.join(alone)}) are not a finished match; "
                   f"the match constraint chose {''.join(best_o['sets'])} (p {best_o['p']:.3f})")
            stats.notes.append("MATCH CONSTRAINT OVERRODE THE SET EVIDENCE: " + msg)
            print("fuse: WARNING:", msg, file=sys.stderr)
    return info


def score_info_head(sf: ScoreFit) -> dict:
    windows, goldens, set_ev = sf.windows, sf.goldens, sf.set_ev
    n_golden = sum(goldens)
    return {
        "golden_point": n_golden * 2 > len(windows),
        "golden_point_by_set": {str(w["set"]): g for w, g in zip(windows, goldens)},
        "log_evidence": round(sf.res["log_evidence"], 3),
        "format_log_evidence": [{"set": w["set"], "advantage": round(set_ev[False][i], 3),
                                 "golden": round(set_ev[True][i], 3)} for i, w in enumerate(windows)],
        "format_note": "formats chosen with the prior (uncalibrated) reliabilities and a uniform order prior",
        "reliability": {(k if isinstance(k, str) else f"{k[0]}:{k[1]}"): {
            "prior": r3(sf.rel_prior[k]), "fitted": r3(v), "n": len(sf.stated[k])}
            for k, v in sorted(sf.rel.items(), key=lambda kv: str(kv[0]))}}


def apply_fit(sf: ScoreFit, model_fit: ScoreModelFit):
    """winner_team, confidence, score_before, prov and ext.score per rally from the fit; returns
    (sets summary, games summary)."""
    res, alt, rel = sf.res, sf.alt, sf.rel
    completed, sets_summary, games = [], [], []
    for si, w in enumerate(sf.windows):
        golden = sf.goldens[si]
        sc = SM.Scoring(golden)
        order = res["chosen"][si]
        best = res["fits"][si][order]
        alt_best = alt["fits"][si][alt["chosen"][si]]
        wts = res["weights"][si]
        post = res["post"][si]
        obs = model_fit.observations(w["rallies"], rel)
        cur = None
        for i, (rw, step, astep, p, o) in enumerate(zip(w["rallies"], best.path, alt_best.path, post, obs)):
            r = rw.out
            ext, flags = r["ext"], r["ext"]["flags"]
            s = step["state"]
            pp = p["A"] + p["B"]
            pa = p["A"] / pp if pp > 1e-12 else 0.5
            # winner = the winner on the jointly most likely score path (so winner_team, the
            # path's score_before and score.py's tally all agree); confidence = its posterior
            # P(this rally is a point won by that team). The per-rally argmax stays in prov.
            map_w = step["act"] if step["act"] in ("A", "B") else None
            post_w = ("A" if pa >= 0.5 else "B") if pp >= 0.5 else None
            win = map_w
            conf = p[win] if win else 0.0
            if post_w != map_w:
                flags.append("map_winner_differs_from_posterior")
            if r["end_reason"] == "let":
                win, conf = None, 0.0
            if p["missed"] >= 0.5:
                flags.append("suspected_missing_point_before")
            if p["skip"] >= 0.5 or step["act"] == "skip":
                flags.append("suspected_not_a_point")
            adj_real = (ext.get("adjudication") or {}).get("is_real_point")
            if adj_real is True and step["act"] == "skip":
                flags.append("adjudicated_real_point_not_placed")   # no score path fits it as a point
            elif adj_real is False:
                flags.append("adjudicated_not_a_point")
            raw = next((pk for nm, pk, _ in rw.sources if nm == "astra"), None)
            if win and raw and raw != win:
                flags.append("winner_changed_by_score_model")
            r["winner_team"] = win
            r["confidence"] = r3(conf)
            pw = r["prov"]["winner_team"]
            pw.update(confidence=r3(conf), rule="score_model", p_point=r3(pp),
                      note="posterior of the padel score model over every evidence source")
            pw["candidates"].update(score_model=win, map=map_w, posterior_argmax=post_w, evidence_p_a=r3(o.p_a), posterior_p_a=r3(pa),
                                    alt_format_map=astep["act"] if astep["act"] in ("A", "B") else None)
            exp_server = step["server"]
            exp_side = None if s == SM.DONE else SM.Scoring.side(s)
            ext["score"] = {"p_a": r3(pa), "p_point": r3(pp), "p_not_a_point": r3(p["skip"]),
                            "missed_before": r3(p["missed"]), "map_winner": map_w,
                            "map_missed_before": step["missed"], "map_not_a_point": step["act"] == "skip",
                            "expected_server": exp_server, "observed_server": rw.serve["server_obs"],
                            "expected_side": exp_side, "observed_side": rw.serve["side"],
                            "side_rel": r3(o.side_rel) if o.side else None, "serve_geometry": {
                                k: rw.serve[k] for k in ("geo_side", "astra_side", "depth_gap_m", "d_m")}}
            if s == SM.DONE:
                r["score_before"] = None
                flags.append("after_reconstructed_set_end")
                r["prov"]["score_before"] = {"source": "fused", "confidence": 0.0,
                                             "note": "the score model ends the set before this rally"}
            else:
                sp = SM.state_confidence(res["fits"][si], wts, i, s)
                r["score_before"] = {"sets": [list(x) for x in completed], "games": [s[0], s[1]],
                                     "points": sc.label(s), "serving_team": lineup_rules.team_in(r["teams"], exp_server)}
                r["prov"]["score_before"] = {"source": "fused", "confidence": r3(sp),
                                             "note": f"most likely path of the padel score model "
                                                     f"({'golden point' if golden else 'advantage'}); "
                                                     f"confidence = posterior of this exact score"}
                key = (w["set"], s[0], s[1])
                if key != (cur or {}).get("key"):
                    cur = {"key": key, "set": w["set"], "games_before": [s[0], s[1]], "server": exp_server,
                           "rallies": [], "missed": 0, "skips": 0, "raw_ok": True, "obs_ok": True, "conf": []}
                    games.append(cur)
                # missed points that end the previous game belong to it
                if step["missed"] and s[2] + s[3] == 0 and len(games) > 1 and games[-2]["set"] == w["set"]:
                    games[-2]["missed"] += step["missed"]
                else:
                    cur["missed"] += step["missed"]
                cur["rallies"].append(r["id"])
                cur["skips"] += step["act"] == "skip"
                if win:
                    cur["conf"].append(conf)
                # raw fit (the fuse v1 measure): the chunk answer's winner and server unchanged
                if map_w is None or raw != map_w or rw.ann.get("server") != exp_server:
                    cur["raw_ok"] = False
                if (o.server and o.server != exp_server) or (o.side and o.side != exp_side):
                    cur["obs_ok"] = False
        if games and games[-1]["set"] == w["set"]:
            games[-1]["missed"] += best.missed_at_end
        final = best.final_games
        completed.append(final)
        sg = [g for g in games if g["set"] == w["set"]]
        p_set = {"A": sum(p["set_won_A"] for p in post), "B": sum(p["set_won_B"] for p in post)}
        p_ind = (res.get("independent_p_won_a") or {}).get(w["set"])
        sets_summary.append({
            "set": w["set"], "games": final, "finished": best.end_state == SM.DONE,
            "t0": r3(w["t0"]), "t1": r3(w["t1"]),
            "p_won": {k: r3(v) for k, v in p_set.items()},
            **({"p_won_independent": {"A": r3(p_ind), "B": r3(1 - p_ind)}} if p_ind is not None else {}),
            "order": list(order), "order_weight": r3(wts[order]), "games_played": len(sg),
            "games_raw_fit": sum(g["raw_ok"] and not g["missed"] and not g["skips"] for g in sg),
            "games_complete": sum(not g["missed"] and not g["skips"] for g in sg),
            "games_obs_consistent": sum(g["obs_ok"] for g in sg),
            "missed_points": sum(st["missed"] for st in best.path) + best.missed_at_end,
            "not_points": sum(st["act"] == "skip" for st in best.path),
            "winner_changes": sum(1 for rw, st in zip(w["rallies"], best.path) if st["act"] in ("A", "B")
                                  and any(nm == "astra" and pk != st["act"] for nm, pk, _ in rw.sources)),
            "alt_format_games": alt_best.final_games})
    for g in games:
        g["min_conf"] = r3(min(g["conf"])) if g["conf"] else None
        g["mean_conf"] = r3(sum(g["conf"]) / len(g["conf"])) if g["conf"] else None
        del g["conf"], g["key"]
    return sets_summary, games


def match_summary(res, sets_summary):
    """ext.fuse.score.match for a complete match phase: the set winners each set's evidence alone
    prefers, against the finished-match constraint."""
    alone = [("A" if s["p_won_independent"]["A"] >= 0.5 else "B") for s in sets_summary if "p_won_independent" in s]
    best_o = res["outcomes"][0]
    return {
        "outcomes": [{"sets": o["sets"], "p": r3(o["p"])} for o in res["outcomes"]],
        "set_winners": best_o["sets"], "winner": best_o["sets"][-1], "p": r3(best_o["p"]),
        "independent_set_winners": alone,
        "independent_consistent": alone in [o["sets"] for o in res["outcomes"]],
        "note": "the match phase is complete (match_config phases): only set-winner sequences of a "
                "finished match are possible; each set's score is conditioned on the most probable one"}


def unscored_rallies(works):
    """Rallies outside the match phases (practice, warm-up; match_config phases) are kept and
    viewable but are not points: no winner, no score. Their winner evidence stays in
    prov.winner_team (candidates, sources) and ext (ending, ball_ending)."""
    for w in works:
        r = w.out
        if model.is_scored(r):
            continue
        r["winner_team"], r["confidence"], r["score_before"] = None, None, None
        pw = r["prov"].setdefault("winner_team", {"source": "fused", "candidates": {}})
        pw.update(confidence=None, rule="not_scored",
                  note=f"{r['phase']} phase (match_config phases): not a point, no score was kept; "
                       "the winner evidence is kept in candidates / sources")
        pw["sources"] = [{"source": n, "winner": t, "confidence": r3(c)} for n, t, c in w.sources or []]
        r["prov"]["score_before"] = {"source": "fused", "confidence": None,
                                     "note": f"{r['phase']} phase: not scored"}
        r["ext"].pop("score", None)
        r["ext"]["flags"] = [f for f in r["ext"]["flags"] if f not in (
            "suspected_not_a_point", "suspected_missing_point_before", "map_winner_differs_from_posterior",
            "winner_changed_by_score_model", "after_reconstructed_set_end")]


def phases_out(phases, score_info):
    """match.json `phases`: match_config phases, the match phases with their sets (times and
    games from the score model) and result."""
    if not phases:
        return None
    sets = (score_info or {}).get("sets") or []
    out = []
    for ph in phases:
        d = {k: ph[k] for k in ("kind", "t0", "t1", "format", "complete", "note") if k in ph}
        if ph.get("result"):
            d["result_given"] = ph["result"]       # the players' result (a hard constraint on the score model)
        d["t0"], d["t1"] = r3(ph["t0"]), r3(ph["t1"])
        if ph["kind"] == "match":
            mine = [x for x in sets if ph["t0"] <= x["t0"] < ph["t1"]]
            d["sets"] = [{"set": x["set"], "t0": x["t0"], "t1": x["t1"], "games": x["games"],
                          "finished": x["finished"]} for x in mine]
            mt = (score_info or {}).get("match")
            if mt and ph.get("complete"):
                d["result"] = {"winner": mt["winner"], "sets": [x["games"] for x in mine], "p": mt["p"]}
        out.append(d)
    return out
