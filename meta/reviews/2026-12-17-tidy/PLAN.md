# Tidy-up plan (2026-12-17, branch tidy/sturdy-base from 8ba2148)

Goal (user): a sturdy foundation that follows professional practice. It must work exactly as before:
no new features and no regressions.

## Gates (every fix commit)
- `scripts/test.sh` passes.
- `scripts/golden.sh check`: the pipeline stages that can be recomputed (merge, endings merge, ball
  export, shots run, rallies_local, fuse incl. no-Astra and synthetic), every analysis/insight on
  both matches, and the ball bench outputs are byte-identical to the baseline recorded at 8ba2148.
- Web changes: `node scripts/ui-snapshots.mjs check` (DOM text, console, screenshots) matches the
  baseline.

## Ground rules
- Out of scope: anything that changes an output or a UI behaviour, even a bug fix. Those go to
  "Deferred: needs the user's decision" below.
- Never call Astra. Never change anything that feeds an Astra cache key: prompt text, CODEX_FLAGS
  string, exec script text, files under data/*/astra*/prompts.
- Old import paths may remain as thin re-exports for a short time; the final pass removes them
  once nothing imports them.

## Work packages (disjoint file ownership; one worktree each)
| # | Package | Owns | Findings |
|---|---|---|---|
| F1 | Fuse + model + scoring | pipeline/fuse.py → pipeline/fuse/, score_model.py, score.py, model.py, run.py, config.py (paths) | P-1..P-16, P-18, P-19, P-22.., X dead-code rows in these files |
| F2 | Ball | pipeline/ball*.py, tools/ball/ (new), pipeline/court.py (new constants), scripts/ball*.mjs | B-*, X court constants, X camera boxes (config via a new config.py accessor) |
| F3 | Astra layer | astra*.py, hits_audit.py, prompts (read-only) | A-* (structural only), X atomic writes for the Astra cache |
| F4 | Other stages | players.py, shots.py, activity.py, rallies_local.py, calibrate.py, calib_setup.py, synth.py | P-20, P-21, players split, CLI conventions, X ffmpeg helper |
| F5 | Web shell | web/js except analyses/ insights/ score.js; web/css; src/server.js | W-* (excluding W-1, W-5 text unification, W-22) |
| F6 | Analyses + insights | web/js/analyses/**, web/js/insights/**, web/js/score.js | N-* |
| F7 | Tests + repo hygiene | tests/**, scripts/test.sh, .gitignore, requirements.txt | R test findings, X-24 sklearn pin |
| F8 | Docs + meta (last) | AGENTS.md, README.md, docs/*, meta/PLAN.md, meta/TASKS.md | R docs findings |

Order: F1–F6 in parallel, merged one at a time, with the gates rerun after each merge. Then F7
(it touches every test file), then F8 (the docs describe the final layout). Then a fresh-eyes
review of the whole diff.

## Deferred: needs the user's decision (behaviour changes)
- P-6 set breaks: 2 sources with 3 predicates (no-Astra vs score model disagree when there is no changeover record).
- P-17 run.py stage inputs miss real dependencies (players ← overview/match_config, ball ← players.json, ball_flight/verify/weights).
- W-1 player rename saves overrides by hand (can resurrect an unsaved revert; races a result save).
- W-5 rally text formats disagree in edge cases; W-22 stale scoreboard tooltip.
- A-2/A-5/A-11/A-4 latent Astra merge-safety bugs (no current output affected).
- B-2 shared default-argument RNG in contact_grid (track not reproducible); B-12 silent skip of proxy sync.
- Stale codex flag `local-video` (needs a frozen cache-key constant first: A-1).
- X silent excepts that change error reporting (corrections.js "server not reachable", review.js undo).
- hits_audit.py `default_match()` at parse time (latent crash with 2 matches); fps 50 default in ball code.
- Repo: commit or gitignore data/court7_2026-12-16/overrides.json (real names); empty .aws/.codex/.agents dirs; prototype zip in git; optional package.json/ruff/Playwright smoke.
