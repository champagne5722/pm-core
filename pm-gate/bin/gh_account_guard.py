#!/usr/bin/env python3
"""gh account-owner guard (stdlib only). Refuses GitHub writes when the active gh account is wrong.

Rules live in a local JSON file, never in this repo:

  {
    "default_account": "personal-user",
    "owners": {"personal-user": "personal-user", "acme-org": "work-user"}
  }

  owners           repo owner -> gh account that MUST be active for writes to that owner
  default_account  account restored after a run that had to switch away from it

Config lookup order: --config <path>, $PM_ACCOUNT_GUARD_CONFIG, ~/.config/pm-core/accounts.json.
No config, unreadable config, or no rule for the owner: refused with exit 3 (fail closed).

Usage:
  gh_account_guard.py [--config <path>] check <owner|owner/repo|github-url>
  gh_account_guard.py [--config <path>] run [--switch] <owner|owner/repo|github-url> -- <cmd...>
  gh_account_guard.py active

  check     exit 0 when the active account matches the owner rule, 3 otherwise
  run       guard first, then run the command; nothing runs on a mismatch
  --switch  when the owner needs a non-default account, switch to it, run, and always switch back;
            owners that need the default account are never switched to (mismatch is refused)
  active    print the active gh login
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

EXIT_USAGE = 2
EXIT_REFUSED = 3
ENV_CONFIG = "PM_ACCOUNT_GUARD_CONFIG"
DEFAULT_CONFIG = Path("~/.config/pm-core/accounts.json")


class GuardConfigError(Exception):
    pass


def config_path(cli_path: str | None = None) -> Path:
    return Path(cli_path or os.environ.get(ENV_CONFIG) or DEFAULT_CONFIG).expanduser()


def load_rules(cli_path: str | None = None) -> tuple[dict[str, str], str]:
    """Returns (lower-cased owner -> required account, default account). Raises GuardConfigError."""
    path = config_path(cli_path)
    if not path.is_file():
        raise GuardConfigError(f"ACCOUNT-GUARD-NO-CONFIG: no rules file at {path}; refusing (set --config or ${ENV_CONFIG})")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GuardConfigError(f"ACCOUNT-GUARD-BAD-CONFIG: {path} is not valid JSON ({exc}); refusing")
    owners = data.get("owners") if isinstance(data, dict) else None
    if not isinstance(owners, dict) or not owners or not all(isinstance(k, str) and isinstance(v, str) and k and v for k, v in owners.items()):
        raise GuardConfigError(f"ACCOUNT-GUARD-BAD-CONFIG: {path} needs a non-empty 'owners' object of owner -> account; refusing")
    default = data.get("default_account", "")
    if not isinstance(default, str):
        raise GuardConfigError(f"ACCOUNT-GUARD-BAD-CONFIG: 'default_account' in {path} must be a string; refusing")
    return {k.lower(): v for k, v in owners.items()}, default


def owner_of(target: str) -> str:
    t = target.strip()
    m = re.match(r"^(?:https?://github\.com/|git@github\.com:|ssh://git@github\.com/)([^/]+)(?:/.*)?$", t)
    t = m.group(1) if m else t.split("/", 1)[0]
    return t[:-4] if t.endswith(".git") else t


def active_account() -> str:
    p = subprocess.run(["gh", "api", "user", "--jq", ".login"], capture_output=True, text=True, check=False)
    return p.stdout.strip() if p.returncode == 0 else ""


def check(target: str, rules: dict[str, str], active: str | None = None) -> tuple[bool, str]:
    owner = owner_of(target)
    required = rules.get(owner.lower())
    if required is None:
        return False, f"ACCOUNT-GUARD-UNKNOWN-OWNER: owner {owner!r} has no account rule; refusing"
    act = active_account() if active is None else active
    # GitHub logins are case-insensitive.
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
    head = argv[: argv.index("--")] if "--" in argv else list(argv)
    cmd = argv[argv.index("--") + 1:] if "--" in argv else []
    cli_config = None
    if "--config" in head:
        i = head.index("--config")
        if i + 1 >= len(head):
            print(__doc__, file=sys.stderr)
            return EXIT_USAGE
        cli_config = head[i + 1]
        del head[i:i + 2]
    auto_switch = "--switch" in head
    head = [a for a in head if a != "--switch"]

    if head == ["active"]:
        print(active_account())
        return 0
    if len(head) != 2 or head[0] not in ("check", "run"):
        print(__doc__, file=sys.stderr)
        return EXIT_USAGE
    mode, target = head
    if mode == "run" and not cmd:
        print("run mode needs: run <target> -- <cmd...>", file=sys.stderr)
        return EXIT_USAGE

    try:
        rules, default = load_rules(cli_config)
    except GuardConfigError as exc:
        print(exc, file=sys.stderr)
        return EXIT_REFUSED

    required = rules.get(owner_of(target).lower())
    switched = False
    if mode == "run" and auto_switch and required and default and required.lower() != default.lower():
        if not switch(required):
            print(f"ACCOUNT-GUARD-SWITCH-FAILED: cannot switch gh to {required!r}; refusing", file=sys.stderr)
            return EXIT_REFUSED
        switched = True
    try:
        ok, msg = check(target, rules)
        print(msg, file=sys.stdout if ok else sys.stderr)
        if not ok:
            return EXIT_REFUSED
        if mode == "check":
            return 0
        return subprocess.run(cmd, check=False).returncode
    finally:
        if switched:
            switch(default)
            print(f"ACCOUNT-GUARD-RESTORE: active gh account is now {active_account()!r}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
