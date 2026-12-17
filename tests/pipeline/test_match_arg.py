"""match_cli.add_match_arg / match_arg: --match wins; otherwise default_match() is resolved after parsing
($PADEL_MATCH here), never while the parser is built (also for hits_audit.py, whose default used to be built eagerly).

Run: python3 tests/pipeline/test_match_arg.py
"""
import argparse
import os
import sys

from unittest.mock import patch

import _lib  # noqa: F401  (puts pipeline/ on sys.path)
import hits_audit  # noqa: E402
import match_cli  # noqa: E402


def two_configs():
    raise SystemExit("pass --match (or set PADEL_MATCH): match configs found: ['a', 'b']")


def check_hits_audit() -> None:
    """hits_audit resolves --match after parsing: with several match configs, --match X still works."""
    seen = []
    with patch.object(match_cli, "default_match", two_configs), \
         patch.object(hits_audit, "cmd_eval", lambda a: seen.append(a.match)):
        hits_audit.main(["eval", "--match", "given"])
        try:
            hits_audit.main(["eval"])
            raise AssertionError("no --match with two configs must exit")
        except SystemExit:
            pass
    assert seen == ["given"], seen


def main() -> int:
    ap = argparse.ArgumentParser()
    match_cli.add_match_arg(ap)
    act = next(a for a in ap._actions if a.dest == "match")
    assert act.default is None and act.help == match_cli.MATCH_HELP
    old = os.environ.get("PADEL_MATCH")
    try:
        os.environ["PADEL_MATCH"] = "env_match"
        assert match_cli.match_arg(ap.parse_args([])) == "env_match"
        assert match_cli.match_arg(ap.parse_args(["--match", "given"])) == "given"
    finally:
        if old is None:
            os.environ.pop("PADEL_MATCH", None)
        else:
            os.environ["PADEL_MATCH"] = old
    ap2 = argparse.ArgumentParser()
    match_cli.add_match_arg(ap2, help=None)
    assert next(a for a in ap2._actions if a.dest == "match").help is None
    check_hits_audit()
    print("ok: test_match_arg")
    return 0


if __name__ == "__main__":
    sys.exit(main())
