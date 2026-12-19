# Tidy checklist

One page, for the tidy slice at the end of every session (AGENTS.md "Tidy little and often") and for a
reviewer of any merge. It condenses the seven audits of the 2026-12-17 tidy-up
(`meta/reviews/2026-12-17-tidy/`); each line names the kind of mess that cost a day to undo.

Scope: the diff since the `tidy-checkpoint` tag (`git diff tidy-checkpoint..HEAD`), plus any file it touched.
What a machine checks (file size budgets, layering, one writer per artefact, tracked imports, shared facts,
complexity) is in `scripts/test.sh` already: do not re-check it by hand, but do read why an allowlist grew.

## 1. Shape
- **A second responsibility in an existing file.** A feature added to the nearest module instead of a new
  one (fuse.py became a 1,930-line class; views/common.js held 9 concerns). Ask: would an experienced dev
  have created a module here?
- **The output doubling as working state.** A dict or object that is both the result and the scratchpad,
  so step order becomes an unwritten contract.
- **A mode bolted on.** A new path (no-Astra, a second adjudication round) done as flags and special cases
  through existing code instead of its own small component behind the same interface.
- **Computation mixed with I/O,** functions that look read-only but write, hidden module state (caches that
  every writer must remember to clear).

## 2. One owner for every fact
- Constants (court geometry, net height, fps, frame size, palettes, cost figures), vocabularies
  (end types, phases), and rules (padel scoring, team of player, line-up at time, set breaks) each live in
  one module. A second copy, even "just a literal", is a finding.
- Paths to artefacts come from their owner, not spelled out by hand.
- Match-specific facts (times, ids, pixel boxes, names) live in `data/<m>/match_config.json`, never in code.

## 3. Duplication
- grep before writing a helper: ffprobe/ffmpeg (`media.py`), JSON writes (`jsonio.py`, atomic), DOM
  builders, `isNum`/`mean`/Wilson, name lookups, rally text (`web/js/ui/rallytext.js`).
- Two implementations that "do the same thing" with different tolerances or fallbacks: pick one.

## 4. Errors
- No swallowed exceptions or empty catches. A failure is either raised, or reported where the user sees it.
- No defensive code that hides wiring errors (a `?.` or `|| []` on something that must exist).

## 5. Dead and stale
- Unused exports, helpers, CLI flags, compatibility branches no producer reaches, dead config keys.
- Comments and docs that no longer match the code; docs/ and AGENTS.md updated for what changed.

## 6. Tests
- New behaviour has a test; tests pin exact values only on synthetic fixtures, invariants on real data.
- Test scaffolding is shared (`tests/lib`, `tests/pipeline/_lib.py`), not copied.

## 7. Astra and data safety
- Nothing that feeds a cache key changed in place (prompt text, `KEY_FLAGS`, the exec script).
- Every Astra call went through `astra.ask` and is logged in `meta/ASTRA_USAGE.md`.
- Known and accepted: real court7 data and player names in git history (Scott, 2026-12-19; see AGENTS.md Rules).

## Doing the slice
1. One fresh-eyes reviewer agent (and `/simplify`) on the diff since `tidy-checkpoint`, with this file.
2. Fix behaviour-preserving findings at once; `scripts/gate.sh` must stay identical.
3. Findings that change output, or need a decision, go to `meta/TASKS.md` for Scott.
4. Move the tag: `git tag -f tidy-checkpoint HEAD`. Log one line in `meta/LOGBOOK.md`.
