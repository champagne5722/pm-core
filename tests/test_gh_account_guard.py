"""Account-owner guard tests. Uses a fake `gh` on PATH so no real account is switched."""
import os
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


FAKE_GH = r'''#!/usr/bin/env bash
# fake gh: state file holds the active account
S="$FAKE_GH_STATE"
if [ "$1" = api ] && [ "$2" = user ]; then cat "$S"; exit 0; fi
if [ "$1" = auth ] && [ "$2" = switch ]; then echo "$4" > "$S"; exit 0; fi
if [ "$1" = WRITE ]; then echo "WRITE by $(cat "$S") to $2" >> "$FAKE_GH_LOG"; exit 0; fi
exit 1
'''


class GuardEnv:
    def __init__(self, active):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        (d / "gh").write_text(FAKE_GH)
        (d / "gh").chmod(0o755)
        (d / "state").write_text(active + "\n")
        self.d = d
        self.env = dict(os.environ, PATH=f"{d}:{os.environ['PATH']}", FAKE_GH_STATE=str(d / "state"), FAKE_GH_LOG=str(d / "log"))

    @property
    def active(self):
        return (self.d / "state").read_text().strip()

    @property
    def writes(self):
        p = self.d / "log"
        return p.read_text().splitlines() if p.exists() else []

    def run(self, *args):
        return subprocess.run(list(args), env=self.env, capture_output=True, text=True)

    def close(self):
        self.tmp.cleanup()


class TestAccountGuard(unittest.TestCase):
    def pure(self, target, active):
        return g.check(target, active=active)[0]

    def test_match_champagne5722(self):
        for t in ["champagne5722", "champagne5722/rent-poc", "https://github.com/champagne5722/pm-core.git", "git@github.com:champagne5722/pm-core.git"]:
            self.assertTrue(self.pure(t, "champagne5722"), t)

    def test_match_sensationsprint(self):
        self.assertTrue(self.pure("sensationsprint/erp-spec", "Kawato-Miles"))
        self.assertTrue(self.pure("https://github.com/sensationsprint/erp-spec", "kawato-miles"))

    def test_mismatch_champagne_repo_with_kawato_refused(self):
        self.assertFalse(self.pure("champagne5722/pm-core", "Kawato-Miles"))

    def test_mismatch_sensationsprint_repo_with_champagne_refused(self):
        self.assertFalse(self.pure("sensationsprint/erp-spec", "champagne5722"))

    def test_unknown_owner_and_no_account_fail_closed(self):
        self.assertFalse(self.pure("someone-else/repo", "champagne5722"))
        self.assertFalse(self.pure("champagne5722/pm-core", ""))

    def test_cli_refuses_mismatch_before_write(self):
        e = GuardEnv("Kawato-Miles")
        try:
            p = e.run("python3", str(GUARD), "run", "champagne5722/rent-poc", "--", "gh", "WRITE", "champagne5722/rent-poc")
            self.assertEqual(p.returncode, 3, p.stderr)
            self.assertIn("ACCOUNT-GUARD-MISMATCH", p.stderr)
            self.assertEqual(e.writes, [])
            self.assertEqual(e.active, "Kawato-Miles")
        finally:
            e.close()

    def test_cli_allows_match(self):
        e = GuardEnv("champagne5722")
        try:
            p = e.run("python3", str(GUARD), "run", "champagne5722/rent-poc", "--", "gh", "WRITE", "champagne5722/rent-poc")
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(e.writes, ["WRITE by champagne5722 to champagne5722/rent-poc"])
        finally:
            e.close()

    def test_safe_wrapper_sensationsprint_switches_and_restores(self):
        e = GuardEnv("champagne5722")
        try:
            p = e.run("bash", str(SAFE), "sensationsprint/erp-spec", "--", "gh", "WRITE", "sensationsprint/erp-spec")
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(e.writes, ["WRITE by Kawato-Miles to sensationsprint/erp-spec"])
            self.assertEqual(e.active, "champagne5722")
        finally:
            e.close()

    def test_safe_wrapper_champagne_refuses_when_kawato_active(self):
        e = GuardEnv("Kawato-Miles")
        try:
            p = e.run("bash", str(SAFE), "champagne5722/pm-core", "--", "gh", "WRITE", "champagne5722/pm-core")
            self.assertEqual(p.returncode, 3, p.stderr)
            self.assertEqual(e.writes, [])
        finally:
            e.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
