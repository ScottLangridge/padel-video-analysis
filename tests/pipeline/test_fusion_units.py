"""Pure helpers of the fusion package on synthetic inputs (golden covers the whole stage):
evidence.rule_winner, rallies.overview_sides / lineup_teams_at, output.ball_events (which rally an
event belongs to), common r3 / median.

Run: python3 tests/pipeline/test_fusion_units.py   (standard library only)
"""
import sys
from types import SimpleNamespace

import _lib  # (puts pipeline/ on sys.path)
from fusion import common, evidence, output, rallies  # noqa: E402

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

    ov = {"changeovers": [{"t_s": 100.0, "near_team_after": "B"}, {"t_s": 200.0, "near_team_after": "A"}]}
    ck(rallies.overview_sides(ov, 50, None) == {"A": "near", "B": "far"}, "before any changeover")
    ck(rallies.overview_sides(ov, 150, "x") == {"B": "near", "A": "far"}, "after one")
    ck(rallies.overview_sides(ov, 250, "B") == {"B": "near", "A": "far"}, "Astra's near team wins")
    lus = [{"from_s": 10.0, "teams": TEAMS}, {"from_s": 100.0, "teams": {"A": ["P1", "P4"], "B": ["P2", "P3"]}}]
    ck(rallies.lineup_teams_at(lus, 100.0) is lus[1]["teams"], "line-up at the boundary")
    ck(rallies.lineup_teams_at(lus, 99.9) is lus[0]["teams"], "line-up just before a boundary")
    ck(rallies.lineup_teams_at(lus, 5.0) is lus[0]["teams"], "before the first line-up: the first one")

    # ball events: by the ball stage's rally id when it names the source's rallies, else by time
    def work(rid, src_id, t0, t1):
        return SimpleNamespace(out={"id": rid, "start_t": t0, "end_t": t1, "ext": {}}, ann={"id": src_id},
                               shots=[], events=[], trimmed_end=False)
    works = [work("R001", "a1", 10.0, 20.0), work("R002", "a2", 30.0, 40.0)]
    ball = {"windows": [], "events": [
        {"type": "bounce", "t": 15.0, "conf": 0.9, "ext": {"rally_id": "a2"}},    # id says a2, time says R001
        {"type": "wall", "t": 16.0, "conf": 0.9, "wall": "back_near"},            # no rally id
        {"type": "net", "t": 25.0, "conf": 0.9}]}                                 # between rallies
    rid = lambda evs: [e["rally_id"] for e in evs]  # noqa: E731
    ck(rid(output.ball_events(works, ball, True)[0]) == ["R002", "R001", None], "by id, else by time")
    ck(rid(output.ball_events(works, ball, False)[0]) == ["R001", "R001", None], "by time only (no Astra)")

    ck(common.r3(None) is None and common.r3(1.23456) == 1.235 and common.r3("2") == 2.0, "r3")
    ck(common.median([]) is None and common.median([3, 1, 2]) == 2 and common.median([1, 2, 3, 4]) == 2.5, "median")
    print("ok" if not ck.fails else f"{ck.fails} failure(s)")
    return 1 if ck.fails else 0


if __name__ == "__main__":
    sys.exit(main())
