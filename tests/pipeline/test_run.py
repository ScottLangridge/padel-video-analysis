"""Tests for the orchestrator (pipeline/run.py) and fuse's no-Astra mode.

  * file names from the court system -> match id, title, recording times
  * which stages `all`, `all --no-astra` and the legacy runner pick (Astra never re-paid when
    merely stale; never run under --no-astra)
  * the Astra estimate of a new match from its length, and that it counts cached answers as free
  * fuse without Astra on court7 (when its work/ files exist): rallies from rallies_local.json,
    no shots or winners, a valid match written to a temp dir

Run: python3 tests/pipeline/test_run.py   (standard library only)
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from _lib import REAL_MATCH, ROOT, TEMP_PREFIX, Checks, skip_part  # also puts pipeline/ on sys.path
import config as C  # noqa: E402
import artefacts  # noqa: E402
from orchestrator import astra_cost, execute, new_match, stage_table, staleness  # noqa: E402

check = Checks()


def test_names():
    n = new_match.name_from_file(Path("Court7___16-12-2026___20-00-46___21-30-17__000__2L_1L_192.168.194.7__04a0b816.mp4"))
    check(n["id"] == "court7_2026-12-16_2000", n)    # court + date + start time: two sessions a day differ
    check(n["title"] == "Court 7, Wed 16 Dec 2026, 20:00", n)
    check(n["recorded_at"] == "2026-12-16T20:00:46" and n["recorded_end"] == "2026-12-16T21:30:17", n)
    o = new_match.name_from_file(Path("/x/My Match (final).MP4"))
    check(new_match.MATCH_ID.match(o["id"]) and o["id"] == "my_match_final", o)
    check(new_match.match_id_for(Path("/x/v.mp4"), "given") == "given", "--match-id wins")
    if C.config_path(REAL_MATCH).exists():     # a video registered under the old id rule keeps its id
        check(new_match.match_id_for(C.video(REAL_MATCH).resolve()) == REAL_MATCH, "existing match keeps its id")
    else:
        skip_part(f"existing-id check: no data/{REAL_MATCH}")


def test_wanted():
    loc, astra, needs = ({"name": "x", "kind": k} for k in ("local", "astra", "needs_astra"))
    for mode in ("all", "all_no_astra", "legacy"):
        check(execute.wanted(loc, "stale", None, mode) and not execute.wanted(loc, "fresh", None, mode), f"local {mode}")
    check(execute.wanted(astra, "missing", None, "all") and execute.wanted(astra, "incomplete", None, "all"), "astra missing runs")
    check(not execute.wanted(astra, "stale", None, "all"), "a stale Astra stage is not re-paid implicitly")
    check(not execute.wanted(astra, "missing", None, "all_no_astra"), "--no-astra skips Astra")
    check(not execute.wanted(needs, "missing", None, "all_no_astra"), "--no-astra skips what needs Astra")
    check(not execute.wanted(astra, "missing", None, "legacy"), "legacy runner never runs Astra implicitly")
    check(execute.wanted(astra, "fresh", ["x"], "legacy"), "a named stage always runs")


def test_estimate():
    m = f"{TEMP_PREFIX}run-{os.getpid()}"
    d = ROOT / "data" / m
    try:
        d.mkdir(parents=True)
        (d / "match_config.json").write_text(json.dumps(
            {"match_id": m, "video": {"source": {"path": "nowhere.mp4", "duration": 5354.04}}}))
        C.load.cache_clear()
        est = {r["stage"]: r for r in (astra_cost.astra_estimate(m, s) for s in astra_cost.RECIPE)}
        check(est["astra_overview"]["calls"] == 2, est["astra_overview"])
        check(28 <= est["astra_annotate"]["calls"] <= 32, est["astra_annotate"])     # court7: 30 chunks
        check(18 <= est["astra_endings"]["calls"] <= 22, est["astra_endings"])       # court7: 20 calls
        w = artefacts.work_dir(m) / "astra"
        w.mkdir(parents=True)
        (w / "overview_1.json").write_text(json.dumps({"answer": {"players": []}}))
        check(astra_cost.astra_estimate(m, "astra_overview")["calls"] == 1, "a cached overview part is free")
        (w / "overview_2.json").write_text(json.dumps({"status": "incomplete_delivery", "answer": {"players": []}}))
        check(astra_cost.astra_estimate(m, "astra_overview")["calls"] == 1, "an unusable overview part is not answered")
        st = {s["name"]: staleness.status(s, m)[0] for s in stage_table.stages(m)}
        check(st["proxy"] == "missing" and st["fuse"] == "missing", st)
    finally:
        shutil.rmtree(d, ignore_errors=True)
        shutil.rmtree(artefacts.work_dir(m), ignore_errors=True)
        C.load.cache_clear()


def test_fuse_no_astra():
    m = REAL_MATCH
    if not (artefacts.work_dir(m) / "players.json").exists() or not (artefacts.work_dir(m) / "rallies_local.json").exists():
        skip_part("fuse no-Astra test (no work/ files for court7)")
        return
    import fusion
    from fusion.common import read_json
    from fusion.sources import LocalRallies
    hidden = ("annotations.json", "overview.json", "endings.json", "adjudication.json", "chunks.json", "ball.json")
    read = lambda p: None if p.name in hidden else read_json(p)
    tmp = Path(tempfile.mkdtemp())
    try:
        res = fusion.fuse(m, read=read)
        check(isinstance(res.source, LocalRallies), "no annotations -> local mode")
        fusion.write(res, data_dir=tmp, work_dir=tmp, link_proxy=False)
        out = res.match
        rs = out["rallies"]
        n_local = len(json.loads((artefacts.work_dir(m) / "rallies_local.json").read_text())["rallies"])
        check(len(rs) == n_local and not out["shots"], (len(rs), n_local, len(out["shots"])))
        check(all(r["winner_team"] is None and r["score_before"] is None for r in rs), "no winners or scores")
        check(all("no_astra" in r["ext"]["flags"] and r["sides"] for r in rs), "flagged, sides known")
        check(out["format"]["golden_point"] is None, out["format"])
        check((tmp / "match.json").exists() and (tmp / "fuse_report.md").exists(), "written to the temp dir")
        # no Astra overview either: the fallback ends are players.json's line-ups, and the report says so
        check(all(r["prov"]["sides"]["source"] in ("cv", "fused") for r in rs), "no side credited to Astra")
        report = (tmp / "fuse_report.md").read_text()
        check("the overview" not in report and "players.json line-ups" in report, "report names the real source")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    for t in (test_names, test_wanted, test_estimate, test_fuse_no_astra):
        t()
    print("test_run:", "FAILED" if check.fails else "ok", f"({check.fails} failures)" if check.fails else "")
    sys.exit(1 if check.fails else 0)
