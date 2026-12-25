import tempfile
import unittest
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pm-gate/bin"))
import pm_gate


def _init_repo(td: str) -> Path:
    repo = Path(td)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    return repo


class TestPstackCoreGuardrails(unittest.TestCase):
    def test_matt_pocock_pack_removed(self):
        self.assertFalse((ROOT / "pm-gate" / "packs" / "matt-pocock").exists())
        with tempfile.TemporaryDirectory() as td:
            repo = _init_repo(td)
            res = pm_gate.resolve_skills(
                repo,
                {"skills": {"packs": ["matt-pocock"]}},
                packs_dir=ROOT / "pm-gate" / "packs",
            )
            self.assertFalse(res["ok"])
            self.assertTrue(any("SKILL-PACK-MISSING" in e for e in res["errors"]))

    def test_agents_md_50_lines_passes_and_51_lines_fails(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _init_repo(td)
            (repo / "AGENTS.md").write_text("\n".join([f"line {i}" for i in range(1, 51)]) + "\n", encoding="utf-8")
            ok_res = pm_gate.check_gate_b(repo, {})
            self.assertEqual(ok_res["agents_md_lines"], 50)
            self.assertEqual(ok_res["agents_md_findings"], [])

            (repo / "AGENTS.md").write_text("\n".join([f"line {i}" for i in range(1, 52)]) + "\n", encoding="utf-8")
            bad_res = pm_gate.check_gate_b(repo, {})
            self.assertEqual(bad_res["agents_md_lines"], 51)
            self.assertTrue(any("GATE-B-AGENTS-MD-TOO-LONG" in f for f in bad_res["agents_md_findings"]))

    def test_hardcoded_workspace_and_home_box_paths_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _init_repo(td)
            (repo / "README.md").write_text("See /workspace/my-secret-dir for files\n", encoding="utf-8")
            res1 = pm_gate.check_gate_b(repo, {})
            self.assertGreater(res1["local_path_count"], 0)

        with tempfile.TemporaryDirectory() as td:
            repo = _init_repo(td)
            (repo / "run.sh").write_text("export CFG=/home/box/.claude-personal\n", encoding="utf-8")
            res2 = pm_gate.check_gate_b(repo, {})
            self.assertGreater(res2["local_path_count"], 0)

        with tempfile.TemporaryDirectory() as td:
            repo = _init_repo(td)
            (repo / "README.md").write_text("# Clean repo\nUses relative paths only.\n", encoding="utf-8")
            res3 = pm_gate.check_gate_b(repo, {})
            self.assertEqual(res3["local_path_count"], 0)

    def test_pm_core_self_agents_md_within_limit(self):
        agents = ROOT / "AGENTS.md"
        if agents.is_file():
            self.assertLessEqual(len(agents.read_text(encoding="utf-8").splitlines()), 50)


if __name__ == "__main__":
    unittest.main(verbosity=2)
