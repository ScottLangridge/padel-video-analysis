"""Tests for the score tally (pipeline/score.py, port of web/js/score.js).

It must reproduce fuse's score_before exactly when nothing was corrected, follow padel rules
(deuce, golden point, tie-break, set end) and carry a corrected game result forward through the
loader. Python/JS parity is checked by tests/model/score.mjs. Standard library only.

Run: python3 tests/pipeline/test_score.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import model as M  # noqa: E402
import score as S  # noqa: E402

REAL = ROOT / "data" / "court7_2026-12-16" / "match.json"
SYN = ROOT / "data" / "synthetic" / "match.json"


def raw(p):
    return M.load_match_dict(str(p), overrides=False, tracks=False, derive=False)


def play(seq, golden, s=(0, 0, 0, 0)):
    before = []
    for w in seq:
        before.append(s)
        s = S.point(s, w, golden)
    return before, s


def test_deuce_and_advantage():
    before, end = play("AAABBBABAA", False)
    assert S.label(before[6]) == ["40", "40"] and S.label(before[7]) == ["AD", "40"]
    assert S.label(before[8]) == ["40", "40"] and end == (1, 0, 0, 0)


def test_golden_point():
    _, end = play("AAABBBB", True)
    assert end == (0, 1, 0, 0)
    assert S.golden_for_set({"golden_point": True, "golden_point_by_set": {"3": False}}, 3) is False
    assert S.golden_for_set({"golden_point": False, "ext": {"golden_point_by_set": {"1": True}}}, 1) is True


def test_tiebreak_and_set_end():
    assert S.point((5, 4, 3, 0), "A", False) == S.DONE
    assert S.point((5, 5, 3, 0), "A", False) == (6, 5, 0, 0)
    assert S.games_after((6, 6, 6, 4), "A", False) == [7, 6]
    assert S.point((6, 6, 6, 6), "A", True) == (6, 6, 7, 6)
    before, end = play("ABABABABABABAA", False, (6, 6, 0, 0))
    assert S.label(before[1]) == [1, 0] and end == S.DONE
    assert [S.server_index((6, 6, n, 0)) for n in range(5)] == [0, 1, 1, 2, 2]


def test_phantom_points():
    """Same synthetic fuse-style scores as tests/model/score.mjs: jumps are replayed as phantoms."""
    def sb(games, points, st):
        return {"sets": [], "games": games, "points": points, "serving_team": st}
    items = [
        {"id": "P1", "act": "A", "score_before": sb([0, 0], ["0", "0"], "A")},
        {"id": "P2", "act": "A", "score_before": sb([0, 0], ["30", "0"], "A")},
        {"id": "P3", "act": "A", "score_before": sb([0, 0], ["40", "0"], "A")},
        {"id": "P4", "act": "B", "score_before": sb([1, 0], ["0", "15"], "B")},
        {"id": "P5", "act": "B", "score_before": sb([1, 0], ["0", "30"], "B")},
        {"id": "P6", "act": "A", "score_before": sb([1, 0], ["30", "40"], "B")},
        {"id": "P7", "act": "B", "score_before": sb([3, 0], ["0", "0"], "B")},
    ]
    plan = S.build_plan(items, {"golden_point": False})
    ph = "".join(p["phantom"] for ps in plan for g in ps["segments"] for p in g["points"] if "phantom" in p)
    assert ph == "ABAA", ph
    t = S.tally(plan, [{"id": x["id"], "act": x["act"]} for x in items])
    assert all(t["rallies"][x["id"]]["score_before"] == x["score_before"] for x in items)
    assert t["rallies"]["P7"]["reanchored"] and not t["rallies"]["P6"]["reanchored"]
    t2 = S.tally(plan, [{"id": x["id"], "act": "A" if x["id"] == "P5" else x["act"]} for x in items])
    assert t2["rallies"]["P6"]["score_before"]["points"] == ["40", "30"]


def test_reproduces_fuse():
    for p in (REAL, SYN):
        m = raw(p)
        snap = S.pipeline_snapshot(m)
        t = S.tally(S.build_plan(snap["rallies"], m.get("format"), snap["setFinals"]), snap["rallies"])
        bad = [r["id"] for r in m["rallies"] if t["rallies"][r["id"]]["score_before"] != r.get("score_before")]
        assert not bad, f"{p.parent.name}: {len(bad)} differ, first {bad[:3]}"
        assert not any(x["reconciled"] or x["reanchored"] for x in t["rallies"].values())
    m = raw(REAL)
    snap = S.pipeline_snapshot(m)
    t = S.tally(S.build_plan(snap["rallies"], m["format"], snap["setFinals"]), snap["rallies"])
    assert [s["games"] for s in t["sets"]] == [s["games"] for s in m["ext"]["fuse"]["score"]["sets"]]


def test_correction_through_loader():
    """R008 (set 1, game 1, 40-40 golden point; fuse: A) corrected to B: the game and the set change."""
    with tempfile.TemporaryDirectory() as d:
        ov = os.path.join(d, "overrides.json")
        with open(ov, "w") as fh:
            json.dump({"schema": "padel-overrides/1", "rallies": {"R008": {"winner_team": "B"}}}, fh)
        m = M.load_match_dict(str(REAL), overrides=ov, tracks=False)
    by = {r["id"]: r for r in m["rallies"]}
    assert by["R009"]["score_before"]["games"] == [0, 1]
    assert by["R052"]["score_before"]["sets"] == [[3, 5]]
    assert by["R008"]["prov"]["score_before"]["source"] == "recomputed"
    assert by["R008"]["prov"]["score_before"]["confidence"] >= S.MANUAL_GAME_CONFIDENCE
    plain = M.load_match_dict(str(REAL), overrides=False, tracks=False)
    assert all(a["score_before"] == b.get("score_before") for a, b in zip(plain["rallies"], raw(REAL)["rallies"]))


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"ok {name}")
            except AssertionError as e:
                fails += 1
                print(f"FAIL {name}: {e}")
    print(f"{'all passed' if not fails else f'{fails} failed'}")
    sys.exit(1 if fails else 0)
