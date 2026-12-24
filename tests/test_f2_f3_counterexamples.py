"""Adversarial proof for F2 (blank cloud env), F3 (v1->v2 upgrade & config bloat),
F4 (zero hardcoded external names in core), and F5 (immutable 40-char SHA pin)."""
import json
import os
import subprocess
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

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



class TestCounterexamplesF2ToF5(unittest.TestCase):
    def test_f2_blank_cloud_env_private_raw_url_404_and_bootstrap_fix(self):
        with tempfile.TemporaryDirectory() as blank_home, tempfile.TemporaryDirectory() as blank_repo:
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": blank_home,
                "GH_CONFIG_DIR": str(Path(blank_home) / "empty-gh"),
            }
            curl = subprocess.run(
                ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
                 "https://raw.githubusercontent.com/champagne5722/pm-agent-playbook/main/README.md"],
                env=env, capture_output=True, text=True, timeout=15, check=False,
            )
            self.assertEqual(curl.stdout.strip(), "404")

            boot = subprocess.run(
                ["python3", str(ROOT / "pm-gate/bin/bootstrap_skill.py"),
                 "--repo", blank_repo, "--ref", "v1"],
                env=env, capture_output=True, text=True, timeout=15, check=False,
            )
            data = json.loads(boot.stdout)
            # Blank env with no gh auth: loads pm-core from the PUBLIC core repo without credentials,
            # or falls back to the explicit offline floor if the public repo is unreachable. Never silent.
            self.assertIn(data["mode"], ("public-core", "offline-floor"))
            self.assertEqual(data["floor_active"], data["mode"] == "offline-floor")

            env_with_cache = dict(env)
            env_with_cache["PM_PLAYBOOK_DIR"] = str(ROOT / "pm-gate")
            boot_ok = subprocess.run(
                ["python3", str(ROOT / "pm-gate/bin/bootstrap_skill.py"),
                 "--repo", blank_repo, "--ref", "v1"],
                env=env_with_cache, capture_output=True, text=True, timeout=15, check=False,
            )
            data_ok = json.loads(boot_ok.stdout)
            self.assertEqual(boot_ok.returncode, 0)
            self.assertEqual(data_ok["mode"], "pinned-core")

    def test_f3_core_v1_to_v2_upgrade_and_config_bloat_guard(self):
        with tempfile.TemporaryDirectory() as tmp_packs:
            pdir = Path(tmp_packs)
            for pk, sks in [("diagram-design", ["diagram-design", "html-effectiveness"]), ("qa-browser-v2", ["smoke-ui"])]:
                for sk in sks:
                    d = pdir / pk / "skills" / sk
                    d.mkdir(parents=True)
                    (d / "SKILL.md").write_text("# Real Skill\n\nThis is a real cross-platform skill body with enough content to pass the non-stub length check.\n", encoding="utf-8")
            rent_cfg = pm_gate.parse_simple_yaml(RENT_CFG)
            repo = _mk_repo(tmp_packs + "/repo")
            res = pm_gate.resolve_skills(repo, rent_cfg, packs_dir=pdir)
            self.assertTrue(res["ok"])
            self.assertEqual(res["pack_skill_count"], 2)

        bloated = "\n".join([f"k{i}: v{i}" for i in range(30)])
        self.assertTrue(any("CFG-BLOAT-LINES" in f for f in pm_gate.check_config_simplicity(bloated)))
        self.assertTrue(any("CFG-LEGACY-ADAPTER-FORBIDDEN" in f for f in pm_gate.check_config_simplicity("project: x\nadapters:\n  a: b\n")))

    def test_f4_zero_hardcoded_external_names_in_core_and_dynamic_pstack_plug_in(self):
        """F4: Core SKILL.md and pm_gate.py must contain ZERO hardcoded external pack/vendor names,
        and plugging in a brand-new unseen pack ('pstack') works with ZERO core edits."""
        core_skill = Path(str(ROOT / "pm-gate/skills/pm-core/SKILL.md")).read_text(encoding="utf-8").lower()
        core_gate = Path(str(ROOT / "pm-gate/bin/pm_gate.py")).read_text(encoding="utf-8").lower()
        for forbidden in ["matt-pocock", "mattpocock", "grill-me", "pstack", "diagram-design", "known_packs"]:
            self.assertNotIn(forbidden, core_skill, f"Hardcoded {forbidden} leaked into pm-core/SKILL.md")
            self.assertNotIn(forbidden, core_gate, f"Hardcoded {forbidden} leaked into pm_gate.py")

        with tempfile.TemporaryDirectory() as tmp_packs, tempfile.TemporaryDirectory() as tmp_repo:
            d = Path(tmp_packs) / "pstack" / "skills" / "unslop"
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text("# Unslop Skill\n\nCut AI tells from writing with concrete rules and verifiable checks so it is never a 1-line stub.\n", encoding="utf-8")
            cfg = {"project": "demo", "skills": {"packs": ["pstack"], "extra": ""}}
            res = pm_gate.resolve_skills(Path(tmp_repo), cfg, packs_dir=Path(tmp_packs))
            self.assertTrue(res["ok"])
            self.assertEqual(res["pack_skill_count"], 1)

    def test_f5_ci_rejects_mutable_v1_tag_and_requires_40char_sha(self):
        """F5: Mutable tag 'ref: v1' MUST be rejected; 40-char commit SHA MUST pass."""
        mutable_wf = """
jobs:
  pm-gate:
    steps:
      - uses: actions/checkout@v4
        with:
          repository: champagne5722/pm-agent-playbook
          ref: v1
"""
        findings = pm_gate.check_ci_workflow_safety(mutable_wf)
        self.assertTrue(any("CI-MUTABLE-REF-FORBIDDEN" in f for f in findings), findings)

        tpl = Path(str(ROOT / "pm-gate/ci/caller-workflow-template.yml")).read_text(encoding="utf-8")
        self.assertEqual(pm_gate.check_ci_workflow_safety(tpl), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
