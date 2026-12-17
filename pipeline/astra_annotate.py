"""Full-match semantic annotation with GPT-6.3 Astra, in resumable stages.

  overview  -> work/<m>/astra/overview_<k>.json: the whole video in parts of <= OVERVIEW_MAX_PART s,
               one call each (fps 0.08, res 240, frames only); part k > 1 gets part 1's player
               descriptors. astra_merge.py overview -> data/<m>/astra/overview.json
  plan      -> data/<m>/astra/chunks.json     (<=180 s chunks of match play, cut in quiet moments)
  run       -> one cached Astra call per chunk (pipeline/astra.py); safe to re-run: answered
               chunks cost nothing, a credit/rate-limit error (exit 3) stops the loop cleanly, and
               so do 2 consecutive other failures or a refused call (exit 4).

Usage:
  .venv/bin/python pipeline/astra_annotate.py overview [--match M] [--dry-run]
  .venv/bin/python pipeline/astra_annotate.py todo [--match M]      # JSON: chunks `run` would pay for
  .venv/bin/python pipeline/astra_annotate.py plan     [--match M]
  .venv/bin/python pipeline/astra_annotate.py run --only c01,c05      # pilot
  .venv/bin/python pipeline/astra_annotate.py run                     # chunks with no usable answer
  .venv/bin/python pipeline/astra_annotate.py run --upgrade           # ALSO re-ask chunks answered
                                                                      # only by an older prompt version
  .venv/bin/python pipeline/astra_annotate.py status

The chunk prompt is data/<m>/astra/prompts/<template> rendered with the players of each end at that
chunk; the schema is prompts/<schema>. Both, and how players are rendered, are part of the version:
a prompt change is a new version in PROMPTS, never an edit.

Paying rules (meta/ASTRA.md): an answer is found by its time window (start, duration), not by the
chunk id, so a re-plan that renumbers chunks reuses every answer whose window is unchanged. An
answer whose frames did not all arrive (checked from the event log, see astra.verify_delivery) is
re-asked at most once per window; after that it stays unusable and the merge reports the gap.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import astra  # noqa: E402
import astra_job as J  # noqa: E402
import config as C  # noqa: E402
import artefacts  # noqa: E402
import lineup_rules  # noqa: E402
import match_cli  # noqa: E402
import jsonio  # noqa: E402


MAX_CHUNK = 180.0      # s; exec payload cap is ~200 s at fps 1, res 240, + audio
MAX_LAST = 190.0       # s; a segment tail up to this long stays one chunk (no tiny last chunk)
MIN_CHUNK = 150.0      # cut searched in [start+MIN_CHUNK, start+MAX_CHUNK]
OVERLAP = 8.0          # s shared by consecutive chunks; astra_merge.py matches rallies and hits across it
VIEW = dict(fps=1.0, res=240, modalities=("frames", "audio"), effort="low")
MAX_REJECTS = 1        # re-asks per chunk window after an answer with missing frames

# Prompt versions: (template, schema, player rendering). All three are part of the version.
#   fixed_teams: players listed by the overview's STARTING teams at whichever end the chunk had
#                that team (v1, v2: what was sent for this match; wrong names after a partner
#                rotation, undone by astra_merge.answer_relabel).
#   lineup:      players listed from the line-up at the chunk (lineup_rules.lineups: players.json).
PROMPTS = {"v1": ("chunk_template.txt", "chunk_schema.json", "fixed_teams"),
           "v2": ("chunk_template_v2.txt", "chunk_schema_v2.json", "fixed_teams"),
           "v3": ("chunk_template_v2.txt", "chunk_schema_v2.json", "lineup")}
CURRENT = "v3"

# Overview (stage A): sparse frames over the whole video. 2700 s at fps 0.08, res 240 is 216
# frames, ~50 MB of exec output (cap 64 MiB): court7 used 2 calls of 2680 s, ~54k input each.
OVERVIEW_VIEW = dict(fps=0.08, res=240, modalities=("frames",), effort="low")
OVERVIEW_MAX_PART = 2700.0
OVERVIEW_PROMPTS = ("overview_first_v1.txt", "overview_next_v1.txt", "overview_schema.json")


class Match(J.AstraMatch):
    """The chunk and overview jobs' view of a match: answers (tag files, STATUS.md) in `answers`
    (work/<m>/astra), the activity table, and the clip source (match_config `astra.source`, the
    360p proxy; resolved up front, so a match without one fails here)."""

    def __init__(self, match: str):
        super().__init__(match)
        self.activity = C.activity_paths(match)[0]
        self.source = astra.default_source(match)
        self.index = J.AnswerIndex(self.answers)
        self.log = J.StatusLog(self.answers)

    def starting_teams(self) -> dict:
        """The overview's teams at the start of play, {"A": [...], "B": [...]}."""
        ov = artefacts.overview(self.id) or {}
        teams: dict = {}
        for p in ov.get("players", []):
            teams.setdefault(p["team"], []).append(p["id"])
        return {k: sorted(v) for k, v in teams.items()} or ov.get("teams") or {"A": ["P1", "P2"], "B": ["P3", "P4"]}

    def descriptor(self, pid: str) -> str:
        """Prompt descriptor of a player: match_config (what was sent) else the overview's own.
        Hashed into the prompt: deliberately not astra_endings' rule (which falls back to the id)."""
        if pid in self.players_cfg and self.players_cfg[pid].get("prompt"):
            return self.players_cfg[pid]["prompt"]
        ov = artefacts.overview(self.id) or {}
        d = next((p["descriptor"] for p in ov.get("players", []) if p["id"] == pid), "")
        return f"{pid} = {d.split('.')[0]}"

    def short(self, pid: str) -> str:
        return (self.players_cfg.get(pid) or {}).get("short") or self.descriptor(pid).split("=")[-1].split(",")[0].strip()


def overview_parts(duration: float) -> list[tuple[float, float]]:
    n = max(1, math.ceil(duration / OVERVIEW_MAX_PART))
    edges = [round(duration * i / n, 2) for i in range(n + 1)]
    return list(zip(edges, edges[1:]))


def overview_usable(r: dict) -> bool:
    """Can an overview part's answer be used (skipped by run, merged by astra_merge)? Status ok,
    or no status at all: answers cached before ask() had a status (court7's, accepted by hand)."""
    return r.get("status") in (None, "ok") and bool(r.get("answer"))


def run_overview(m: Match, dry_run: bool = False) -> int:
    """One cached call per part (tag overview_<k>); part k > 1 is told part 1's players and which
    team was near at the end of the previous part, so ids stay consistent."""
    dur = float(m.cfg["video"]["source"]["duration"])
    parts = overview_parts(dur)
    first_t, next_t, schema_f = ((m.data / "prompts" / f) for f in OVERVIEW_PROMPTS)
    schema = json.loads(schema_f.read_text())
    step = 1 / OVERVIEW_VIEW["fps"]
    prev = None
    for k, (a, b) in enumerate(parts, start=1):
        tag = f"overview_{k}"
        done = m.answers / f"{tag}.json"
        if done.exists():
            prev = json.loads(done.read_text())
            if overview_usable(prev):
                continue
            # A cached unusable answer: never re-asked here (ask() would return it again from its
            # cache) and never used for the next part or the merge.
            (print if dry_run else m.log)(f"overview part {k}: {prev.get('status')} (cached; not used). "
                                          "Check the answer by hand.")
            return 0 if dry_run else 4
        if k == 1:
            part = ("This clip is the whole recorded session (warmup, then a match)." if len(parts) == 1 else
                    "This clip is the FIRST part of a recorded session (warmup, then a match).")
            prompt = first_t.read_text().format(session_part=part, step_s=step)
        else:
            if prev is None or not prev.get("answer"):
                print(f"overview: part {k} needs part {k - 1}'s answer first"
                      + (" (dry run stops here)" if dry_run else ""))
                return 0 if dry_run else 4
            p1 = json.loads((m.answers / "overview_1.json").read_text())["answer"]
            block = "\n".join(f"- {p['id']} (team {p['team']}, started {p['start_end']}-{p['start_position']}): "
                              f"{p['descriptor']}" for p in sorted(p1["players"], key=lambda p: p["id"]))
            last = [q for q in prev["answer"]["periods"] if q["near_team"] in ("A", "B")]
            near = last[-1]["near_team"] if last else None
            near_line = (f"At the start of this clip team {near} is probably on the NEAR end and team "
                         f"{lineup_rules.opponent_or_unknown(near)} on the far end (from the previous part; check)." if near else
                         "Which team is on the near end at the start of this clip is not known: tell from the clothing.")
            prompt = next_t.read_text().format(part=k, parts=len(parts), offset_s=a, step_s=step,
                                               players_block=block, near_line=near_line)
        try:
            r = astra.ask(m.id, prompt, schema, start=a, dur=round(b - a, 2), clip_height=240,
                          purpose=f"overview part {k} ({a:.0f}-{b:.0f}s)", tag=tag, source=m.source,
                          dry_run=dry_run, **OVERVIEW_VIEW)
        except astra.AstraQuotaError as e:
            m.log(f"overview STOPPED at part {k}: credits/rate limit ({str(e)[-200:]!r})")
            return 3
        if dry_run:
            continue
        if r.get("status") != "ok":
            m.log(f"overview part {k}: {r.get('status')} (cached; not used). Check the answer by hand.")
            return 4
        m.log(f"overview part {k} {'cached' if r.get('cached') else 'ok'}: {r['answer']['notes'][:160]}")
        prev = r
    return 0


def quietness(act: pd.DataFrame) -> pd.Series:
    """Lower = more likely a dead-ball gap. Hall audio is shared with other courts, so motion
    dominates; far motion is weighted up because far players are small in the frame."""
    s = act["motion_near"] + 3 * act["motion_far"] + 0.005 * act["onset_peak"]
    return s.rolling(5, center=True, min_periods=1).mean()


def plan(m: Match) -> list[dict]:
    """Chunks over the overview's play segments. The near team of each chunk comes from the
    line-ups (players.json) where known, else from the overview; a chunk must not straddle a
    line-up change or a changeover (asserted)."""
    ov = artefacts.overview(m.id)
    act = pd.read_csv(m.activity).set_index("t")
    q = quietness(act)
    lus, cos = lineup_rules.lineups(m.id), lineup_rules.changeovers(m.id)
    chunks = []
    for seg in ov["play_segments"]:
        a, b = seg["start_s"], seg["end_s"]
        start = a
        while start < b - 5:
            if b - start <= MAX_LAST:
                end = b
            else:
                win = q.loc[start + MIN_CHUNK:start + MAX_CHUNK]
                end = float(win.idxmin()) if len(win) else start + MAX_CHUNK
            lu = lineup_rules.lineup_at(lus, (start + end) / 2)
            near = lu["near"] or seg["near_team"]
            if lu["near"] and lu["near"] != seg["near_team"]:
                print(f"plan: {start:.0f}-{end:.0f} s: players.json says team {lu['near']} is near, "
                      f"the overview says {seg['near_team']}; using players.json")
            if lineup_rules.straddles(lus, start, end, cos):
                raise J.PlanError(f"plan: chunk {start:.1f}-{end:.1f} s straddles a line-up change or "
                                  f"changeover; the overview play segments disagree with players.json")
            chunks.append({"id": f"c{len(chunks) + 1:02d}", "start_s": round(start, 2),
                           "dur_s": round(end - start, 2), "near_team": near, "far_team": lineup_rules.opponent_or_unknown(near)})
            if end >= b:
                break
            start = end - OVERLAP
    doc = {"match": m.id, "made": dt.datetime.now().isoformat(timespec="seconds"),
           "method": (f"play segments from overview.json; chunks <= {MAX_CHUNK:g} s, each cut at the "
                      f"quietest 5 s (motion_near + 3*motion_far + 0.005*onset_peak) in "
                      f"[start+{MIN_CHUNK:g}, start+{MAX_CHUNK:g}]; consecutive chunks overlap "
                      f"{OVERLAP:g} s; near team from players.json line-ups"),
           "view": {**VIEW, "modalities": list(VIEW["modalities"])},
           "prompt_version": CURRENT,
           "prompts": {v: dict(zip(("template", "schema", "players"), f)) for v, f in PROMPTS.items()},
           "total_s": round(sum(c["dur_s"] for c in chunks), 1), "chunks": chunks}
    jsonio.write_json(artefacts.artefact(m.id, "chunks"), doc)
    return chunks


def prompt_players(m: Match, c: dict, version: str) -> dict:
    """The players the prompt of `version` lists for each end of chunk c:
    {"near_team", "far_team", "near": [ids], "far": [ids]}."""
    mode = PROMPTS[version][2]
    if mode == "fixed_teams":
        teams = m.starting_teams()
        return {"near_team": c["near_team"], "far_team": c["far_team"],
                "near": teams.get(c["near_team"], []), "far": teams.get(c["far_team"], [])}
    lu = lineup_rules.lineup_at(lineup_rules.lineups(m.id), c["start_s"] + c["dur_s"] / 2)
    near = lu["near"] or c["near_team"]
    return {"near_team": near, "far_team": lineup_rules.opponent_or_unknown(near),
            "near": lu["teams"][near], "far": lu["teams"][lineup_rules.opponent_or_unknown(near)]}


def render_prompt(m: Match, c: dict, version: str, template: str) -> str:
    """Fill a chunk template. Every version's placeholders are passed; format() ignores extras."""
    pp = prompt_players(m, c, version)
    full = {k: "; ".join(m.descriptor(p) for p in pp[k]) for k in ("near", "far")}
    short = {k: " + ".join(f"{p} {m.short(p)}" for p in pp[k]) for k in ("near", "far")}
    return template.format(near=pp["near_team"], far=pp["far_team"],
                           near_desc=short["near"], far_desc=short["far"],
                           near_players=full["near"], far_players=full["far"], changeover_hint="")


def load_prompt(m: Match, version: str) -> tuple[str, dict]:
    tpl, sch, _ = PROMPTS[version]
    return (m.data / "prompts" / tpl).read_text(), json.loads((m.data / "prompts" / sch).read_text())


def tag_of(c: dict, version: str) -> str:
    return f"chunk_{c['id']}_{version}"


def _same(a: float, b: float) -> bool:
    return abs(float(a) - float(b)) < 1e-6


def answer_path(m: Match, c: dict, version: str) -> Path | None:
    """The tag file of this chunk's WINDOW for `version`: same start and duration (and, for answers
    that recorded it, the same near team and prompt), whatever the chunk id was when it was asked.
    The wrapper writes the tag file after a paid call and on a cache hit (when it holds another
    key), so an answer whose tag file a re-plan's call overwrote is found again on its next ask."""
    for p in m.index.glob(f"chunk_*_{version}.json"):
        r = m.index.read(p)
        if not _same(r.get("offset_s", -1), c["start_s"]):
            continue
        if not _same(r["view"]["end"] - r["view"]["start"], c["dur_s"]):
            continue
        meta = r.get("meta") or {}
        if meta and (meta.get("near_team") != c["near_team"] or meta.get("version") != version):
            continue
        return p
    return None


def answer_status(m: Match, c: dict, version: str) -> str:
    """'missing' | 'ok' | 'incomplete' (frames missing: model says so or the log shows it) |
    'malformed'. The chunk job's usable rule ('ok'); the other jobs' rules differ (A-3)."""
    p = answer_path(m, c, version)
    if not p:
        return "missing"
    r = m.index.read(p)
    if r.get("status") == "malformed" or r.get("answer") is None:
        return "malformed"
    if not m.index.delivery(r)["ok"] or not r["answer"].get("frames_complete", True):
        return "incomplete"
    return "ok"


def best_version(m: Match, c: dict) -> str | None:
    """Newest prompt version with a usable answer (status ok) for this chunk."""
    return next((v for v in reversed(PROMPTS) if answer_status(m, c, v) == "ok"), None)


def n_rejected(m: Match, c: dict, version: str) -> int:
    n = 0
    for p in m.index.glob(f"rejected/*/chunk_*_{version}.json"):
        r = m.index.read(p)
        if _same(r.get("offset_s", -1), c["start_s"]) and _same(r["view"]["end"] - r["view"]["start"], c["dur_s"]):
            n += 1
    return n


def reject(m: Match, c: dict, version: str, why: str) -> bool:
    """Move an unusable answer (frames missing, malformed) out of the cache so the chunk can be
    re-asked, at most MAX_REJECTS times per window. Kept under work/<m>/astra/rejected/ for the
    record; its tokens stay in the ledger. Returns True if moved."""
    p = answer_path(m, c, version)
    if not p:
        return False
    if n_rejected(m, c, version) >= MAX_REJECTS:
        m.log(f"{c['id']} {version}: answer unusable ({why}) and already re-asked "
              f"{MAX_REJECTS}x: kept, NOT re-asked (merge reports the gap)")
        return False
    key = m.index.read(p)["key"]
    dst = m.answers / "rejected" / f"{p.stem}_{key}"
    dst.mkdir(parents=True, exist_ok=True)
    if (m.answers / "cache" / key).exists():
        (m.answers / "cache" / key).rename(dst / "cache")
    p.rename(dst / p.name)
    m.index.refresh()
    m.log(f"{c['id']} {version}: rejected cached answer {key} ({why}); will re-ask once")
    return True


def run_chunk(m: Match, c: dict, version: str) -> dict:
    template, schema = load_prompt(m, version)
    prompt = render_prompt(m, c, version, template)
    meta = {"chunk": c, "near_team": c["near_team"], "version": version,
            "prompt_players": prompt_players(m, c, version),
            "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()[:16]}
    return astra.ask(m.id, prompt, schema, start=c["start_s"], dur=c["dur_s"], clip_height=240,
                     purpose=f"chunk {c['id']} ({version})", tag=tag_of(c, version),
                     source=m.source, meta=meta, **VIEW)


class ChunkJob(J.AstraJob):
    """The chunk run loop (prompt `version` for every chunk). Deliberately preserved (A-3): a
    fresh answer counts as usable on its status alone; frames_complete and the re-checked
    delivery (answer_status) only decide on the next run, which rejects and re-asks it once."""

    def __init__(self, m: Match, version: str):
        super().__init__(m.log, m.index)
        self.m, self.version = m, version

    def call(self, c: dict, dry_run: bool) -> dict:
        return run_chunk(self.m, c, self.version)

    def accept(self, c: dict, r: dict) -> bool:
        return r.get("status", "ok") == "ok"

    def report_ok(self, c: dict, r: dict) -> str:
        ans, u = r["answer"], r["usage"]
        return (f"{c['id']} {self.version} {'cached' if r['cached'] else 'ok'}: "
                f"{len(ans['rallies'])} rallies, in {u['input_tokens']:,} / "
                f"out {u['output_tokens']:,} | {ans['notes'][:160]}")

    def report_unusable(self, c: dict, r: dict, fails: int) -> str:
        d = r.get("delivery") or {}
        return (f"{c['id']} {self.version} {r.get('status', 'ok').upper()} ({fails} in a row): "
                f"{d.get('frames')}/{d.get('expected_frames')} frames; cached, re-asked at "
                f"most once on a later run")

    def report_quota(self, c: dict, e: Exception) -> str:
        return (f"STOPPED at {c['id']}: credits/rate limit ({str(e)[-200:]!r}). "
                f"Resume with `pipeline/astra_annotate.py run` after the refresh.")

    def report_stop_failed(self, fails: int) -> str:
        return (f"STOPPED: {fails} failures in a row (auth, codex upgrade, schema?). "
                f"Fix the cause before running again.")


@J.cli_errors
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("cmd", choices=["overview", "plan", "run", "status", "todo"])
    match_cli.add_match_arg(ap)
    ap.add_argument("--only", help="comma-separated chunk ids")
    ap.add_argument("--version", default=CURRENT, choices=list(PROMPTS))
    ap.add_argument("--dry-run", action="store_true", help="overview: print the calls, spend nothing")
    ap.add_argument("--upgrade", action="store_true",
                    help="also re-ask chunks whose only usable answer is an older prompt version")
    a = ap.parse_args()
    m = Match(match_cli.match_arg(a))
    if a.cmd == "overview":
        m.answers.mkdir(parents=True, exist_ok=True)
        return run_overview(m, a.dry_run)
    if a.cmd == "plan":
        cs = plan(m)
        print(f"{len(cs)} chunks, {sum(c['dur_s'] for c in cs):.0f} s")
        for c in cs:
            print(c, best_version(m, c) or "todo")
        return 0
    doc = json.loads(artefacts.artefact(m.id, "chunks").read_text())
    chunks = [c for c in doc["chunks"] if not a.only or c["id"] in a.only.split(",")]
    if a.cmd == "status":
        for c in chunks:
            print(c["id"], c["start_s"], best_version(m, c) or "todo",
                  {v: answer_status(m, c, v) for v in PROMPTS})
        return 0
    # `todo` counts what is not usable now; `run` first rejects unusable answers (once per window)
    # and then asks the missing ones, so `todo` can count a call `run` will not make (A-9,
    # deliberately preserved).
    if a.cmd == "todo":     # the paid calls `run` would make now (pipeline/run.py confirms them)
        ids = [c["id"] for c in chunks if answer_status(m, c, a.version) != "ok"
               and (a.upgrade or best_version(m, c) is None)]
        print(json.dumps({"calls": len(ids), "ids": ids}))
        return 0
    for c in chunks:
        st = answer_status(m, c, a.version)
        if st in ("incomplete", "malformed"):
            reject(m, c, a.version, st)
    todo = [c for c in chunks if answer_status(m, c, a.version) == "missing"
            and (a.upgrade or best_version(m, c) is None)]
    skipped = [c["id"] for c in chunks if answer_status(m, c, a.version) == "missing" and c not in todo]
    if skipped:
        print(f"not re-asking {len(skipped)} chunks answered by an older version (use --upgrade): {skipped}")
    todo.sort(key=lambda c: best_version(m, c) is not None)
    return ChunkJob(m, a.version).run(todo)


if __name__ == "__main__":
    sys.exit(main())
