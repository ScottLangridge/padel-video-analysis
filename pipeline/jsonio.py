"""Atomic file writes for pipeline outputs and the paid Astra cache.

The text goes to a temporary sibling first and os.replace() then swaps it in, so a crash or a
full disk never leaves a truncated file (a half-written result.json would cost a paid re-ask).
The bytes written are exactly what `Path.write_text(text)` would have written.
"""
from __future__ import annotations

import json
import os
from pathlib import Path


def write_text(path: str | os.PathLike, text: str) -> None:
    """Write `text` to `path` atomically (same encoding as Path.write_text)."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def write_json(path: str | os.PathLike, obj, *, indent: int | None = 1, newline: bool = False) -> None:
    """json.dumps(obj, indent=indent) (+ a final newline if `newline`), written atomically."""
    write_text(path, json.dumps(obj, indent=indent) + ("\n" if newline else ""))
