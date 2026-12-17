"""jsonio atomic writes: the file mode is what a plain open() gives (umask-based, not mkstemp's
0600), threads writing at the same time never share a temporary file, and nothing is left behind.

Run: python3 tests/pipeline/test_jsonio_atomic.py   (standard library only)
"""
import os
import stat
import sys
import tempfile
import threading
from pathlib import Path

import _lib  # (puts pipeline/ on sys.path)
import jsonio  # noqa: E402


def main() -> int:
    ck = _lib.Checks()
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "plain.json").write_text("{}")
        jsonio.write_json(d / "atomic.json", {})
        mode = lambda p: stat.S_IMODE(p.stat().st_mode)  # noqa: E731
        ck(mode(d / "atomic.json") == mode(d / "plain.json"), f"mode {oct(mode(d / 'atomic.json'))}")
        ck((d / "atomic.json").read_bytes() == (d / "plain.json").read_bytes(), "bytes")

        errors = []

        def writer(k):
            try:
                for i in range(50):
                    jsonio.write_json(d / "shared.json", {"k": k, "i": i})
            except Exception as e:  # noqa: BLE001
                errors.append(e)
        ts = [threading.Thread(target=writer, args=(k,)) for k in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        ck(not errors, f"concurrent writers: {errors[:1]}")
        ck(sorted(os.listdir(d)) == ["atomic.json", "plain.json", "shared.json"], f"left behind: {os.listdir(d)}")
    print("ok" if not ck.fails else f"{ck.fails} failure(s)")
    return 1 if ck.fails else 0


if __name__ == "__main__":
    sys.exit(main())
