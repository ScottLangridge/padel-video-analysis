"""Unit tests for the padel score model (pipeline/score_model.py) on synthetic sets.

Each test simulates one set (seeded): point winners, the service order, serve sides and pauses,
turns it into observations, and checks what the model recovers. Standard library only.

Run: python3 tests/pipeline/test_score_model.py
"""
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import score_model as SM  # noqa: E402

LINEUP = {"A": ["P1", "P2"], "B": ["P3", "P4"]}
ORDER = ("P1", "P3", "P2", "P4")


def simulate(seed, golden, p_a_win=0.62):
    """One set: [(winner, state_before, server)], played until the set is over."""
    rng = random.Random(seed)
    sc = SM.Scoring(golden)
    s, pts = (0, 0, 0, 0), []
    while s != SM.DONE:
        w = "A" if rng.random() < p_a_win else "B"
        pts.append((w, s, ORDER[sc.server_index(s)]))
        s = sc.point(s, w)
    return pts


def observe(pts, evidence=0.8, seed=0):
    """Observations of every point: winner evidence `evidence` towards the truth, the real server
    and side, pauses of 8 s within a game and 20 s between games."""
    obs = []
    for i, (w, s, srv) in enumerate(pts):
        gap = 20.0 if s[2] + s[3] == 0 else 8.0
        obs.append(SM.Obs(p_a=evidence if w == "A" else 1 - evidence, server=srv, side=SM.Scoring.side(s),
                          side_rel=0.98, server_rel=0.95, server_mate=0.03, gap_s=gap))
    return obs


def fit(obs, golden):
    fits = SM.fit_set(obs, LINEUP, golden, (30.0, 0.0), (30.0, 0.0), 0.02)
    chosen, weights, total = SM.combine_sets([fits], [LINEUP])
    return fits, chosen[0], weights[0], total


def test_recovers_clean_set():
    for golden in (False, True):
        pts = simulate(1, golden)
        fits, order, weights, _ = fit(observe(pts), golden)
        assert order == ORDER, (order, ORDER)
        path = fits[order].path
        assert [st["act"] for st in path] == [w for w, _, _ in pts]
        assert [st["state"] for st in path] == [s for _, s, _ in pts]
        assert sum(st["missed"] for st in path) == 0
        post = SM.mixed_posterior(fits, weights)
        right = sum((p["A"] > p["B"]) == (w == "A") for p, (w, _, _) in zip(post, pts))
        assert right == len(pts), (right, len(pts))


def test_format_from_game_lengths():
    """Advantage games reach 8+ points; golden-point games stop at 7: the evidence picks the format."""
    for golden in (False, True):
        pts = simulate(7, golden, p_a_win=0.5)
        obs = observe(pts, evidence=0.6)
        ev = {g: SM.lse([x.log_z for x in SM.fit_set(obs, LINEUP, g, (30.0, 0.0), (30.0, 0.0), 0.02).values()])
              for g in (False, True)}
        assert (ev[True] > ev[False]) == golden, (golden, ev)


def test_missing_rally_flagged():
    """Drop one mid-game point and make its pause long: the model inserts a missed point there."""
    pts = simulate(3, False)
    k = next(i for i in range(5, len(pts)) if pts[i][1][2] + pts[i][1][3] == 2)   # a game's 3rd point
    obs = observe(pts)
    obs.pop(k)
    obs[k].gap_s = 8.0 + 11.0 + 8.0          # pause + the missed point + pause
    fits, order, weights, _ = fit(obs, False)
    post = SM.mixed_posterior(fits, weights)
    assert post[k]["missed"] > 0.5, post[k]
    assert sum(p["missed"] > 0.5 for p in post) == 1


def test_extra_rally_flagged():
    """Insert a fragment (a fault re-served from the same side, no winner evidence)."""
    pts = simulate(5, True)
    obs = observe(pts)
    k = 10
    frag = SM.Obs(p_a=0.5, server=obs[k].server, side=obs[k].side, side_rel=0.98, server_rel=0.95,
                  server_mate=0.03, gap_s=obs[k].gap_s, q_skip=0.1)
    obs[k].gap_s = 3.0
    obs.insert(k, frag)
    fits, order, weights, _ = fit(obs, True)
    post = SM.mixed_posterior(fits, weights)
    assert post[k]["skip"] > 0.5, post[k]
    assert fits[order].path[k]["act"] == "skip"


def test_deterministic():
    pts = simulate(11, False, p_a_win=0.55)
    obs = observe(pts, evidence=0.65)
    a = fit(obs, False)
    b = fit(obs, False)
    assert a[3] == b[3]
    assert [st["act"] for st in a[0][a[1]].path] == [st["act"] for st in b[0][b[1]].path]


def brute_force(m, order, obs):
    """Exact log Z and per-rally marginals by enumerating every path (tiny sets only)."""
    import itertools
    import math
    sc, ss = m.ss.sc, m.ss
    srv_tabs = m._emit_tables(order)
    totals = {"z": 0.0, "post": [{"A": 0.0, "B": 0.0, "skip": 0.0, "missed": 0.0} for _ in obs]}

    def gap_options(s, T):
        """(state after, k, weight) for every winner sequence of k missed points."""
        out = []
        for k in range(SM.MAX_MISSED + 1):
            for seq in itertools.product("AB", repeat=k):
                cur, crossed, ok, f = s, s != SM.DONE and s[2] + s[3] == 0 or s == SM.DONE, True, 1.0
                for w in seq:
                    if cur == SM.DONE:
                        ok = False
                        break
                    cur = sc.point(cur, w)
                    if cur == SM.DONE:          # a missed set point: weighted by its winner
                        f = m.ew[0 if w == "A" else 1]
                    crossed = crossed or cur == SM.DONE or cur[2] + cur[3] == 0
                if ok and f > 0:
                    out.append((cur, k, T[k][crossed] * 0.5 ** k * f))
        return out

    def rec(i, s, w, acts):
        if i == len(obs):
            for s2, k, g in gap_options(s, m.gp_close):
                x = w * g * (1.0 if s2 == SM.DONE else m.p_unf)
                totals["z"] += x
                for j, (a, kk) in enumerate(acts):
                    totals["post"][j][a] += x
                    totals["post"][j]["missed"] += x * kk
            return
        fs, fa, fb = m.f[i]
        for s2, k, g in gap_options(s, m.gp[i]):
            e = srv_tabs[i](ss.idx[s2])
            rec(i + 1, s2, w * g * e * fs, acts + [("skip", k)])
            if s2 != SM.DONE:
                for team, ft, ew in (("A", fa, m.ew[0]), ("B", fb, m.ew[1])):
                    s3 = sc.point(s2, team)
                    rec(i + 1, s3, w * g * e * ft * (ew if s3 == SM.DONE else 1.0), acts + [(team, k)])

    rec(0, (0, 0, 0, 0), 1.0, [])
    z = totals["z"]
    return math.log(z), [{k: v / z for k, v in p.items()} for p in totals["post"]]


def test_forward_backward_exact():
    """The pruned, scaled forward-backward equals brute-force enumeration on a 4-rally set."""
    pts = simulate(2, False)[:4]
    obs = observe(pts, evidence=0.7)
    obs[2].gap_s = 30.0                     # make missed points plausible somewhere
    obs[1].q_skip = 0.2
    m = SM.SetModel(obs, LINEUP, False, (30.0, 0.0), (30.0, 5.0), 0.3)
    lz, fw = m.forward(ORDER)
    post = m.backward(fw)
    blz, bpost = brute_force(m, ORDER, obs)
    assert abs(lz - blz) < 1e-6, (lz, blz)
    for p, q in zip(post, bpost):
        for k in ("A", "B", "skip", "missed"):
            assert abs(p[k] - q[k]) < 1e-6, (k, p[k], q[k])


def test_end_weights_split_the_evidence():
    """Conditioning a set on its winner (end_weights): for a set that must finish (P(unfinished) 0)
    Z(A wins) + Z(B wins) = Z, with missed set points in the closing gap included; the
    conditioned Viterbi path ends with that team winning the set, also against the evidence."""
    import math
    pts = simulate(5, True)
    obs = observe(pts, evidence=0.6)[:-1]     # the set point itself unseen: it falls in the closing gap
    winner = pts[-1][0]
    lz = {}
    for ew in ((1.0, 0.0), (0.0, 1.0), (1.0, 1.0)):
        m = SM.SetModel(obs, LINEUP, True, (30.0, 0.0), (30.0, 0.0), 0.0, end_weights=ew)
        lz[ew], fw = m.forward(ORDER)
        if ew == (1.0, 1.0):
            continue
        path, end, _ = m.viterbi(ORDER, fw[0])
        assert end == SM.DONE
        games = m.final_games(path)
        assert games[0 if ew[0] else 1] > games[1 if ew[0] else 0], (ew, games)
    za, zb, z = (math.exp(lz[k] - lz[(1.0, 1.0)]) for k in ((1.0, 0.0), (0.0, 1.0), (1.0, 1.0)))
    assert abs(za + zb - z) < 1e-9, (za, zb, z)
    assert (za > zb) == (winner == "A"), (winner, za, zb)


def test_outcome_matches():
    assert SM.outcome_matches(("A", "A"), {"winner_team": "A", "sets_won": [2, 0]})
    assert not SM.outcome_matches(("B", "B"), {"winner_team": "A"})
    assert not SM.outcome_matches(("A", "B", "A"), {"sets_won": [2, 0]})
    assert SM.outcome_matches(("B", "A", "A"), {"set_winners": ["B", "A", "A"]})


def test_configured_result_is_reconstructed():
    """Real data invariant: when match_config gives a match phase's result, the fused match.json
    reproduces it (winner and sets won), and practice rallies carry no winner or score."""
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    for cfgp in sorted((root / "data").glob("*/match_config.json")):
        mp = cfgp.parent / "match.json"
        if not mp.exists():
            continue
        cfg, m = json.loads(cfgp.read_text()), json.loads(mp.read_text())
        for ph in cfg.get("phases") or []:
            res = ph.get("result")
            if ph["kind"] != "match" or not res:
                continue
            out = next(p for p in m["phases"] if p["kind"] == "match" and abs(p["t0"] - ph["t0"]) < 1e-3)
            games = [s["games"] for s in out["sets"]]
            won = [sum(g[0] > g[1] for g in games), sum(g[1] > g[0] for g in games)]
            assert all(s["finished"] for s in out["sets"]), out["sets"]
            if res.get("sets_won"):
                assert won == list(res["sets_won"]), (cfgp, games, res)
            if res.get("winner_team"):
                assert out["result"]["winner"] == res["winner_team"]
                assert won["AB".index(res["winner_team"])] > won[1 - "AB".index(res["winner_team"])]
        for r in m["rallies"]:
            if r.get("phase") not in (None, "match"):
                assert r["winner_team"] is None and r["score_before"] is None, r["id"]


def test_match_outcomes():
    assert SM.match_outcomes(2, 3) == [("A", "A"), ("B", "B")]
    assert sorted(SM.match_outcomes(3, 3)) == [("A", "B", "A"), ("A", "B", "B"), ("B", "A", "A"), ("B", "A", "B")]
    assert SM.match_outcomes(1, 3) == []
    assert SM.match_outcomes(1, 1) == [("A",), ("B",)]


def test_complete_set_closing_gap():
    """A set known to be complete (set_breaks_complete) whose observed rallies leave it one point
    short (the point before the set-winning one was not seen; the pause around it is 15 s). With the
    closing gap uninformative the cheapest fix is a missed point after the last rally; with a short
    (10 s) informative closing gap the missed point goes into the 15 s pause inside the set."""
    pts = simulate(3, True)
    obs = observe(pts)
    k = len(pts) - 2
    obs = obs[:k] + obs[k + 1:]
    obs[k].gap_s = 15.0
    obs[k].side = None                       # its side would tell (golden 40-40 points carry none)
    for informative, want in ((False, (1, 0)), (True, (0, 1))):
        m = SM.SetModel(obs, LINEUP, True, (30.0, 0.0), (10.0, 0.0), 1e-6, close_informative=informative)
        _, fw = m.forward(ORDER)
        path, end, n_end = m.viterbi(ORDER, fw[0])
        assert end == SM.DONE
        assert (n_end, path[k]["missed"]) == want, (informative, n_end, path[k]["missed"])


def test_choose_formats():
    assert SM.choose_formats([-10, -10, -1], [-1, -1, -10], 0.1) == [True, True, False]
    assert SM.choose_formats([-10, -1, -10], [-9, -2, -9], 0.1) == [True, True, True]


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("ok", t.__name__)
    print(f"{len(tests)} passed")
