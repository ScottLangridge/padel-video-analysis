"""Tests for the Astra chunk merge (pipeline/astra_merge.py).

Exact behaviours are pinned on synthetic chunks: hit alignment, the overlap owner, agreeing,
disagreeing and single hits, fragments cut by a chunk edge, stable ids, and the id relabel after a
partner rotation. On the real match's cached answers only invariants are checked (AGENTS.md: tests
must not pin values from real-match outputs).

Zero credits: astra.ask is replaced by a function that fails the test if anything tries to call
Astra. The real-data part needs work/court7_2026-12-16/astra/ (cached answers, gitignored) and
players.json; without them it is skipped (the synthetic part still runs).

Run: .venv/bin/python tests/pipeline/test_merge.py
"""
import json
import sys
from types import SimpleNamespace

from _lib import REAL_MATCH as MATCH, ROOT, skip_part  # also puts pipeline/ on sys.path
import astra  # noqa: E402
import astra_annotate as A  # noqa: E402
import astra_merge as M  # noqa: E402
import artefacts  # noqa: E402
import lineup_rules  # noqa: E402


def no_astra(*a, **k):
    raise AssertionError("the merge tried to call Astra")


# ----------------------------------------------------------------------------- synthetic fixtures
def chunk(cid, start, dur, rallies, cut_before=False, cut_after=False):
    """A chunk with its answer, in the form astra_merge.load_chunks() returns it."""
    c = {"id": cid, "start_s": start, "dur_s": dur, "end_s": start + dur, "answer": {"rallies": rallies},
         "relabel": {"players": {}, "teams": {}, "near_team": "A", "issues": []}}
    if cut_before:
        c["cut_before"] = True
    if cut_after:
        c["cut_after"] = True
    return c


def rally(start, end, hits, serve_t=None):
    """One answer rally; times relative to the chunk start, hits = [(t, player, confidence)]."""
    return {"start_s": start, "end_s": end, "serve_t": serve_t, "server": "P1", "serving_team": "A",
            "serve_side": "left", "last_hitter": hits[-1][1] if hits else "unknown", "end_reason": "winner",
            "out_wall": "none", "winner_team": "A", "end_confidence": 0.8, "score": None, "notes": "",
            "hits": [{"t": t, "player": p, "confidence": c, "shot_type": "forehand",
                      "serve_result": "not_a_serve"} for t, p, c in hits]}


def stitch(ca, cb):
    """Stitch two consecutive overlapping chunks -> (rallies in time order, dropped fragments)."""
    dropped = []
    prev, cur = M.stitch_boundary(M.absolute_rallies(ca), M.absolute_rallies(cb), ca, cb, dropped)
    return sorted(prev + cur, key=lambda r: r["start_s"]), dropped


def test_match_hits_dp():
    """A systematic 0.5-1 s offset between two calls must not let a closest-first choice steal the
    neighbour's partner (c28/c29 at 5027 s)."""
    ha = [{"t": 5027.32, "player": "P1"}, {"t": 5028.08, "player": "P3"}]
    hb = [{"t": 5027.86, "player": "P1"}, {"t": 5029.12, "player": "P3"}]
    assert M.match_hits(ha, hb) == [(0, 0), (1, 1)]
    assert M.match_hits(ha, []) == []
    assert M.match_hits([{"t": 1.0, "player": "P1"}], [{"t": 3.0, "player": "P1"}]) == []


def test_duplicate_rally_merged():
    """One rally seen by both calls of an overlap becomes one rally: the call that saw it away from
    its cut edge owns it, and the hits are matched by time, not split at the overlap midpoint (55 s)."""
    ca = chunk("ca", 0.0, 60.0, [rally(52.0, 58.9, [(53.0, "P1", 0.9), (55.4, "P3", 0.8), (57.0, "P2", 0.7)])],
               cut_after=True)
    cb = chunk("cb", 50.0, 60.0, [rally(2.1, 12.0, [(3.2, "P1", 0.6), (5.6, "P3", 0.9), (7.1, "P2", 0.8),
                                                    (9.5, "P4", 0.9)])], cut_before=True)
    rallies, dropped = stitch(ca, cb)
    assert len(rallies) == 1 and dropped == [], (rallies, dropped)
    r = rallies[0]
    assert r["chunks"] == ["ca", "cb"] and r["overlap"]["owner"] == "cb" and r["owner"] == "cb", r["overlap"]
    assert [(h["player"], h.get("overlap")) for h in r["hits"]] == \
        [("P1", "agree"), ("P3", "agree"), ("P2", "agree"), ("P4", None)], r["hits"]
    assert [h["t"] for h in r["hits"]] == [53.1, 55.5, 57.05, 59.5], r["hits"]   # pairs: mean time
    assert all(sorted(h["sources"]) == ["ca", "cb"] for h in r["hits"][:3]) and r["hits"][3]["sources"] == ["cb"]
    assert [h["confidence"] for h in r["hits"]] == [0.9, 0.9, 0.8, 0.9]           # agree: the higher one
    assert r["overlap"]["agree"] == 3 and r["start_s"] == 52.1 and r["end_s"] == 62.0, r["overlap"]


def test_disagree_and_single_hits():
    """Where the two calls name different hitters both are kept (the better-placed call's as the
    hitter), each at half confidence; a hit only one call reports while the other saw that moment
    reliably is kept at 0.7x confidence."""
    ca = chunk("ca", 0.0, 60.0, [rally(52.0, 58.9, [(53.0, "P1", 0.9), (55.0, "P3", 0.8)])], cut_after=True)
    cb = chunk("cb", 50.0, 60.0, [rally(2.1, 12.0, [(3.1, "P1", 0.7), (4.0, "P2", 1.0), (5.1, "P4", 0.6)])],
               cut_before=True)
    (r,), _ = stitch(ca, cb)
    by_t = {h["t"]: h for h in r["hits"]}
    assert sorted(by_t) == [53.05, 54.0, 55.05], sorted(by_t)
    d = by_t[55.05]
    assert d["overlap"] == "disagree" and d["player"] == "P4" and d["confidence"] == 0.3, d
    assert d["alternatives"] == [{"player": "P3", "shot_type": "forehand", "serve_result": "not_a_serve",
                                  "chunk": "ca", "confidence": 0.4}], d["alternatives"]
    s = by_t[54.0]
    assert s["overlap"] == "single" and s["confidence"] == 0.7 and s["sources"] == ["cb"], s
    assert r["overlap"]["disagree"] == 1 and r["overlap"]["single"] == 1, r["overlap"]


def test_fragments_dropped():
    """A rally cut by a chunk edge that the neighbouring call saw and reports nothing at is a
    fragment and is dropped; rallies away from the overlap survive untouched."""
    ca = chunk("ca", 0.0, 60.0, [rally(10.0, 20.0, [(11.0, "P1", 0.9)]), rally(58.8, 60.0, [(59.0, "P2", 0.9)])],
               cut_after=True)
    cb = chunk("cb", 50.0, 60.0, [rally(0.0, 1.2, [(0.5, "P3", 0.9)]), rally(30.0, 40.0, [(31.0, "P4", 0.9)])],
               cut_before=True)
    rallies, dropped = stitch(ca, cb)
    assert [(r["start_s"], r["end_s"], r["owner"]) for r in rallies] == [(10.0, 20.0, "ca"), (80.0, 90.0, "cb")]
    assert [(d["chunk"], d["start_s"], d["end_s"]) for d in dropped] == [("ca", 58.8, 60.0), ("cb", 50.0, 51.2)]
    assert dropped[0]["reason"].startswith("fragment cut by the end of ca; cb saw"), dropped[0]
    assert dropped[1]["reason"].startswith("fragment cut by the start of cb; ca saw"), dropped[1]
    assert dropped[0]["hits"] == [{"t": 59.0, "player": "P2"}]
    # a fragment the neighbour did not see (no overlap) is kept, flagged by the cut
    assert M.absolute_rallies(ca)[1]["_cut_end"] and not M.absolute_rallies(ca)[0]["_cut_end"]


def test_stable_ids():
    """Ids survive a re-merge by best time overlap; new rallies get ids after the highest id ever
    used (retired ones included), and dropped ids are retired."""
    prev = {"rallies": [{"id": "r001", "start_s": 0, "end_s": 10}, {"id": "r002", "start_s": 20, "end_s": 30},
                        {"id": "r003", "start_s": 40, "end_s": 50}],
            "summary": {"ids": {"retired": ["r007"]}}}
    now = [{"start_s": 0.5, "end_s": 10}, {"start_s": 40, "end_s": 50}, {"start_s": 60, "end_s": 70}]
    ids, info = M.stable_ids(now, prev)
    assert ids == ["r001", "r003", "r008"], ids
    assert info == {"dropped": ["r002"], "new": ["r008"], "retired": ["r002", "r007"]}, info
    ids, info = M.stable_ids(now, {})
    assert ids == ["r001", "r002", "r003"] and info["dropped"] == [] and info["new"] == [], (ids, info)


def test_relabel_after_partner_rotation():
    """A fixed_teams prompt lists the starting pairs; after a partner rotation its ids are mapped to
    the real line-up (per end: the one remaining listed id -> the one remaining real player)."""
    lus = [{"from_s": 0.0, "teams": {"A": ["P1", "P2"], "B": ["P3", "P4"]}, "near": "A"},
           {"from_s": 100.0, "teams": {"A": ["P1", "P4"], "B": ["P2", "P3"]}, "near": "A"}]
    listed = {"near_team": "A", "far_team": "B", "near": ["P1", "P2"], "far": ["P3", "P4"]}
    saved = M.annotate.prompt_players, M.lineup_rules.changeovers
    M.annotate.prompt_players = lambda m, c, v: listed
    M.lineup_rules.changeovers = lambda match: []
    try:
        m = SimpleNamespace(id="zz-test-merge")
        before = M.answer_relabel(m, {"start_s": 20.0, "dur_s": 60.0, "near_team": "A"}, "v2", lus)
        after = M.answer_relabel(m, {"start_s": 120.0, "dur_s": 60.0, "near_team": "A"}, "v2", lus)
        across = M.answer_relabel(m, {"start_s": 80.0, "dur_s": 60.0, "near_team": "A"}, "v2", lus)
    finally:
        M.annotate.prompt_players, M.lineup_rules.changeovers = saved
    assert before == {"players": {}, "teams": {"A": "A", "B": "B"}, "near_team": "A", "issues": []}, before
    assert after == {"players": {"P2": "P4", "P4": "P2"}, "teams": {"A": "A", "B": "B"}, "near_team": "A",
                     "issues": []}, after
    assert across["players"] == {"P2": "P4", "P4": "P2"} and len(across["issues"]) == 1 \
        and "straddles a line-up change" in across["issues"][0], across
    # the relabel is applied to every id in the answer
    c = chunk("c1", 120.0, 60.0, [rally(1.0, 5.0, [(1.5, "P2", 0.9), (3.0, "P4", 0.9)])])
    c["relabel"] = after
    r = M.absolute_rallies(c)[0]
    assert [h["player"] for h in r["hits"]] == ["P4", "P2"] and r["last_hitter"] == "P2", r["hits"]


# ----------------------------------------------------------------------------- real-data invariants
def check_cached(m, doc: dict, previous: dict):
    rallies = doc["rallies"]
    ids = [r["id"] for r in rallies]
    # 1. ids: in time order, never reusing a retired id, and summary counts consistent
    assert ids == sorted(ids), "ids should still be in time order"
    assert len(set(ids)) == len(ids)
    retired = set(previous.get("summary", {}).get("ids", {}).get("retired", []))
    assert not retired & set(ids), retired & set(ids)
    assert doc["summary"]["rallies"] == len(rallies)
    # no chunk-edge fragment survives the merge
    assert "cut_by_chunk_edge" not in doc["summary"]["flags"], doc["summary"]["flags"]
    assert all(d["reason"].startswith("fragment cut by the") for d in doc["dropped_fragments"])
    # 2. no overlapping rallies; hits sorted, inside their rally, none before the serve
    for r0, r1 in zip(rallies, rallies[1:]):
        assert r0["end_s"] <= r1["start_s"], (r0["id"], r1["id"])
    for r in rallies:
        ts = [h["t"] for h in r["hits"]]
        assert ts == sorted(ts), r["id"]
        assert all(r["start_s"] - 1e-6 <= t <= r["end_s"] + 1e-6 for t in ts), r["id"]
        if r["serve_t"] is not None and r.get("overlap"):
            assert all(t >= r["serve_t"] - M.SERVE_TOL - 1e-6 for t in ts), r["id"]
        for h in r["hits"]:
            assert h["sources"], (r["id"], h["t"])
    # 3. a rally seen by two calls lists both chunks and is owned by one of them
    for r in rallies:
        if r.get("overlap"):
            assert len(r["chunks"]) == 2 and r["overlap"]["owner"] in r["chunks"], r["id"]
        else:
            assert len(r["chunks"]) == 1, r["id"]
    # 4. hits matched across an overlap name both calls; unmatched hits name one
    hits = [(r, h) for r in rallies for h in r["hits"]]
    for r, h in hits:
        if h.get("overlap") in ("agree", "disagree"):
            assert len(h["sources"]) == 2 and set(h["sources"]) <= set(r["chunks"]), (r["id"], h["t"])
        else:
            assert len(h["sources"]) == 1, (r["id"], h["t"])
    # 5. where the two calls disagree both hitters are kept, with lower confidence
    for r, h in hits:
        if h.get("overlap") == "disagree":
            assert h["confidence"] <= 0.5 and h["alternatives"][0]["player"] != h["player"], (r["id"], h)
            assert h["alternatives"][0]["confidence"] <= 0.5
            assert "chunks_disagree_on_hitter" in r["flags"], r["id"]
    assert all(h["confidence"] <= 0.7 for _, h in hits if h.get("overlap") == "single")
    # 6. ids: relabel derived from the prompts vs the players.json line-up, not hard-coded. A
    #    fixed_teams answer is relabelled exactly when the partners at its midpoint are not the
    #    starting pairs, and every relabel is a permutation of the line-up's players.
    lus = lineup_rules.lineups(MATCH)
    assert [{k: v for k, v in lu.items() if k != "relabel"} for lu in doc["lineups"]] == lus
    pairs = lambda teams: {frozenset(v) for v in teams.values()}
    start = pairs(m.starting_teams())
    plan = {c["id"]: c for c in json.loads(artefacts.artefact(MATCH, "chunks").read_text())["chunks"]}
    rel = doc["summary"]["relabelled_chunks"]
    for cid, version in doc["chunk_versions"].items():
        if A.PROMPTS[version][2] != "fixed_teams":
            continue
        c = plan[cid]
        lu = lineup_rules.lineup_at(lus, c["start_s"] + c["dur_s"] / 2)
        assert (cid in rel) == (pairs(lu["teams"]) != start), (cid, rel.get(cid), lu["teams"])
    everyone = {p for lu in lus for ps in lu["teams"].values() for p in ps}
    for cid, mp in rel.items():
        assert sorted(mp) == sorted(mp.values()) and set(mp) <= everyone, (cid, mp)
    for r, h in hits:
        assert h["team"] == lineup_rules.team_of(lus, h["player"], r["start_s"]), (r["id"], h)
    # sets: 1 + the configured set-break changeovers before the rally (match_config changeovers)
    breaks = [c["t_from"] for c in lineup_rules.changeovers(MATCH) if c.get("set_break")]
    for r in rallies:
        assert r["set"] == 1 + sum(1 for b in breaks if r["start_s"] >= b), (r["id"], r["set"])
    # 7. overlap self-agreement is reported, consistent with the hits
    ova = doc["summary"]["overlap_self_agreement"]
    n_pairs = sum(1 for _, h in hits if h.get("overlap") in ("agree", "disagree"))
    n_agree = sum(1 for _, h in hits if h.get("overlap") == "agree")
    assert ova.get("pairs", 0) == n_pairs and ova.get("same_player", 0) == n_agree, ova
    assert ova["player_agreement"] is None if not n_pairs else 0 <= ova["player_agreement"] <= 1, ova


def main() -> int:
    astra.ask = no_astra
    astra._call = no_astra
    for t in (test_match_hits_dp, test_duplicate_rally_merged, test_disagree_and_single_hits,
              test_fragments_dropped, test_stable_ids, test_relabel_after_partner_rotation):
        t()
    m_work = ROOT / "work" / MATCH / "astra"
    if not m_work.exists() or not (ROOT / "work" / MATCH / "players.json").exists():
        skip_part("real-match merge invariants: cached Astra answers or players.json missing")
        print("ok: test_merge (synthetic only)")
        return 0
    m = A.Match(MATCH)
    current = json.loads(artefacts.artefact(MATCH, "annotations").read_text())
    doc = M.merge_annotations(m, write=False, previous=current)
    check_cached(m, doc, current)
    # deterministic, and ids are stable on a re-merge
    again = M.merge_annotations(m, write=False, previous=doc)
    assert json.dumps(again["rallies"]) == json.dumps(doc["rallies"])
    assert again["summary"]["ids"]["dropped"] == [] and again["summary"]["ids"]["new"] == []
    print("ok: test_merge")
    return 0


if __name__ == "__main__":
    sys.exit(main())
