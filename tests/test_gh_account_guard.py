"""Account-owner guard tests. Synthetic owners and accounts only; a fake `gh` on PATH means no real account is touched."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "pm-gate" / "bin"
GUARD = BIN / "gh_account_guard.py"
SAFE = ROOT / "bin" / "gh_safe.sh"
sys.path.insert(0, str(BIN))
import gh_account_guard as g  # noqa: E402

RULES = {"default_account": "personal-user", "owners": {"personal-user": "personal-user", "acme-org": "work-user"}}
OWNERS = {"personal-user": "personal-user", "acme-org": "work-user"}

FAKE_GH = r'''#!/usr/bin/env bash
# fake gh: state file holds the active account
S="$FAKE_GH_STATE"
if [ "$1" = api ] && [ "$2" = user ]; then cat "$S"; exit 0; fi
if [ "$1" = auth ] && [ "$2" = switch ]; then echo "$4" > "$S"; exit 0; fi
if [ "$1" = WRITE ]; then echo "WRITE by $(cat "$S") to $2" >> "$FAKE_GH_LOG"; exit 0; fi
exit 1
'''


class GuardEnv:
    """Temp HOME + fake gh. `config` is where the rules file goes: 'env', 'home', 'flag', or None for no rules."""

    def __init__(self, active, config="env", rules=RULES):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        (d / "gh").write_text(FAKE_GH)
        (d / "gh").chmod(0o755)
        (d / "state").write_text(active + "\n")
        (d / "home").mkdir()
        self.d = d
        self.env = dict(os.environ, PATH=f"{d}:{os.environ['PATH']}", HOME=str(d / "home"),
                        FAKE_GH_STATE=str(d / "state"), FAKE_GH_LOG=str(d / "log"))
        self.env.pop(g.ENV_CONFIG, None)
        self.flag = []
        text = rules if isinstance(rules, str) else json.dumps(rules)
        if config == "env":
            (d / "rules.json").write_text(text)
            self.env[g.ENV_CONFIG] = str(d / "rules.json")
        elif config == "home":
            (d / "home" / ".config" / "pm-core").mkdir(parents=True)
            (d / "home" / ".config" / "pm-core" / "accounts.json").write_text(text)
        elif config == "flag":
            (d / "flag-rules.json").write_text(text)
            self.flag = ["--config", str(d / "flag-rules.json")]

    @property
    def active(self):
        return (self.d / "state").read_text().strip()

    @property
    def writes(self):
        p = self.d / "log"
        return p.read_text().splitlines() if p.exists() else []

    def guard(self, *args):
        return subprocess.run(["python3", str(GUARD), *self.flag, *args], env=self.env, capture_output=True, text=True)

    def safe(self, *args):
        return subprocess.run(["bash", str(SAFE), *args], env=self.env, capture_output=True, text=True)

    def close(self):
        self.tmp.cleanup()


class TestRuleMatching(unittest.TestCase):
    def pure(self, target, active):
        return g.check(target, OWNERS, active=active)[0]

    def test_match_personal_owner_in_every_target_form(self):
        for t in ["personal-user", "personal-user/demo-app", "https://github.com/personal-user/demo-app.git", "git@github.com:personal-user/demo-app.git"]:
            self.assertTrue(self.pure(t, "personal-user"), t)

    def test_match_org_owner_case_insensitive(self):
        self.assertTrue(self.pure("acme-org/internal-spec", "work-user"))
        self.assertTrue(self.pure("https://github.com/Acme-Org/internal-spec", "Work-User"))

    def test_mismatch_refused_both_ways(self):
        self.assertFalse(self.pure("personal-user/demo-app", "work-user"))
        self.assertFalse(self.pure("acme-org/internal-spec", "personal-user"))

    def test_unknown_owner_and_no_account_fail_closed(self):
        ok, msg = g.check("someone-else/repo", OWNERS, active="personal-user")
        self.assertFalse(ok)
        self.assertIn("ACCOUNT-GUARD-UNKNOWN-OWNER", msg)
        self.assertFalse(self.pure("personal-user/demo-app", ""))

    def test_empty_rules_refuse_everything(self):
        self.assertFalse(g.check("personal-user/demo-app", {}, active="personal-user")[0])


class GuardCase(unittest.TestCase):
    def env(self, *a, **kw):
        e = GuardEnv(*a, **kw)
        self.addCleanup(e.close)
        return e


class TestConfigLoading(GuardCase):
    def test_no_config_fails_closed_with_exit_3_before_any_write(self):
        e = self.env("personal-user", config=None)
        for p in (e.guard("check", "personal-user/demo-app"), e.guard("run", "personal-user/demo-app", "--", "gh", "WRITE", "x"), e.safe("personal-user/demo-app", "--", "gh", "WRITE", "x")):
            self.assertEqual(p.returncode, 3, p.stderr)
            self.assertIn("ACCOUNT-GUARD-NO-CONFIG", p.stderr)
        self.assertEqual(e.writes, [])

    def test_config_found_via_env_home_default_and_flag(self):
        for where in ("env", "home", "flag"):
            e = self.env("personal-user", config=where)
            p = e.guard("check", "personal-user/demo-app")
            self.assertEqual(p.returncode, 0, f"{where}: {p.stderr}")
            self.assertIn("ACCOUNT-GUARD-OK", p.stdout)

    def test_flag_beats_env_beats_home(self):
        e = self.env("personal-user", config="home", rules={"owners": {"only-home": "personal-user"}})
        (e.d / "rules.json").write_text(json.dumps({"owners": {"only-env": "personal-user"}}))
        e.env[g.ENV_CONFIG] = str(e.d / "rules.json")
        self.assertEqual(e.guard("check", "only-env/x").returncode, 0)
        self.assertEqual(e.guard("check", "only-home/x").returncode, 3)
        (e.d / "flag.json").write_text(json.dumps({"owners": {"only-flag": "personal-user"}}))
        self.assertEqual(e.guard("--config", str(e.d / "flag.json"), "check", "only-flag/x").returncode, 0)
        self.assertEqual(e.guard("check", "only-env/x", "--config", str(e.d / "flag.json")).returncode, 3)

    def test_malformed_or_empty_config_fails_closed(self):
        for bad in ("not json", "[]", "{}", '{"owners": {}}', '{"owners": {"acme-org": 5}}', '{"owners": {"a": "b"}, "default_account": 1}'):
            e = self.env("personal-user", rules=bad)
            p = e.guard("check", "personal-user/demo-app")
            self.assertEqual(p.returncode, 3, bad)
            self.assertIn("ACCOUNT-GUARD-BAD-CONFIG", p.stderr, bad)

    def test_owner_without_rule_exits_3(self):
        e = self.env("personal-user")
        p = e.guard("run", "someone-else/repo", "--", "gh", "WRITE", "someone-else/repo")
        self.assertEqual(p.returncode, 3)
        self.assertIn("ACCOUNT-GUARD-UNKNOWN-OWNER", p.stderr)
        self.assertEqual(e.writes, [])

    def test_usage_errors_exit_2(self):
        e = self.env("personal-user")
        for args in ((), ("bogus",), ("check",), ("run", "personal-user/demo-app"), ("check", "x", "--config")):
            self.assertEqual(e.guard(*args).returncode, 2, args)

    def test_active_needs_no_config(self):
        e = self.env("work-user", config=None)
        p = e.guard("active")
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "work-user"))


class TestRunAndWrapper(GuardCase):
    def test_run_refuses_mismatch_before_write_and_never_switches(self):
        e = self.env("work-user")
        p = e.guard("run", "personal-user/demo-app", "--", "gh", "WRITE", "personal-user/demo-app")
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertIn("ACCOUNT-GUARD-MISMATCH", p.stderr)
        self.assertEqual((e.writes, e.active), ([], "work-user"))

    def test_run_allows_match_and_returns_command_exit_code(self):
        e = self.env("personal-user")
        p = e.guard("run", "personal-user/demo-app", "--", "gh", "WRITE", "personal-user/demo-app")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(e.writes, ["WRITE by personal-user to personal-user/demo-app"])
        self.assertEqual(e.guard("run", "personal-user/demo-app", "--", "gh", "unknown-subcommand").returncode, 1)

    def test_plain_run_does_not_switch_for_org_owner(self):
        e = self.env("personal-user")
        p = e.guard("run", "acme-org/internal-spec", "--", "gh", "WRITE", "acme-org/internal-spec")
        self.assertEqual((p.returncode, e.writes, e.active), (3, [], "personal-user"))

    def test_safe_wrapper_switches_for_org_owner_and_restores_default(self):
        e = self.env("personal-user")
        p = e.safe("acme-org/internal-spec", "--", "gh", "WRITE", "acme-org/internal-spec")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(e.writes, ["WRITE by work-user to acme-org/internal-spec"])
        self.assertEqual(e.active, "personal-user")
        self.assertIn("ACCOUNT-GUARD-RESTORE", p.stderr)

    def test_safe_wrapper_restores_default_even_when_command_fails(self):
        e = self.env("personal-user")
        p = e.safe("acme-org/internal-spec", "--", "gh", "unknown-subcommand")
        self.assertEqual((p.returncode, e.active), (1, "personal-user"))

    def test_safe_wrapper_refuses_default_owner_when_other_account_active(self):
        e = self.env("work-user")
        p = e.safe("personal-user/demo-app", "--", "gh", "WRITE", "personal-user/demo-app")
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertEqual((e.writes, e.active), ([], "work-user"))

    def test_safe_wrapper_usage_error(self):
        e = self.env("personal-user")
        self.assertEqual(e.safe("personal-user/demo-app", "gh", "WRITE").returncode, 2)


class TestNoRealIdentitiesInGuard(unittest.TestCase):
    def test_guard_sources_hold_only_synthetic_names(self):
        allowed = {"personal-user", "work-user", "acme-org", "Acme-Org", "someone-else", "only-home", "only-env", "only-flag"}
        for p in (GUARD, SAFE, Path(__file__)):
            text = p.read_text(encoding="utf-8")
            owners = set(re.findall(r"github\.com[/:]([A-Za-z0-9-]+)/", text))
            owners |= set(re.findall(r"[\"']([A-Za-z0-9-]+)/(?:demo-app|internal-spec|repo|x)\b", text))
            self.assertLessEqual(owners, allowed, p.name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
