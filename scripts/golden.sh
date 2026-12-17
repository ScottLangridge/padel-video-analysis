#!/usr/bin/env bash
# Golden regression check: does a refactor change any output? (docs/PIPELINE.md "Golden regression check")
#   scripts/golden.sh record    snapshot inputs + baseline outputs -> $GOLDEN_REF/{inputs,baseline}/
#   scripts/golden.sh check     recompute -> $GOLDEN_OUT/current/, diff; exit 0 iff identical
#   options: --only pipeline,model,web   -n N (differences shown per file)
#   env: GOLDEN_REF, GOLDEN_OUT (default work/golden of this repo), GOLDEN_PY (stage interpreter)
set -u
cd "$(dirname "$0")/.."
PY=python3
main=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null | xargs -r dirname)
for p in .venv/bin/python "${main:-.}/.venv/bin/python"; do [[ -x "$p" ]] && { PY=$p; break; }; done
exec "$PY" scripts/golden.py "$@"
