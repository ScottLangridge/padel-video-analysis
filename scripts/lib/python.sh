# Sourced by scripts/{test,gate,golden}.sh from the repo root: sets PY, the Python with the CV requirements
# (meta/ENVIRONMENT.md "Python CV env"): $PYTHON when set (the Docker image sets /opt/venv/bin/python), else
# this checkout's .venv, else the main checkout's .venv (from a git worktree), else python3. Exported as PYTHON,
# so the Python programs these scripts start (run.py via orchestrator/common.py PY, golden.py, the server's /api/status) use the same one.
PY=${PYTHON:-}
if [[ -z $PY ]]; then
  PY=python3
  py_main=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null | xargs -r dirname)
  for p in "$PWD/.venv/bin/python" "${py_main:-$PWD}/.venv/bin/python"; do   # absolute: it is exported
    [[ -x "$p" ]] && { PY=$p; break; }
  done
fi
export PYTHON=$PY
