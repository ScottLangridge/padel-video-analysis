# Review: content-staleness
Head: ef66468a2d9402680a61ff88cd5edd464d3c4030
Range: a5c9b867bf6d765151a46f52ec9f090706570690..ef66468a2d9402680a61ff88cd5edd464d3c4030 (round 1 at 0a762b3; round 2 reviewed d59a36a..ef66468)
Reviewer: Claude subagent (fresh-eyes reviewer, not the author)
Verdict: approve

## What was checked
- Split is behaviour-preserving. Every top-level function and constant of the old run.py exists byte-identical in
  `pipeline/orchestrator/` (AST comparison), except `status`, `execute`, `status_doc` and `main`, which differ only by
  the fingerprint/`accept` additions. Both trees were extracted with identical file times and the same work/, data/
  and assets links. `status` and `all --dry-run` output for court7 are identical between a5c9b86 and the head once the
  new `(mtime rule: no fingerprint)` suffix is removed. Exit codes are unchanged: `--yes-astra --no-astra` 2, unknown
  stage 2, unknown match 1. `status --json` only adds keys (`rule`, `changed`), and `why` gains a suffix.
  `--help` gains only the `accept` lines.
- `status` and `--dry-run` are read-only: a size/mtime listing of work/court7 and data/court7 is unchanged before
  and after, and no stage_state.json was created. After scripts/test.sh, work/ has no stray stage_state.json or
  zz-test folders.
- Astra stages: `wanted()` is unchanged, so a stale Astra stage is still only reported. The `astra_cost` functions
  are byte-identical. The cost gate in `execute` is unchanged.
- Structure: run.py dropped from 840 to about 100 lines and its allowlist entry is removed, so the allowlist shrank.
  The modules are small, each has one job, and imports only flow one way. stage_state.json has one writer
  (`fingerprints.save`) and is written atomically via jsonio (tmp file + os.replace).
- Fingerprint keys are not resolved, so a worktree with linked work/ uses the same keys as main. A worktree run then
  records its own code hashes in the shared file, so main sees those stages as stale. That only errs towards
  stale, which is acceptable.
- size+mtime_ns shortcut: it misses a change only when size and mtime_ns both stay the same (`touch -r`, `cp -p` or
  `rsync -a` of a different same-size version with the same mtime, or two writes in one kernel tick). The old rule
  trusted mtimes the same way, so this is acceptable.
- A failing stage records nothing (`execute` returns before `record`). Hand-edited outputs make the stage fall back
  to the mtime rule and do not rerun it, so the edit is not overwritten. Downstream stages go stale because their
  input content changed. Adding or removing an input in the table (or a new code module) shows as `changed`, so the
  stage goes stale. That is correct, and `accept` covers the refactor case.
- web/js/views/pipeline.js: only the header comment changed. ui-snapshots `check` replays the saved /api/status
  answer, so the changed `why` text cannot alter the UI check. Nothing on this branch plausibly breaks the court7
  page load. The worktree timeout fits the known work/ symlink setup (docs/WEB.md), not this change.
- scripts/test.sh in the worktree (.venv, work, assets and data/court7 linked from main, node 24 on PATH): all 59
  suites pass, ruff included. tests/pipeline/test_staleness.py covers the intended rules well.
- `git merge-tree --write-tree main content-staleness`: conflict in meta/LOGBOOK.md (F1).

## Findings
- meta/LOGBOOK.md:579 (end of file): the branch no longer merges into main (a480a28). Both sides appended a
  2026-12-19 section, so the merge conflicts. AGENTS.md says to resolve it on the branch: merge main into it, keep
  both entries, then ask for a re-review. -> fixed in cf93c7e
- pipeline/orchestrator/staleness.py:80 (`accept`), docs/PIPELINE.md:91-97, meta/TASKS.md:96: `accept` defaults to
  every stage. The docs and the TASKS follow-up ("golden check, then `run.py accept` on court7") treat a passing
  golden check as proof that the outputs in work/<m> are current. golden.py does not prove that: it recomputes from
  its own input snapshot and covers only astra_merge, astra_endings merge, ball export, shots run, rallies_local and
  fuse. It does not cover proxy, calibrate, activity, players, ball track, shots pose or the Astra stages. On court7
  today, activity, ball, shots and others are stale by mtime because pipeline/schema.py, media.py and validation.py
  are newer. A blanket `accept` would mark them fresh without proving it, which is the silent wrong "not stale" an
  unattended worker must never see. Fix: require `--stage` (no default of all stages), and list in docs/PIPELINE.md
  "Fingerprints" which stages a golden pass actually vouches for. Correct the TASKS follow-up the same way. -> fixed in ef66468
- pipeline/orchestrator/execute.py:101, staleness.py:69-76: inputs are fingerprinted after the run. A concurrent
  change to an input during the run (another `run.py`, a hand edit, the planned worker) is recorded as already
  consumed, so the stage stays fresh with stale output. The old mtime rule had most of the same hole, so this is
  not a regression, but fingerprints could close it. There is also no per-match lock, and `fingerprints.save` is
  load-modify-write, so two runs lose each other's stage records (that falls back to the mtime rule). Fix before the
  background worker: fingerprint inputs before the run, and re-take only the inputs the stage writes itself (the
  shots pose cache) afterwards; add a per-match flock around `all`/`accept`. -> fixed in ef66468
- pipeline/orchestrator/staleness.py:57, fingerprints.py:63: a same-bytes rewrite of an input leaves the stage fresh,
  but the record keeps the old mtime. Every later status call therefore re-hashes that file, and each /api/status
  call is a new process, so the lru_cache does not help. For a touched or copied 2.7 GB source video, or the 0.8 GB
  720p proxy under ball while `--no-astra` never reruns it, that is seconds per page load forever. Fix: when `all`
  finds a stage fresh by fingerprint, refresh that record's size and mtime (status stays read-only). -> fixed in ef66468
- pipeline/orchestrator/staleness.py:48-62, fingerprints.py:74-78: a record that is missing `inputs`, `outputs`,
  `at` or `how` (an older format or a hand edit) raises KeyError from `explain`. `status_doc` does not guard it, so
  /api/status fails. A corrupt file is swallowed silently (`load` returns {}). Fix: treat a malformed record as no
  record, and say so in `why` ("mtime rule: unreadable fingerprint"). -> fixed in ef66468
- pipeline/orchestrator/staleness.py:54: when outputs changed since the record, the mtime rule decides alone, even
  though the record can show that inputs also changed since. Example: an input changes, then an output is
  hand-edited, and the stage is judged fresh. That matches old behaviour, but under the worker's priority (wrong
  "fresh" is worse than wrong "stale") it should be stale when the recorded inputs differ. Cost: at most one extra
  rerun after a hand-run stage. -> fixed in ef66468
- tests/pipeline/test_staleness.py: there is no case for a failing stage (rc != 0 keeps the old record and
  re-checks) and none for a key under a symlinked directory. Both are cheap to add with the existing setup.
  -> fixed in ef66468

## Round 2 (d59a36a..ef66468)
- Merge: `git merge-tree --write-tree main content-staleness` is clean against a480a28. cf93c7e keeps both
  2026-12-19 LOGBOOK sections.
- accept: `run.py accept --match synthetic` without `--stage` exits 2 with argparse's "required: --stage" and
  writes nothing. The golden coverage in docs/PIPELINE.md "Fingerprints" and AGENTS.md matches the command list in
  scripts/golden.py:299-311 exactly: astra_merge (`all`), astra_endings merge, ball export, shots run,
  rallies_local and fuse, plus the no-Astra rallies_local and fuse. The docs are conservative: they also require
  that the stage was current before the change, and they leave astra_overview out although its post step runs too.
  The TASKS follow-up is corrected.
- Lock: the lock is fcntl.flock with LOCK_NB on work/<m>/stage_state.lock, held for the whole of `all`, `--stage`
  and `accept`; a dry run takes none. Tested in a temp dir: a second taker exits at once (SystemExit, rc 1). After
  `kill -9` of the holder, the kernel releases the lock and the next run gets it, so a stale lock cannot survive a
  crash. Holding it for hours is fine. Python opens the fd close-on-exec, so stage subprocesses do not hold the
  lock. `status` takes no lock and creates no file. A court7 `status` / `--dry-run` listing was unchanged and no
  stage_state.lock appeared.
- Pre-run fingerprint: `snapshot` runs before the stage, without `self_inputs`. `record` merges in those self
  inputs (shots' pose cache, the only one) taken after the run. That is correct.
- `refresh`: runs only in a non-dry `all` for stages fresh by fingerprint, under the lock. It keeps `at`, `how` and
  the hashes, and only updates size and mtime.
- Bad records: `read` or `valid` turn an unreadable file or a malformed record into "no record", and the reason is
  in `why`. Nothing raises from `explain`.
- Inputs and outputs both changed: now stale by fingerprint, with "outputs also changed" in `why`.
- Tests: the 8 new tests each exercise the real path. The failing stage returns rc 3 and leaves the record
  byte-equal. A write inside the stage script stays stale. The self-input cache ends up in the record. Two flocks in
  one process really conflict (flock locks per open file description). There are also tests for refresh preserving
  `at`, corrupt and malformed files, the inputs+outputs case, and a symlinked key. scripts/test.sh: all 59 suites
  pass. work/court7 was untouched, and no stage_state* or zz-test files were left in work/.
- Nothing new that blocks the merge.

## Notes for the background worker (design inputs, not findings on this branch)
- A busy lock exits with rc 1, the same as a failed stage. The worker should tell them apart, for example by its
  own lock check, or by run.py exiting with a distinct code for "busy".
- If run.py is SIGKILLed while a stage subprocess keeps running, the lock is released and that child may still be
  writing. The worker should kill the whole process group.
- `fingerprints.save` on an unreadable stage_state.json replaces it, which drops the other stages' records. They
  fall back to the mtime rule, which is safe, but it happens silently.
