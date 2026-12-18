"""Shared facts: the court's dimensions have one owner per language, pipeline/schema.py COURT (Python; court.py
derives its names from it) and web/js/config.js COURT (JS). The tidy-up found facts with 2-4 owners.

Kept narrow on purpose (bare 10, 20, 5 or 3 are everywhere and mostly not court geometry):
* owners-agree: schema.COURT and config.js COURT hold the same values (snake_case <-> camelCase keys).
* literals: the numbers that can only mean court geometry, the service line 6.95 and the net tape heights
  0.88 / 0.92, do not appear as numeric literals in code (comments and strings excluded) in pipeline/,
  tools/, web/js/, src/, scripts/ outside the two owners. Existing uses are allowlisted per file and
  number with their count as a ceiling ("facts", key "<file> <number>").
* named: no module outside the owners assigns a numeric literal to a court-dimension name (COURT_W,
  HALF_LENGTH, NET_HEIGHT, SERVICE_LINE, GLASS_HEIGHT, courtWidth, netHeight, ...).
Tests (tests/) are exempt: fixtures may pin values.

Run: python3 tests/structure/test_shared_facts.py
"""
import io
import re
import sys
import tokenize
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "lib"))
import fitness as F  # noqa: E402

sys.path.insert(0, str(F.PIPELINE))
from schema import COURT  # noqa: E402

ROOT = F.ROOT
OWNERS = {"pipeline/schema.py", "web/js/config.js"}
DIRS = ("pipeline", "tools", "web/js", "src", "scripts")
GEOMETRY = {6.95: "the service line, COURT service_line / serviceLine",
            0.88: "the net tape height at the centre, COURT net_height_centre / netHeightCentre",
            0.92: "the net tape height at the posts, COURT net_height_post / netHeightPost"}
FIX = ("use the owner instead: Python `from schema import COURT` (COURT[\"service_line\"], ...) or court.py "
       "(SERVICE_LINE, NET_H_CENTRE, NET_H_POST, net_tape_height); JS `import { COURT } from \"./config.js\"` "
       "(COURT.serviceLine, ...)")
NAME = re.compile(r"^(?:COURT_?(?:W|L|WIDTH|LENGTH)|HALF_?(?:W|L|WIDTH|LENGTH)|NET_?H(?:EIGHT)?(?:_\w+)?|SERVICE_?LINE"
                  r"|(?:BACK_?)?GLASS_?H(?:EIGHT)?|court_?(?:w|l|width|length)|half_?(?:width|length)|net_?height\w*"
                  r"|service_?line|courtWidth|courtLength|halfWidth|halfLength|netHeight\w*|serviceLine|glassHeight)$",
                  re.IGNORECASE)
JS_NUM = re.compile(r"(?<![\w$.])(\d+\.\d+|\d+)(?![\w.])")
JS_ASSIGN = re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*-?(\d+(?:\.\d+)?)\s*[;,\n]")


def py_numbers(src: str):
    """(line, value) of every numeric literal in Python code (tokenize: comments and strings excluded)."""
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type == tokenize.NUMBER:
            try:
                yield tok.start[0], float(tok.string.replace("_", ""))
            except ValueError:
                pass


def js_numbers(code: str):
    for m in JS_NUM.finditer(code):
        yield code.count("\n", 0, m.start()) + 1, float(m.group(1))


def check_owners_agree(rep: F.Report) -> None:
    """schema.py COURT and web/js/config.js COURT hold the same values"""
    src = (ROOT / "web/js/config.js").read_text()
    m = re.search(r"export const COURT = Object\.freeze\(\{(.*?)\}\);", src, re.S)
    if not m:
        rep.fail("web/js/config.js: `export const COURT = Object.freeze({...});` not found. Update this test's parser")
        return
    js = {}
    for k, v in re.findall(r"(\w+):\s*(\[[^\]]*\]|[^,\n]+)", F.js_code(m.group(1))):
        nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", v)]
        js[re.sub(r"[A-Z]", lambda c: "_" + c.group().lower(), k)] = nums[0] if len(nums) == 1 else tuple(nums)
    py = {k: tuple(float(x) for x in v) if isinstance(v, tuple) else float(v) for k, v in COURT.items()}
    if js != py:
        diff = sorted(k for k in set(js) | set(py) if js.get(k) != py.get(k))
        rep.fail(f"COURT differs between pipeline/schema.py and web/js/config.js for {diff}: "
                 f"schema {[py.get(k) for k in diff]} vs config.js {[js.get(k) for k in diff]}. Make the two "
                 "owners agree (docs/SCHEMA.md §2 is the reference)")


def check_literals(rep: F.Report) -> None:
    """no bare service-line / net-height literal outside the owners (beyond the allowlisted ceilings)"""
    allow = F.allowlist("facts")
    found = {}
    for f in F.source_files(DIRS, (".py", *F.JS_EXT)):
        if f in OWNERS:
            continue
        src = (ROOT / f).read_text()
        nums = py_numbers(src) if f.endswith(".py") else js_numbers(F.js_code(src))
        for line, v in nums:
            if v in GEOMETRY:
                found.setdefault(f"{f} {v:g}", []).append(line)
    for key, lines in sorted(found.items()):
        f, v = key.rsplit(" ", 1)
        ceiling = allow.get(key, {}).get("max_count", 0)
        if len(lines) > ceiling:
            what = GEOMETRY[float(v)]
            extra = f" (allowlisted: {ceiling})" if ceiling else ""
            rep.fail(f"{f}: the literal {v} ({what}) appears {len(lines)} times{extra}, at lines {lines}. Court "
                     f"geometry has one owner: {FIX}")
        elif len(lines) < ceiling:
            rep.fail(f"{f}: the literal {v} now appears {len(lines)} times, under its ceiling of {ceiling}. Lower "
                     f"\"max_count\" to {len(lines)} for \"{key}\" in {F.ALLOWLIST_REL} \"facts\" (remove the entry at 0)")
    for key in allow:
        if key not in found:
            rep.fail(f"{F.ALLOWLIST_REL} \"facts\" lists \"{key}\", which no longer appears. Remove the entry")


def check_named(rep: F.Report) -> None:
    """no court-dimension name is assigned a numeric literal outside the owners"""
    for f in F.source_files(DIRS, (".py", *F.JS_EXT)):
        if f in OWNERS:
            continue
        src = (ROOT / f).read_text()
        if f.endswith(".py"):
            import ast
            for n in ast.walk(ast.parse(src)):
                if isinstance(n, ast.Assign) and isinstance(n.value, (ast.Constant, ast.UnaryOp)):
                    val = n.value.operand if isinstance(n.value, ast.UnaryOp) else n.value
                    if not isinstance(getattr(val, "value", None), (int, float)) or isinstance(val.value, bool):
                        continue
                    for t in n.targets:
                        if isinstance(t, ast.Name) and NAME.match(t.id):
                            rep.fail(f"{f}:{n.lineno}: {t.id} = {ast.unparse(n.value)} restates a court dimension. "
                                     f"{FIX}")
        else:
            code = F.js_code(src)
            for m in JS_ASSIGN.finditer(code):
                if NAME.match(m.group(1)):
                    rep.fail(f"{f}:{code.count(chr(10), 0, m.start()) + 1}: {m.group(1)} = {m.group(2)} restates a "
                             f"court dimension. {FIX}")


if __name__ == "__main__":
    F.run("test_shared_facts", [check_owners_agree, check_literals, check_named])
