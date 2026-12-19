"""A stage's state: missing, incomplete, stale or fresh (docs/PIPELINE.md "Process a new match"),
and the fingerprints recorded when a stage completes (or is accepted) that decide "stale".

A stage is stale when the content of its inputs differs from the fingerprint recorded when it last
completed (fingerprints.py). Without a usable record (none yet, or its outputs changed since)
the old rule applies: stale when an input is newer than the oldest output; the reason says which
rule decided. `missing` and `incomplete` come first, as before.

Standard library only.
"""
from __future__ import annotations

from artefacts import ROOT

from . import fingerprints as FP
from .common import expand, rel

RULE_FINGERPRINT, RULE_MTIME = "fingerprint", "mtime"
SHOW_CHANGED = 3        # files named in a "inputs changed" reason; the rest are counted


def _mtime_rule(ins: list, outs: list) -> tuple[str, str]:
    if not ins:
        return "fresh", "no inputs found (cannot check)"
    newest_in = max(ins, key=lambda p: p.stat().st_mtime)
    oldest_out = min(outs, key=lambda p: p.stat().st_mtime)
    if newest_in.stat().st_mtime > oldest_out.stat().st_mtime:
        return "stale", f"{rel(newest_in)} is newer than {rel(oldest_out)}"
    return "fresh", "outputs newer than inputs"


def _names(files: list[str]) -> str:
    more = len(files) - SHOW_CHANGED
    return ", ".join(files[:SHOW_CHANGED]) + (f" (+{more} more)" if more > 0 else "")


def explain(st: dict, m: str) -> dict:
    """{state: fresh | stale | missing | incomplete, why, rule: fingerprint | mtime (for fresh and
    stale), changed: [files] (stale by fingerprint)}."""
    globbed = [p for p in st["outputs"] if any(c in p for c in "*?[")]
    plain = [p for p in st["outputs"] if p not in globbed]
    missing = [p for p in plain if not (ROOT / p).exists()]
    outs = expand(st["outputs"])
    if missing or not outs:
        return {"state": "missing", "why": f"no {', '.join(missing) or st['outputs'][0]}"}
    if st.get("check"):
        c = st["check"](m)
        if c:
            return {"state": c[0], "why": c[1]}
    ins = expand(st["inputs"])
    rec = FP.load(m).get(st["name"])
    if rec is None:
        note = "mtime rule: no fingerprint"
    elif FP.changed(rec["outputs"], FP.fingerprint(outs, rec["outputs"])):
        note = f"mtime rule: outputs changed since the fingerprint of {rec['at']}"
    else:
        changed = FP.changed(rec["inputs"], FP.fingerprint(ins, rec["inputs"]))
        if changed:
            return {"state": "stale", "why": f"inputs changed: {_names(changed)}", "rule": RULE_FINGERPRINT,
                    "changed": changed}
        since = "accepted" if rec["how"] == "accept" else "it ran"
        return {"state": "fresh", "why": f"inputs unchanged since {since} ({rec['at']})", "rule": RULE_FINGERPRINT}
    state, why = _mtime_rule(ins, outs)
    return {"state": state, "why": f"{why} ({note})", "rule": RULE_MTIME}


def status(st: dict, m: str) -> tuple[str, str]:
    """('fresh' | 'stale' | 'missing' | 'incomplete', reason)."""
    e = explain(st, m)
    return e["state"], e["why"]


def record(st: dict, m: str, how: str) -> None:
    """Record the stage's input and output fingerprints now (after it completed, or on accept).
    Taken after the run, so files a stage writes into its own inputs (shots' pose cache) count as
    seen: the same moment the mtime rule compared (outputs newer than inputs)."""
    old = FP.load(m).get(st["name"]) or {}
    FP.save(m, st["name"], how, FP.fingerprint(expand(st["inputs"]), old.get("inputs")),
            FP.fingerprint(expand(st["outputs"]), old.get("outputs")))


def accept(m: str, sts: list[dict]) -> int:
    """`run.py accept`: record the current fingerprints of the given stages whose outputs exist and
    are complete, so their current outputs count as made from their current inputs. Only after the
    golden gate proved a change behaviour-preserving (docs/PIPELINE.md "Accepting the current
    outputs")."""
    for st in sts:
        e = explain(st, m)
        if e["state"] in ("missing", "incomplete"):
            print(f"[{st['name']}] not accepted: {e['state']} ({e['why']})")
            continue
        record(st, m, "accept")
        print(f"[{st['name']}] accepted (was {e['state']}: {e['why']})")
    print(f"recorded in {rel(FP.state_path(m))}")
    return 0
