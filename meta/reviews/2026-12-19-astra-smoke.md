# Review: astra-smoke
Head: 96d9d70e71bb23b1980763369a18434eae7a0996
Range: a5c9b867bf6d765151a46f52ec9f090706570690..96d9d70e71bb23b1980763369a18434eae7a0996
Reviewer: Claude subagent (fresh-eyes reviewer, not the author)
Verdict: approve

## Findings
None open.

## Checked
- §0 open-ended pass: docs/meta only (ASTRA_USAGE, ENVIRONMENT, LOGBOOK, TASKS); nothing to wince at.
- Ledger: the failed row has the same shape `astra.py` writes for a failed call (compare 2026-12-17 15:08:
  `in 0 (cached 0) / out 0 (reasoning 0)`, `FAILED rc=1: '...'`); the SUMMARY row follows the existing SUMMARY
  rows (`in X / out Y`). The ledger keeps no running total, so there is none to update; 0 tokens is right.
- Re-login instruction: in codex-cli 0.178.0 (in the image) `codex login --device-auth`, `codex plugin list` and
  `codex doctor` all exist (checked with `--help` in the container; no login, no paid call). The container
  runs as uid 1000 with the host `HOME` and mounts `~/.codex` read-write (compose.yaml), so the new
  `auth.json` lands on the host, owned by scott.
- Scratch-match smoke call: `--match`/`--source` exist in `pipeline/astra.py` main(); with `--source`,
  `build_clip`/`ask` cache under `work/<match>/astra/` and only call `default_source` (the match_config read)
  on a legacy clip name, which a new match id cannot have. So the claim "no match_config is read" holds.
  `work/proxy/match_360p10.mp4` exists in the mounted repo; `work/astra-smoke/` does not exist now (no
  attempts.json left over to count against MAX_ATTEMPTS on the re-run).
- §7: no cache-key input changed (prompt text, KEY_FLAGS, exec script, pipeline/ untouched by the diff).
- Docs consistent: TASKS "Infrastructure", ENVIRONMENT "Docker" and the LOGBOOK entry agree with each other
  and with the ledger rows.

## Notes (non-blocking, no action required)
- The CLI also needs `--prompt-file`, `--schema`, `--start/--dur/--fps/--res`; ENVIRONMENT/TASKS give the
  parameters and the `...` form, which is enough for an agent that reads `astra.py --help`.
- compose mounts the main checkout (`PADEL_REPO`), so the re-run's ledger row is appended to the main
  checkout's `meta/ASTRA_USAGE.md`; it must be committed on a branch (main is hook-protected), as this branch did.
