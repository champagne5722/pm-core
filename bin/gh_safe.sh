#!/usr/bin/env bash
# gh_safe.sh <owner|owner/repo|url> -- <gh/git write command...>
# sensationsprint/*: switch to Kawato-Miles, guard re-verifies, run, always switch back to champagne5722.
# champagne5722/*:   active must already be champagne5722, otherwise refuse (exit 3).
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
GUARD="$HERE/../playbook-core/bin/gh_account_guard.py"
[ -f "$GUARD" ] || GUARD="$HERE/../pm-gate/bin/gh_account_guard.py"
if [ $# -lt 3 ] || [ "$2" != "--" ]; then echo "usage: gh_safe.sh <target> -- <cmd...>" >&2; exit 2; fi
target="$1"; shift 2
owner="$target"; owner="${owner#https://github.com/}"; owner="${owner%%/*}"; owner="${owner,,}"
if [ "$owner" = "sensationsprint" ]; then
  gh auth switch --user Kawato-Miles >/dev/null 2>&1 || { echo "cannot switch to Kawato-Miles" >&2; exit 3; }
  trap 'gh auth switch --user champagne5722 >/dev/null 2>&1' EXIT
  python3 "$GUARD" run "$target" -- "$@"
  exit $?
fi
exec python3 "$GUARD" run "$target" -- "$@"
