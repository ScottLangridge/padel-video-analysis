#!/usr/bin/env bash
# Golden regression check: does a refactor change any output? (docs/PIPELINE.md "Golden regression check")
#   scripts/golden.sh record    snapshot inputs + baseline outputs -> $GOLDEN_REF/{inputs,baseline}/
#   scripts/golden.sh check     recompute -> $GOLDEN_OUT/current/, diff; exit 0 iff identical
#   options: --only pipeline,model,web   -n N (differences shown per file)
#   env: GOLDEN_REF, GOLDEN_OUT (default work/golden of this repo), GOLDEN_PY (stage interpreter; else $PYTHON, else the .venv)
set -u
cd "$(dirname "$0")/.."
source scripts/lib/python.sh   # PY: $PYTHON, else .venv/bin/python (here or in the main checkout), else python3
exec "$PY" scripts/golden.py "$@"
