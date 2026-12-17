"""config.add_match_arg / match_arg: --match wins; otherwise default_match() is resolved after parsing
($PADEL_MATCH here), never while the parser is built.

Run: python3 tests/pipeline/test_match_arg.py
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import config as C  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    C.add_match_arg(ap)
    act = next(a for a in ap._actions if a.dest == "match")
    assert act.default is None and act.help == C.MATCH_HELP
    old = os.environ.get("PADEL_MATCH")
    try:
        os.environ["PADEL_MATCH"] = "env_match"
        assert C.match_arg(ap.parse_args([])) == "env_match"
        assert C.match_arg(ap.parse_args(["--match", "given"])) == "given"
    finally:
        if old is None:
            os.environ.pop("PADEL_MATCH", None)
        else:
            os.environ["PADEL_MATCH"] = old
    ap2 = argparse.ArgumentParser()
    C.add_match_arg(ap2, help=None)
    assert next(a for a in ap2._actions if a.dest == "match").help is None
    print("ok: test_match_arg")
    return 0


if __name__ == "__main__":
    sys.exit(main())
