"""Validation of the hand-checked result fields the web Review queue writes (SCHEMA.md §5):
error_type ("forced" | "unforced"), not_a_point and verified (booleans), applied through
overrides like any rally field. The JS side and the merge parity: tests/model/run.mjs.

Run: python3 tests/pipeline/test_review_fields.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import model as M  # noqa: E402

SYN = ROOT / "data" / "synthetic" / "match.json"


def issues(layer):
    m = M.load_match_dict(str(SYN), overrides=False, tracks=False)
    m = M.normalise(M.apply_overrides(m, layer))
    return M.validate(m)


def test_valid_answers():
    out = issues({"rallies": {"R004": {"not_a_point": True, "winner_team": None, "verified": True},
                              "R006": {"winner_team": "A", "end_reason": "net", "error_type": "forced",
                                       "last_hitter": "P3", "verified": True}}})
    assert not [m for k, m in out if k == "error" and ("R004" in m or "R006" in m)], out


def test_bad_values():
    out = issues({"rallies": {"R004": {"error_type": "lazy", "verified": "yes"}}})
    errs = [m for k, m in out if k == "error"]
    assert any("error_type" in m for m in errs), errs
    assert any("verified" in m for m in errs), errs


def test_not_a_point_with_winner_warns():
    out = issues({"rallies": {"R004": {"not_a_point": True, "winner_team": "A"}}})
    assert any(k == "warning" and "not_a_point" in m for k, m in out), out


def test_manual_last_hitter_beats_shots():
    m = M.load_match_dict(str(SYN), overrides=False, tracks=False)
    m = M.normalise(M.apply_overrides(m, {"rallies": {"R007": {"last_hitter": "P2"}}}))
    r = next(r for r in m["rallies"] if r["id"] == "R007")
    assert r["last_hitter"] == "P2" and r["prov"]["last_hitter"]["source"] == "manual"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
