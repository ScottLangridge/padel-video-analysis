"""Content-based staleness (pipeline/orchestrator/staleness.py, fingerprints.py) on synthetic stages in a
temp dir: the record of a stage that completed decides "stale" by content, not modification time.

  * no record: the old mtime rule, and the reason says so
  * same-bytes rewrite of an input (a git checkout, a rerun with identical output): not stale
  * a data or code input whose content changed, or a new file under a glob input: stale, named
  * outputs changed since the record: back to the mtime rule
  * the size+mtime shortcut keeps a recorded hash without reading the file
  * `accept` records stages with outputs, never missing or incomplete ones
  * `all` records a stage that completed, and does not rerun it after a same-bytes rewrite; a failing
    stage keeps its old record; inputs are fingerprinted before the run (a change during it stays
    stale), except the stage's own `self_inputs`; a second run on the match is refused (lock)
  * `all` refreshes the file times of same-bytes files in a fresh stage's record
  * a corrupt file or a malformed record is "no fingerprint" (mtime rule), never an exception
  * outputs and inputs both changed since the record: stale
  * keys are repo-relative without resolving symlinks

Run: python3 tests/pipeline/test_staleness.py   (standard library only)
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

from _lib import ROOT  # noqa: F401  (also puts pipeline/ on sys.path)
from orchestrator import execute as EX  # noqa: E402
from orchestrator import fingerprints as FP  # noqa: E402
from orchestrator import staleness as S  # noqa: E402

M = "zz-test-staleness"     # never on disk: the record goes to the temp dir (FP.state_path patched)


class Staleness(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        self._state_path = FP.state_path
        FP.state_path = lambda m: self.d / "stage_state.json"
        self.t = 1_700_000_000      # file times are set explicitly, one second apart
        self.data = self.write("in/data.json", "{\"a\": 1}")
        self.code = self.write("stage_code.py", "x = 1\n")
        self.out = self.write("out/result.json", "{\"r\": 1}")
        self.st = {"name": "demo", "kind": "local", "match": M,
                   "inputs": [str(self.data), str(self.code), str(self.d / "in" / "extra_*.json")],
                   "outputs": [str(self.out)]}

    def tearDown(self):
        FP.state_path = self._state_path
        self._tmp.cleanup()

    def write(self, name: str, text: str) -> Path:
        """Write a file with the next file time (later than every file written before)."""
        p = self.d / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        self.t += 1
        os.utime(p, (self.t, self.t))
        return p

    def explain(self, st=None):
        return S.explain(st or self.st, M)

    def test_no_record_uses_the_mtime_rule(self):
        e = self.explain()
        self.assertEqual((e["state"], e["rule"]), ("fresh", S.RULE_MTIME))
        self.assertIn("no fingerprint", e["why"])
        self.write("in/data.json", "{\"a\": 1}")
        e = self.explain()
        self.assertEqual(e["state"], "stale")
        self.assertIn("is newer than", e["why"])
        self.assertIn("mtime rule: no fingerprint", e["why"])

    def test_same_bytes_rewrite_is_not_stale(self):
        S.record(self.st, M, "run")
        self.assertEqual((self.explain()["state"], self.explain()["rule"]), ("fresh", S.RULE_FINGERPRINT))
        self.write("in/data.json", "{\"a\": 1}")      # newer than the output, same bytes
        self.write("stage_code.py", "x = 1\n")
        self.assertEqual(S._mtime_rule([self.data], [self.out])[0], "stale", "the old rule would rerun it")
        e = self.explain()
        self.assertEqual((e["state"], e["rule"]), ("fresh", S.RULE_FINGERPRINT), e)
        self.assertIn("since it ran", e["why"])

    def test_content_change_is_stale(self):
        S.record(self.st, M, "run")
        self.write("in/data.json", "{\"a\": 2}")
        e = self.explain()
        self.assertEqual((e["state"], e["rule"]), ("stale", S.RULE_FINGERPRINT))
        self.assertEqual(e["changed"], [str(self.data)])
        self.assertIn("inputs changed: " + str(self.data), e["why"])

    def test_same_size_content_change_is_stale(self):
        S.record(self.st, M, "run")
        self.write("in/data.json", "{\"a\": 9}")      # same length, new mtime: hashed
        self.assertEqual(self.explain()["state"], "stale")

    def test_code_change_is_stale(self):
        S.record(self.st, M, "run")
        self.write("stage_code.py", "x = 2  # changed\n")
        e = self.explain()
        self.assertEqual(e["state"], "stale")
        self.assertEqual(e["changed"], [str(self.code)])

    def test_new_and_removed_inputs_are_stale(self):
        S.record(self.st, M, "run")
        extra = self.write("in/extra_1.json", "{}")
        self.assertEqual(self.explain()["changed"], [str(extra)])
        S.record(self.st, M, "run")
        extra.unlink()
        self.assertEqual(self.explain()["changed"], [str(extra)])

    def test_reason_names_a_few_and_counts_the_rest(self):
        S.record(self.st, M, "run")
        for i in range(S.SHOW_CHANGED + 2):
            self.write(f"in/extra_{i}.json", "{}")
        self.assertIn("(+2 more)", self.explain()["why"])

    def test_changed_outputs_fall_back_to_the_mtime_rule(self):
        S.record(self.st, M, "run")
        self.write("out/result.json", "{\"r\": 2}")    # rewritten outside run.py
        e = self.explain()
        self.assertEqual((e["state"], e["rule"]), ("fresh", S.RULE_MTIME))
        self.assertIn("outputs changed since the fingerprint", e["why"])

    def test_size_and_mtime_shortcut_skips_reading(self):
        fp = FP.fingerprint([self.data])
        size, mtime_ns, _ = fp[str(self.data)]
        known = {str(self.data): [size, mtime_ns, "recorded-hash"]}
        self.assertEqual(FP.fingerprint([self.data], known)[str(self.data)][2], "recorded-hash")
        known = {str(self.data): [size, mtime_ns - 1, "recorded-hash"]}
        self.assertNotEqual(FP.fingerprint([self.data], known)[str(self.data)][2], "recorded-hash")

    def test_accept(self):
        self.write("in/data.json", "{\"a\": 1}")
        self.assertEqual(self.explain()["state"], "stale")
        missing = dict(self.st, name="gone", outputs=[str(self.d / "out" / "nothing.json")])
        incomplete = dict(self.st, name="partial", check=lambda m: ("incomplete", "2 chunks without an answer"))
        S.accept(M, [self.st, missing, incomplete])
        e = self.explain()
        self.assertEqual((e["state"], e["rule"]), ("fresh", S.RULE_FINGERPRINT))
        self.assertIn("since accepted", e["why"])
        self.assertEqual(sorted(FP.load(M)), ["demo"])
        self.assertEqual(FP.load(M)["demo"]["how"], "accept")
        self.write("in/data.json", "{\"a\": 3}")       # accepting is not a blanket "fresh"
        self.assertEqual(self.explain()["state"], "stale")

    def test_all_records_a_completed_stage_and_skips_same_bytes(self):
        runs = self.d / "runs.txt"
        script = self.write("make.py", f"open({str(runs)!r}, 'a').write('run\\n')\n"
                                       f"open({str(self.out)!r}, 'w').write('{{\"r\": 1}}')\n")
        st = dict(self.st, cmds=[[sys.executable, str(script)]])
        stages, EX.stages = EX.stages, lambda m: [st]
        try:
            self.write("in/data.json", "{\"a\": 1}")
            self.assertEqual(EX.execute(M, None, EX.MODE_ALL, False, False), 0)      # stale by mtime: runs
            self.assertEqual(FP.load(M)["demo"]["how"], "run")
            self.write("in/data.json", "{\"a\": 1}")                                # same bytes, newer
            self.assertEqual(EX.execute(M, None, EX.MODE_ALL, False, False), 0)
            self.assertEqual(runs.read_text().count("run"), 1, "a same-bytes rewrite must not rerun the stage")
            at = FP.load(M)["demo"]["inputs"]
            self.write("in/data.json", "{\"a\": 2}")
            self.assertEqual(EX.execute(M, None, EX.MODE_ALL, True, False), 0)       # dry run: nothing recorded
            self.assertEqual(FP.load(M)["demo"]["inputs"], at)
            self.assertEqual(EX.execute(M, None, EX.MODE_ALL, False, False), 0)      # content changed: runs
            self.assertEqual(runs.read_text().count("run"), 2)
            self.assertEqual(self.explain(st)["state"], "fresh")
        finally:
            EX.stages = stages

    def run_all(self, st):
        stages, EX.stages = EX.stages, lambda m: [st]
        try:
            return EX.execute(M, None, EX.MODE_ALL, False, False)
        finally:
            EX.stages = stages

    def stage_running(self, code: str, **extra):
        script = self.write("step.py", code)
        return dict(self.st, cmds=[[sys.executable, str(script)]], **extra)

    def test_failing_stage_keeps_its_old_record(self):
        S.record(self.st, M, "accept")
        before = FP.load(M)["demo"]
        self.write("in/data.json", "{\"a\": 5}")
        st = self.stage_running(f"open({str(self.out)!r}, 'w').write('half')\nraise SystemExit(3)\n")
        self.assertEqual(self.run_all(st), 3)
        self.assertEqual(FP.load(M)["demo"], before)
        self.assertEqual(self.explain(st)["state"], "stale")       # inputs changed: still stale

    def test_input_changed_during_the_run_stays_stale(self):
        self.write("in/data.json", "{\"a\": 1}")
        st = self.stage_running(f"open({str(self.data)!r}, 'w').write('edited meanwhile')\n"
                                f"open({str(self.out)!r}, 'w').write('r')\n")
        self.assertEqual(self.run_all(st), 0)
        e = self.explain(st)
        self.assertEqual((e["state"], e["changed"]), ("stale", [str(self.data)]))

    def test_self_inputs_are_taken_after_the_run(self):
        cache = self.d / "in" / "extra_cache.json"
        st = self.stage_running(f"open({str(cache)!r}, 'w').write('pose')\nopen({str(self.out)!r}, 'w').write('r')\n",
                                self_inputs=[str(self.d / "in" / "extra_*.json")])
        self.write("in/data.json", "{\"a\": 1}")
        self.assertEqual(self.run_all(st), 0)
        self.assertEqual(self.explain(st)["state"], "fresh")
        self.assertIn(str(cache), FP.load(M)["demo"]["inputs"])

    def test_a_second_run_is_refused(self):
        with FP.match_lock(M):
            with self.assertRaises(SystemExit):
                self.run_all(self.st)
            with self.assertRaises(SystemExit):
                S.accept(M, [self.st])

    def test_all_refreshes_same_bytes_file_times(self):
        S.record(self.st, M, "run")
        at = FP.load(M)["demo"]["at"]
        self.write("in/data.json", "{\"a\": 1}")
        self.assertEqual(self.run_all(self.st), 0)                  # fresh: not run, record refreshed
        rec = FP.load(M)["demo"]
        self.assertEqual(rec["inputs"][str(self.data)][1], self.data.stat().st_mtime_ns)
        self.assertEqual(rec["at"], at)
        self.assertFalse(S.refresh(self.st, M), "nothing left to refresh")

    def test_bad_records_are_no_record(self):
        FP.state_path(M).write_text("{not json")
        e = self.explain()
        self.assertEqual(e["rule"], S.RULE_MTIME)
        self.assertIn("unreadable stage_state.json", e["why"])
        FP.state_path(M).write_text('{"stages": {"demo": {"how": "run", "inputs": {}}}}')
        e = self.explain()
        self.assertEqual(e["rule"], S.RULE_MTIME)
        self.assertIn("malformed fingerprint record", e["why"])
        S.record(self.st, M, "run")                                  # a good record replaces it
        self.assertEqual(self.explain()["rule"], S.RULE_FINGERPRINT)

    def test_inputs_and_outputs_changed_is_stale(self):
        S.record(self.st, M, "run")
        self.write("in/data.json", "{\"a\": 2}")
        self.write("out/result.json", "{\"r\": 2}")                # newer than the input: mtime says fresh
        e = self.explain()
        self.assertEqual((e["state"], e["rule"]), ("stale", S.RULE_FINGERPRINT))
        self.assertIn("outputs also changed", e["why"])

    def test_keys_do_not_resolve_symlinks(self):
        real = self.d / "elsewhere"
        real.mkdir()
        (real / "f.json").write_text("{}")
        (self.d / "work").symlink_to(real)
        root, FP.ROOT = FP.ROOT, self.d
        try:
            self.assertEqual(list(FP.fingerprint([self.d / "work" / "f.json"])), ["work/f.json"])
        finally:
            FP.ROOT = root

if __name__ == "__main__":
    unittest.main()
