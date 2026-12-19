#!/usr/bin/env bash
# Run every test suite: the node suites (every tests/**/*.mjs), the python tests (tests/**/test_*.py, with $PYTHON or
# .venv/bin/python when it exists, scripts/lib/python.sh: some need cv2/numpy), `pipeline/model.py validate` on every data/<m>/match.json, and the Python lint
# (`ruff check .`, config in ruff.toml; ruff comes from requirements-dev.txt, the suite is skipped when it is missing).
#   scripts/test.sh            run everything
#   scripts/test.sh -v         also print the output of passing suites
# Exit code: 0 when every suite passed or was skipped, 1 otherwise. A failing suite's output is printed.
#
# Requirements: node >= 22 (the suites import web/js/*.js ES modules without a package.json "type"; that relies on
# node's module-syntax detection), python 3 (.venv for cv2/numpy/torch), ffmpeg for a few parts.
#
# Suite results:
#   PASS  exit 0
#   SKIP  exit 77: the suite's inputs are absent (e.g. the gitignored work/ folder on a fresh clone)
#   PASS  with "(skipped: ...)": exit 0, but the suite printed a line starting with "SKIP:" (one part did not run)
#   FAIL  any other exit code, or a suite that printed nothing (it ran no test, e.g. a missing __main__ block)
# Helpers that are not suites: tests/**/lib/*, tests/analyses/harness.mjs, tests/pipeline/_*.py, and the HELPERS
# below (subprocess helpers of the .mjs parity tests, the geometry fixture generator). Any other .mjs/.py file
# under tests/ that is not a suite fails the run as an orphan.
set -u
cd "$(dirname "$0")/.."

verbose=0
[[ "${1:-}" == "-v" ]] && verbose=1

source scripts/lib/python.sh   # PY: $PYTHON, else .venv/bin/python (here or in the main checkout), else python3

SKIPPED=77
TEMP_PREFIX=zz-test-           # temporary match folders of running tests (tests/lib/harness.mjs, tests/pipeline/_lib.py)
HELPERS=(tests/model/parity.py tests/model/score_parity.py tests/geometry/make_fixture.py)

G= R= Y= N=
[[ -t 1 ]] && G=$'\e[32m' R=$'\e[31m' Y=$'\e[33m' N=$'\e[0m'

node_major=$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)
(( node_major >= 22 )) || printf '%swarning: node >= 22 is required (found %s)%s\n' "$Y" "$(node --version 2>/dev/null || echo none)" "$N"

pass=() fail=() skip=() partial=()
log=$(mktemp); trap 'rm -f "$log"' EXIT

run() {  # run <label> <cmd...>
  local label=$1; shift
  local t0=$SECONDS rc=0
  "$@" </dev/null >"$log" 2>&1 || rc=$?
  local dt=$((SECONDS - t0))
  if (( rc == SKIPPED )); then
    skip+=("$label")
    printf '  %sSKIP%s  %-52s %3ss  %s\n' "$Y" "$N" "$label" "$dt" "$(grep -m1 '^ *SKIP:' "$log" | sed 's/^ *SKIP: *//')"
  elif (( rc == 0 )) && [[ ! -s "$log" ]]; then
    fail+=("$label")
    printf '  %sFAIL%s  %-52s %3ss  (exit 0 but no output: did it run any test?)\n' "$R" "$N" "$label" "$dt"
  elif (( rc == 0 )); then
    pass+=("$label")
    local parts; parts=$(grep -c '^ *SKIP:' "$log")
    if (( parts )); then
      partial+=("$label")
      printf '  %sPASS%s  %-52s %3ss  %s(skipped: %s)%s\n' "$G" "$N" "$label" "$dt" "$Y" \
        "$(grep '^ *SKIP:' "$log" | sed 's/^ *SKIP: *//' | paste -sd ';' -)" "$N"
    else
      printf '  %sPASS%s  %-52s %3ss\n' "$G" "$N" "$label" "$dt"
    fi
    (( verbose )) && sed 's/^/        /' "$log"
  else
    fail+=("$label")
    printf '  %sFAIL%s  %-52s %3ss  (exit %s)\n' "$R" "$N" "$label" "$dt" "$rc"
    sed 's/^/        /' "$log" | tail -40
  fi
}

is_helper() {  # is_helper <path>: a test helper module, not a suite
  case "$1" in
    tests/*/lib/*|tests/lib/*|tests/analyses/harness.mjs|tests/pipeline/_*.py) return 0 ;;
  esac
  local h; for h in "${HELPERS[@]}"; do [[ "$1" == "$h" ]] && return 0; done
  return 1
}

node_suites=() py_suites=() orphans=()
while IFS= read -r f; do
  if is_helper "$f"; then continue
  elif [[ "$f" == *.mjs ]]; then node_suites+=("$f")
  elif [[ "$(basename "$f")" == test_*.py ]]; then py_suites+=("$f")
  else orphans+=("$f")
  fi
done < <(find tests \( -name '*.mjs' -o -name '*.js' -o -name '*.py' \) -not -path '*/__pycache__/*' | sort)

echo "node suites"
for f in "${node_suites[@]}"; do run "$f" node "$f"; done

echo "python tests ($PY)"
for f in "${py_suites[@]}"; do run "$f" "$PY" "$f"; done

echo "match validation"
for m in data/*/match.json; do
  [[ "$m" == data/"$TEMP_PREFIX"* ]] && continue   # temporary folders of a running test
  # model.py is standard library only and runs with the system python3, as the web server runs it
  run "validate $m" python3 pipeline/model.py validate "$m"
  run "validate $m --overrides" python3 pipeline/model.py validate "$m" --overrides
done

echo "lint"
lint() {  # ruff check . (fails on any finding); exit 77 (skip) when ruff is not installed
  local ruff
  ruff=$(dirname "$PY")/ruff   # next to the chosen python (its venv); else ruff on PATH
  [[ -x $ruff ]] || ruff=$(command -v ruff) || { echo "SKIP: ruff not installed (pip install -r requirements-dev.txt)"; return 77; }
  "$ruff" check .
}
run "ruff check ." lint

if (( ${#orphans[@]} )); then
  echo "orphan test files (not a suite and not a known helper: rename to test_*.py / .mjs, or list in HELPERS)"
  for f in "${orphans[@]}"; do fail+=("orphan $f"); printf '  %sFAIL%s  %s\n' "$R" "$N" "$f"; done
fi

echo
total=$(( ${#pass[@]} + ${#fail[@]} + ${#skip[@]} ))
notes=""
(( ${#skip[@]} )) && notes+=", ${#skip[@]} skipped"
(( ${#partial[@]} )) && notes+=", ${#partial[@]} with skipped parts"
if (( ${#fail[@]} )); then
  printf '%s%d of %d suites failed%s:%s\n' "$R" "${#fail[@]}" "$total" "$notes" "$N"
  printf '  %s\n' "${fail[@]}"
  exit 1
fi
if (( ${#skip[@]} )); then
  printf '%s%d of %d suites passed%s%s\n' "$G" "${#pass[@]}" "$total" "$notes" "$N"
else
  printf '%sall %d suites passed%s%s\n' "$G" "$total" "$notes" "$N"
fi
