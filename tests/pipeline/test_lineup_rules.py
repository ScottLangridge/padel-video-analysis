"""pipeline/lineup_rules.py team helpers on synthetic line-ups: team_in, team_of, lineup_at, and the
three "other team" rules, each with its consumers' semantics for an unknown team.

Run: python3 tests/pipeline/test_lineup_rules.py   (standard library only)
"""
import sys

import _lib  # (puts pipeline/ on sys.path)
import lineup_rules as L  # noqa: E402

LUS = [{"from_s": 10.0, "teams": {"A": ["P1", "P2"], "B": ["P3", "P4"]}},
       {"from_s": 100.0, "teams": {"A": ["P1", "P4"], "B": ["P2", "P3"]}}]


def main() -> int:
    ck = _lib.Checks()
    ck(L.team_in(LUS[0]["teams"], "P3") == "B", "team_in")
    ck(L.team_in(LUS[0]["teams"], "P9") is None and L.team_in(LUS[0]["teams"], None) is None, "team_in unknown")
    ck(L.lineup_at(LUS, 5.0) is LUS[0] and L.lineup_at(LUS, 100.0) is LUS[1], "lineup_at clamps / boundary")
    ck(L.team_of(LUS, "P2", 50.0) == "A" and L.team_of(LUS, "P2", 150.0) == "B", "team_of")
    ck(L.team_of(LUS, "P9", 50.0) == "unknown", "team_of unknown")
    for t, none, unknown, far in [("A", "B", "B", "B"), ("B", "A", "A", "A"),
                                  (None, None, "unknown", "A"), ("x", None, "unknown", "A")]:
        ck(L.opponent_or_none(t) == none, f"opponent_or_none({t!r})")
        ck(L.opponent_or_unknown(t) == unknown, f"opponent_or_unknown({t!r})")
        ck(L.far_team_of(t) == far, f"far_team_of({t!r})")
    ck(L.set_break_changeovers([{"set_break": True}, {"set_break": None}, {"set_break": False}, {}], True)
       == [{"set_break": True}, {"set_break": None}, {}], "set breaks, unknown counts")
    ck(L.set_break_changeovers([{"set_break": True}, {"set_break": None}, {"set_break": False}], False)
       == [{"set_break": True}], "set breaks, unknown does not count")
    print("ok" if not ck.fails else f"{ck.fails} failure(s)")
    return 1 if ck.fails else 0


if __name__ == "__main__":
    sys.exit(main())
