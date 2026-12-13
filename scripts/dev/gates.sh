#!/usr/bin/env bash
# Run every local check for this repo, and record a pass that a push can be checked against.
#
#   scripts/dev/gates.sh [BASE]          run the checks this commit needs (BASE defaults to origin/main)
#   scripts/dev/gates.sh --check [REV]   exit 0 if REV (default HEAD) has a recorded pass
#   scripts/dev/gates.sh --show [REV]    print REV's record, to paste into a PR's test plan
#
# This script, not the person or agent running it, decides whether a check passed:
# each check's exit status is read here, so a pipe such as `pytest | tail` can't hide
# a failure. A pass is stored under the commit's tree hash (its exact content) in
# .git/gates/, which is never pushed and is shared by every worktree.
#
# A commit that only adds or edits documentation (DOCS below) since content that
# already passed runs only the checks marked "always".
#
# Exit codes: 0 passed (or already recorded), 1 a check failed or no record,
#             2 the checks could not run; treat 2 as "not checked", never as clean.
#
# Works in Git Bash on Windows, macOS's bash 3.2 and Linux. Set PYTHON to choose the
# interpreter (default: python). Edit only the CHECKS section.
set -u

PY="${PYTHON:-python}"

# ---------------------------------------------------------------------- CHECKS
# check NAME always|full 'COMMAND' ['REGEX the output must contain']
# Commands run from the repo root under `bash -o pipefail`.
run_checks() {
  check synthetic-data full \
    "$PY scripts/make_synthetic_data.py >/dev/null && git diff --exit-code --stat -- 'data/synthetic/*/ground_truth.json' data/synthetic/edc_export.csv; s=\$?; git checkout -q -- data/synthetic; exit \$s"
  check tests full "$PY -m pytest -q" '[0-9]+ passed'
  check smoke full \
    "out=\$(mktemp -d) && $PY -m cwqc.cli --mock --out \"\$out\" && test -n \"\$(ls -A \"\$out\")\"; s=\$?; rm -rf \"\$out\"; exit \$s"
}
# Paths (extended regex) that count as documentation. Deletions and renames never do.
DOCS='^docs/|^[^/]+\.md$|^\.github/[^/]+\.md$|^data/[^/]+/README\.md$'
# ----------------------------------------------------------------------------

fail_to_run() { echo "gates: $*" >&2; exit 2; }

git rev-parse --git-dir >/dev/null 2>&1 || fail_to_run "not inside a git repository"
root="$(git rev-parse --show-toplevel)"
cd "$root" || fail_to_run "cannot enter $root"
store="$(cd "$(git rev-parse --git-common-dir)" && pwd)/gates"

tree() { git rev-parse --verify --quiet "$1^{tree}"; }

case "${1:-}" in
  --check|--show)
    rev="${2:-HEAD}"
    t="$(tree "$rev")" || fail_to_run "no such commit: $rev"
    if [ -f "$store/$t" ]; then
      [ "$1" = --show ] && cat "$store/$t"
      exit 0
    fi
    echo "gates: $(git rev-parse --short "$rev") has no recorded pass; run scripts/dev/gates.sh" >&2
    exit 1 ;;
  -h|--help) sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
esac

BASE="${1:-origin/main}"
git rev-parse --verify --quiet "$BASE^{commit}" >/dev/null || fail_to_run "no such base: $BASE"

if [ -n "$(git status --porcelain --untracked-files=all)" ]; then
  echo "gates: commit or remove these first, so the checks test exactly what will be pushed:" >&2
  git status --short >&2
  exit 2
fi

head="$(git rev-parse HEAD)"
t="$(tree HEAD)"
if [ -f "$store/$t" ]; then
  echo "gates: this content already passed:"; cat "$store/$t"; exit 0
fi

# Docs-only? Compare with the nearest earlier commit on this branch that passed,
# or else with the point where the branch left BASE.
fork="$(git merge-base "$BASE" HEAD)" || fail_to_run "no common history with $BASE"
since="$fork"
for c in $(git rev-list --first-parent "$fork..HEAD^" 2>/dev/null); do
  if [ -f "$store/$(tree "$c")" ]; then since="$c"; break; fi
done
scope=full
changes="$(git diff --name-status "$since" HEAD)"
if [ -n "$changes" ] && ! printf '%s\n' "$changes" | grep -Ev "^[AM]	" | grep -q . \
   && ! printf '%s\n' "$changes" | cut -f2 | grep -Evq "$DOCS"; then
  scope=docs-only
fi
echo "gates: $(git rev-parse --short HEAD), $scope change since $(git rev-parse --short "$since")"

logs="$(mktemp -d)" || fail_to_run "cannot make a temp folder"
passed=""
check() {
  name="$1"; when="$2"; cmd="$3"; must="${4:-}"
  if [ "$scope" = docs-only ] && [ "$when" != always ]; then return 0; fi
  echo "gates: [$name] running"
  bash -o pipefail -c "$cmd" >"$logs/$name.log" 2>&1
  status=$?
  tail -n 8 "$logs/$name.log"
  if [ "$status" -ne 0 ]; then
    echo "gates: [$name] FAILED (exit $status). Full log: $logs/$name.log" >&2; exit 1
  fi
  if [ -n "$must" ] && ! grep -Eq "$must" "$logs/$name.log"; then
    echo "gates: [$name] exited 0 but never printed /$must/, so it may have run nothing. Log: $logs/$name.log" >&2; exit 1
  fi
  last="$(grep -v '^[[:space:]]*$' "$logs/$name.log" | tail -n 1)"
  passed="$passed$name: passed${last:+ ($last)}
"
}
run_checks

if [ "$(git rev-parse HEAD)" != "$head" ] || [ -n "$(git status --porcelain --untracked-files=all)" ]; then
  echo "gates: the commit or the files changed while the checks ran; nothing recorded." >&2
  git status --short >&2
  exit 1
fi

mkdir -p "$store" || fail_to_run "cannot create $store"
{
  echo "commit: $head"
  echo "tree:   $t"
  echo "base:   $BASE at $(git rev-parse --short "$fork")"
  echo "scope:  $scope"
  echo "when:   $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  printf '%s' "$passed"
} >"$store/$t"
rm -rf "$logs"
echo "gates: passed and recorded."
