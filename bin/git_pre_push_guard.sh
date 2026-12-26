#!/usr/bin/env bash
# git_pre_push_guard.sh <remote-name> <remote-url>
# Refuses a direct `git push` when the active gh account (or git user.email) does not fit the repo owner.
# Call it from any repo's .githooks/pre-push (enable with: git config core.hooksPath .githooks):
#   /path/to/pm-core/bin/git_pre_push_guard.sh "$@" || exit $?
# Rules come from the local JSON file (see pm-gate/bin/gh_account_guard.py). Non-GitHub remotes are ignored.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
url="${2:-}"
if [ -z "$url" ] && [ -n "${1:-}" ]; then url="$(git remote get-url --push "$1" 2>/dev/null)"; fi
# stdin holds the pushed refs; leave it for the rest of the calling hook.
exec python3 "$HERE/../pm-gate/bin/gh_account_guard.py" check-push "$url" </dev/null
