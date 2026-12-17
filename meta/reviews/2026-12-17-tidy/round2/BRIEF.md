# Round 2 brief (common to every fix agent)

Context: the 2026-12-17 tidy-up (meta/reviews/2026-12-17-tidy/, STATUS.md, PLAN.md "Deferred") refactored
the codebase with zero output change. Round 2 now fixes the follow-ups it deliberately left
(meta/TASKS.md "Tidy-up follow-ups"). The user approved these fixes, including the output changes some of
them cause. Read AGENTS.md first and obey it (Astra rules especially).

## Rules
- Work ONLY in your git worktree, on its branch. Main checkout: /home/scott/personal/padel-video-coach
  (branch tidy/sturdy-base). Do not modify the main checkout.
- Setup: in your worktree, symlink `.venv`, `assets` and `work` to the main checkout's (if missing).
- NEVER call Astra. Never pass --yes-astra. Never run a pipeline stage that writes into work/ or data/
  (they are shared through the symlink). Put every output you produce in a scratch folder
  (/tmp/claude-1000/s/369534157311/scratchpad/round2/<your-id>/).
- Never re-record any baseline (golden, UI, Astra snapshot). Baselines are re-recorded once by the
  orchestrator at the end.
- Scope: do exactly your listed items. No new features, no drive-by refactors outside your area. If an item
  turns out bigger or riskier than described, or needs a user decision, do not improvise: skip it and say why.
- Each fix: smallest clean change, plus a test where it makes sense (tests must not pin real-match values;
  pin exact values only on synthetic fixtures). Update docs the change touches (docs/*, AGENTS.md if a rule
  changes). Tick the item in meta/TASKS.md "Tidy-up follow-ups" (change `- [ ]` to `- [x]` and append
  " Done round 2 (<short note>)."). Only touch the TASKS lines for your own items.
- Commit with explicit paths, small commits, one per item where practical. End every commit message with:
    Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
    Claude-Session: https://claude.ai/code/session_01Q1h7g2QAnj7imYmFoyR43H

## Gates (run from your worktree, at the end, after `git status` shows NOTHING untracked or modified)
M=/home/scott/personal/padel-video-coach; S=/tmp/claude-1000/s/369534157311/scratchpad/round2/<your-id>
1. scripts/test.sh                                            -> must pass fully
2. .venv/bin/python tests/pipeline/test_astra_cache.py --check $M/work/golden/astra_snapshot.json
                                                              -> must be identical (zero calls)
3. GOLDEN_REF=$M/work/golden GOLDEN_OUT=$S/golden scripts/golden.sh check
4. UI_REF=$M/work/golden/ui/baseline UI_OUT=$S/ui node scripts/ui-snapshots.mjs check
Gates 3 and 4 must be identical, EXCEPT for differences your items intend. For every differing file, explain
which item causes it and why that is the intended effect. An unexplained difference is a bug: fix it.

## Deliverable
meta/reviews/2026-12-17-tidy/round2/<your-id>-status.md (committed): per item done / skipped (why), commits,
gate results, the list of intended golden/UI differences with their cause, and which pipeline stages must be
rerun on the real match for the change to take effect (the orchestrator reruns them; you must not).
Your final message: the same, short.
