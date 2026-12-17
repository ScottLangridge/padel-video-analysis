# Tidy audit: Astra integration layer (2026-12-17)

Scope: pipeline/astra.py, astra_annotate.py, astra_merge.py, astra_endings.py, astra_adjudicate.py,
hits_audit.py, pipeline/prompts/* (+ data/court7_2026-12-16/astra/prompts/), the output interface
that fuse.py reads, tests/pipeline/test_astra_delivery.py and test_merge.py. Audit only. No code was
changed and no Astra call was made. Every usage claim below was checked with grep and by reading the
cached tag files in work/court7_2026-12-16/astra/.

## Summary
1. `astra.ask` is a sound, well-documented primitive: a content-hash cache, an attempt cap, a lock,
   and a delivery check from the event log. The weak spot is what sits above it. Four drivers
   (annotate chunks, annotate overview, endings, adjudication rounds 1 and 2) each re-implement
   plan → build → find cached answer → run loop → usable? → merge, and each does it differently.
2. The drivers do not agree on what "usable" means or on what to do with an unusable answer.
   annotate re-asks once. endings and adjudication never re-ask. The overview treats any tag file
   as done, and its merge does not check status. Adjudication merges ignore `frames_complete`.
   Today's data is all clean, so these are latent bugs, not wrong outputs.
3. The cache key hashes `' '.join(CODEX_FLAGS)` and the JS script text. Removing the stale
   `local-video` flag therefore changes every key. This is not output-neutral for the cache: any
   unusable answer, and any caller that relies only on `ask`'s cache (visual QA), would be paid for again.
4. Round 2 adjudication, endings redo/v3 and the overview were added by copying code inside the
   same module. They were not built as new instances of one job type. Clip layout code is
   copied 4x, balanced packing 2x, run loops 5x and `Match` classes 3x.
5. Prompt files: nothing in the tree is truly dead. Every versioned template is either hashed into
   cached keys or needed to read a cached answer. The gaps are in `pipeline/prompts/`, which lacks
   the round-2 templates, and in two unreferenced literal overview prompts.

## Findings (ranked by value)

### A-1: Cache key includes CODEX_FLAGS and the exec script, so the stale-flag fix changes every key
- Where: pipeline/astra.py:58-70 (CODEX_FLAGS, incl. `-c mcp_servers.local-video.enabled=false` at :62),
  :369-374 (key parts: `f"{MODEL}|{effort}|{' '.join(CODEX_FLAGS)}"` and `_prompt("<CLIP>", "", view)`).
- Problem: `local-video` is no longer in ~/.codex/config.toml (I checked: no `mcp_servers` entry
  there), so the flag now breaks codex. Removing it, or editing any invocation-only flag or a
  comment-free byte of `_JS`, changes every cache key. Callers that check their tag file
  first (the annotate, endings and adjudicate run loops) skip status-ok answers, so they are safe. Three things are not:
  (a) a cached `incomplete_delivery` or `malformed` answer used to come back free from `ask`, and
  would now be paid for again. The per-key `attempts.json` cap also resets with the new key.
  (b) callers that rely only on `ask`'s cache would pay again on a re-run. Example:
  meta/reviews/2026-12-17-astra-visual-qa/run.py (visual_qa_2 is cached as incomplete_delivery).
  (c) `--dry-run` would print keys that match nothing.
- Fix: separate invocation flags from the key. Freeze the key component as a constant, e.g.
  `KEY_RECIPE = "<the exact legacy joined string>"`, and hash that instead of
  `' '.join(CODEX_FLAGS)`. Then drop the `local-video` flag from CODEX_FLAGS. Do the same for the
  script: hash a `SCRIPT_VERSION = "exec-v1"` string, or keep hashing `_prompt("<CLIP>", "", view)`
  but add a test that pins its sha. Add a zero-credit key-stability test: for every
  `work/<m>/astra/*.json` tag, rebuild the call with `dry_run=True` and assert that the returned key
  equals `r["key"]`. Accept `legacy_key` too, because the pre-source chunk answers only match that.
  `ask(dry_run=True)` returns only `key` today, so it needs to return `legacy_key` as well.
- Behaviour risk: none for merged outputs if the key string is frozen. High (re-payment) if the flag is just deleted.
- Effort: S
- Confidence: high (both key parts and the config.toml state verified)

### A-2: The overview's run and merge accept unusable answers
- Where: astra_annotate.py:123-126 (`if done.exists(): prev = ...; continue`), :155-157;
  astra_merge.py:61-64 (reads every `overview_*.json` and uses `p["answer"]` without a status check).
- Problem: if an overview part comes back `incomplete_delivery` or `malformed`, `run_overview` returns 4 once.
  On the next run the tag file exists, so the part counts as done. It is never re-asked, and
  `merge_overview` merges it into overview.json, which feeds plan, sides and fuse. run.py's
  `astra_estimate` also counts any `overview_*.json` as answered (run.py:213). The court7 overview
  answers are legacy (no `status` field) and were accepted by hand, so outputs are fine today.
- Fix: route the overview through the shared usable() and reject() rules (see the proposed
  abstraction). At minimum, skip a part only when `status in (None, "ok")` and merge only those.
- Behaviour risk: none for court7 (legacy answers have no status, so they count as ok).
- Effort: S
- Confidence: high

### A-3: Five run loops, three "usable" rules, and only one driver can re-ask
- Where: astra_annotate.py:389-434 (chunks), :121-160 (overview); astra_endings.py:670-704;
  astra_adjudicate.py:350-365 and :379-395 (rounds 1 and 2, near-identical).
- Problem: each loop re-implements the quota → exit 3, refused → exit 4 and fails-in-a-row logic,
  with drift between them:
  * annotate: usable = status ok + `delivery_ok` (re-verified from events for legacy answers) +
    `frames_complete`. It rejects an unusable answer and re-asks once (`reject`, MAX_REJECTS).
  * endings: `usable()` = status ok + `frames_complete`. There is no reject: an unusable batch is re-sent
    to `ask` on every run and comes back as a free cache hit, so it can never be fixed
    without deleting files by hand.
  * adjudication: skips when `status == "ok"` only. There is no fails-in-a-row cap and no `except Exception`
    (one ffmpeg error ends the loop with a traceback), no status_line, and plain prints.
  * MAX_FAILS_IN_A_ROW is defined twice, and status_line twice with different prefixes.
- Fix: one `run_items(job, items)` loop (see "Proposed shared abstraction") with one `usable(r)` that
  every driver and merge calls, and one `reject` policy (move to `rejected/`, at most N per item identity).
- Behaviour risk: low. Merged outputs are unchanged as long as usable() keeps accepting all
  current answers (they are all status ok or legacy, and all have `frames_complete: true`, verified).
- Effort: M
- Confidence: high

### A-4: Tag-file naming can hide a cached answer after a re-plan (annotate)
- Where: astra_annotate.py:247-248 (`tag_of` = `chunk_{id}_{version}`), :255-275 (`answer_path` scans tag
  files by window); astra.py:459-460 (the tag is written only after a paid call, never on a cache hit).
- Problem: the docstring promises that "a re-plan that renumbers chunks reuses every answer whose
  window is unchanged". But the tag file is keyed by chunk id. Suppose a re-plan turns old c05's window
  into c06 and gives c05 a new window. Asking the new c05 overwrites `chunk_c05_v2.json`, which was the only index
  entry for the old window. The old answer is still in `cache/`, but `answer_path` no longer
  finds it. c06 is then "missing" every run: `ask` returns a free cache hit but does not rewrite the tag, and
  the merge reports a gap. If A-1 changes the key in between, it is paid for again. endings
  (`endings_{id}_{v}`) has the same overwrite hazard for a reused batch id.
- Fix: name tags by identity, not by plan position. Use e.g. `chunk_s{start:g}_d{dur:g}_{v}`, or
  keep the name but have `ask` (re)write the tag on a cache hit as well. Better still, index answers from
  `cache/*/result.json` + `meta` (the AnswerIndex below) and treat tag files as convenience copies.
- Behaviour risk: none if the lookup still finds today's files (keep reading the old names).
- Effort: S/M
- Confidence: high (logic traced; not reproduced)

### A-5: Adjudication merges use answers whose model said frames were missing
- Where: astra_adjudicate.py:134 and :286 (`r.get("status") == "ok" and r.get("answer")`).
- Problem: endings and annotate both reject `frames_complete == false` (the c16 lesson in AGENTS.md).
  Adjudication records `frames_complete` in `calls` but merges anyway. All 11 cached adjudication
  answers have `frames_complete: true`, so outputs are unaffected today.
- Fix: use the shared `usable()`.
- Behaviour risk: none (verified on the cached answers).
- Effort: S
- Confidence: high

### A-6: Round 2 adjudication is a copy-pasted second module inside the first
- Where: astra_adjudicate.py:178-327 and :368-395 (`R2_*` constants, `plan_round2`, `render_round2`,
  `run_round2_batch`, `result_round2`, `merge_round2`, `main_round2`) mirror :76-175 and :341-365.
  The `--round` flag switches the whole CLI.
- Problem: `run_batch` / `run_round2_batch` and `result` / `result_round2` differ only in
  constants. The two merges co-own adjudication.json: round 1 does `{**prev, **doc}` to keep
  round 2, and round 2 re-reads the file and sets `doc["round2"]`. A round 3 would mean a third copy.
  The output keys `q1_set1_game2_winners` / `q2_missing_points` / `q3_real_points` map to the
  kinds winners / gap / real_point in a different order (q2 = j3, q3 = j2), and q1 carries court7
  semantics in its name. fuse.py:1060-1078 reads these exact keys.
- Fix: one `AdjudicationRound` job type parameterised by (version, template, schema, fps, item
  source: QUESTIONS table or frozen targets, label suffix, per-kind record builder). A small
  `KIND_TO_KEY = {"winners": "q1_set1_game2_winners", "gap": "q2_missing_points", "real_point":
  "q3_real_points"}` keeps the output keys byte-identical (do not rename them: fuse and the golden
  diff depend on them). Move QUESTIONS and R2_SET1_GAMES to match_config (see pipeline-3 review M4).
  The values must stay identical, because the clip bytes, and therefore the keys, come from them.
- Behaviour risk: low (adjudication.json must diff clean, including key order: round 1's merge
  writes keys in the order `**prev, **doc`).
- Effort: M
- Confidence: high

### A-7: Segment layout and balanced packing are copied four and two times
- Where: clip_t0/dur loop at astra_endings.py:178-186, :244-249, astra_adjudicate.py:79-90, :238-245.
  Balanced greedy packing at astra_endings.py:151-157 (`pack`, hard-wired to MAX_FRAMES) and
  re-inlined at astra_adjudicate.py:234-236 because `pack` cannot take a cap.
- Problem: four hand-written copies of "segments + 1 black frame between them at fps f → clip_t0,
  dur_s, frames". Rounding is subtly different: the endings plan uses `if j: t += GAP/FPS`, the
  others use the ternary. The results are the same today, but a copy can drift and change the
  clip bytes, and with them the key.
- Fix: `layout(segments, fps, gap_frames) -> (segments with clip_t0, dur_s, frames)` and
  `pack(sizes, items, cap=MAX_FRAMES)` in one clip module. Endings and adjudication call them.
- Behaviour risk: low (the plan JSON and clip bytes must be identical: check plan.json diffs and key stability).
- Effort: S
- Confidence: high

### A-8: Three `Match` classes, and `m.work` means a different directory in each
- Where: astra_annotate.py:74-103 (`work` = work/<m>/astra, the answer dir), astra_endings.py:103-121
  (`work` = work/<m>/astra/endings, its scratch dir; loads annotations.json in `__init__`),
  astra_adjudicate.py:69-73 (subclasses endings' Match, overrides `work` again, loads match.json).
- Problem: endings and adjudicate read their answers from `C.work_dir(m.id) / "astra"`
  (astra_endings.py:433, astra_adjudicate.py:122/274) because `m.work` is not the answer dir.
  `E.build_batch` and `E.payload_estimate` only work for adjudication by duck typing on `m.work`.
  Each class has a different `descriptor()`: annotate falls back to the overview, endings to the bare pid.
  The source video comes three ways: `astra.default_source` (proxy), `ROOT / cfg[...]["path"]` (endings), and
  `C.video()` (hits_audit). Endings' `Match()` loads annotations.json even for `status` and `todo`.
- Fix: one `AstraMatch` with explicit `answers_dir`, `scratch(job)`, `source_video`, `proxy` and
  `lineups`. Keep each job's descriptor function as is, because prompt text is hashed, so each
  renderer must stay byte-identical.
- Behaviour risk: low (prompt renderers must not change: guard with the A-1 key-stability test).
- Effort: M
- Confidence: high

### A-9: Three implementations of "is this chunk answered", with different tolerances
- Where: astra_annotate.py:251-275 (`_same`, 1e-6, also checks meta near_team/version),
  :308-314 (`n_rejected`: window only); pipeline/run.py:180-189 (`unanswered_chunks`: rounding to
  3 dp, `status ok` only, no delivery or frames_complete check).
- Problem: run.py's `chunks_complete` can call a stage complete even though annotate's `todo` still
  counts calls, or the reverse. Annotate's `todo` also overcounts: an incomplete answer whose re-ask is
  spent still counts as a call, but `run` will not make it (astra_annotate.py:385 vs :393). The user is
  asked to confirm calls that never happen.
- Fix: run.py should ask the job (`todo` subcommand / `AnswerIndex`) rather than re-deriving it.
  Make `todo` use the same predicate as `run`'s todo list.
- Behaviour risk: none for data outputs (only stage-status text and confirmation counts).
- Effort: S
- Confidence: high

### A-10: `ask()` and `_call()` take 20+ loose parameters
- Where: astra.py:335-341 (21 kwargs, `max_attempts` passed by nobody: grep), :403-404 and :410-411
  (`_call` with 21 positional parameters), :365 and :382 (`_prompt` built twice).
- Problem: this is hard to read and easy to get wrong when extending (e.g. adding a field to the key).
  `ask` mixes three jobs: clip resolution (cut vs ready-made), call spec and key, and cache/lock/pay.
- Fix: `CallSpec` dataclass (match, task, schema, clip, source, view, effort, purpose, tag, meta,
  payload_est), `spec.key()` and `spec.legacy_key()` (frozen per A-1), `ask(spec, dry_run=False)`.
  Keep a thin compatibility wrapper with today's signature for the ad-hoc scripts.
- Behaviour risk: low (key composition must stay identical byte for byte).
- Effort: M
- Confidence: high

### A-11: `_cached()` rebuild path marks an unverified answer "ok"
- Where: astra.py:315-323.
- Problem: if the process dies after answer.json is written but before result.json, the
  rebuilt result gets `status: "ok"` without the delivery check. The events.jsonl it needs is already on
  disk (it is written first, :427). An incomplete answer could pass as usable. Not seen in court7:
  the only cache dir without result.json is a failed attempt with no answer.json.
- Fix: pass `view`/`aspect` into `_cached` and run `verify_delivery` on the cached events in the
  rebuild path (annotate's `delivery_ok` already does this for legacy answers, so the logic moves
  down into one place).
- Behaviour risk: none on current data.
- Effort: S
- Confidence: high

### A-12: Endings prompt versions are chosen two ways
- Where: astra_endings.py:91-95 (CURRENT v2, REDO_VERSION v3), :251 (redo batches store `version`),
  :675 (`b.get("version", a.version)`), :619 (`--version`), :661 (`status` shows `a.version`'s failure
  state rather than the batch's version).
- Problem: normal batches take their version from the CLI flag. Redo batches carry it in the plan. A
  `run --version v1` would ask new non-redo batches with v1. The version belongs to the plan item.
- Fix: write `version` into every planned batch (CURRENT at plan time), drop `--version` from
  run, and show the batch's own version in `status`. `best_result` already tries all versions for the merge.
- Behaviour risk: none (merge uses `best_result`, independent of the flag). plan.json gains a field
  only when re-planned. Existing kept batches would need `version` defaulted on read.
- Effort: S
- Confidence: high

### A-13: Padel game-scoring logic exists twice, and endings imports a private helper
- Where: astra_merge.py:399-411 (`_game_ends_exactly`), :445-505 (`game_check`, which re-implements the
  same scoring inline to get verdicts); astra_endings.py:571 (`from astra_merge import
  _game_ends_exactly` inside a function).
- Problem: two copies of the scoring rule (advantage plus 4-3 golden point), one of them private and imported
  across modules. pipeline-3 notes that fuse has its own score model as well.
- Fix: a small `padel_scoring.py` (`game_state(seq)` → points, ended_at, verdict; `ends_exactly(seq)`),
  used by astra_merge (game_check, game_fit) and astra_endings.game_fit_counts.
- Behaviour risk: low (verdict strings must stay identical: annotations.json `games[].verdict`, endings summary).
- Effort: S
- Confidence: high

### A-14: The endings end_type vocabulary is defined in three places
- Where: astra_endings.py:98-100 (`HITTER_WINS`), fuse.py:205-208 (`ENDING_HOW`),
  prompts/endings_schema_v2.json (enum). Also `other()` at astra_annotate.py:163 and astra_merge.py:39,
  vs inline `"B" if near == "A" else "A"` at astra_endings.py:120, astra_adjudicate.py:83, :229 (these
  have no "unknown" case).
- Problem: adding an end type means touching three files, and fuse silently passes unknown types
  through (`ENDING_HOW.get(how, how)`).
- Fix: one `ENDING_TYPES = {type: (hitter_wins, rule_how)}` next to the endings job, imported by fuse.
  One `other_team()` in config.py.
- Behaviour risk: none.
- Effort: S
- Confidence: high

### A-15: fuse's `load_endings` accepts output shapes no producer writes
- Where: fuse.py:211-240 (list or dict; `rally_id`/`astra_id`/`id`; `winner_team`/`winner`;
  `end_type`/`end_reason`/`how`; `t_end`/`end_s`).
- Problem: this is speculative generality on the interface. endings.json has exactly one shape (dict keyed by
  Astra rally id, written by astra_endings.merge) and no `schema` tag. annotations.json does have one:
  `astra-annotations/1`. Interface only: fuse internals belong to the fuse auditor.
- Fix: add `"schema": "astra-endings/1"` (and `astra-adjudication/1`) to the producers and read only
  that shape. Adding a key changes the output file, so do it in a separate, deliberate commit, or
  defer it until the golden check allows additive keys.
- Behaviour risk: none for the reader simplification. Adding a schema key is a (benign) output diff.
- Effort: S
- Confidence: high

### A-16: Cost constants are scattered and disagree
- Where: astra.py:53 (FIXED_OVERHEAD_TOKENS 20000, for the delivery floor), astra_endings.py:83-84
  (229 tokens/frame, 23000 overhead), astra_adjudicate.py:374 (inline `23000 + n * 222`),
  run.py:49-59 (RECIPE per stage), astra_adjudicate.py:188 (`~304 KB/frame`) vs astra_endings.py:80
  (`~320 KB`) vs the docstring at :9 (`~260 KB`).
- Problem: four estimates of the same measured facts, plus magic numbers inline.
- Fix: one `astra_costs` table (overhead, tokens per frame by frame size, PNG bytes per frame)
  in astra.py, used by the estimators. Keep FIXED_OVERHEAD_TOKENS for the delivery check as it is
  (it decides `ok`, so changing it would change statuses).
- Behaviour risk: none if the delivery-floor constants are untouched.
- Effort: S
- Confidence: high

### A-17: Inconsistent error signalling in the endings/adjudication build path
- Where: astra_endings.py:387, :390 (`raise SystemExit` from `build_batch` for a frame-count mismatch
  or payload cap) vs astra.py:367 (`ValueError` for the same cap); the run loops catch `Exception`
  (astra_annotate.py:410, astra_endings.py:683), which does not catch SystemExit.
- Problem: a library function exits the process. The cap is checked twice (build_batch and ask) with
  different exception types. A bad batch aborts the whole run instead of counting as one failure.
- Fix: raise a `ClipError(ValueError)` from the builders and let the shared loop decide.
- Behaviour risk: none (only the failure path).
- Effort: S
- Confidence: high

### A-18: hits_audit.py: not an Astra caller, but has its own small mess
- Where: pipeline/hits_audit.py.
  * :51-64 and :281-295: two copies of "iterate match.json hit events → (astra rally, astra_t) key".
  * :397 `--match default=C.default_match()` is evaluated at parse time. Once a second match config
    exists, every command (even `--match X`) exits before parsing. Every other script uses
    `a.match or C.default_match()`.
  * :118 `crop_rect(..., ball_pts)`: the parameter is unused (called with `[]`).
  * :263-276 `cmd_collect` hard-codes `"labelled_at": "2026-12-17"` and a notes text with the seed and set
    sizes, so a later collect stamps the wrong date.
  * :338 local `model = {...}` shadows the imported `model` module inside `cmd_fit`.
  * :44, :78, :161, :230, :284 use `ROOT / "data" / match` instead of `C.data_dir`.
  * The docstring lists sample/sheets/eval but not collect/fit.
- Fix: one `hit_records(m)` generator used by both, a lazy default match, drop `ball_pts`, take
  `labelled_at` from the date (or keep the old one when it exists), and rename the local variable.
- Behaviour risk: none, except that `labelled_at` would change on the next collect (labels file, not a pipeline output).
- Effort: S
- Confidence: high

### A-19: Small global-state and robustness items in astra_annotate
- Where: astra_annotate.py:255-258 (`@lru_cache _tags` keyed on the work dir, invalidated by hand at :334
  and :418), :261-275 / :289-305 (each `answer_status` call re-reads every tag JSON, roughly 100 KB each.
  `best_version` × versions × chunks gives hundreds of reads per command), astra_merge.py:178 (re-reads the
  file `answer_status` just parsed), :641 `frames_incomplete_chunks` (always empty: `best_version` already
  excludes such chunks).
- Problem: a process-global cache with manual invalidation is fragile. A missed `cache_clear` makes a
  new answer invisible until restart. The re-reads waste work.
- Fix: the AnswerIndex object (built once per command, refreshed after each paid call) replaces
  `_tags`, `answer_path`, `n_rejected` and `delivery_ok`.
- Behaviour risk: none (`frames_incomplete_chunks` must stay in the summary as an empty list).
- Effort: S (falls out of the abstraction)
- Confidence: high

### A-20: Tests: the cache and pay safety of `ask` and the endings and adjudication merges are untested
- Where: tests/pipeline/test_astra_delivery.py (verify_delivery, clip_aspect only),
  tests/pipeline/test_merge.py (chunk merge on real cached answers).
- Problem: the refactor proposed here touches exactly the untested parts: key composition, legacy
  key fallback, attempt cap, quota attempts not counting, reject bound, and merges for endings and
  adjudication. test_merge also pins real-match values (r151, r089, 195 rallies), which AGENTS.md
  discourages. It is defensible here only because its inputs are frozen paid answers.
- Fix: before refactoring, add (1) the A-1 key-stability test over all cached tags, (2) synthetic
  unit tests for `ask` with `_call` stubbed: cache hit, legacy hit, refused after MAX_ATTEMPTS, quota
  attempt not counted, and (3) a "todo is 0 for every job on court7" assertion: zero paid calls
  would be made. The golden output diff covers the merges.
- Behaviour risk: none.
- Effort: S/M
- Confidence: high

## Prompt and schema versions: keep or remove

| File (data/court7…/astra/prompts) | Referenced by | Needed? |
|---|---|---|
| chunk_template.txt, chunk_schema.json (v1) | astra_annotate PROMPTS v1; chunks.json `prompts` | Keep: 3 cached v1 answers (c05, c13, c26); `status` and `answer_relabel(v1)` read them. Shadowed by v2 in the merge. |
| chunk_template_v2.txt, chunk_schema_v2.json | PROMPTS v2 and v3 | Keep (all 30 chunks in use). |
| endings_template_v1.txt, endings_schema_v1.json | astra_endings PROMPTS v1 | Keep: e01 is answered **only** by v1 and is merged. |
| endings_template_v2/v3, endings_schema_v2 | PROMPTS v2/v3 | Keep. |
| adjudication_*_v1, adjudication_*_r2v1 | astra_adjudicate | Keep. r2v1 is **missing from pipeline/prompts/**, so `run.py new` matches cannot run round 2 (pipeline-3 M4). |
| overview_schema.json | OVERVIEW_PROMPTS | Keep. |
| overview_1.txt, overview_2.txt | nothing (grep) | Literal prompts sent for court7, written by hand before the templates existed. They are the only record of what was asked. Keep as a record, or move to `astra/prompts/sent/`. Not used by code. |
| pipeline/prompts/overview_first_v1.txt, overview_next_v1.txt | OVERVIEW_PROMPTS (new matches) | Keep. Absent from court7's prompts dir, which is harmless because court7's overview tags exist and short-circuit the loop. |
| data/court7…/astra_experiments/prompts | meta/ASTRA.md history | Keep (record). |

Nothing is safe to delete. Every versioned template is either hashed into a cached key or needed to
read a cached answer, and the project rule is to add versions, never edit them.

## Proposed shared abstraction

A new `pipeline/astra_job.py`. `astra.ask` stays as the only paid primitive and gets the frozen key from A-1.

```python
@dataclass(frozen=True)
class PromptVersion:            # template file, schema file, renderer id (all three are the version)
    template: str; schema: str; render: str = "default"

@dataclass
class Item:                     # one paid call
    id: str                     # c05 / e12 / j1 / k03
    identity: dict              # what a cached answer must match: window(s), rallies/segments, near_team
    version: str                # chosen at plan time (fixes A-12)
    payload: dict               # plan data for the builder (segments, fps, ...)

class AstraJob(Protocol):
    name: str                   # "chunk" | "overview" | "endings" | "adjudication" | "adjudication_r2"
    versions: dict[str, PromptVersion]
    max_rejects: int            # 1 for every job (fixes A-3)
    def plan(self) -> list[Item]                     # pure; writes the plan file
    def build(self, item) -> AskSpec                 # clip (cut or panel clip) + prompt + schema + meta
    def merge(self, answers: dict[str, tuple[str, dict]]) -> dict   # item id -> (version, result)

class AnswerIndex:              # replaces _tags/answer_path/n_rejected/delivery_ok/cached_result/result*
    def __init__(self, match, job): ...      # one scan of tag files (+ cache/*/result.json, fixes A-4)
    def find(self, item, version) -> dict | None   # identity match, today's tolerances
    def best(self, item) -> tuple[str, dict] | None
    def reject(self, item, version, why) -> bool    # moves to rejected/, bounded by max_rejects
def usable(r) -> bool           # status ok (or legacy None) + delivery ok (re-verified from events
                                # when absent) + frames_complete  (fixes A-2, A-5, A-11)
def todo(job, index, items, upgrade=False) -> list[Item]      # same predicate run uses (A-9)
def run_items(job, items, *, dry_run, upgrade, log) -> int   # 0 / 3 quota / 4 refused or N fails;
                                                               # reject-then-reask; StatusLog prefix
```

The clip builders move to `pipeline/astra_clips.py`: `cut(match, start, dur, height, audio)` (today's
`astra.build_clip`) and `PanelClip(match, scratch).segment(e, fps)` / `.batch(id, segments, fps)` with
`layout()` and `pack()` (A-7), `matte()`, `zoom_rect()`, `payload_estimate()`.

Each driver then shrinks to its genuinely specific parts: planning, the prompt renderer (byte-identical),
and the merge. That covers chunks (quiet-cut planning, overlap merge in astra_merge), overview (parts,
part-1 descriptors), endings (windows, redo windows, the endings merge) and adjudication (one class, two
round configs). The ad-hoc scripts (visual QA, ball overlay audit) become one-item jobs and get the
index and usable() for free.

Migration order (each step must pass the golden diff, the key-stability test and "todo = 0"):
1. A-1 freeze the key, then drop the stale flag.
2. Add the A-20 tests.
3. AnswerIndex + usable() behind today's functions.
4. run_items, used by all five loops.
5. Clip module.
6. Adjudication rounds unified.
7. The Match classes.

## Not worth doing
- Merging or deduplicating prompt templates (v2/v3 endings, v1/r2v1 adjudication): the text is hashed
  into cached keys. Versions are meant to be separate files.
- Renaming adjudication.json's `q1/q2/q3` keys or annotations' field names: fuse and the golden diff
  depend on them. Map them internally instead (A-6).
- Making `astra_merge`'s overlap and DP logic generic: it is specific to chunk overlaps, well tested
  and documented.
- Removing the legacy fallbacks (`legacy_key`, legacy clip-name rename in `build_clip`,
  `delivery_ok` re-verification, answers without `meta`/`status`): every court7 chunk answer depends on
  them. All 33 chunk tag files have no `status`, `delivery` or `meta`.
- Folding hits_audit into the Astra job abstraction: it makes no Astra calls (it is a local
  contact-sheet and label tool). Only the A-18 clean-ups apply.
- Replacing the `-c` flags with a `-p astra` profile: it is untested, and it is an invocation change with credit risk.
