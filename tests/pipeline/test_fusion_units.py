"""Pure helpers of the fusion package on synthetic inputs (golden covers the whole stage):
evidence.rule_winner / match_ending, rallies.overview_sides / _lineup_at_strict, common r3 / median.

Run: python3 tests/pipeline/test_fusion_units.py   (standard library only)
"""
import sys
from types import SimpleNamespace

import _lib  # (puts pipeline/ on sys.path)
from fusion import common, evidence, rallies  # noqa: E402

TEAMS = {"A": ["P1", "P2"], "B": ["P3", "P4"]}


def main() -> int:
    ck = _lib.Checks()
    rw = evidence.rule_winner
    ck(rw(TEAMS, "P3", "winner", "A") == "B", "winner -> hitter's team")
    for reason in ("net", "out_back", "out_left", "forced_error", "unforced_error", "error", "outside"):
        ck(rw(TEAMS, "P3", reason, "A") == "A", f"{reason} -> other team")
    ck(rw(TEAMS, "P3", "double_fault", "B") == "A", "double fault -> receivers")
    ck(rw(TEAMS, "P3", "double_fault", None) is None, "double fault, unknown server")
    ck(rw(TEAMS, None, "net", "A") is None and rw(TEAMS, "P9", "winner", "A") is None, "unknown hitter")
    ck(rw(TEAMS, "P1", "let", "A") is None and rw(TEAMS, "P1", None, "A") is None, "no rule")

    ends = [{"id": "r1", "t": 10.0}, {"id": "r2", "t": 31.0}, {"id": "r3", "t": "?"}, {"id": "r4", "t": 33.5}]
    inp = SimpleNamespace(endings=ends)
    r = lambda aid, s, e: {"ext": {"astra_id": aid}, "start_t": s, "end_t": e}  # noqa: E731
    ck(evidence.match_ending(inp, r("r1", 50, 60)) is ends[0], "by id first")
    ck(evidence.match_ending(inp, r("x", 25, 32)) is ends[1], "by time: nearest to the end")
    ck(evidence.match_ending(inp, r("x", 25, 30.4)) is ends[1], "up to 3 s after the end")
    ck(evidence.match_ending(inp, r("x", 40, 45)) is None, "nothing near")
    ck(evidence.match_ending(SimpleNamespace(endings=[]), r("r1", 0, 1)) is None, "no endings")

    ov = {"changeovers": [{"t_s": 100.0, "near_team_after": "B"}, {"t_s": 200.0, "near_team_after": "A"}]}
    ck(rallies.overview_sides(ov, 50, None) == {"A": "near", "B": "far"}, "before any changeover")
    ck(rallies.overview_sides(ov, 150, "x") == {"B": "near", "A": "far"}, "after one")
    ck(rallies.overview_sides(ov, 250, "B") == {"B": "near", "A": "far"}, "Astra's near team wins")
    lus = [{"from_s": 10.0, "teams": TEAMS}, {"from_s": 100.0, "teams": {"A": ["P1", "P4"], "B": ["P2", "P3"]}}]
    ck(rallies._lineup_at_strict(lus, 100.0) is lus[1]["teams"], "strict line-up at the boundary")
    try:
        rallies._lineup_at_strict(lus, 5.0)
        ck(False, "strict line-up before the first one must raise")
    except IndexError:
        pass

    ck(common.r3(None) is None and common.r3(1.23456) == 1.235 and common.r3("2") == 2.0, "r3")
    ck(common.median([]) is None and common.median([3, 1, 2]) == 2 and common.median([1, 2, 3, 4]) == 2.5, "median")
    print("ok" if not ck.fails else f"{ck.fails} failure(s)")
    return 1 if ck.fails else 0


if __name__ == "__main__":
    sys.exit(main())
