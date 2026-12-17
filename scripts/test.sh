#!/usr/bin/env bash
# Run every test suite: the node suites (every tests/**/*.mjs), the python tests (tests/**/test_*.py, with .venv/bin/python
# when it exists: some need cv2/numpy), and `pipeline/model.py validate` on every data/<m>/match.json.
#   scripts/test.sh            run everything
#   scripts/test.sh -v         also print the output of passing suites
# Exit code: 0 when every suite passed, 1 otherwise. A failing suite's output is printed.
set -u
cd "$(dirname "$0")/.."

verbose=0
[[ "${1:-}" == "-v" ]] && verbose=1

PY=python3
[[ -x .venv/bin/python ]] && PY=.venv/bin/python

G= R= N=
[[ -t 1 ]] && G=$'\e[32m' R=$'\e[31m' N=$'\e[0m'

pass=() fail=()
log=$(mktemp); trap 'rm -f "$log"' EXIT

run() {  # run <label> <cmd...>
  local label=$1; shift
  local t0=$SECONDS
  if "$@" </dev/null >"$log" 2>&1; then
    pass+=("$label")
    printf '  %sPASS%s  %-52s %3ss\n' "$G" "$N" "$label" $((SECONDS - t0))
    (( verbose )) && sed 's/^/        /' "$log"
  else
    fail+=("$label")
    printf '  %sFAIL%s  %-52s %3ss\n' "$R" "$N" "$label" $((SECONDS - t0))
    sed 's/^/        /' "$log" | tail -40
  fi
}

echo "node suites"
while IFS= read -r f; do run "$f" node "$f"; done < <(find tests -name '*.mjs' | sort)

echo "python tests ($PY)"
while IFS= read -r f; do run "$f" "$PY" "$f"; done < <(find tests -name 'test_*.py' | sort)

echo "match validation"
for m in data/*/match.json; do
  [[ "$m" == data/zz-* ]] && continue   # temporary folders of a running server test
  run "validate $m" python3 pipeline/model.py validate "$m"
  run "validate $m --overrides" python3 pipeline/model.py validate "$m" --overrides
done

echo
total=$(( ${#pass[@]} + ${#fail[@]} ))
if (( ${#fail[@]} )); then
  printf '%s%d of %d suites failed:%s\n' "$R" "${#fail[@]}" "$total" "$N"
  printf '  %s\n' "${fail[@]}"
  exit 1
fi
printf '%sall %d suites passed%s\n' "$G" "$total" "$N"
