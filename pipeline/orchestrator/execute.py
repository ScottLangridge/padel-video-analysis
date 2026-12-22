"""`run.py all` and the legacy runner: which stages run, in order, and how (local commands, or an
Astra stage's free planning, confirmed paid calls and free merge).

Standard library only.
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import sys

import artefacts
from artefacts import ROOT

from . import astra_approval
from .astra_cost import confirm_stage, print_estimate
from .run_record import RunRecord
from .stage_table import stages
from . import fingerprints as FP
from .staleness import RULE_FINGERPRINT, explain, record, refresh, snapshot, status


def run_cmds(cmds: list, dry: bool) -> int:
    for cmd in cmds:
        print("  $", " ".join(cmd))
        if dry:
            continue
        rc = subprocess.call(cmd)
        if rc != 0:
            return rc
    return 0


def run_stage(st: dict, m: str, dry: bool) -> int:
    if "fn" in st:
        return st["fn"](m, dry)
    return run_cmds(st["cmds"], dry)


def approval_check(rec: RunRecord, stage: str | None):
    """astra_approval.check that also records what was not covered in the run record (for the worker)."""
    def check(m: str, calls: int, input_tokens: int) -> tuple[bool, str]:
        ok, why = astra_approval.check(m, calls, input_tokens)
        if not ok:
            rec.needs_approval(stage, calls, input_tokens, why)
        return ok, why
    return check


def run_astra_stage(st: dict, m: str, dry: bool, yes: bool, approval=None) -> int:
    """Free planning first, then the exact count of paid calls is confirmed (approval: by the stored
    approval, approval_check, else NEEDS_APPROVAL), then the paid commands, then the free merge."""
    rc = run_cmds(st["prep"], dry)
    if rc:
        return rc
    if dry:
        for cmd in st["pay"]:
            print("  $", " ".join(cmd), "   # paid: confirmed with the exact call count first")
        return run_cmds(st["post"], True)
    if approval is not None:
        return (run_cmds(st["pay"], dry) or run_cmds(st["post"], dry)) \
            if confirm_stage(st, m, yes, approval=approval) else astra_approval.NEEDS_APPROVAL
    if not confirm_stage(st, m, yes):
        return 2
    return run_cmds(st["pay"], dry) or run_cmds(st["post"], dry)


# run modes: `all`, `all --no-astra`, and the old interface without a subcommand
MODE_ALL, MODE_NO_ASTRA, MODE_LEGACY = "all", "all_no_astra", "legacy"


def wanted(st: dict, state: str, named: list[str] | None, mode: str) -> bool:
    """mode: MODE_ALL | MODE_NO_ASTRA | MODE_LEGACY (stale local stages only, never Astra; the
    stages that need Astra only once annotations.json exists)."""
    if named:
        return st["name"] in named
    if st["kind"] == "astra":
        return mode == MODE_ALL and state in ("missing", "incomplete")
    if st["kind"] == "needs_astra" and (mode == MODE_NO_ASTRA or (
            mode == MODE_LEGACY and not artefacts.artefact(st["match"], "annotations").exists())):
        return False
    return state != "fresh"


def pending_astra(m: str) -> list[str]:
    """The Astra stages `all` would run now (missing or incomplete), in order: what an approval must cover."""
    return [st["name"] for st in stages(m) if st["kind"] == "astra" and wanted(st, status(st, m)[0], None, MODE_ALL)]


def execute(m: str, named: list[str] | None, mode: str, dry: bool, yes_astra: bool, use_approval: bool = False) -> int:
    """Run the wanted stages in order, under the match's lock (fingerprints.match_lock; a dry run
    takes none: it writes nothing). Each stage's state is read just before it runs, so a stage made
    stale by an earlier one in the same run is rerun too (and one whose inputs an earlier stage
    rewrote with the same content is not). A stage's inputs are fingerprinted just before it runs
    and recorded when it completes (staleness.snapshot / record); a stage found fresh by fingerprint
    gets its record's file times refreshed (staleness.refresh). Before the first Astra stage the
    whole run's estimate is printed; each Astra stage then runs its free planning, asks its runner
    how many paid calls it would make and confirms that number (--yes-astra or a terminal "y"; with
    use_approval the stored approval instead, astra_approval: exit NEEDS_APPROVAL when it does not
    cover them). The run is recorded in work/<m>/progress/_run.json (run_record)."""
    os.chdir(ROOT)
    with contextlib.nullcontext() if dry else FP.match_lock(m):
        rec = RunRecord(m, mode if not named else "stage", enabled=not dry)
        rc = _execute(m, named, mode, dry, yes_astra, use_approval, rec)
        rec.finish(rc)
        return rc


def _execute(m: str, named: list[str] | None, mode: str, dry: bool, yes_astra: bool, use_approval: bool,
             rec: RunRecord) -> int:
    first = [(st, *status(st, m)) for st in stages(m)]
    astra_names = [st["name"] for st, state, _ in first if st["kind"] == "astra" and wanted(st, state, named, mode)]
    shown = False
    for name in [st["name"] for st, _, _ in first]:
        st = next(s for s in stages(m) if s["name"] == name)      # paths can depend on earlier outputs
        e = explain(st, m)
        state, why = e["state"], e["why"]
        if not wanted(st, state, named, mode):
            if state == "fresh" and e.get("rule") == RULE_FINGERPRINT and not dry:
                refresh(st, m)
            if st["kind"] != "local" and state != "fresh":
                if mode == MODE_NO_ASTRA:
                    print(f"[{name}] skipped (--no-astra)")
                elif st["kind"] == "astra":
                    print(f"[{name}] {state} ({why}); Astra stage: name it with --stage {name} to rerun")
            continue
        if st["kind"] == "astra" and not shown:
            shown = True        # the whole run's estimate once, so the user sees the total up front
            est = print_estimate(m, astra_names)
            if use_approval and not dry:
                # nothing due by the estimate: no approval needed up front (as the worker's gate); each
                # stage's exact count is still checked against the approval before any call
                ok, note = approval_check(rec, None)(m, est["calls"], est["input_tokens"]) if est["calls"] else \
                    (True, "no Astra call due by the estimate")
                print(f"  {'Approved' if ok else 'Not approved'}: {note}")
                if not ok:
                    return astra_approval.NEEDS_APPROVAL
            elif not dry and not yes_astra and not sys.stdin.isatty():
                print("  Not confirmed: rerun with --yes-astra to spend the credits, or --no-astra to skip Astra.")
                return 2
        print(f"[{name}] running ({'requested' if named else why})")
        before = None if dry else snapshot(st, m)
        rec.start(name)
        approval = approval_check(rec, name) if use_approval else None
        rc = run_astra_stage(st, m, dry, yes_astra, approval) if st["kind"] == "astra" else run_stage(st, m, dry)
        rec.end(name, rc)
        if rc != 0:
            print(f"[{name}] failed with exit code {rc}")
            return rc
        if not dry:     # outputs and own caches: re-read, its paths can depend on its own outputs
            record(next(s for s in stages(m) if s["name"] == name), m, "run", before)
    if mode == MODE_NO_ASTRA and not dry:
        print(f"\nDone without Astra: {m} has rallies but no shots, winners or scores. "
              f"`run.py all --match {m}` adds them after showing the cost.")
    return 0
