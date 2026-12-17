"""pipeline/jsonio.py: atomic writes produce exactly the bytes of Path.write_text(json.dumps(...)).

Run: python3 tests/pipeline/test_jsonio.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import jsonio  # noqa: E402

DOC = {"b": [1, 2.5, None], "a": {"x": "é"}, "n": 0}


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        jsonio.write_json(d / "a.json", DOC)
        assert (d / "a.json").read_text() == json.dumps(DOC, indent=1)
        jsonio.write_json(d / "b.json", DOC, newline=True)
        assert (d / "b.json").read_text() == json.dumps(DOC, indent=1) + "\n"
        jsonio.write_json(d / "a.json", [1])          # replaces
        assert (d / "a.json").read_text() == "[\n 1\n]"
        jsonio.write_json(d / "s.json", DOC, indent=None, separators=(",", ":"), newline=True)
        assert (d / "s.json").read_text() == json.dumps(DOC, separators=(",", ":")) + "\n"
        jsonio.write_json(d / "u.json", DOC, indent=None, separators=(",", ":"), ensure_ascii=False,
                          allow_nan=False, encoding="utf-8")
        assert (d / "u.json").read_bytes() == json.dumps(DOC, separators=(",", ":"), ensure_ascii=False).encode()
        try:
            jsonio.write_json(d / "u.json", [float("nan")], allow_nan=False)
            raise AssertionError("no error")
        except ValueError:
            pass
        (d / "s.json").unlink()
        (d / "u.json").unlink()
        jsonio.write_text(d / "c.txt", "raw text")
        assert (d / "c.txt").read_text() == "raw text"
        try:                                          # a failed write leaves the old file and no temp file
            jsonio.write_json(d / "a.json", {"bad": object()})
            raise AssertionError("no error")
        except TypeError:
            pass
        assert (d / "a.json").read_text() == "[\n 1\n]"
        assert sorted(os.listdir(d)) == ["a.json", "b.json", "c.txt"]
    print("ok: test_jsonio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
