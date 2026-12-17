"""The working state that fusion steps pass along: one RallyWork per rally, one FuseStats."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field


@dataclass
class RallyWork:
    """One rally while it is being fused. `out` is the match.json rally (schema key order: the
    steps fill its fields in place); everything else is working state that is never written.

    Filled by:  rallies.build      out, ann, hits, shots, events, trimmed_end
                serve.serve_geometry   serve
                evidence.evidence      sources, q_skip
                adjudication.apply     sources, q_skip, missed_scale
    """
    out: dict                   # the rally as written to match.json
    ann: dict                   # the source's rally record (Astra annotation, or the local stand-in)
    hits: list                  # the source's hits that were kept, in time order (one per shot)
    shots: list                 # the rally's match.json shots
    events: list                # the rally's hit events (one per shot)
    trimmed_end: bool           # the rally end was moved earlier (post-point trimming)
    serve: dict | None = None   # serve observations for the score model (serve_geometry)
    sources: list = field(default_factory=list)   # winner evidence [(source, team, stated confidence)]
    q_skip: float | None = None                    # prior that the rally is not a point
    missed_scale: float = 1.0                      # factor on the missed-point prior of the gap before it

    @property
    def id(self) -> str:
        return self.out["id"]


@dataclass
class FuseStats:
    """Counters per step (fuse_report.md and ext.fuse read them) and the report's free text."""
    trim: Counter = field(default_factory=Counter)          # rallies: trimming, phantoms, hit times
    shot_types: Counter = field(default_factory=Counter)    # rallies: shots.py vs Astra types
    checks: Counter = field(default_factory=Counter)        # rallies (line-ups) + hitters.summaries_and_checks
    hitters: Counter = field(default_factory=Counter)       # hitters.choose_hitters
    serve: Counter = field(default_factory=Counter)         # serve.serve_geometry
    evidence: Counter = field(default_factory=Counter)      # evidence.evidence
    adjudication: Counter = field(default_factory=Counter)  # adjudication.apply
    phases: Counter = field(default_factory=Counter)        # sets.assign_phases: rallies per phase kind
    flags: Counter = field(default_factory=Counter)         # rally flags over the match
    notes: list = field(default_factory=list)               # report notes (score model)
    contradictions: list = field(default_factory=list)      # report: first contradictions
