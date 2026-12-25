import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
import subprocess
import sys

sys.path.insert(0, str(ROOT / "pm-gate/bin"))
import pm_gate

RENT_CFG = '''project: rent-poc
ssot_dirs:
  - docs
skills:
  packs:
    - diagram-design
  extra: .claude/skills
gates:
  forbid_scratch: true
  forbid_local_paths: true
  check_broken_links: true
'''
PACK_CFG = '''project: demo
skills:
  packs:
    - diagram-design
  extra: .claude/skills
'''


def _mk_repo(base, scratch=0, leak=False, csv_example=False, extra_skills=()):
    """Synthetic stand-in for a real project checkout (public tests ship no private fixtures)."""
    repo = Path(base)
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "docs" / "research").mkdir(parents=True)
    (repo / "docs" / "a.md").write_text("# doc\n", encoding="utf-8")
    if csv_example:
        (repo / "docs" / "research" / "javafx.csv.md").write_text("example path /Users/me/data.csv and /Users/user/x\n", encoding="utf-8")
    if leak:
        (repo / "docs" / "research" / "notes.md").write_text("worktree at /Users/realperson/Side/repo-wt here\n", encoding="utf-8")
    if scratch:
        (repo / ".scratch").mkdir()
        for i in range(scratch):
            (repo / ".scratch" / f"f{i}.txt").write_text("x", encoding="utf-8")
        subprocess.run(["git", "add", "-f", ".scratch"], cwd=repo, check=True)
    for sk in extra_skills:
        d = repo / ".claude" / "skills" / sk
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text("# local skill\n\nlocal project skill body long enough to be real.\n", encoding="utf-8")
    return repo



class TestAdversarialV3(unittest.TestCase):
    def test_01_ci_cross_org_private_reusable_trap_caught(self):
        broken_ci = """
jobs:
  check:
    uses: champagne5722/pm-agent-playbook/.github/workflows/pm-gate.yml@v1
"""
        findings = pm_gate.check_ci_workflow_safety(
            broken_ci, caller_owner="sensationsprint", playbook_owner="champagne5722", playbook_private=True
        )
        self.assertTrue(any("CI-CROSS-ORG-PRIVATE-REUSABLE" in f for f in findings), findings)

    def test_02_ci_pinned_checkout_template_passes(self):
        tpl = Path(str(ROOT / "pm-gate/ci/caller-workflow-template.yml")).read_text(encoding="utf-8")
        findings = pm_gate.check_ci_workflow_safety(
            tpl, caller_owner="sensationsprint", playbook_owner="champagne5722", playbook_private=True
        )
        self.assertEqual(findings, [])

    def test_03_ci_unpinned_checkout_rejected(self):
        unpinned = """
steps:
  - uses: actions/checkout@v4
    with:
      repository: champagne5722/pm-agent-playbook
      ref: main
"""
        findings = pm_gate.check_ci_workflow_safety(
            unpinned, caller_owner="sensationsprint", playbook_owner="champagne5722", playbook_private=True
        )
        self.assertTrue(any("CI-MUTABLE-REF-FORBIDDEN" in f for f in findings), findings)

    def test_04_tracked_scratch_and_real_mac_paths_caught(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _mk_repo(td, scratch=3, leak=True)
            res = pm_gate.check_gate_b(repo, pm_gate.parse_simple_yaml(RENT_CFG))
            self.assertEqual(res["scratch_count"], 3)
            self.assertGreaterEqual(res["local_path_count"], 1, res)

    def test_05_zero_false_positives_on_csv_doc_examples(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _mk_repo(td, csv_example=True, leak=True)
            res = pm_gate.check_gate_b(repo, pm_gate.parse_simple_yaml(RENT_CFG))
            self.assertEqual(res["scratch_count"], 0)
            self.assertFalse(any("javafx.csv" in h for h in res["local_path_hits"]), res["local_path_hits"])
            self.assertGreaterEqual(res["local_path_count"], 1, "Should catch real personal home-dir leaks in docs/research/")

    def test_06_gate_a_blocks_4byte_stub_and_weasel_fluff(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stub = root / "stub.md"
            stub.write_text("ok\n", encoding="utf-8")
            self.assertTrue(any("GATE-A-STUB" in f for f in pm_gate.check_gate_a(stub, root)))

            fluff = root / "fluff.md"
            fluff.write_text("# 計畫\n\n目標是全面升級並優化體驗，讓大家更好用，細節之後再討論。\n", encoding="utf-8")
            findings = pm_gate.check_gate_a(fluff, root)
            self.assertTrue(any("GATE-A-NO-METRIC" in f for f in findings))
            self.assertTrue(any("GATE-A-WEASEL-FLUFF" in f for f in findings))

    def test_07_gate_a_triangle_invalidation_on_ssot_edit(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ssot = root / "GLOSSARY.md"
            ssot.write_text("# Glossary\n- 租約 = 固定期合約\n", encoding="utf-8")
            spec = root / "spec.md"
            spec.write_text(
                "# 規格\n成功定義：0 誤殺、掃描耗時 < 1 秒。依據：[術語表](GLOSSARY.md)。\n", encoding="utf-8"
            )
            lock = root / "tri.lock.json"
            # First run passes & locks P3 hash
            self.assertEqual(pm_gate.check_gate_a(spec, root, lock), [])
            # Edit underlying SSOT without touching spec -> MUST invalidate triangle!
            ssot.write_text("# Glossary\n- 租約 = 含自動續約條款\n", encoding="utf-8")
            findings = pm_gate.check_gate_a(spec, root, lock)
            self.assertTrue(any("GATE-A-TRIANGLE-INVALIDATED" in f for f in findings), findings)

    def test_08_gate_c_isolation_blocks_bad_pm_html_ignores_eng_spec(self):
        td0 = tempfile.TemporaryDirectory()
        self.addCleanup(td0.cleanup)
        # Engineering spec containing 'webhook' must NOT be blocked by Gate C
        eng_spec = Path(td0.name) / "eng-spec.md"
        eng_spec.write_text("# Engineering spec\nUses a webhook and JSON payload; CLI only.\n", encoding="utf-8")
        self.assertEqual(pm_gate.check_gate_c(eng_spec, is_pm_report=False), [])

        with tempfile.TemporaryDirectory() as td:
            bad_pm = Path(td) / "pm.html"
            bad_pm.write_text("<html><body><p>已幫你跑完 webhook 跟 smoke test，JSON 沒錯。</p></body></html>", encoding="utf-8")
            findings = pm_gate.check_gate_c(bad_pm, is_pm_report=True)
            self.assertTrue(any("GATE-C-NO-DIAGRAM" in f for f in findings))
            self.assertTrue(any("GATE-C-PM-JARGON" in f for f in findings))

    def test_09_skill_pack_isolation_and_override_detection(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _mk_repo(td, extra_skills=("design-review", "backoffice-ui"))
            res = pm_gate.resolve_skills(repo, pm_gate.parse_simple_yaml(PACK_CFG), packs_dir=ROOT / "pm-gate" / "packs")
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["pack_skill_count"], 1)
            self.assertEqual(res["external_packs"], [])
            matt_res = pm_gate.resolve_skills(repo, {"skills": {"packs": ["matt-pocock"]}}, packs_dir=ROOT / "pm-gate" / "packs")
            self.assertFalse(matt_res["ok"])
            self.assertTrue(any("SKILL-PACK-MISSING" in e for e in matt_res["errors"]))
            self.assertIn("design-review", res["extra"])
            self.assertIn("backoffice-ui", res["extra"])

            bad_res = pm_gate.resolve_skills(repo, {"skills": {"packs": ["unknown-vendor"]}})
            self.assertFalse(bad_res["ok"])
            self.assertTrue(any("SKILL-PACK-MISSING" in e for e in bad_res["errors"]))

    def test_10_malformed_yaml_raises_clean_error(self):
        with self.assertRaises(ValueError):
            pm_gate.parse_simple_yaml("skills:\n\tpacks: [diagram-design]\n")
        with self.assertRaises(ValueError):
            pm_gate.parse_simple_yaml("not-a-key-value-line\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
