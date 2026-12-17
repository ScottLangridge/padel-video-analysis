"""Session phases and set windows: which rallies are scored, and the rallies per set with the dead
time that opens and closes each set (the score model's input structure)."""
from __future__ import annotations

import config as C
import lineup_rules


def score_path_set_breaks(cfg):
    """The set-break changeovers the score path uses: match_config `changeovers` only (no
    players.json fallback), with an unknown `set_break` (None) counted as a break. The no-Astra
    rally source counts only `set_break: true` from lineup_rules.changeovers; the difference is kept on
    purpose (meta/reviews/2026-12-17-tidy/PLAN.md, deferred P-6)."""
    return lineup_rules.set_break_changeovers(cfg.get("changeovers") or [], unknown_is_break=True)


def set_breaks_in(cfg, ph):
    """The set-break changeovers inside a match phase, in time order."""
    cos = score_path_set_breaks(cfg)
    return sorted((c for c in cos if ph["t0"] < c["t_from"] and c["t_to"] < ph["t1"]), key=lambda c: c["t_to"])


def assign_phases(works, inp, stats):
    """rally.phase from match_config phases (the phase the rally starts in) and ext.set = the
    set within the match phases (set-break changeovers inside a match phase; sets count on
    across match phases). Without phases nothing changes (every rally is the match)."""
    if not inp.phases:
        return
    n_before = 0
    spans = []          # (t0, t1, first set number, set breaks) per match phase
    for ph in inp.phases:
        if ph["kind"] == "match":
            brk = set_breaks_in(inp.cfg, ph)
            spans.append((ph, n_before + 1, brk))
            n_before += len(brk) + 1
    for w in works:
        r = w.out
        ph = C.phase_at(inp.phases, r["start_t"])
        r["phase"] = ph["kind"]
        stats.phases[ph["kind"]] += 1
        r["ext"]["astra_set"] = r["ext"].get("set")
        r["ext"]["set"] = None
        for mph, first, brk in spans:
            if mph is ph:
                r["ext"]["set"] = first + sum(r["start_t"] >= c["t_to"] for c in brk)


def _window(sid, rs, t_open, t_close, last, at_break, ends_match, phase, inp):
    """One set window: its rallies (RallyWorks) and the dead time before / after them."""
    t_open, t_close = min(t_open, rs[0].out["start_t"]), max(t_close, rs[-1].out["end_t"])
    return {"set": sid, "rallies": rs, "lineup": rs[0].out["teams"],
            "open": (rs[0].out["start_t"] - t_open, inp.uncovered_s(t_open, rs[0].out["start_t"])),
            "close": (t_close - rs[-1].out["end_t"], inp.uncovered_s(rs[-1].out["end_t"], t_close)),
            "last": last, "at_break": at_break, "ends_match": ends_match,
            "phase": phase, "t0": t_open, "t1": t_close}


def set_windows(works, scored, inp, ov):
    """Rallies per set and the dead time that opens/closes each set (set breaks are the
    changeovers marked set_break; the first set opens at the warm-up end). With phases, only
    match-phase rallies (`scored`), and a set also closes at the end of its match phase."""
    if inp.phases:
        return _phase_set_windows(scored, inp)
    cos = score_path_set_breaks(inp.cfg)
    sets = {}
    for w in works:
        sets.setdefault(w.out["ext"]["set"] or 1, []).append(w)
    ids = sorted(sets)
    t_first = ov.get("warmup_end_s") or 0.0
    t_last = ov.get("match_end_s") or inp.source["duration"]
    out = []
    for i, sid in enumerate(ids):
        rs = sets[sid]
        t_open = t_first if i == 0 else (cos[i - 1]["t_to"] if i - 1 < len(cos) else rs[0].out["start_t"])
        t_close = cos[i]["t_from"] if i < len(cos) else t_last
        out.append(_window(sid, rs, t_open, t_close, last=i == len(ids) - 1, at_break=i < len(cos),
                           ends_match=False, phase=None, inp=inp))
    return out


def _phase_set_windows(scored, inp):
    out = []
    match_phases = [ph for ph in inp.phases if ph["kind"] == "match"]
    for pi, ph in enumerate(match_phases):
        brk = set_breaks_in(inp.cfg, ph)
        sets = {}
        for w in scored:
            t = w.out["start_t"]
            if ph["t0"] <= t < ph["t1"] or C.phase_at(inp.phases, t) is ph:
                sets.setdefault(w.out["ext"]["set"], []).append(w)
        ids = sorted(sets)
        first = ids[0] if ids else 1
        for sid in ids:
            rs = sets[sid]
            i = sid - first                     # sets before it in this phase
            t_open = ph["t0"] if i == 0 else brk[i - 1]["t_to"]
            t_close = brk[i]["t_from"] if i < len(brk) else ph["t1"]
            ends = i >= len(brk)
            out.append(_window(sid, rs, t_open, t_close, last=ends and pi == len(match_phases) - 1,
                               at_break=not ends, ends_match=ends and bool(ph.get("complete")), phase=ph, inp=inp))
    return out
