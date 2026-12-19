"""A stage's state: missing, incomplete, stale or fresh (docs/PIPELINE.md "Process a new match").

Standard library only.
"""
from __future__ import annotations

from artefacts import ROOT

from .common import expand, rel


def status(st: dict, m: str) -> tuple[str, str]:
    """('fresh' | 'stale' | 'missing' | 'incomplete', reason)."""
    globbed = [p for p in st["outputs"] if any(c in p for c in "*?[")]
    plain = [p for p in st["outputs"] if p not in globbed]
    missing = [p for p in plain if not (ROOT / p).exists()]
    outs = expand(st["outputs"])
    if missing or not outs:
        return "missing", f"no {', '.join(missing) or st['outputs'][0]}"
    if st.get("check"):
        c = st["check"](m)
        if c:
            return c
    ins = expand(st["inputs"])
    if not ins:
        return "fresh", "no inputs found (cannot check)"
    newest_in = max(ins, key=lambda p: p.stat().st_mtime)
    oldest_out = min(outs, key=lambda p: p.stat().st_mtime)
    if newest_in.stat().st_mtime > oldest_out.stat().st_mtime:
        return "stale", f"{rel(newest_in)} is newer than {rel(oldest_out)}"
    return "fresh", "outputs newer than inputs"
