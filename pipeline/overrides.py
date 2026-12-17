"""overrides.json (SCHEMA.md §12) and the derived fields both loaders fill (SCHEMA.md §5, §6, §9).
web/js/model.js implements the same rules (applyOverrides, hydrate); tests/model checks they
agree. Works on plain match dicts. Stdlib only."""

from __future__ import annotations

import copy
import os
import sys
from typing import Any, Optional

if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from schema import ERROR_OUTCOMES  # noqa: E402

# ---------------------------------------------------------------------------
# Overrides (SCHEMA.md §12). Works on plain dicts, before dataclass conversion.
# web/js/model.js applyOverrides implements the same steps; tests/model checks they agree.
# ---------------------------------------------------------------------------

_COLLECTIONS = ("players", "rallies", "shots", "events", "segments")

# A patch for an id that matches no record creates one only if it has these keys.
REQUIRED_TO_CREATE = {
    "players": ("team",),
    "rallies": ("start_t", "end_t"),
    "shots": ("rally_id",),
    "events": ("type", "t"),
    "segments": ("t0", "t1", "kind"),
}


def num_key(t: float) -> str:
    """A time as an override key: the shortest decimal that round-trips, without a trailing ".0".
    Same string as JS String(Number(t)) for any time a match can hold (0 or >= 1e-4 s, < 1e16 s)."""
    s = repr(float(t))
    return s[:-2] if s.endswith(".0") else s


def segment_key(seg: dict) -> str:
    """Override key of a segment: its rally_id for play segments, else its t0 (num_key)."""
    return seg["rally_id"] if seg.get("rally_id") else num_key(seg["t0"])


def _merge_patch(target: Any, patch: Any) -> Any:
    """RFC 7386 JSON merge patch; keys starting with '_' are annotations and skipped."""
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    if not isinstance(target, dict):
        target = {}
    for k, v in patch.items():
        if k.startswith("_"):
            continue
        if v is None:
            target.pop(k, None)
        else:
            target[k] = _merge_patch(target.get(k), v)
    return target


def apply_overrides(match: dict, overrides: dict, warnings: Optional[list] = None) -> dict:
    """Return a new match dict with an overrides layer applied (input untouched).

    Problems (a malformed layer, ids that match nothing, incomplete new records) never raise:
    the offending part is skipped and a message is appended to `warnings` if given.
    Track arrays are shared with the input, not copied (overrides never touch them).
    """
    warn = (warnings.append if warnings is not None else (lambda msg: None))
    m = {k: v for k, v in match.items() if k != "tracks"}
    m = copy.deepcopy(m)
    m["tracks"] = match.get("tracks")
    if not overrides:
        return m
    if not isinstance(overrides, dict):
        warn("overrides: layer is not a JSON object; ignored")
        return m
    manual = {"source": "manual", "confidence": 1.0}

    def patches_of(coll):
        p = overrides.get(coll)
        if p is None:
            return {}
        if not isinstance(p, dict):
            warn(f"overrides: {coll} must be an object keyed by id; ignored")
            return {}
        out = {}
        for k, v in p.items():
            if v is not None and not isinstance(v, dict):
                warn(f"overrides: {coll}.{k} must be an object or null; ignored")
                continue
            out[k] = v
        return out

    layers = {c: patches_of(c) for c in _COLLECTIONS}

    # Shot sugar: shots.<id>.player -> the shot's hit event.
    for sid, patch in list(layers["shots"].items()):
        if isinstance(patch, dict) and "player" in patch:
            patch = dict(patch)
            pid = patch.pop("player")
            layers["shots"][sid] = patch
            hit = next((e for e in m.get("events", [])
                        if e.get("shot_id") == sid and e.get("type") == "hit"), None)
            if hit:
                ep = dict(layers["events"].get(hit["id"]) or {})
                ep["player"] = pid
                layers["events"][hit["id"]] = ep
            else:
                warn(f"overrides: shots.{sid}.player: the shot has no hit event; ignored")

    deleted = {"rallies": set(), "shots": set()}
    for coll in _COLLECTIONS:
        key = segment_key if coll == "segments" else (lambda r: r["id"])
        recs = {key(r): r for r in m.get(coll, [])}
        for rid, patch in layers[coll].items():
            if patch is None:
                if rid in recs:
                    del recs[rid]
                    if coll in deleted:
                        deleted[coll].add(rid)
                else:
                    warn(f"overrides: {coll}.{rid} (delete) matches no record")
                continue
            if rid in recs:
                rec = _merge_patch(recs[rid], patch)
            else:
                missing = [k for k in REQUIRED_TO_CREATE[coll] if patch.get(k) is None]
                if missing:
                    warn(f"overrides: {coll}.{rid} matches no record and lacks {', '.join(missing)} "
                         f"to create one; skipped")
                    continue
                rec = _merge_patch({} if coll == "segments" else {"id": rid}, patch)
            if coll != "segments":
                prov = rec.get("prov") or {}
                for k in patch:
                    if not k.startswith("_") and k not in ("prov", "id"):
                        prov[k] = dict(manual)
                rec["prov"] = prov
            recs[rid] = rec
        m[coll] = list(recs.values())

    # Cascading deletes.
    if deleted["rallies"]:
        gone = {s["id"] for s in m["shots"] if s.get("rally_id") in deleted["rallies"]}
        deleted["shots"] |= gone
        m["shots"] = [s for s in m["shots"] if s["id"] not in gone]
        m["events"] = [e for e in m["events"] if e.get("rally_id") not in deleted["rallies"]]
        for seg in m["segments"]:          # its play window becomes dead time
            if seg.get("rally_id") in deleted["rallies"]:
                seg["kind"] = "dead"
                seg.pop("rally_id", None)
    if deleted["shots"]:
        m["events"] = [e for e in m["events"] if e.get("shot_id") not in deleted["shots"]]

    # Keep chronological order (stable; records without a time keep their place at the end).
    inf = float("inf")
    m["rallies"].sort(key=lambda r: inf if r.get("start_t") is None else r["start_t"])
    m["events"].sort(key=lambda e: inf if e.get("t") is None else e["t"])
    m["segments"].sort(key=lambda s: inf if s.get("t0") is None else s["t0"])

    if overrides.get("match"):
        if isinstance(overrides["match"], dict):
            _merge_patch(m, {k: v for k, v in overrides["match"].items() if k not in _COLLECTIONS + ("tracks",)})
        else:
            warn("overrides: match must be an object; ignored")
    return m


# ---------------------------------------------------------------------------
# Normalise: derived fields that both loaders fill the same way (SCHEMA.md §5, §6, §9).
# web/js/model.js hydrate() applies the same rules.
# ---------------------------------------------------------------------------

def is_serve_fault(shot: dict) -> bool:
    return shot.get("type") == "serve" and (shot.get("outcome") == "fault" or shot.get("outcome") in ERROR_OUTCOMES)


def normalise(m: dict) -> dict:
    """In place: event.rally_id from its shot; serve attempts where missing; rally summaries.

    Summary priority per field: a manual override (prov[field].source == "manual") > the value
    derived from the shots > the stored pipeline value.
    """
    shots = {s.get("id"): s for s in m.get("shots", [])}
    for e in m.get("events", []):
        s = shots.get(e.get("shot_id"))
        if s is not None:
            e["rally_id"] = s.get("rally_id")
    hits = {}
    for e in m.get("events", []):
        if e.get("type") == "hit" and e.get("shot_id") in shots and e["shot_id"] not in hits:
            hits[e["shot_id"]] = e
    teams = {p.get("id"): p.get("team") for p in m.get("players", [])}
    by_rally = {}
    for s in m.get("shots", []):
        by_rally.setdefault(s.get("rally_id"), []).append(s)
    for r in m.get("rallies", []):
        ss = sorted(by_rally.get(r.get("id"), []), key=lambda s: s.get("index") or 0)
        attempt = 1
        for s in ss:
            if s.get("type") != "serve":
                continue
            if s.get("attempt") is None:
                s["attempt"] = attempt
            if is_serve_fault(s):
                attempt = min(2, s["attempt"] + 1)
            elif s.get("outcome") != "let":
                attempt = s["attempt"]
        serves = [s for s in ss if s.get("type") == "serve"]
        deciding = hits.get(serves[-1]["id"]) if serves else None
        last = hits.get(ss[-1]["id"]) if ss else None
        derived = {"serve_t": deciding and deciding.get("t"),
                   "server": deciding and deciding.get("player"),
                   "last_hitter": last and last.get("player")}
        prov = r.get("prov") or {}
        manual = lambda f: (prov.get(f) or {}).get("source") == "manual"
        for f, v in derived.items():
            if not manual(f) and v is not None:
                r[f] = v
        st = rally_team_of(r, r.get("server"), teams.get(r.get("server")))
        if not manual("serving_team") and st:
            r["serving_team"] = st
    return m


def rally_team_of(rally: dict, pid: Optional[str], fallback: Optional[str]) -> Optional[str]:
    """A player's team in one rally: the rally's line-up (`rally.teams`) if it has one, otherwise
    `fallback` (their players[].team). SCHEMA.md §5: partners may rotate between sets."""
    for team, ps in ((rally or {}).get("teams") or {}).items():
        if pid in (ps or []):
            return team
    return fallback
