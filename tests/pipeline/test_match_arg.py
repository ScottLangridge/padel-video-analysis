"""match_cli.add_match_arg / match_arg: --match wins; otherwise default_match() is resolved after parsing
($PADEL_MATCH here), never while the parser is built.

Run: python3 tests/pipeline/test_match_arg.py
"""
import argparse
import os
import sys

import _lib  # noqa: F401  (puts pipeline/ on sys.path)
import match_cli  # noqa: E402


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
    print("ok: test_match_arg")
    return 0


if __name__ == "__main__":
    sys.exit(main())
