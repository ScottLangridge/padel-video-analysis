"""Shared helpers of the structural fitness tests (tests/structure/test_*.py).

The fitness tests are ratchets on the code's structure: today's state passes, and it may only get
better. Their exceptions live in one file, tests/structure/allowlist.json, one reason per entry; an
entry that is no longer needed fails the test too, so the list only shrinks. Every failure message
says what to do. Standard library only (scripts/test.sh runs them like every other suite).

Import from a test: sys.path.insert(0, str(Path(__file__).parent / "lib")); import fitness
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ALLOWLIST_PATH = ROOT / "tests" / "structure" / "allowlist.json"
ALLOWLIST_REL = "tests/structure/allowlist.json"
PIPELINE = ROOT / "pipeline"
JS_EXT = (".js", ".mjs", ".cjs")


def allowlist(section: str) -> dict:
    """One section of allowlist.json (its "_doc" key dropped)."""
    data = json.loads(ALLOWLIST_PATH.read_text())
    return {k: v for k, v in data[section].items() if not k.startswith("_")}


def _git(*args: str) -> list[str]:
    out = subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True, text=True).stdout
    return [line for line in out.split("\0") if line]


def tracked() -> set[str]:
    """Repo-relative paths in git's index (`git ls-files`)."""
    return set(_git("ls-files", "-z"))


def source_files(dirs: tuple[str, ...], exts: tuple[str, ...]) -> list[str]:
    """Tracked plus untracked-but-not-ignored files under `dirs` with one of `exts`, that exist."""
    files = _git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *dirs)
    return sorted({f for f in files if f.endswith(exts) and (ROOT / f).is_file()})


class Report:
    """Collects failures; `finish()` prints them and returns the exit code (0 = pass)."""

    def __init__(self, suite: str) -> None:
        self.suite, self.fails = suite, []

    def fail(self, msg: str) -> None:
        self.fails.append(msg)

    def ok(self, what: str) -> None:
        print(f"  ok  {what}")

    def finish(self) -> int:
        for f in self.fails:
            print(f"  FAIL {f}")
        if self.fails:
            print(f"{self.suite}: {len(self.fails)} failure(s). Allowlist: {ALLOWLIST_REL} (only to record an "
                  "existing exception with a reason; never to let new code in)")
            return 1
        print(f"ok: {self.suite}")
        return 0


def run(suite: str, checks) -> None:
    """Run check functions `fn(report)` and exit with the result."""
    rep = Report(suite)
    for fn in checks:
        n = len(rep.fails)
        fn(rep)
        if len(rep.fails) == n:
            rep.ok(fn.__doc__.strip().splitlines()[0] if fn.__doc__ else fn.__name__)
    sys.exit(rep.finish())


# ------------------------------------------------------------------------------------------ JS source
_REGEX_PREV = set("(,=:[!&|?{};+-*%<>~^") | {""}
_REGEX_KEYWORDS = {"return", "typeof", "case", "do", "else", "in", "of", "new", "delete", "void", "throw", "yield",
                   "await"}


def js_code(src: str) -> str:
    """JS source with comments removed and the contents of strings, template literals and regex literals
    blanked (each character replaced by a space, newlines kept, so line numbers still match). The quotes
    stay. A light tokenizer, good enough for scanning identifiers, not a parser."""
    out = []
    i, n = 0, len(src)
    prev = ""   # last significant (non-space) token character or word, for regex detection

    def blank(s: str) -> str:
        return re.sub(r"[^\n]", " ", s)

    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            out.append(blank(src[i:j])); i = j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(blank(src[i:j])); i = j
        elif c in "'\"`":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            out.append(c + blank(src[i + 1:j]) + (c if j < n else "")); i = j + 1; prev = "str"
        elif c == "/" and (prev in _REGEX_PREV or prev in _REGEX_KEYWORDS):
            j, in_class = i + 1, False
            while j < n and src[j] != "\n":
                if src[j] == "\\":
                    j += 2; continue
                if src[j] == "[":
                    in_class = True
                elif src[j] == "]":
                    in_class = False
                elif src[j] == "/" and not in_class:
                    break
                j += 1
            out.append("/" + blank(src[i + 1:j]) + "/"); i = j + 1; prev = "re"
        else:
            m = re.match(r"[A-Za-z_$][\w$]*|\d[\w.]*", src[i:i + 200])
            if m:
                out.append(m.group()); i += len(m.group()); prev = m.group(); continue
            out.append(c)
            if not c.isspace():
                prev = c
            i += 1
    return "".join(out)


# import specifiers: static `import ... from "x"` / `import "x"` / `export ... from "x"`, dynamic import("x"),
# require("x"), new URL("x", import.meta.url). Matched on the raw source (specifiers are strings).
_JS_SPEC = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*|\bnew\s+URL\s*\(\s*)(["'])([^"'\n]+)\1""")


def js_imports(path: Path) -> list[tuple[int, str]]:
    """(line, specifier) of every literal import / require / new URL(..., import.meta.url) in a JS file,
    comments excluded."""
    src = path.read_text()
    code = js_code(src)
    out = []
    for m in _JS_SPEC.finditer(src):
        # keep only matches whose keyword survives comment stripping (not inside a comment or a string)
        if code[m.start():m.start() + 3] != src[m.start():m.start() + 3]:
            continue
        spec = m.group(2)
        if m.group(0).lstrip().startswith("new") and "import.meta.url" not in src[m.end():m.end() + 40]:
            continue
        out.append((src.count("\n", 0, m.start()) + 1, spec))
    return out


def resolve_js(path: Path, spec: str) -> Path | None:
    """The file a relative specifier points at (as written; node needs the extension), else None."""
    if not spec.startswith((".", "/")) or spec.startswith("//"):
        return None
    base = (ROOT / "web") if spec.startswith("/") else path.parent
    return (base / spec.lstrip("/")).resolve() if spec.startswith("/") else (base / spec).resolve()


def rel(p: Path) -> str:
    try:
        return str(p.resolve().relative_to(ROOT))
    except ValueError:
        return str(p)


# -------------------------------------------------------------------------------------- Python source
def py_imports(path: Path) -> list[tuple[int, list[str], int]]:
    """(line, dotted module parts, relative level) of every import in a Python file, function-level ones
    too. `from a import b` yields both a and a.b (b may be a submodule)."""
    import ast
    out = []
    for n in ast.walk(ast.parse(path.read_text())):
        if isinstance(n, ast.Import):
            out += [(n.lineno, a.name.split("."), 0) for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            head = n.module.split(".") if n.module else []
            if head:
                out.append((n.lineno, head, n.level))
            out += [(n.lineno, head + [a.name], n.level) for a in n.names if a.name != "*"]
    return out


def _module_file(parts: list[str], base: Path) -> Path | None:
    for c in (base.joinpath(*parts).with_suffix(".py"), base.joinpath(*parts, "__init__.py")):
        if c.is_file():
            return c
    return None


def resolve_py(path: Path, parts: list[str], level: int) -> Path | None:
    """The repo file an import resolves to, the way the code runs: relative imports against the package;
    bare names against pipeline/ (every stage and tool puts it on sys.path), the repo root (`tools.x`) and
    the importing file's own folder (a script's folder is on sys.path). None: not in the repo (stdlib,
    third party)."""
    if not parts:
        return None
    if level:
        base = path.parent
        for _ in range(level - 1):
            base = base.parent
        return _module_file(parts, base)
    for base in (PIPELINE, ROOT, path.parent):
        f = _module_file(parts, base)
        if f is not None:
            return f
    return None
