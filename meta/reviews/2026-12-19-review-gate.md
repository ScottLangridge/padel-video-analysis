# Review: review-gate
Head: 9f43b152042d8c6c26afef6c65ab009c83f81e4c
Range: 73b348f0cf3b0907769e8551468a98ae4c2fe52e..9f43b152042d8c6c26afef6c65ab009c83f81e4c
Reviewer: Claude subagent (fresh-eyes reviewer, not the author)
Verdict: changes needed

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
  tests/hooks/test_git_hooks.py. -> open
- scripts/git-hooks/pre-push:8,49-50: the comment says history from before the hook is never rejected, but a
  first push of main to a remote that has no main (new remote, or the remote given as a URL so
  `--remotes=<url>` matches nothing) checks all of main's history and refuses the old direct commits
  (reproduced: "6813ea5 is not a merge"). Rare; fix the comment, or check only commits after a recorded
  cut-over commit/tag. -> open (LOG level)
- scripts/git-hooks/pre-push:40: any change under `meta/reviews/` is allowed after the reviewed head, so the
  review's own `Verdict:` can be flipped to approve (or another branch's record edited) without a new review.
  Fix: exclude only the file named in the trailer (`grep -vxF "$review"`), and say so in TIDY_CHECKLIST
  "Review record". -> open (LOG level)
- tests/hooks/test_git_hooks.py:80-141: refusal paths not covered: trailer outside meta/reviews/, missing or
  unknown `Head:`, reviewed head not on the merged branch, two merges in one push (second one bad), first push
  to an empty remote. Cheap to add next to the evil-merge case. -> open (LOG level)
- scripts/git-hooks/pre-push:25: with pipefail, `xargs` failing on a quote in the trailer value exits the hook
  non-zero with no message. Use `sed` trimming as in `field`. -> open (LOG level)

## Notes (no action)
- Docs (AGENTS.md "Branches and review", ENVIRONMENT.md, TIDY_CHECKLIST, LOGBOOK, TASKS) agree with each other
  and with the code apart from the conflict-resolution point above. The hooks are inert until Scott runs
  `git config core.hooksPath scripts/git-hooks` (TASKS item; tidy-status.sh reminds at session start).
- The mise fallback for node works (`mise exec --` uses the global config, which pins node 24). The pre-push
  hook does not export GIT_DIR, so the hook test run inside the gate does not touch the real repo.
