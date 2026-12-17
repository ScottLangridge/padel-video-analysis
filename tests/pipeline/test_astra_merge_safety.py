"""Merge safety of the Astra jobs on synthetic answers (zero credits, astra.ask stubbed, temp dirs):
which cached answers the overview run skips and the overview and adjudication merges use.

  A-2  overview: a cached part whose status is not ok (incomplete_delivery, malformed) is neither
       skipped as done nor used for the next part, and the merge refuses it. Legacy parts (no
       status, cached before ask() had one) still count as ok.
  A-5  adjudication merges: an answer whose model said frames were missing (frames_complete
       false) is not merged.

Run: .venv/bin/python tests/pipeline/test_astra_merge_safety.py
"""
import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from _lib import ROOT  # noqa: F401  (also puts pipeline/ on sys.path)
import astra_adjudicate as D  # noqa: E402
import astra_annotate as A  # noqa: E402
import astra_job as J  # noqa: E402
import astra_merge as M  # noqa: E402


def part(k: int, status, offset: float, notes: str) -> dict:
    ans = {"players": [{"id": "P1", "team": "A", "start_end": "near", "start_position": "left", "descriptor": "d1"},
                       {"id": "P3", "team": "B", "start_end": "far", "start_position": "left", "descriptor": "d3"}],
           "periods": [{"kind": "play", "near_team": "A", "start_s": 10.0, "end_s": 90.0, "notes": notes}],
           "changeovers": [], "match_end_s": None, "notes": notes, "structure": "s",
           "warmup_end_s": 5.0, "match_start_s": 10.0}
    r = {"tag": f"overview_{k}", "key": f"k{k}", "offset_s": offset,
         "view": {"start": 0.0, "end": 100.0, "fps": 0.08, "res": 240, "modalities": ["frames"]},
         "answer": ans}
    if status is not None:
        r["status"] = status
    return r


def fake_match(t: Path) -> SimpleNamespace:
    (t / "prompts").mkdir()
    (t / "prompts/overview_first_v1.txt").write_text("first {session_part} {step_s}")
    (t / "prompts/overview_next_v1.txt").write_text("next {part} {parts} {offset_s} {step_s} {players_block} {near_line}")
    (t / "prompts/overview_schema.json").write_text("{}")
    logs = []
    return SimpleNamespace(id="zz-test-astra-safety", cfg={"video": {"source": {"duration": 5000.0}}},
                           data=t, answers=t, source=t / "src.mp4", log=logs.append, logs=logs)


def test_overview_usable():
    assert A.overview_usable(part(1, None, 0, "legacy"))
    assert A.overview_usable(part(1, "ok", 0, "ok"))
    assert not A.overview_usable(part(1, "incomplete_delivery", 0, "x"))
    assert not A.overview_usable(part(1, "malformed", 0, "x"))
    assert not A.overview_usable({**part(1, "ok", 0, "x"), "answer": None})


def test_run_overview():
    asked = []
    orig = A.astra.ask

    def ask(match, prompt, schema, **kw):
        asked.append(kw["tag"])
        return {**part(len(asked), "ok", kw["start"], "fresh"), "cached": False}
    A.astra.ask = ask
    try:
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            t = Path(tmp)
            m = fake_match(t)            # 5000 s: two parts
            # a legacy part 1 (no status) counts as done; part 2 is asked
            (t / "overview_1.json").write_text(json.dumps(part(1, None, 0, "legacy")))
            assert A.run_overview(m) == 0 and asked == ["overview_2"], asked
            # an unusable part 1: not skipped, not used for part 2, not re-asked; exit 4
            asked.clear()
            (t / "overview_2.json").unlink(missing_ok=True)   # the stub ask writes no tag file
            (t / "overview_1.json").write_text(json.dumps(part(1, "incomplete_delivery", 0, "bad")))
            assert A.run_overview(m) == 4 and asked == [], asked
            assert m.logs[-1].startswith("overview part 1: incomplete_delivery (cached; not used)"), m.logs
            n = len(m.logs)
            assert A.run_overview(m, dry_run=True) == 0 and asked == [] and len(m.logs) == n
            # an unusable part 2 after a good part 1: exit 4, nothing asked
            (t / "overview_1.json").write_text(json.dumps(part(1, "ok", 0, "good")))
            (t / "overview_2.json").write_text(json.dumps(part(2, "malformed", 2500, "bad")))
            assert A.run_overview(m) == 4 and asked == []
    finally:
        A.astra.ask = orig


def test_merge_overview():
    orig_load, orig_lineups = M.C.load, M.lineup_rules.lineups
    M.C.load = lambda match: {}
    M.lineup_rules.lineups = lambda match: []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            m = fake_match(t)
            (t / "overview_1.json").write_text(json.dumps(part(1, None, 0, "legacy")))
            (t / "overview_2.json").write_text(json.dumps(part(2, "ok", 2500, "fresh")))
            doc = M.merge_overview(m, write=False)
            assert doc["notes"] == ["[overview_1] legacy", "[overview_2] fresh"], doc["notes"]
            for bad in ("incomplete_delivery", "malformed"):
                (t / "overview_2.json").write_text(json.dumps(part(2, bad, 2500, "bad")))
                try:
                    M.merge_overview(m, write=False)
                    raise AssertionError(f"merged a {bad} overview part")
                except J.AstraJobError as e:
                    assert f"overview_2 ({bad})" in str(e), e
    finally:
        M.C.load, M.lineup_rules.lineups = orig_load, orig_lineups


def test_adjudication_merged():
    ok = {"status": "ok", "answer": {"frames_complete": True, "segments": []}}
    assert D.merged(ok)
    assert D.merged({"status": "ok", "answer": {"segments": []}})        # field absent: not a "no"
    assert not D.merged({"status": "ok", "answer": {"frames_complete": False, "segments": []}})
    assert not D.merged({"status": "incomplete_delivery", "answer": ok["answer"]})
    assert not D.merged({"status": "ok", "answer": None}) and not D.merged(None)
    # the round 2 merge leaves out an answer with frames missing
    m = SimpleNamespace(id="zz-test-astra-safety", index=SimpleNamespace(tag=lambda name: tags.get(name)))
    seg = {"label": "S1", "near_team": "A", "far_team": "B", "t0": 100.0, "t1": 110.0, "clip_t0": 0.0,
           "cut": False, "fusion_rally": "r001"}
    batch = {"id": "k01", "endings": [seg]}
    ans = {"notes": "n", "frames_complete": False, "segments": [
        {"label": "S1", "is_real_point": "yes", "winner_end": "near", "last_hitter": "P1", "how": "winner",
         "error_type": "none", "t_end": 5.0, "evidence": "e", "confidence": 0.9}]}
    tags = {"adjudication_k01_r2v1": {"status": "ok", "key": "kk", "usage": {"input_tokens": 1, "output_tokens": 1},
                                      "meta": {"segments": ["S1"]}, "answer": ans}}
    orig = D.round2_targets, D.jsonio.write_json, D.artefacts.artefact
    D.round2_targets = lambda m: [{"rally": "r001", "why": "w", "winner_before": "B", "confidence_before": 0.5}]
    D.jsonio.write_json = lambda p, doc: None
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "adjudication.json").write_text("{}")
        D.artefacts.artefact = lambda match, name: Path(tmp) / f"{name}.json"
        try:
            assert D.merge_round2(m, [batch])["rallies"] == {}
            ans["frames_complete"] = True
            r2 = D.merge_round2(m, [batch])
            assert list(r2["rallies"]) == ["r001"] and r2["rallies"]["r001"]["winner_team"] == "A", r2
        finally:
            D.round2_targets, D.jsonio.write_json, D.artefacts.artefact = orig


def main() -> int:
    test_overview_usable()
    test_run_overview()
    test_merge_overview()
    test_adjudication_merged()
    print("ok: test_astra_merge_safety")
    return 0


if __name__ == "__main__":
    sys.exit(main())
