"""Full-match semantic annotation with GPT-6.3 Astra, in resumable stages.

  overview  -> data/<m>/astra/overview.json   (from the cached overview calls; see astra_merge.py)
  plan      -> data/<m>/astra/chunks.json     (<=180 s chunks of match play, cut in quiet moments)
  run       -> one cached Astra call per chunk (pipeline/astra.py); safe to re-run: cached chunks
               cost nothing, and a credit/rate-limit error (exit 3) stops the loop cleanly.

Usage:
  .venv/bin/python pipeline/astra_annotate.py plan
  .venv/bin/python pipeline/astra_annotate.py run --only c01,c05      # pilot
  .venv/bin/python pipeline/astra_annotate.py run                     # everything not cached yet
  .venv/bin/python pipeline/astra_annotate.py status

The chunk prompt is data/<m>/astra/prompts/chunk_template.txt rendered with the ends (which team
is near) of each chunk; the schema is prompts/chunk_schema.json. Both are part of the cache key,
so a prompt change is a new version in PROMPTS (chunk_template_v2.txt), never an edit.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import astra  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
MATCH = "court7_2026-12-16"
DATA = ROOT / "data" / MATCH / "astra"
WORK = ROOT / "work" / MATCH / "astra"
ACTIVITY = ROOT / "work/activity.csv"

MAX_CHUNK = 180.0      # s; exec payload cap is ~200 s at fps 1, res 240, + audio
MAX_LAST = 190.0       # s; a segment tail up to this long stays one chunk (no tiny last chunk)
MIN_CHUNK = 150.0      # cut searched in [start+MIN_CHUNK, start+MAX_CHUNK]
OVERLAP = 8.0          # s shared by consecutive chunks; astra_merge.py stitches across it
VIEW = dict(fps=1.0, res=240, modalities=("frames", "audio"), effort="low")

# Prompt versions. Each (template, schema) pair is part of the cache key, so a prompt change is a
# new version, never an edit. v1 = pilot recipe; v2 = per-end player lists + always judge the winner.
PROMPTS = {"v1": ("chunk_template.txt", "chunk_schema.json"),
           "v2": ("chunk_template_v2.txt", "chunk_schema_v2.json")}
CURRENT = "v2"

# v1 placeholders
TEAM_DESC = {"A": "P1 orange + P2 charcoal", "B": "P3 pale/cap + P4 black"}
# v2 placeholders
PLAYER_DESC = {
    "P1": "P1 = bright orange-red shirt, dark navy shorts, dark hair",
    "P2": "P2 = charcoal / dark olive-grey shirt, black shorts, brown hair, dark headband",
    "P3": "P3 = very pale grey / off-white shirt and light shorts, cream cap",
    "P4": "P4 = black / very dark long-sleeved top, dark shorts, short brown hair",
}
TEAM_PLAYERS = {"A": ("P1", "P2"), "B": ("P3", "P4")}


def quietness(act: pd.DataFrame) -> pd.Series:
    """Lower = more likely a dead-ball gap. Hall audio is shared with other courts, so motion
    dominates; far motion is weighted up because far players are small in the frame."""
    s = act["motion_near"] + 3 * act["motion_far"] + 0.005 * act["onset_peak"]
    return s.rolling(5, center=True, min_periods=1).mean()


def plan() -> list[dict]:
    ov = json.loads((DATA / "overview.json").read_text())
    act = pd.read_csv(ACTIVITY).set_index("t")
    q = quietness(act)
    chunks = []
    for seg in ov["play_segments"]:
        a, b, near = seg["start_s"], seg["end_s"], seg["near_team"]
        start = a
        while start < b - 5:
            if b - start <= MAX_LAST:
                end = b
            else:
                win = q.loc[start + MIN_CHUNK:start + MAX_CHUNK]
                end = float(win.idxmin()) if len(win) else start + MAX_CHUNK
            chunks.append({"id": f"c{len(chunks) + 1:02d}", "start_s": round(start, 2),
                           "dur_s": round(end - start, 2), "near_team": near,
                           "far_team": "B" if near == "A" else "A"})
            if end >= b:
                break
            start = end - OVERLAP
    doc = {"match": MATCH, "made": dt.datetime.now().isoformat(timespec="seconds"),
           "method": (f"play segments from overview.json; chunks <= {MAX_CHUNK:g} s, each cut at the "
                      f"quietest 5 s (motion_near + 3*motion_far + 0.005*onset_peak) in "
                      f"[start+{MIN_CHUNK:g}, start+{MAX_CHUNK:g}]; consecutive chunks overlap "
                      f"{OVERLAP:g} s"),
           "view": {**VIEW, "modalities": list(VIEW["modalities"])},
           "prompt_version": CURRENT, "prompts": {v: dict(zip(("template", "schema"), f))
                                                  for v, f in PROMPTS.items()},
           "total_s": round(sum(c["dur_s"] for c in chunks), 1), "chunks": chunks}
    (DATA / "chunks.json").write_text(json.dumps(doc, indent=1))
    return chunks


def render_prompt(c: dict, template: str) -> str:
    """Fill a chunk template. Every version's placeholders are passed; format() ignores extras."""
    players = {t: "; ".join(PLAYER_DESC[p] for p in ps) for t, ps in TEAM_PLAYERS.items()}
    return template.format(near=c["near_team"], far=c["far_team"],
                           near_desc=TEAM_DESC[c["near_team"]], far_desc=TEAM_DESC[c["far_team"]],
                           near_players=players[c["near_team"]], far_players=players[c["far_team"]],
                           changeover_hint="")


def load_prompt(version: str) -> tuple[str, dict]:
    tpl, sch = PROMPTS[version]
    return (DATA / "prompts" / tpl).read_text(), json.loads((DATA / "prompts" / sch).read_text())


def tag_of(c: dict, version: str) -> str:
    return f"chunk_{c['id']}_{version}"


def answer_path(c: dict, version: str) -> Path | None:
    """The wrapper writes the tag file only on success; check it belongs to this chunk's window."""
    p = WORK / f"{tag_of(c, version)}.json"
    if p.exists() and json.loads(p.read_text()).get("offset_s") == c["start_s"]:
        return p
    return None


def best_version(c: dict) -> str | None:
    """Newest prompt version with a successful answer whose frames all arrived."""
    return next((v for v in reversed(PROMPTS) if answer_complete(c, v)), None)


def answer_complete(c: dict, version: str) -> bool:
    p = answer_path(c, version)
    return bool(p) and json.loads(p.read_text())["answer"].get("frames_complete", True)


def reject(c: dict, version: str, why: str) -> None:
    """Move a plumbing-failed answer (frames missing) out of the cache so the chunk can be re-asked.
    Kept under work/<m>/astra/rejected/ for the record; its tokens stay in the ledger."""
    p = answer_path(c, version)
    if not p:
        return
    key = json.loads(p.read_text())["key"]
    dst = WORK / "rejected" / f"{tag_of(c, version)}_{key}"
    dst.mkdir(parents=True, exist_ok=True)
    (WORK / "cache" / key).rename(dst / "cache")
    p.rename(dst / p.name)
    status_line(f"{c['id']} {version}: rejected cached answer {key} ({why}); will re-ask")


def run_chunk(c: dict, version: str) -> dict:
    template, schema = load_prompt(version)
    return astra.ask(MATCH, render_prompt(c, template), schema, start=c["start_s"], dur=c["dur_s"],
                     clip_height=240, purpose=f"chunk {c['id']} ({version})",
                     tag=tag_of(c, version), **VIEW)


def status_line(msg: str) -> None:
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    with (WORK / "STATUS.md").open("a") as f:
        f.write(f"- {now} {msg}\n")
    print(msg, flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("cmd", choices=["plan", "run", "status"])
    ap.add_argument("--only", help="comma-separated chunk ids")
    ap.add_argument("--version", default=CURRENT, choices=list(PROMPTS))
    a = ap.parse_args()
    if a.cmd == "plan":
        cs = plan()
        print(f"{len(cs)} chunks, {sum(c['dur_s'] for c in cs):.0f} s")
        for c in cs:
            print(c)
        return 0
    doc = json.loads((DATA / "chunks.json").read_text())
    chunks = [c for c in doc["chunks"] if not a.only or c["id"] in a.only.split(",")]
    if a.cmd == "status":
        for c in chunks:
            print(c["id"], best_version(c) or "todo")
        return 0
    # Chunks with no answer at all first, then chunks that only have an older version's answer.
    for c in chunks:      # answers whose notes report missing frames are re-asked (once per run)
        if answer_path(c, a.version) and not answer_complete(c, a.version):
            reject(c, a.version, "frames_complete=false")
    todo = [c for c in chunks if not answer_path(c, a.version)]
    todo.sort(key=lambda c: best_version(c) is not None)
    for c in todo:
        try:
            r = run_chunk(c, a.version)
        except astra.AstraQuotaError as e:
            status_line(f"STOPPED at {c['id']}: credits/rate limit ({str(e)[-200:]!r}). "
                        f"Resume with `pipeline/astra_annotate.py run` after the refresh.")
            return 3
        except Exception as e:  # noqa: BLE001  (log and continue with the next chunk)
            status_line(f"{c['id']} FAILED: {str(e)[-300:]!r}")
            continue
        ans, u = r["answer"], r["usage"]
        flag = "" if ans.get("frames_complete", True) else " FRAMES INCOMPLETE"
        status_line(f"{c['id']} {a.version} {'cached' if r['cached'] else 'ok'}: "
                    f"{len(ans['rallies'])} rallies, in {u['input_tokens']:,} / "
                    f"out {u['output_tokens']:,}{flag} | {ans['notes'][:160]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
