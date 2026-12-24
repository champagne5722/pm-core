"""Regression tests for F6-F10 uncovered by independent zero-context blind audit."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(ROOT / "pm-gate/bin"))
import pm_gate



class TestBlindAuditF6ToF10(unittest.TestCase):
    def test_f6_f7_f8_e2e_cli_with_embedded_pm_playbook_dir(self):
        """F6+F7+F8: Exact CI command `--gate all` runs end-to-end when `_pm_playbook/` is inside repo,
        does NOT self-trigger on `_pm_playbook`, and actually executes config + Gate B + Gate C + CI checks."""
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            # Simulate CI checking out playbook into repo/_pm_playbook
            shutil.copytree(str(ROOT / "pm-gate"), repo / "_pm_playbook" / "pm-gate", ignore=shutil.ignore_patterns("__pycache__"))
            (repo / ".github" / "workflows").mkdir(parents=True)
            shutil.copy(
                str(ROOT / "pm-gate/ci/caller-workflow-template.yml"),
                repo / ".github" / "workflows" / "pm-gate.yml",
            )
            (repo / "project.yaml").write_text(
                "project: clean-demo\nssot_dirs:\n  - docs\nskills:\n  packs:\n    - diagram-design\n  extra: .agents/skills\ngates:\n  pm_report_globs:\n    - reports/*.html\n",
                encoding="utf-8",
            )
            (repo / "docs").mkdir()
            (repo / "docs" / "a.md").write_text("# Clean doc\n", encoding="utf-8")

            # Run exact CI command!
            proc = subprocess.run(
                ["python3", "_pm_playbook/pm-gate/bin/pm_gate.py", "--repo", ".", "--config", "project.yaml", "--gate", "all"],
                cwd=repo, capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, f"CI command failed: {proc.stdout}\n{proc.stderr}")
            res = json.loads(proc.stdout)
            self.assertTrue(res["ok"])
            self.assertEqual(res["gate_b"]["local_path_count"], 0)
            self.assertEqual(res["ci_findings"], [])

            # Now drop a bad PM HTML report (no SVG + tech jargon) -> Gate C MUST fail via `--gate all`!
            (repo / "reports").mkdir()
            (repo / "reports" / "bad.html").write_text("<html><body>webhook OAuth PR</body></html>", encoding="utf-8")
            proc_bad = subprocess.run(
                ["python3", "_pm_playbook/pm-gate/bin/pm_gate.py", "--repo", ".", "--config", "project.yaml", "--gate", "all"],
                cwd=repo, capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc_bad.returncode, 1)
            res_bad = json.loads(proc_bad.stdout)
            self.assertTrue(any("GATE-C" in f for f in res_bad["gate_c"]))

    def test_f9_caller_workflow_zero_deploy_key_for_public_core(self):
        """F9: Zero-secret public core template needs NO PLAYBOOK_DEPLOY_KEY (works on company private repo & public fork PRs)."""
        tpl = Path(str(ROOT / "pm-gate/ci/caller-workflow-template.yml")).read_text(encoding="utf-8")
        self.assertNotIn("PLAYBOOK_DEPLOY_KEY", tpl)
        self.assertEqual(pm_gate.check_ci_workflow_safety(tpl), [])

    def test_f10_no_personal_handles_in_core_and_tight_metric_regex_and_refresh_lock(self):
        """F10: Zero personal workstation usernames in pm_gate.py; '1 個' / 'PASS' rejected as fake metrics; --refresh-lock works."""
        gate_src = Path(str(ROOT / "pm-gate/bin/pm_gate.py")).read_text(encoding="utf-8").lower()
        for leak in ["b-f-03-029", "/users/b-f-", "/users/miles"]:
            self.assertNotIn(leak, gate_src, f"Personal handle {leak} leaked into pm_gate.py")

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "docs").mkdir()
            (repo / "docs" / "ssot.md").write_text("v1\n", encoding="utf-8")
            spec = repo / "spec.md"
            spec.write_text("# 需求\n第 1 個步驟：請盡快優化體驗，PASS 就好。\n" + ("背景補充 " * 15), encoding="utf-8")
            findings = pm_gate.check_gate_a(spec, repo)
            self.assertTrue(any("GATE-A-NO-METRIC" in f for f in findings), findings)

            # Valid spec + lock + SSOT change -> invalidates; refresh_lock=True -> clears!
            spec.write_text("# 需求\n依據：[SSOT](docs/ssot.md)\n目標：結帳耗時 <= 300 ms，錯誤率 < 0.5%。\n" + ("背景補充 " * 15), encoding="utf-8")
            lock = repo / ".ssot.lock"
            self.assertEqual(pm_gate.check_gate_a(spec, repo, lock_path=lock), [])
            (repo / "docs" / "ssot.md").write_text("v2 changed\n", encoding="utf-8")
            self.assertTrue(any("TRIANGLE-INVALIDATED" in f for f in pm_gate.check_gate_a(spec, repo, lock_path=lock)))
            self.assertEqual(pm_gate.check_gate_a(spec, repo, lock_path=lock, refresh_lock=True), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
