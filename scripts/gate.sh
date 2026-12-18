#!/usr/bin/env bash
# Every regression gate in one command (AGENTS.md "Regression gates"). Exit 0 only when all of them pass.
#   scripts/gate.sh                 clean tree, test.sh, golden check, UI check, Astra cache check
#   scripts/gate.sh --allow-dirty   the same on an uncommitted tree (a trial run: the result does not count)
#
# Gates, in order (every gate runs even after a failure; a summary table follows):
#   clean   `git status --porcelain` shows nothing modified or untracked. meta/scratch/* is only a warning
#           (a *-MUST-READ-IF-LEFT-UNCOMMITTED* note there must be read first: AGENTS.md "Start here").
#   test    scripts/test.sh (every suite, incl. the structural fitness tests in tests/structure/, and ruff).
#   golden  scripts/golden.sh check (docs/PIPELINE.md "Golden regression check").
#   ui      node scripts/ui-snapshots.mjs check (docs/WEB.md "UI regression snapshots").
#   astra   tests/pipeline/test_astra_cache.py --check on a copy of the snapshot (zero credits).
#
# Baselines are only read; they default to this repo's work/golden (in a worktree whose work/ is a symlink
# to the main checkout's, that is the main checkout's baseline). Outputs go to a fresh temp dir (removed
# when every gate passes, kept for inspection otherwise). Environment overrides:
#   GOLDEN_REF (default work/golden)   UI_REF (default work/golden/ui/baseline)
#   ASTRA_SNAPSHOT (default work/golden/astra_snapshot.json)
#   GATE_OUT (default: mktemp -d; then kept), GOLDEN_OUT (default $GATE_OUT/golden), UI_OUT ($GATE_OUT/ui)
# Baselines are never re-recorded here: that is a deliberate separate step (AGENTS.md "Regression gates").
set -u
cd "$(dirname "$0")/.."
ROOT=$PWD

allow_dirty=0
for a in "$@"; do
  case "$a" in
    --allow-dirty) allow_dirty=1 ;;
    -h|--help) sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "gate.sh: unknown argument $a (see --help)" >&2; exit 2 ;;
  esac
done

G= R= Y= N=
[[ -t 1 ]] && G=$'\e[32m' R=$'\e[31m' Y=$'\e[33m' N=$'\e[0m'

PY=python3
main=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null | xargs -r dirname)
for p in .venv/bin/python "${main:-.}/.venv/bin/python"; do [[ -x "$p" ]] && { PY=$p; break; }; done

export GOLDEN_REF=${GOLDEN_REF:-$ROOT/work/golden}
export UI_REF=${UI_REF:-$ROOT/work/golden/ui/baseline}
ASTRA_SNAPSHOT=${ASTRA_SNAPSHOT:-$ROOT/work/golden/astra_snapshot.json}
own_out=0
if [[ -z "${GATE_OUT:-}" ]]; then GATE_OUT=$(mktemp -d -t gate.XXXXXX); own_out=1; fi
mkdir -p "$GATE_OUT"
export GOLDEN_OUT=${GOLDEN_OUT:-$GATE_OUT/golden}
export UI_OUT=${UI_OUT:-$GATE_OUT/ui}

names=() results=() secs=()
record() { names+=("$1"); results+=("$2"); secs+=("$3"); }

gate() {  # gate <name> <cmd...>: run, stream the output (also to $GATE_OUT/<name>.log), record the result
  local name=$1; shift
  printf '\n%s== %s ==%s %s\n' "$Y" "$name" "$N" "$*"
  local t0=$SECONDS
  "$@" </dev/null 2>&1 | tee "$GATE_OUT/$name.log"
  local rc=${PIPESTATUS[0]}
  record "$name" "$( ((rc == 0)) && echo PASS || echo "FAIL (exit $rc)")" $((SECONDS - t0))
}

clean_tree() {
  local dirty=() scratch=() line path
  while IFS= read -r line; do
    path=${line:3}
    if [[ "$path" == meta/scratch/* || "$path" == \"meta/scratch/* ]]; then scratch+=("$line"); else dirty+=("$line"); fi
  done < <(git status --porcelain)
  if (( ${#scratch[@]} )); then
    echo "warning: meta/scratch/ has files (not counted; read any *-MUST-READ-IF-LEFT-UNCOMMITTED* note first):"
    printf '  %s\n' "${scratch[@]}"
  fi
  if (( ${#dirty[@]} )); then
    echo "the tree is not clean: commit or remove these, then rerun (the gates must test committed code):"
    printf '  %s\n' "${dirty[@]}"
    (( allow_dirty )) && { echo "(--allow-dirty: reported, not failed; this run does not count as passing the gate)"; return 0; }
    return 1
  fi
  echo "clean: nothing modified or untracked"
}

astra_check() {
  [[ -f "$ASTRA_SNAPSHOT" ]] || { echo "no Astra snapshot at $ASTRA_SNAPSHOT (set ASTRA_SNAPSHOT)"; return 1; }
  # --check writes <snapshot>.current.d next to the snapshot: check a copy so the baseline folder stays untouched
  mkdir -p "$GATE_OUT/astra"
  cp "$ASTRA_SNAPSHOT" "$GATE_OUT/astra/astra_snapshot.json"
  "$PY" tests/pipeline/test_astra_cache.py --check "$GATE_OUT/astra/astra_snapshot.json"
}

echo "gate: outputs in $GATE_OUT"
echo "  GOLDEN_REF=$GOLDEN_REF GOLDEN_OUT=$GOLDEN_OUT"
echo "  UI_REF=$UI_REF UI_OUT=$UI_OUT"
echo "  ASTRA_SNAPSHOT=$ASTRA_SNAPSHOT"

gate clean clean_tree
gate test scripts/test.sh
gate golden scripts/golden.sh check
gate ui node scripts/ui-snapshots.mjs check
gate astra astra_check

echo
printf '%-8s %-16s %6s\n' gate result seconds
failed=0
for i in "${!names[@]}"; do
  c=$G; [[ "${results[$i]}" == PASS ]] || { c=$R; failed=1; }
  printf '%-8s %s%-16s%s %6s\n' "${names[$i]}" "$c" "${results[$i]}" "$N" "${secs[$i]}"
done
if (( failed )); then
  printf '%sgate FAILED%s: logs and outputs kept in %s\n' "$R" "$N" "$GATE_OUT"
  exit 1
fi
(( own_out )) && rm -rf "$GATE_OUT"
if (( allow_dirty )) && [[ -n "$(git status --porcelain | grep -v '^.. "\{0,1\}meta/scratch/')" ]]; then
  printf '%sall gates passed on an uncommitted tree%s (--allow-dirty: commit, then rerun for a result that counts)\n' "$Y" "$N"
else
  printf '%sall gates passed%s\n' "$G" "$N"
fi
