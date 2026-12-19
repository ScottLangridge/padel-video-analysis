# Review: review-gate
Head: 239a6c6db480b158a7a408df5434550f2a92531c
Range: 73b348f0cf3b0907769e8551468a98ae4c2fe52e..239a6c6db480b158a7a408df5434550f2a92531c (round 1 reviewed ..9f43b15)
Reviewer: Claude subagent (fresh-eyes reviewer, not the author)
Verdict: approve

Checked: `python3 tests/hooks/test_git_hooks.py` passes (13 cases; `scripts/test.sh` discovers it). The
hooks were also tried against a scratch clone with a bare remote (core.hooksPath set there only).

## Findings
- scripts/git-hooks/pre-push:37-42 (and pre-commit:3-4,8): **unreviewed code reaches main through the merge
  commit itself.** The hook checks the merged branch tip against the review, but never checks that the merge
  commit's tree is the plain merge of its two parents. Reproduced: `git merge --no-ff --no-commit feat`, add
  `evil.txt`, `git commit -m "Merge feat" -m "Reviewed: ..."`: pre-commit allows it (MERGE_HEAD is set) and
  pre-push accepts it; `evil.txt` lands on main unreviewed. The same goes, by accident, for every hand-resolved
  conflict, which pre-commit's comment explicitly invites. This is the one hole in "no non-reviewed code goes
  into main". Fix: in check_merge, refuse unless `git rev-parse "$c^{tree}"` equals
  `git merge-tree --write-tree "${parents[1]}" "$tip"` (git >= 2.38; this host has 2.43) with a message "merge
  main into the branch, resolve there, get the new head reviewed"; reword the pre-commit comment and AGENTS.md
  to say conflicts are resolved on the branch, not in the merge; add the evil-merge case to
  tests/hooks/test_git_hooks.py. -> fixed in 239a6c6
- scripts/git-hooks/pre-push:8,49-50: the comment says history from before the hook is never rejected, but a
  first push of main to a remote that has no main (new remote, or the remote given as a URL so
  `--remotes=<url>` matches nothing) checks all of main's history and refuses the old direct commits
  (reproduced: "6813ea5 is not a merge"). Rare; fix the comment, or check only commits after a recorded
  cut-over commit/tag. -> fixed in 239a6c6 (comment now documents it; Scott pushes that one-off with --no-verify)
- scripts/git-hooks/pre-push:40: any change under `meta/reviews/` is allowed after the reviewed head, so the
  review's own `Verdict:` can be flipped to approve (or another branch's record edited) without a new review.
  Fix: exclude only the file named in the trailer (`grep -vxF "$review"`), and say so in TIDY_CHECKLIST
  "Review record". -> fixed in 239a6c6
- tests/hooks/test_git_hooks.py:80-141: refusal paths not covered: trailer outside meta/reviews/, missing or
  unknown `Head:`, reviewed head not on the merged branch, two merges in one push (second one bad), first push
  to an empty remote. Cheap to add next to the evil-merge case. -> fixed in 239a6c6 (9 cases in refusals(); see round 2 for the gaps left)
- scripts/git-hooks/pre-push:25: with pipefail, `xargs` failing on a quote in the trailer value exits the hook
  non-zero with no message. Use `sed` trimming as in `field`. -> fixed in 239a6c6

## Notes (no action)
- Docs (AGENTS.md "Branches and review", ENVIRONMENT.md, TIDY_CHECKLIST, LOGBOOK, TASKS) agree with each other
  and with the code apart from the conflict-resolution point above. The hooks are inert until Scott runs
  `git config core.hooksPath scripts/git-hooks` (TASKS item; tidy-status.sh reminds at session start).
- The mise fallback for node works (`mise exec --` uses the global config, which pins node 24). The pre-push
  hook does not export GIT_DIR, so the hook test run inside the gate does not touch the real repo.

## Re-review (round 2, `git diff 8927c18..239a6c6`)
Checked in a scratch clone with the hooks of 239a6c6: the evil merge (`--no-commit`, extra file, commit) is now
refused ("adds changes of its own"); a hand-resolved conflict merge is refused ("its parents conflict"); the
proper route (merge main into the branch, resolve there, new review, `--no-ff` merge) is accepted; two clean
reviewed merges in one push, with main advanced since the second branch's review and a rename, are accepted (no
false refusal). `python3 tests/hooks/test_git_hooks.py` passes; removing the merge-tree check would fail its
evil-merge case. `ruff check .` (main checkout's ruff) passes on the branch.

test.sh "2 skipped": in this worktree they are `tests/pipeline/test_astra_cache.py` (exit 77: work/<m>/astra
missing, work/ is empty here) and `ruff check .` (ruff not installed for the worktree; it has no .venv). Both are
environment gaps of a bare worktree (the TASKS item on `gate.sh` from a worktree), not code problems: this diff
does not touch Astra, ruff passes when run by hand, and both run for real in the pre-push gate from the main
checkout, which has `.venv/bin/ruff` and `work/court7_2026-12-16/astra`.

New, LOG level (author: fix or add to TASKS; none blocks the merge):
- tests/hooks/test_git_hooks.py "two merges in one push": the bad merge is the newer one, so it is checked first;
  the test does not show the loop gets past a good merge. Put the unreviewed merge first, the reviewed one second.
- tests/hooks/test_git_hooks.py: no case for a hand-resolved conflict ("its parents conflict") or a >2-parent
  merge, the two new refusals in pre-push:31,51.
- scripts/git-hooks/pre-push:51: on git < 2.38 `merge-tree --write-tree` fails and every merge is refused as
  "its parents conflict" (misleading). Fine on homeserver (2.43); name the version in the message if WSL is older.
- meta/LOGBOOK.md:556 still says later commits "may only touch meta/reviews/" (now only the named record), and
  the new entry says "6 more test cases" where `refusals()` has 9.
