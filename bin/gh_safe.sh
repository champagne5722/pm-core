#!/usr/bin/env bash
# gh_safe.sh <owner|owner/repo|url> -- <gh/git write command...>
# Thin wrapper around the account guard in --switch mode. Rules come from the local JSON file
# (see pm-gate/bin/gh_account_guard.py); nothing about owners or accounts is stored in this repo.
#   owner needs a non-default account: switch to it, guard verifies, run, always switch back.
#   owner needs the default account:   it must already be active, otherwise refuse (exit 3).
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
if [ $# -lt 3 ] || [ "$2" != "--" ]; then echo "usage: gh_safe.sh <target> -- <cmd...>" >&2; exit 2; fi
target="$1"; shift 2
exec python3 "$HERE/../pm-gate/bin/gh_account_guard.py" run --switch "$target" -- "$@"
