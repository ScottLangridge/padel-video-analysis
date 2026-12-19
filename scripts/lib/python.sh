# Sourced by scripts/{test,gate,golden}.sh from the repo root: sets PY, the Python with the CV requirements
# (meta/ENVIRONMENT.md "Python CV env"): $PYTHON when set (the Docker image sets /opt/venv/bin/python), else
# this checkout's .venv, else the main checkout's .venv (from a git worktree), else python3.
# pipeline/run.py (PY) and scripts/golden.py follow the same order.
PY=${PYTHON:-}
if [[ -z $PY ]]; then
  PY=python3
  py_main=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null | xargs -r dirname)
  for p in .venv/bin/python "${py_main:-.}/.venv/bin/python"; do [[ -x "$p" ]] && { PY=$p; break; }; done
fi
