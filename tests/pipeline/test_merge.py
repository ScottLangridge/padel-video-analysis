"""Regression test for the Astra chunk merge (pipeline/astra_merge.py) on the cached answers.

Zero credits: astra.ask is replaced by a function that fails the test if anything tries to call
Astra. Needs work/court7_2026-12-16/astra/ (cached answers, gitignored) and players.json; skips
without them.

Run: .venv/bin/python tests/pipeline/test_merge.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import astra  # noqa: E402
import astra_annotate as A  # noqa: E402
import astra_merge as M  # noqa: E402

MATCH = "court7_2026-12-16"
JUNK = {  # review 2026-12-17 finding 1: chunk-edge fragments and a duplicate that survived the old merge
    "r040": (1486.0, 1487.5), "r066": (2163.0, 2163.9), "r067": (2170.0, 2171.0),
    "r150": (4403.8, 4407.0), "r192": (5183.0, 5184.6)}


def no_astra(*a, **k):
    raise AssertionError("the merge tried to call Astra")


def test_match_hits_dp():
    """A systematic 0.5-1 s offset between two calls must not let a closest-first choice steal the
    neighbour's partner (c28/c29 at 5027 s)."""
    ha = [{"t": 5027.32, "player": "P1"}, {"t": 5028.08, "player": "P3"}]
    hb = [{"t": 5027.86, "player": "P1"}, {"t": 5029.12, "player": "P3"}]
    assert M.match_hits(ha, hb) == [(0, 0), (1, 1)]
    assert M.match_hits(ha, []) == []
    assert M.match_hits([{"t": 1.0, "player": "P1"}], [{"t": 3.0, "player": "P1"}]) == []


def test_cached(doc: dict, previous: dict):
    rallies = doc["rallies"]
    ids = [r["id"] for r in rallies]
    # 1. the five junk rallies are gone, nothing new was invented, every other id survives
    assert not set(JUNK) & set(ids), set(JUNK) & set(ids)
    assert doc["summary"]["ids"]["dropped"] == sorted(JUNK), doc["summary"]["ids"]
    assert doc["summary"]["ids"]["new"] == []
    assert set(ids) == {r["id"] for r in previous["rallies"]} - set(JUNK)
    assert ids == sorted(ids), "ids should still be in time order"
    assert "cut_by_chunk_edge" not in doc["summary"]["flags"], doc["summary"]["flags"]
    for rid, (a, b) in JUNK.items():
        assert not any(r["start_s"] >= a - 0.5 and r["end_s"] <= b + 0.5 for r in rallies), rid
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
    by_id = {r["id"]: r for r in rallies}
    # 3. r151 (serve 4410.40) absorbed its duplicate r150 (same serve + return, 6 s earlier in c24)
    r151 = by_id["r151"]
    assert r151["chunks"] == ["c24", "c25"] and r151["overlap"]["owner"] == "c25", r151
    assert [h["player"] for h in r151["hits"]] == ["P1", "P3"]
    # 4. r089 (2787-2795): hits matched by time, not split at the overlap midpoint (old: 2 hits)
    r089 = by_id["r089"]
    assert [(h["player"], h.get("overlap")) for h in r089["hits"]] == \
        [("P1", "agree"), ("P4", "agree"), ("P2", "single")], r089["hits"]
    assert r089["hits"][0]["sources"] == ["c14", "c15"]
    # 5. where the two calls disagree both hitters are kept, with lower confidence
    r149 = by_id["r149"]
    dis = [h for h in r149["hits"] if h.get("overlap") == "disagree"]
    assert len(dis) == 3, r149["hits"]
    for h in dis:
        assert h["confidence"] <= 0.5 and h["alternatives"][0]["player"] != h["player"]
        assert h["alternatives"][0]["confidence"] <= 0.5
    assert "chunks_disagree_on_hitter" in r149["flags"]
    single = [h for r in rallies for h in r["hits"] if h.get("overlap") == "single"]
    assert single and all(h["confidence"] <= 0.7 for h in single)
    # 6. set-3 ids: relabel derived from the prompts vs the players.json line-up, not hard-coded
    rel = doc["summary"]["relabelled_chunks"]
    assert set(rel) == {f"c{i}" for i in range(22, 31)}, rel
    assert all(v == {"P2": "P4", "P4": "P2"} for v in rel.values())
    assert doc["lineups"][-1]["teams"] == {"A": ["P1", "P4"], "B": ["P2", "P3"]}
    assert abs(doc["lineups"][-1]["from_s"] - 3917.2) < 0.5
    sets = {r["set"] for r in rallies if r["start_s"] > 3920}
    assert sets == {3}, sets
    # 7. overlap self-agreement is reported
    ova = doc["summary"]["overlap_self_agreement"]
    assert ova["pairs"] >= 20 and 0 < ova["player_agreement"] < 1
    assert doc["summary"]["rallies"] == 195


def main() -> int:
    m_work = ROOT / "work" / MATCH / "astra"
    if not m_work.exists() or not (ROOT / "work" / MATCH / "players.json").exists():
        print("SKIP: cached Astra answers or players.json missing")
        return 0
    astra.ask = no_astra
    astra._call = no_astra
    test_match_hits_dp()
    m = A.Match(MATCH)
    current = json.loads((m.data / "annotations.json").read_text())
    # ids are kept relative to the annotations.json committed before this merge rewrite
    base = current if current["summary"].get("ids") is None else {
        "rallies": current["rallies"] + [{"id": k, "start_s": a, "end_s": b} for k, (a, b) in JUNK.items()],
        "summary": {}}
    doc = M.merge_annotations(m, write=False, previous=base)
    test_cached(doc, base)
    # deterministic, and ids are stable on a re-merge
    again = M.merge_annotations(m, write=False, previous=doc)
    assert json.dumps(again["rallies"]) == json.dumps(doc["rallies"])
    assert again["summary"]["ids"]["dropped"] == [] and again["summary"]["ids"]["new"] == []
    print("ok: test_merge")
    return 0


if __name__ == "__main__":
    sys.exit(main())
