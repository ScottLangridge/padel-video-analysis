# Proposal: tidy little and often, so a tidy-up day never happens again

Scott, 18 December 2026. Written by Claude (Opus 5.5) after the 17–18 December tidy-up
(meta/sessions/2026-12-17-tidy-up.md). Approved by Scott and implemented on 2026-12-18 (LOGBOOK "Tidy little and often").

## What happened, honestly

- **The mess was built in one day.** About 118 commits from 00:28 to 15:00 on 17 December, almost all
  by subagents, each asked for one feature and each adding it to the nearest existing file. Nobody owned
  the structure. fuse.py reached 2,235 lines, players.py 1,813, ball.py 1,735; views/common.js became a
  grab-bag; the same facts (court dimensions, set breaks, team-of-player, paths) had 2–4 owners.
- **I merged on "tests pass", not on "structure is right".** As orchestrator I checked behaviour, never
  the shape of the diff: file growth, a second responsibility in a module, a duplicated helper.
- **Refactoring had no safety net.** There were no golden/UI/Astra regression gates until the tidy-up
  built them, so every split felt risky, was postponed, and the debt compounded.
- **Your standing instruction existed but had no mechanism.** At 00:55 you said refactors are
  encouraged and to use adversarial reviewers. Nothing made that happen per change.
- **The cleanup cost**: a day of wall time, about 30 subagents (2 safety nets, 7 audits, 16 fix packages,
  2 reviews, 1 equivalence run), ~170 commits, two usage-limit stalls, merge conflicts, and two
  regressions introduced by the refactor itself (caught by review, not by the gates). Most of that cost
  is coordination overhead that only exists because everything was fixed at once.

## The idea

Make structure part of every change's definition of done, check it automatically where a machine can,
and run a small diff-scoped tidy at the end of every session. The gates built during the tidy-up make
that cheap now: a behaviour-preserving refactor is provably safe in a few minutes.

## Proposal

1. **One gate command, every merge.** `scripts/gate.sh`: test.sh (incl. ruff), golden check, UI
   check, Astra cache check, plus a clean-tree check (nothing untracked or modified). Agents run it from a
   clean tree before handing back; the orchestrator runs it after each merge. ~5 min.

2. **Structural fitness tests in test.sh (ratchets that can only get better).**
   - Size budget: Python modules ≤ 800 lines, JS files ≤ 500. Today's over-budget files go in an
     allowlist with a reason; the list may only shrink and a listed file may not grow.
   - Layering: pipeline stages don't import each other's internals; `tools/` is never imported by
     `pipeline/`; analyses are pure (no DOM, no fetch); views don't import other views; each artefact has
     one writing stage (the overview.json double-writer found tonight would have failed this).
   - Every imported / required source file is tracked by git (the kit/export.js incident).
   - Shared facts live in one place: a test that fails on court constants, fps, or paths written as
     literals outside their owner modules.
   - Complexity: ruff C901 with a ratchet baseline.

3. **Definition of done for every agent brief** (a short AGENTS.md section the orchestrator pastes into
   every brief). Each hand-back must answer: Did you extend an existing module or create a new one, and
   why? Did the change add a second responsibility to a file? Did you grep for an existing helper before
   writing one? Are new constants and paths in their owner? Docs and TASKS updated? Gate output from a
   clean tree? A hand-back without these answers is not merged.

4. **Refactor first, then feature.** If a feature would push a file over budget or add a second
   responsibility, the agent first splits it (behaviour-preserving, gates identical, own commit), then
   adds the feature. This is the "experienced dev" move, made a rule.

5. **A tidy slice at the end of every session** (and after every ~10 feature commits): one fresh-eyes
   reviewer agent, plus /simplify, on the diff since the git tag `tidy-checkpoint`, using one checklist
   (`meta/TIDY_CHECKLIST.md`, the seven audit flavours of this tidy-up condensed to one page). Fix the
   behaviour-preserving findings at once under the gates; log behaviour changes to TASKS for you. Move
   the tag. Budget: 1–2 agents, about 15 minutes. Never a day.

6. **Keep the baselines current.** After any intended output change, re-record the baselines as an
   explicit step in the same session, so the next refactor always has a valid gate.

7. **Make it hard to forget.** A Claude Code hook (via settings, not memory): at session start, print
   the commit count since `tidy-checkpoint` and any MUST-READ files; at stop, if more than ~10 commits are
   past the checkpoint, remind that a tidy slice is due.

8. **Orchestrator review of shape, not only results.** For every merge I look at the diffstat: files
   that grew by more than ~100 lines, new cross-layer imports, new files in the wrong layer. Anything odd
   goes back to the agent before merging.

## Cost to set up

About an hour: one agent for gate.sh and the fitness tests (2), me for the AGENTS.md definition of done,
the checklist and the tag (3–6), and the hook (7) with your OK, since it changes Claude Code settings.

## What I need from you

Read this, then tell me: go as proposed, or what to change. Delete this file when it is settled.
