# G3 (Astra tooling): status

No Astra call and no codex model call was made. No baseline was re-recorded.

## Items
1. **A-1 + stale codex flag: done** (a77a9c0).
   - `pipeline/astra.py`: new `KEY_FLAGS`, a frozen copy of the historical `' '.join(CODEX_FLAGS)`
     (it still contains `-c mcp_servers.local-video.enabled=false`), commented as frozen ("changing
     it re-keys every cached answer"). The key hashes it instead of `CODEX_FLAGS`.
     `CODEX_FLAGS` (what codex is given) no longer contains the local-video flag.
   - The frozen string was checked to equal the old `' '.join(CODEX_FLAGS)` byte for byte.
   - `tests/pipeline/test_astra_ask.py` pins `KEY_FLAGS`, the sha of the hashed exec-script prompt
     (`_prompt("<CLIP>", "", view)`), the new command line, and checks that local-video is not passed.
   - Call-free config check: `codex features <the -c/--disable flags> list` loads the config
     without contacting the model. With the new flags: exit 0. With the local-video flag added:
     exit 1, "failed to load bootstrap configuration: invalid transport". So codex 0.178 accepts the
     new flag set and rejected the old one. The exec-only flags (`--sandbox`, `--json`,
     `--skip-git-repo-check`) are unchanged and were not checked this way.
   - Docs: AGENTS.md (the key rule now names `KEY_FLAGS`), meta/ASTRA.md "Flags".
2. **A-11: done** (a77a9c0). `_cached()` now runs `verify_delivery` on the cached `events.jsonl`
   when it rebuilds a result from `answer.json` alone (`view` and `aspect` passed in). Without an
   event log the answer counts as `incomplete_delivery`. Tested on synthetic answers (ok, partial,
   no log). court7 has no such cache dir.
3. **A-4: done** (ca0bd03). On a cache hit with a `tag`, `ask` writes the cache dir's `result.json`
   to `<tag>.json` when that file is missing or holds another key. It never writes in a dry run, and
   never when the tag file already holds this key. An answer whose tag file was overwritten by a
   re-plan's call is then found again at no cost. Every court7 tag file already equals its cache's
   `result.json` byte for byte, so nothing is rewritten. Tested in test_astra_ask (tag missing,
   other key, same key, dry run).
4. **A-2: done** (bcec6cb). `astra_annotate.overview_usable(r)` means status ok or absent (legacy,
   which covers court7's two parts) plus an answer.
   - `run_overview` skips only usable parts. A cached unusable part is not used for the next part
     and is not re-asked: the run logs it and exits 4.
   - `astra_merge.merge_overview` refuses unusable parts with an AstraJobError, and the CLI exits
     with the message.
5. **A-5: done** (bcec6cb). `astra_adjudicate.merged()` (round 1 and round 2 merges) also requires
   `frames_complete` not false. All 11 court7 answers have it true.

Tests for A-2 and A-5: new `tests/pipeline/test_astra_merge_safety.py` (synthetic).

The per-job "usable answer" rules for `run` and the reject/re-ask behaviour were not touched, as
the user parked them:
- `AdjudicationJob.answered` still skips an ok answer with frames_complete false. It is now only
  kept out of the merge.
- The chunk and endings loops are unchanged.

Not done (out of my area, for the orchestrator):
- run.py `astra_estimate` still counts any `overview_*.json` as answered (A-2's run.py part).
- The audit's optional `legacy_key` in the `ask(dry_run=True)` return value was not added (not
  needed: gate 2 already checks both keys).

## Gates (after `git status` clean)
1. `scripts/test.sh`: all 49 suites passed.
2. `test_astra_cache.py --check`: **every cache key, lookup, ask argument, prompt, write and
   command output is identical**. The only difference is 74 × `items[*]/dry_run_stdout_sha`: the
   dry-run printout of the codex command line, which no longer contains the local-video flag
   (intended, A-1). Proof: the same check with the old flag put back into `CODEX_FLAGS` reports
   "snapshot identical". When the orchestrator re-records the Astra snapshot, this difference
   goes into the baseline.
3. golden check: IDENTICAL (393/393).
4. UI snapshots: OK, 160/160 files match the baseline (the console 404s already known, recorded in the baseline).

## Stages to rerun on the real match
None: no output changes. Optional zero-credit confirmation: `astra_merge.py overview` and
`astra_adjudicate.py merge` (rounds 1 and 2). Gate 2 already ran these merges in its sandbox,
and the content they would write is identical.
