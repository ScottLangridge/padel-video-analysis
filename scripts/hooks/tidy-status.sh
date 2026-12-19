#!/usr/bin/env bash
# Claude Code hook (.claude/settings.json): keeps "tidy little and often" (AGENTS.md) from being forgotten.
#   tidy-status.sh start   SessionStart: print the commits since the tidy-checkpoint tag and any open MUST-READ
#                          notes; Claude Code adds this text to the session's context.
#   tidy-status.sh stop    Stop: when a MUST-READ note is open, or more than DUE commits are past the tag, show the
#                          user a one-line reminder (JSON systemMessage). Never blocks.
set -u
cd "$(dirname "$0")/../.." || exit 0
DUE=10
mode=${1:-start}

if git rev-parse -q --verify refs/tags/tidy-checkpoint >/dev/null; then
  n=$(git rev-list --count tidy-checkpoint..HEAD)
  since="$n commit(s) since the tidy-checkpoint tag"
else
  n=-1
  since="no tidy-checkpoint tag (create it after the next tidy slice: git tag -f tidy-checkpoint HEAD)"
fi
mapfile -t notes < <(ls meta/scratch/*-MUST-READ-IF-LEFT-UNCOMMITTED* 2>/dev/null)

if [[ $mode == start ]]; then
  echo "Tidy status: $since. A tidy slice is due after $DUE (AGENTS.md \"Tidy little and often\", meta/TIDY_CHECKLIST.md)."
  echo "Work on a branch; main only advances by a reviewed --no-ff merge (AGENTS.md \"Branches and review\")."
  [[ $(git config --get core.hooksPath) == scripts/git-hooks ]] ||
    echo "The git hooks are not active in this clone: git config core.hooksPath scripts/git-hooks (meta/ENVIRONMENT.md)."
  for f in "${notes[@]}"; do
    echo "OPEN MUST-READ NOTE: $f. Read it, alert Scott and wait for his answer before doing anything else."
  done
  exit 0
fi

msg=""
(( ${#notes[@]} )) && msg="Open MUST-READ note: ${notes[0]}. "
(( n > DUE )) && msg+="Tidy slice due: $since (meta/TIDY_CHECKLIST.md)."
[[ -n $msg ]] && printf '{"systemMessage": %s}\n' "$(printf '%s' "$msg" | python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))')"
exit 0
