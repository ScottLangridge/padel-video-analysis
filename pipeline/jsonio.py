"""Atomic file writes for pipeline outputs and the paid Astra cache.

The text goes to a temporary sibling first and os.replace() then swaps it in, so a crash or a
full disk never leaves a truncated file (a half-written result.json would cost a paid re-ask).
The bytes written are exactly what `Path.write_text(text)` would have written, and so is the file
mode: the temporary file is created by an ordinary open() (0666 minus the umask, usually 0644),
not by tempfile.mkstemp (always 0600). Its name is unique per process and thread, so concurrent
writers never share a temporary file.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path


def write_text(path: str | os.PathLike, text: str, *, encoding: str | None = None) -> None:
    """Write `text` to `path` atomically (as Path.write_text(text, encoding=encoding))."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding=encoding)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def write_json(path: str | os.PathLike, obj, *, indent: int | None = 1, newline: bool = False,
               separators: tuple[str, str] | None = None, ensure_ascii: bool = True, allow_nan: bool = True,
               encoding: str | None = None) -> None:
    """json.dumps(obj, indent=indent, separators=separators, ensure_ascii=..., allow_nan=...)
    (+ a final newline if `newline`), written atomically. Each caller passes the formatting its
    file always had, so the bytes do not change."""
    text = json.dumps(obj, indent=indent, separators=separators, ensure_ascii=ensure_ascii, allow_nan=allow_nan)
    write_text(path, text + ("\n" if newline else ""), encoding=encoding)
