"""Is codex logged in well enough for Astra? A free check before the worker starts Astra work, so an
expired login is "needs you" rather than a failed paid stage (docs/WORKER.md "Astra login").

`codex login status` must say it is logged in, and `codex plugin list` (a free authenticated request)
must not report a 401: on 2026-12-19 the login status looked fine while the refresh token was dead, and
`codex plugin list` warned "failed with status 401 Unauthorized ... Please try signing in again".

Standard library only.
"""
from __future__ import annotations

import re
import shutil
import subprocess

TIMEOUT_S = 90
# stricter than outcome.AUTH_RE (which reads stage logs): the plugin list also prints names and versions
REFUSED_RE = re.compile(r"status 401|401 Unauthorized|sign(ing)? in again|could not be refreshed|not logged in", re.I)


def _run(args: list[str]) -> tuple[int, str]:
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, str(e)
    return p.returncode, (p.stdout or "") + "\n" + (p.stderr or "")


def check(codex: str = "codex") -> tuple[bool, str]:
    """(ok, detail). Not ok: codex missing, not logged in, or an authenticated request answered 401."""
    if shutil.which(codex) is None:
        return False, f"{codex} is not installed here (the worker runs in the pipeline image)"
    rc, out = _run([codex, "login", "status"])
    if rc != 0 or "not logged in" in out.lower():
        return False, f"codex login status: {out.strip()[-200:]}"
    rc, out = _run([codex, "plugin", "list"])
    hit = REFUSED_RE.search(out)
    if hit:
        line = next((l for l in out.splitlines() if REFUSED_RE.search(l)), hit.group(0))
        return False, f"codex plugin list: {line.strip()[:200]}"
    return True, "codex is logged in"
