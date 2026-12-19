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


def _record(m: str, name: str) -> tuple[dict | None, str]:
    """(the stage's usable record, or None and why not, as the mtime rule's note)."""
    recs, problem = FP.read(m)
    if problem:
        return None, f"mtime rule: {problem}"
    rec = recs.get(name)
    if rec is None:
        return None, "mtime rule: no fingerprint"
    if not FP.valid(rec):
        return None, "mtime rule: malformed fingerprint record"
    return rec, ""


def explain(st: dict, m: str) -> dict:
    """{state: fresh | stale | missing | incomplete, why, rule: fingerprint | mtime (for fresh and
    stale), changed: [files] (stale by fingerprint)}. Never raises on a bad record: that is "no
    record" (the mtime rule), with the reason in `why`."""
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
    rec, note = _record(m, st["name"])
    if rec is not None:
        changed = FP.changed(rec["inputs"], FP.fingerprint(ins, rec["inputs"]))
        outs_changed = FP.changed(rec["outputs"], FP.fingerprint(outs, rec["outputs"]))
        if changed:     # stale even when the outputs were rewritten since: a wrong "fresh" is the worse error
            also = "; outputs also changed since the fingerprint" if outs_changed else ""
            return {"state": "stale", "why": f"inputs changed: {_names(changed)}{also}", "rule": RULE_FINGERPRINT,
                    "changed": changed}
        if not outs_changed:
            since = "accepted" if rec["how"] == "accept" else "it ran"
            return {"state": "fresh", "why": f"inputs unchanged since {since} ({rec['at']})",
                    "rule": RULE_FINGERPRINT}
        note = f"mtime rule: outputs changed since the fingerprint of {rec['at']}"
    state, why = _mtime_rule(ins, outs)
    return {"state": state, "why": f"{why} ({note})", "rule": RULE_MTIME}


def status(st: dict, m: str) -> tuple[str, str]:
    """('fresh' | 'stale' | 'missing' | 'incomplete', reason)."""
    e = explain(st, m)
    return e["state"], e["why"]


def _own(st: dict) -> set:
    """The input files the stage writes itself (stage table `self_inputs`, e.g. shots' pose cache)."""
    return set(expand(st.get("self_inputs") or []))


def snapshot(st: dict, m: str) -> dict:
    """The fingerprint of the stage's inputs just BEFORE it runs, without the files it writes
    itself: an input changed by someone else during the run then still makes the stage stale."""
    rec, _ = _record(m, st["name"])
    return FP.fingerprint([p for p in expand(st["inputs"]) if p not in _own(st)], rec and rec["inputs"])


def record(st: dict, m: str, how: str, inputs: dict | None = None) -> None:
    """Record the stage's fingerprints. `inputs`: its snapshot() from before the run (the files it
    writes itself are taken now, after it); without, all inputs now (accept). Outputs: now."""
    rec, _ = _record(m, st["name"])
    old = rec or {}
    if inputs is None:
        inputs = FP.fingerprint(expand(st["inputs"]), old.get("inputs"))
    else:
        inputs = {**inputs, **FP.fingerprint(sorted(_own(st)), old.get("inputs"))}
    FP.save(m, st["name"], how, inputs, FP.fingerprint(expand(st["outputs"]), old.get("outputs")))


def refresh(st: dict, m: str) -> bool:
    """For a stage fresh by fingerprint: store the current size and mtime of files rewritten with
    the same bytes, so later status calls (each a new process) take the shortcut instead of hashing
    them again. Content and record time stay. True when the record changed."""
    rec, _ = _record(m, st["name"])
    if rec is None:
        return False
    ins = FP.fingerprint(expand(st["inputs"]), rec["inputs"])
    outs = FP.fingerprint(expand(st["outputs"]), rec["outputs"])
    if FP.changed(rec["inputs"], ins) or FP.changed(rec["outputs"], outs) or (ins, outs) == (rec["inputs"], rec["outputs"]):
        return False
    FP.save(m, st["name"], rec["how"], ins, outs, at=rec["at"])
    return True


def accept(m: str, sts: list[dict]) -> int:
    """`run.py accept --stage S ...`: record the current fingerprints of the named stages whose
    outputs exist and are complete, so their current outputs count as made from their current
    inputs. Only with evidence that they are (docs/PIPELINE.md "Fingerprints": which stages a
    golden pass vouches for)."""
    with FP.match_lock(m):
        for st in sts:
            e = explain(st, m)
            if e["state"] in ("missing", "incomplete"):
                print(f"[{st['name']}] not accepted: {e['state']} ({e['why']})")
                continue
            record(st, m, "accept")
            print(f"[{st['name']}] accepted (was {e['state']}: {e['why']})")
    print(f"recorded in {rel(FP.state_path(m))}")
    return 0
