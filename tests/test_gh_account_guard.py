"""Account-owner guard tests. Synthetic owners and accounts only; a fake `gh` on PATH means no real account is touched."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "pm-gate" / "bin"
GUARD = BIN / "gh_account_guard.py"
SAFE = ROOT / "bin" / "gh_safe.sh"
PUSH = ROOT / "bin" / "git_pre_push_guard.sh"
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

# fake ssh: `ssh -G <alias>` resolves one alias to github.com and never touches the network or the real ssh config
FAKE_SSH = r'''#!/usr/bin/env bash
for h in "$@"; do :; done
if [ "$h" = gh-work-alias ]; then echo "hostname github.com"; else echo "hostname $h"; fi
'''


class GuardEnv:
    """Temp HOME + fake gh. `config` is where the rules file goes: 'env', 'home', 'flag', or None for no rules."""

    def __init__(self, active, config="env", rules=RULES):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        (d / "gh").write_text(FAKE_GH)
        (d / "gh").chmod(0o755)
        (d / "ssh").write_text(FAKE_SSH)
        (d / "ssh").chmod(0o755)
        (d / "state").write_text(active + "\n")
        (d / "home").mkdir()
        self.d = d
        self.env = dict(os.environ, PATH=f"{d}:{os.environ['PATH']}", HOME=str(d / "home"),
                        FAKE_GH_STATE=str(d / "state"), FAKE_GH_LOG=str(d / "log"))
        self.env.pop(g.ENV_CONFIG, None)
        for k in [k for k in self.env if k.startswith("GIT_")]:
            del self.env[k]
        self.repo = d / "repo"
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True, env=self.env)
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

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, env=self.env, capture_output=True, text=True)

    def check_push(self, *args):
        return subprocess.run(["python3", str(GUARD), *self.flag, "check-push", *args], cwd=self.repo, env=self.env, capture_output=True, text=True)

    def hook(self, *args):
        return subprocess.run([str(PUSH), *args], cwd=self.repo, env=self.env, capture_output=True, text=True)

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


def org_remotes():
    r = "acme-org/internal-spec"
    return [r, f"https://github.com/{r}", f"https://github.com/{r}.git", f"https://GitHub.com/{r}.git", f"https://work-user@github.com/{r}.git",
            f"https://work-user:s3cr@t@github.com/{r}.git", f"https://github.com:443/{r}.git", f"ssh://git@github.com/{r}.git", f"ssh://git@github.com:22/{r}.git",
            f"ssh://git@ssh.github.com:443/{r}.git", f"git@github.com:{r}.git", f"github.com:{r}.git", f"git@github.com:/{r}.git",
            f"git@gh-work-alias:{r}.git", f"ssh://gh-work-alias/{r}.git"]


class TestCheckPush(GuardCase):
    def test_every_github_remote_form_is_checked(self):
        ok, bad = self.env("work-user"), self.env("personal-user")
        for url in org_remotes():
            p = ok.check_push(url)
            self.assertEqual(p.returncode, 0, f"{url}: {p.stderr}")
            self.assertIn("ACCOUNT-GUARD-OK", p.stdout, url)
            p = bad.check_push(url)
            self.assertEqual(p.returncode, 3, url)
            self.assertIn("ACCOUNT-GUARD-MISMATCH", p.stderr, url)

    def test_url_credentials_are_never_printed(self):
        for active in ("work-user", "personal-user"):
            p = self.env(active).check_push("https://work-user:s3cret@github.com/acme-org/internal-spec.git")
            self.assertNotIn("s3cret", p.stdout + p.stderr)

    def test_unknown_owner_missing_config_and_no_login_fail_closed(self):
        p = self.env("personal-user").check_push("git@github.com:someone-else/repo.git")
        self.assertEqual((p.returncode, "ACCOUNT-GUARD-UNKNOWN-OWNER" in p.stderr), (3, True))
        p = self.env("personal-user", config=None).check_push("git@github.com:personal-user/demo-app.git")
        self.assertEqual((p.returncode, "ACCOUNT-GUARD-NO-CONFIG" in p.stderr), (3, True))
        self.assertEqual(self.env("").check_push("personal-user/demo-app").returncode, 3)

    def test_unparseable_target_fails_closed(self):
        e = self.env("personal-user")
        for bad in ("", "https://github.com/", "https://", "git@github.com:"):
            self.assertEqual(e.check_push(bad).returncode, 3, repr(bad))

    def test_missing_gh_is_refused_without_a_traceback(self):
        e = self.env("personal-user")
        tools = e.d / "tools"
        tools.mkdir()
        (tools / "git").symlink_to(shutil.which("git"))
        e.env["PATH"] = str(tools)
        p = subprocess.run([sys.executable, str(GUARD), "check-push", "personal-user/demo-app"], env=e.env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    def test_other_hosts_are_ignored_even_without_config(self):
        for config in ("env", None):
            e = self.env("work-user", config=config)
            for url in ("https://gitlab.com/personal-user/demo-app.git", "git@gitlab.com:personal-user/demo-app.git", "https://github.com.example.com/personal-user/x",
                        "https://github.com@example.com/personal-user/x", "/srv/git/demo.git", "../demo.git", "file:///srv/git/demo.git"):
                p = e.check_push(url)
                self.assertEqual(p.returncode, 0, f"{url}: {p.stderr}")
                self.assertIn("ACCOUNT-GUARD-SKIP", p.stdout, url)


class TestPushEmail(GuardCase):
    URL = "git@github.com:acme-org/internal-spec.git"

    def push(self, email, **keys):
        e = self.env("work-user", rules=dict(RULES, **keys))
        if email:
            e.git("config", "user.email", email)
        return e.check_push(self.URL)

    def test_expected_git_email(self):
        self.assertEqual(self.push("work@example.com", expected_git_email="Work@example.com").returncode, 0)
        for email in ("me@example.com", ""):
            p = self.push(email, expected_git_email="work@example.com")
            self.assertEqual(p.returncode, 3, repr(email))
            self.assertIn("ACCOUNT-GUARD-EMAIL-MISMATCH", p.stderr)

    def test_email_map_by_owner_then_account_then_single_value(self):
        for emails in ({"Acme-Org": "work@example.com", "work-user": "other@example.com"}, {"work-user": "work@example.com"}):
            self.assertEqual(self.push("work@example.com", git_emails=emails, expected_git_email="me@example.com").returncode, 0, emails)
            self.assertEqual(self.push("me@example.com", git_emails=emails, expected_git_email="me@example.com").returncode, 3, emails)
        self.assertEqual(self.push("work@example.com", git_emails={"personal-user": "me@example.com"}, expected_git_email="work@example.com").returncode, 0)

    def test_no_email_rule_means_no_email_check(self):
        self.assertEqual(self.push("anything@example.com").returncode, 0)
        self.assertEqual(self.push("anything@example.com", git_emails={"personal-user": "me@example.com"}).returncode, 0)

    def test_malformed_email_rules_fail_closed(self):
        for keys in ({"expected_git_email": 5}, {"git_emails": []}, {"git_emails": {"acme-org": 5}}, {"git_emails": {"acme-org": ""}}):
            p = self.push("work@example.com", **keys)
            self.assertEqual((p.returncode, "ACCOUNT-GUARD-BAD-CONFIG" in p.stderr), (3, True), keys)


class TestPrePushWrapper(GuardCase):
    URL = "https://github.com/acme-org/internal-spec.git"

    def test_wrapper_is_executable_and_uses_the_url_argument(self):
        self.assertTrue(os.access(PUSH, os.X_OK))
        self.assertEqual(self.env("work-user").hook("origin", self.URL).returncode, 0)
        p = self.env("personal-user").hook("origin", self.URL)
        self.assertEqual((p.returncode, "ACCOUNT-GUARD-MISMATCH" in p.stderr), (3, True))

    def test_empty_url_falls_back_to_the_named_remote(self):
        for args in (("origin", ""), ("origin",)):
            e = self.env("personal-user")
            e.git("remote", "add", "origin", self.URL)
            p = e.hook(*args)
            self.assertEqual((p.returncode, "ACCOUNT-GUARD-MISMATCH" in p.stderr), (3, True), p.stderr)

    def test_unresolvable_remote_fails_closed(self):
        for args in ((), ("origin",), ("nope", "")):
            self.assertEqual(self.env("work-user").hook(*args).returncode, 3, args)

    def test_non_github_remote_is_ignored(self):
        p = self.env("personal-user", config=None).hook("origin", "https://gitlab.com/acme-org/x.git")
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_real_git_push_is_stopped_before_anything_is_sent(self):
        for active, code in (("personal-user", 1), ("work-user", 0)):
            e = self.env(active)
            bare = e.d / "bare.git"
            subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True, env=e.env)
            hooks = e.repo / ".githooks"
            hooks.mkdir()
            # The real remote is a local folder; the hook is handed a synthetic GitHub URL instead.
            (hooks / "pre-push").write_text(f'#!/usr/bin/env bash\nexec "{PUSH}" "$1" "{self.URL}"\n')
            (hooks / "pre-push").chmod(0o755)
            for args in (("config", "core.hooksPath", ".githooks"), ("config", "user.name", "tester"), ("config", "user.email", "work@example.com"),
                         ("commit", "-q", "--allow-empty", "-m", "x"), ("remote", "add", "origin", str(bare))):
                self.assertEqual(e.git(*args).returncode, 0, args)
            p = e.git("push", "origin", "HEAD:refs/heads/main")
            self.assertEqual(p.returncode, code, p.stderr)
            refs = subprocess.run(["git", "-C", str(bare), "for-each-ref"], capture_output=True, text=True, env=e.env).stdout
            self.assertEqual(bool(refs), code == 0)


class TestNoRealIdentitiesInGuard(unittest.TestCase):
    def test_guard_sources_hold_only_synthetic_names(self):
        allowed = {"personal-user", "work-user", "acme-org", "Acme-Org", "someone-else", "only-home", "only-env", "only-flag"}
        for p in (GUARD, SAFE, PUSH, Path(__file__)):
            text = p.read_text(encoding="utf-8")
            owners = set(re.findall(r"github\.com(?::\d+/|[/:](?!\d+/))([A-Za-z0-9-]+)/", text))
            owners |= set(re.findall(r"[\"']([A-Za-z0-9-]+)/(?:demo-app|internal-spec|repo|x)\b", text))
            self.assertLessEqual(owners, allowed, p.name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
