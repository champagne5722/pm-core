"""init_project.py: preview, creation, refusal to overwrite, and a new project that passes every gate."""
import re
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, ids, run_cli, run_gate

import pm_gate

STARTER = ROOT / "starter-template"
REF = "a" * 40
EXPECTED = {
    "AGENTS.md", "README.md", "project.yaml", "docs/specs/README.md", "docs/deliveries/README.md", "docs/reports/README.md",
    ".github/workflows/pm-gate.yml", ".github/workflows/pm-handoff-gate.yml",
    ".github/ISSUE_TEMPLATE/work-item.md", ".github/PULL_REQUEST_TEMPLATE.md",
}


class InitCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.base = Path(self._td.name).resolve()
        self.target = self.base / "my-app"

    def init(self, *extra, project="my-app"):
        return run_cli("init_project.py", "--target", self.target, "--project", project, *extra)

    def files(self):
        return {p.relative_to(self.target).as_posix() for p in self.target.rglob("*") if p.is_file()}


class TestInitProject(InitCase):
    def test_dry_run_lists_files_and_writes_nothing(self):
        proc = self.init("--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for rel in EXPECTED:
            self.assertIn(f"建立：{rel}", proc.stdout)
        self.assertFalse(self.target.exists())

    def test_new_project_passes_every_gate(self):
        proc = self.init("--pm-core-ref", REF)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.files(), EXPECTED)
        for rel in EXPECTED:
            self.assertNotIn("__PROJECT_NAME__", (self.target / rel).read_text(encoding="utf-8"), rel)
        for name in ("pm-gate.yml", "pm-handoff-gate.yml"):
            text = (self.target / ".github/workflows" / name).read_text(encoding="utf-8")
            self.assertEqual(re.findall(r"(?m)^\s*ref:\s*([0-9a-f]{40})\b", text), [REF])
            self.assertEqual(pm_gate.check_ci_workflow_safety(text), [])
        code, out = run_gate("--repo", self.target, "--gate", "all")
        self.assertEqual((code, out["ok"], out["project"]), (0, True, "my-app"), out)

    def template(self, folder):
        text = (self.target / f"docs/{folder}/README.md").read_text(encoding="utf-8")
        return re.search(r"```markdown\n([\s\S]*?)```", text).group(1)

    def test_filled_spec_and_delivery_templates_pass_the_first_time(self):
        self.init()
        spec, delivery = self.template("specs"), self.template("deliveries")
        (self.target / "docs/deliveries/d.md").write_text(delivery, encoding="utf-8")
        self.assertEqual(ids(run_gate("--repo", self.target, "--gate", "3")[1]["gate_c"]), {"GATE-C-CLOSING-INCOMPLETE"}, "numbers must be filled in")
        delivery = re.sub(r"(次數|回合數|卡點數)：.*", r"\1：0", delivery)
        (self.target / "docs/deliveries/d.md").write_text(delivery, encoding="utf-8")
        spec = spec.replace("(相對路徑)", "(../../AGENTS.md)").replace("YYYY-MM-DD", "2026-12-20")
        self.assertIn("## 高風險", spec)
        low = spec.split("## 高風險", 1)[0]
        for tier, text in (("feasibility", low), ("value", spec), ("value", low)):
            (self.target / "docs/specs/s.md").write_text(text.replace("風險分級：feasibility", f"風險分級：{tier}"), encoding="utf-8")
            code, out = run_gate("--repo", self.target, "--gate", "all")
            if (tier, text) == ("value", low):
                self.assertEqual(ids(out["gate_a"]), {"GATE-A-P3-PREMORTEM-INCOMPLETE", "GATE-A-P3-EXTERNAL-INCOMPLETE"})
            else:
                self.assertEqual((code, out["gate_a"], out["gate_c"]), (0, [], []), tier)
        self.assertIn("資深產品經理會多看的一點", (self.target / "docs/reports/README.md").read_text(encoding="utf-8"))

    def test_existing_files_are_refused_without_force(self):
        self.target.mkdir()
        (self.target / "README.md").write_text("既有內容\n", encoding="utf-8")
        proc = self.init()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("衝突（檔案已存在）：README.md", proc.stdout)
        self.assertEqual(self.files(), {"README.md"}, "a refused run writes nothing at all")
        self.assertEqual((self.target / "README.md").read_text(encoding="utf-8"), "既有內容\n")

        self.assertIn("覆寫：README.md", self.init("--force", "--dry-run").stdout)
        self.assertEqual(self.files(), {"README.md"})
        self.assertEqual(self.init("--force").returncode, 0)
        self.assertIn("my-app", (self.target / "README.md").read_text(encoding="utf-8"))

    def test_rerun_skips_identical_files(self):
        self.init()
        proc = self.init()
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.count("跳過（內容相同）"), len(EXPECTED))

    def test_force_never_writes_through_a_symlink(self):
        outside = self.base / "outside"
        outside.mkdir()
        self.target.mkdir()
        (self.target / "docs").symlink_to(outside)
        self.assertEqual(self.init("--force").returncode, 1)
        self.assertEqual(list(outside.iterdir()), [])

    def test_invalid_arguments_are_rejected(self):
        for ref in ("main", "A" * 40, "a" * 39):
            self.assertEqual(self.init("--pm-core-ref", ref).returncode, 2, ref)
        for name in ("a: b", "true", "123", "a#b", "../x", ""):
            self.assertEqual(self.init(project=name).returncode, 2, name)
        self.assertFalse(self.target.exists())


class TestStarterTemplate(unittest.TestCase):
    def test_all_gates_are_on(self):
        text = (STARTER / "project.yaml").read_text(encoding="utf-8")
        self.assertEqual(pm_gate.check_config_schema(text), [])
        gates = pm_gate.parse_simple_yaml(text)["gates"]
        for key in ("require_pr_spec", "require_pr_review", "forbid_scratch", "forbid_local_paths", "check_broken_links"):
            self.assertIs(gates[key], True, key)

    def test_agents_file_is_short_and_nothing_uses_emoji(self):
        self.assertLess(len((STARTER / "AGENTS.md").read_text(encoding="utf-8").splitlines()), 60)
        emoji = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")
        for p in [p for p in STARTER.rglob("*") if p.is_file()]:
            self.assertIsNone(emoji.search(p.read_text(encoding="utf-8")), p.name)

    def test_issue_template_starts_with_an_unfilled_whiteboard(self):
        body = (STARTER / ".github/ISSUE_TEMPLATE/work-item.md").read_text(encoding="utf-8").split("---\n", 2)[2]
        with tempfile.TemporaryDirectory() as td:
            issue = Path(td) / "issue.md"
            issue.write_text(body, encoding="utf-8")
            self.assertTrue(pm_gate.check_handoff(issue), "an untouched template must not pass")
            issue.write_text(body.replace("YYYY-MM-DD HH:MM", "2026-12-20 14:05", 1).replace("下一步：待補", "下一步：補規格"), encoding="utf-8")
            self.assertEqual(pm_gate.check_handoff(issue), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
