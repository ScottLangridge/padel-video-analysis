"""Shared scaffolding of the paid Astra jobs: chunk annotation (astra_annotate.py), rally
endings (astra_endings.py) and targeted adjudication rounds 1 and 2 (astra_adjudicate.py).

Every job goes plan -> build clips -> todo -> run -> merge:
  plan    the job's items (chunks, batches), written to the job's plan file
  build   the clip of an item (astra.build_clip, or astra_clips.PanelClips for panel clips)
  todo    the items without a usable cached answer (AnswerIndex over the tag files)
  run     AstraJob.run: one astra.ask per item (the cache, the attempt cap, the lock and the
          delivery check live in ask), with the stop rules below and a progress log
  merge   the job's cached answers -> data/<m>/astra/<job>.json (zero credits)

Planning, prompt rendering and merging stay in each job's module: the prompt text is hashed into
the cache key, so every renderer must stay byte-identical. The run loops of the jobs do not
agree on everything (which answer counts as usable, whether other errors stop the loop, how
progress is logged). Those differences are written out as per-job configuration (AstraJob
attributes and hooks) and marked "deliberately preserved": unifying them changes which answers
are used or re-asked, so each needs its own decision (review meta/reviews/2026-12-17-tidy/astra.md
A-2, A-3, A-5, A-9, A-17).
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import astra  # noqa: E402
import config as C  # noqa: E402
import artefacts  # noqa: E402

MAX_FAILS_IN_A_ROW = 2   # non-quota failures or unusable answers in a row before a run stops (exit 4)


class AstraJobError(Exception):
    """A job cannot go on (bad plan, broken clip). The CLIs turn it into SystemExit(message)."""


class PlanError(AstraJobError):
    """A plan violates an invariant (e.g. a chunk straddles a line-up change)."""


def cli_errors(main: Callable[..., int]) -> Callable[..., int]:
    """Decorator for a CLI main(): an AstraJobError or astra.AstraConfigError ends the process
    like SystemExit(message) did before they were exceptions (message on stderr, exit code 1)."""
    def wrapped(*a, **kw):
        try:
            return main(*a, **kw)
        except (AstraJobError, astra.AstraConfigError) as e:
            raise SystemExit(str(e)) from e
    wrapped.__doc__, wrapped.__name__ = main.__doc__, main.__name__
    return wrapped


def other(team: str) -> str:
    """The opposing team letter; "unknown" for anything but "A"/"B"."""
    return {"A": "B", "B": "A"}.get(team, "unknown")


def opposite(near: str) -> str:
    """The far team of a near team: "B" for "A", else "A". Unlike other() there is no "unknown"
    case; the endings and adjudication plans have always used this rule (deliberately preserved:
    the far team goes into plan files and prompts)."""
    return "B" if near == "A" else "A"


class AstraMatch:
    """Per-match paths and facts shared by the Astra jobs (data/<m>/match_config.json via
    pipeline/config.py).
      data     data/<m>/astra: prompts/ and the merged outputs (overview, chunks, annotations, ...)
      answers  work/<m>/astra: the tag files <tag>.json, cache/, rejected/, STATUS.md
    A job's scratch files (plan, clips, segments, PNG frames) go to answers / <job>."""

    def __init__(self, match: str):
        self.id = match
        self.cfg = C.load(match)
        self.data = artefacts.data_dir(match) / "astra"
        self.answers = artefacts.work_dir(match) / "astra"
        self.players_cfg = self.cfg.get("players") or {}

    def scratch(self, job: str) -> Path:
        return self.answers / job

    @property
    def source_video(self) -> Path:
        """The source video (match_config `video.source.path`)."""
        return artefacts.ROOT / self.cfg["video"]["source"]["path"]


class StatusLog:
    """Progress log of a run: appends '- <YYYY-mm-dd HH:MM> <prefix><msg>' to
    work/<m>/astra/STATUS.md and prints msg."""

    def __init__(self, answers: Path, prefix: str = ""):
        self.path, self.prefix = Path(answers) / "STATUS.md", prefix

    def __call__(self, msg: str) -> None:
        now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
        with self.path.open("a") as f:
            f.write(f"- {now} {self.prefix}{msg}\n")
        print(msg, flush=True)


class AnswerIndex:
    """The cached answers of one match as seen through their tag files (work/<m>/astra/<tag>.json,
    written by astra.ask after each paid call). Each glob and each file is read once per command;
    refresh() after anything that adds, moves or rewrites a tag file (a paid call, a reject)."""

    def __init__(self, answers: Path):
        self.dir = Path(answers)
        self._globs: dict[str, tuple[Path, ...]] = {}
        self._docs: dict[Path, dict] = {}

    def refresh(self) -> None:
        self._globs.clear()
        self._docs.clear()

    def glob(self, pattern: str) -> tuple[Path, ...]:
        if pattern not in self._globs:
            self._globs[pattern] = tuple(sorted(self.dir.glob(pattern)))
        return self._globs[pattern]

    def read(self, path: Path) -> dict:
        if path not in self._docs:
            self._docs[path] = json.loads(path.read_text())
        return self._docs[path]

    def tag(self, name: str) -> dict | None:
        """The result in <name>.json, or None when there is no such tag file."""
        p = self.dir / f"{name}.json"
        return self.read(p) if p.exists() else None

    def delivery(self, r: dict) -> dict:
        """The result's delivery check; answers cached before the check existed are verified now
        from their cached event log (no call)."""
        if r.get("delivery"):
            return r["delivery"]
        ev = self.dir / "cache" / r["key"] / "events.jsonl"
        if not ev.exists():
            return {"ok": True, "unverified": True}
        return astra.verify_delivery(ev.read_text(), r["view"], r.get("usage"))


class AstraJob:
    """The run loop shared by the jobs. A subclass implements call() and the report_* messages
    and sets the configuration attributes; run() is the loop.

    Exit codes of run(): 0 done, 3 credits/rate limit (stop all Astra work), 4 a refused call
    (attempt cap, lock) or too many failures in a row."""

    # Configuration. The defaults are the chunk and endings loops'.
    max_fails: int | None = MAX_FAILS_IN_A_ROW   # None: never stop on failures (adjudication)
    catch_errors = True     # count other exceptions as failures; False: they propagate (adjudication)

    def __init__(self, log: Callable[[str], None], index: AnswerIndex):
        self.log, self.index = log, index

    # ---- per job
    def call(self, item: dict, dry_run: bool) -> dict:
        """Build the item's clip and prompt and ask (astra.ask)."""
        raise NotImplementedError

    def accept(self, item: dict, r: dict) -> bool:
        """Is a fresh answer usable (else it counts as a failure)?"""
        raise NotImplementedError

    def report_ok(self, item: dict, r: dict) -> str:
        raise NotImplementedError

    def report_unusable(self, item: dict, r: dict, fails: int) -> str:
        raise NotImplementedError

    def report_quota(self, item: dict, e: Exception) -> str:
        raise NotImplementedError

    def report_refused(self, item: dict, e: Exception) -> str:
        return f"STOPPED at {item['id']}: {e}"

    def report_failed(self, item: dict, e: Exception, fails: int) -> str:
        return f"{item['id']} FAILED ({fails} in a row): {str(e)[-300:]!r}"

    def report_stop_failed(self, fails: int) -> str:
        raise NotImplementedError

    def report_stop_unusable(self, fails: int) -> str:
        return f"STOPPED: {fails} unusable answers in a row."

    # ---- the loop
    def run(self, items: list[dict], *, dry_run: bool = False,
            skip: Callable[[dict], bool] | None = None) -> int:
        """Ask every item in order; `skip(item)` (checked just before the item) leaves it out."""
        fails = 0
        for it in items:
            if skip is not None and skip(it):
                continue
            try:
                r = self.call(it, dry_run)
            except astra.AstraQuotaError as e:
                self.log(self.report_quota(it, e))
                return 3
            except astra.AstraRefused as e:
                self.log(self.report_refused(it, e))
                return 4
            except (AstraJobError, astra.AstraConfigError):
                # A broken clip, plan or match config ends the run (and the CLI) instead of
                # counting as one failure: deliberately preserved (these were SystemExit; A-17).
                raise
            except Exception as e:  # noqa: BLE001  (logged, counted, stops after max_fails)
                if not self.catch_errors:
                    raise
                fails += 1
                self.log(self.report_failed(it, e, fails))
                if fails >= self.max_fails:
                    self.log(self.report_stop_failed(fails))
                    return 4
                continue
            self.index.refresh()
            if dry_run:
                continue
            if not self.accept(it, r):
                fails += 1
                self.log(self.report_unusable(it, r, fails))
                if self.max_fails is not None and fails >= self.max_fails:
                    self.log(self.report_stop_unusable(fails))
                    return 4
                continue
            fails = 0
            self.log(self.report_ok(it, r))
        return 0
