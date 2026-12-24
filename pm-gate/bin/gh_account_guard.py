#!/usr/bin/env python3
"""gh account-owner guard (stdlib only).

Rule:
  sensationsprint/*  -> active gh account MUST be Kawato-Miles
  champagne5722/*    -> active gh account MUST be champagne5722
  any other owner    -> refused (no rule, fail closed)

Usage:
  gh_account_guard.py check <owner|owner/repo|github-url>   # exit 0 ok, 3 mismatch/unknown
  gh_account_guard.py run   <owner|owner/repo|github-url> -- <cmd...>  # guard, run, restore default
  gh_account_guard.py active                               # print active gh login
"""
from __future__ import annotations

import re
import subprocess
import sys

DEFAULT_ACCOUNT = "champagne5722"
OWNER_ACCOUNT = {
    "champagne5722": "champagne5722",
    "sensationsprint": "Kawato-Miles",
}
EXIT_REFUSED = 3


def owner_of(target: str) -> str:
    t = target.strip()
    m = re.match(r"^(?:https?://github\.com/|git@github\.com:|ssh://git@github\.com/)([^/]+)(?:/.*)?$", t)
    if m:
        t = m.group(1)
    else:
        t = t.split("/", 1)[0]
    return t[:-4] if t.endswith(".git") else t


def active_account() -> str:
    p = subprocess.run(["gh", "api", "user", "--jq", ".login"], capture_output=True, text=True, check=False)
    if p.returncode != 0:
        return ""
    return p.stdout.strip()


def check(target: str, active: str | None = None) -> tuple[bool, str]:
    owner = owner_of(target)
    required = OWNER_ACCOUNT.get(owner.lower())
    if required is None:
        return False, f"ACCOUNT-GUARD-UNKNOWN-OWNER: owner {owner!r} has no account rule; refusing"
    act = active_account() if active is None else active
    # GitHub logins are case-insensitive; compare case-insensitively but require exact account.
    if act.lower() != required.lower():
        return False, (
            f"ACCOUNT-GUARD-MISMATCH: repo owner {owner!r} requires gh account {required!r}, "
            f"active is {act or '<none>'!r}; refusing before any write"
        )
    return True, f"ACCOUNT-GUARD-OK: owner {owner!r} with active gh account {act!r}"


def switch(account: str) -> bool:
    p = subprocess.run(["gh", "auth", "switch", "--user", account], capture_output=True, text=True, check=False)
    return p.returncode == 0


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    mode = argv[0]
    if mode == "active":
        print(active_account())
        return 0
    if mode not in ("check", "run") or len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    target = argv[1]
    ok, msg = check(target)
    print(msg, file=sys.stderr if not ok else sys.stdout)
    if mode == "check":
        return 0 if ok else EXIT_REFUSED
    if not ok:
        return EXIT_REFUSED
    if "--" not in argv:
        print("run mode needs: run <target> -- <cmd...>", file=sys.stderr)
        return 2
    cmd = argv[argv.index("--") + 1:]
    if not cmd:
        return 2
    owner = owner_of(target).lower()
    try:
        return subprocess.run(cmd, check=False).returncode
    finally:
        if owner == "sensationsprint":
            switch(DEFAULT_ACCOUNT)
            print(f"ACCOUNT-GUARD-RESTORE: active gh account is now {active_account()!r}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
