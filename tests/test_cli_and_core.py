"""CLI contract (backward-compatible aliases, end-to-end CI command, event log) and core guardrails."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import BIN, EXTERNAL_SECTION, REAL_HOME, ROOT, ids, init_repo, make_spec, run_cli, run_gate, spec_text

import pm_gate
import weekly_audit

TEMPLATE = ROOT / "pm-gate" / "ci" / "caller-workflow-template.yml"
GOOD_DELIVERY = (
    "# 交付報告\n\n- 建置者：model-alpha-1\n- 獨立盲審者：model-beta-2\n\n"
    "## 證據對照\n\n| 完成聲明 | 證據 | 缺口 |\n| --- | --- | --- |\n| 步驟減為 3 步 | 測試紀錄第 12 筆 | 無 |\n"
)


class CliCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.repo = init_repo(self._td.name)

    def write(self, rel, text):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p


class TestGateAliases(CliCase):
    def test_letter_and_number_aliases_are_equivalent(self):
        spec = make_spec(self.repo)
        self.write("project.yaml", "project: demo\ngates:\n  delivery_globs:\n    - deliveries/*.md\n")
        self.write("deliveries/d1.md", GOOD_DELIVERY)
        for letter, number, key in (("a", "1", "gate_a"), ("b", "2", "gate_b"), ("c", "3", "gate_c")):
            extra = ["--spec", spec] if letter == "a" else []
            code_l, out_l = run_gate("--repo", self.repo, "--gate", letter, *extra)
            code_n, out_n = run_gate("--repo", self.repo, "--gate", number, *extra)
            self.assertEqual((code_l, out_l), (code_n, out_n), letter)
            self.assertEqual(code_l, 0, out_l)
            self.assertIn(key, out_l)
            self.assertEqual(out_l["gate"], letter)

    def test_each_alias_fails_on_its_own_violation_only(self):
        self.write("project.yaml", "project: demo\ngates:\n  delivery_globs:\n    - deliveries/*.md\n")
        self.write("deliveries/d1.md", GOOD_DELIVERY.replace("model-beta-2", "model-alpha-1"))
        self.write("notes.md", f"at {REAL_HOME}\n")
        self.write("GLOSSARY.md", "# 術語表\n")
        bad_spec = self.write("spec.md", spec_text(tier="value"))
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "a", "--spec", bad_spec)[0], 1)
        code, out = run_gate("--repo", self.repo, "--gate", "b")
        self.assertEqual((code, ids(out["gate_b"]["findings"])), (1, {"GATE-B-LOCAL-PATH"}))
        self.assertNotIn("gate_c", out)
        code, out = run_gate("--repo", self.repo, "--gate", "c")
        self.assertEqual((code, ids(out["gate_c"])), (1, {"GATE-C-SELF-REVIEW"}))
        self.assertNotIn("gate_b", out)

    def test_gate_all_runs_everything_and_pre_v4_flags_are_accepted(self):
        self.write("project.yaml", "project: demo\n")
        code, out = run_gate("--repo", self.repo, "--config", self.repo / "project.yaml", "--gate", "all", "--ci", "--fail-on-broken-links")
        self.assertEqual(code, 0, out)
        for key in ("config_findings", "skills", "gate_a", "gate_b", "gate_c", "ci_findings", "ok"):
            self.assertIn(key, out)

    def test_config_is_optional_and_missing_explicit_config_fails_cleanly(self):
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "b")[0], 0)
        code, out = run_gate("--repo", self.repo, "--config", self.repo / "nope.yaml", "--gate", "b")
        self.assertEqual((code, ids(out["config_findings"])), (1, {"CFG-MISSING"}))

    def test_spec_globs_with_committed_sibling_lock(self):
        self.write("project.yaml", "project: demo\ngates:\n  spec_globs:\n    - specs/*.md\n")
        self.write("GLOSSARY.md", "# 術語表\n")
        self.write("specs/checkout.md", spec_text(basis="[術語表](../GLOSSARY.md)"))
        code, out = run_gate("--repo", self.repo, "--gate", "1")
        self.assertEqual((code, out["gate_a_specs"]), (0, [{"spec": "checkout.md", "risk_tier": "feasibility", "findings": 0}]))
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "1", "--refresh-lock")[0], 0)
        self.assertTrue((self.repo / "specs" / "checkout.md.p3lock.json").is_file())
        self.write("GLOSSARY.md", "# 術語表\n- 新增一條定義\n")
        code, out = run_gate("--repo", self.repo, "--gate", "a")
        self.assertEqual((code, ids(out["gate_a"])), (1, {"GATE-A-TRIANGLE-INVALIDATED"}))
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "a", "--refresh-lock")[0], 0)
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "a")[0], 0)


class TestEndToEndCiCommand(CliCase):
    def test_exact_ci_command_with_embedded_core_checkout(self):
        shutil.copytree(ROOT / "pm-gate", self.repo / "_pm_playbook" / "pm-gate", ignore=shutil.ignore_patterns("__pycache__"))
        self.write(".github/workflows/pm-gate.yml", TEMPLATE.read_text(encoding="utf-8"))
        self.write("project.yaml", "project: clean-demo\nssot_dirs:\n  - docs\ngates:\n  pm_report_globs:\n    - reports/*.html\n")
        self.write("docs/a.md", "# Clean doc\n")
        cmd = ["python3", "_pm_playbook/pm-gate/bin/pm_gate.py", "--repo", ".", "--config", "project.yaml", "--gate", "all"]
        proc = subprocess.run(cmd, cwd=self.repo, capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        res = json.loads(proc.stdout)
        self.assertTrue(res["ok"])
        self.assertEqual((res["gate_b"]["local_path_count"], res["ci_findings"]), (0, []))

        self.write("reports/bad.html", "<html><body>webhook OAuth 全部完成</body></html>")
        proc = subprocess.run(cmd, cwd=self.repo, capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 1)
        found = ids(json.loads(proc.stdout)["gate_c"])
        self.assertLessEqual({"GATE-C-NO-DIAGRAM", "GATE-C-NO-BLIND-REVIEW", "GATE-C-NO-EVIDENCE", "GATE-C-UNBACKED-CLAIM"}, found)


class TestEventLog(CliCase):
    def test_log_jsonl_feeds_weekly_audit(self):
        log = self.repo.parent / (self.repo.name + "-log") / "gate.jsonl"
        self.addCleanup(shutil.rmtree, log.parent, True)
        self.write("project.yaml", "project: demo\ngates:\n  delivery_globs:\n    - deliveries/*.md\n")
        self.write("deliveries/d1.md", GOOD_DELIVERY.replace("model-beta-2", "model-alpha-1"))
        spec = make_spec(self.repo, tier="value", approval="產品負責人，2026-12-20", external=EXTERNAL_SECTION, guardrail="")
        code, _ = run_gate("--repo", self.repo, "--gate", "all", "--spec", spec, "--log-jsonl", log)
        self.assertEqual(code, 1)
        rows = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
        by_id = {r["check_id"]: r for r in rows if "check_id" in r}
        gate_checks = {cid for cid, (gate, _cat) in pm_gate.CHECKS.items() if gate in ("1", "2", "3")}
        self.assertEqual(set(by_id), gate_checks, "every registered check of an executed gate logs catch or pass")
        self.assertEqual({cid for cid, r in by_id.items() if r["result"] == "catch"}, {"GATE-A-P1-NO-GUARDRAIL", "GATE-C-SELF-REVIEW"})
        self.assertEqual(by_id["GATE-A-P1-NO-GUARDRAIL"]["category"], "P1")
        spec_rows = [r for r in rows if r.get("event") == "spec"]
        self.assertEqual([(r["risk_tier"], r["escalated"]) for r in spec_rows], [("value", True)])

        p = run_cli("weekly_audit.py", "--input", log, "--json")
        rep = json.loads(p.stdout)
        self.assertEqual((rep["failure_distribution"]["P1"], rep["failure_distribution"]["report"]), (1, 1))
        self.assertEqual(rep["attention_bill"]["by_tier"]["value"], 1)
        self.assertEqual(rep["check_total"], len(gate_checks))

    def test_gates_without_inputs_log_nothing(self):
        log = self.repo / "out" / "gate.jsonl"
        run_gate("--repo", self.repo, "--gate", "a", "--log-jsonl", log)
        run_gate("--repo", self.repo, "--gate", "c", "--log-jsonl", log)
        self.assertFalse(log.exists())

    def test_check_registry_and_audit_agree_on_categories(self):
        for cid, (_gate, category) in pm_gate.CHECKS.items():
            self.assertEqual(weekly_audit.category_of({"check_id": cid}), category, cid)
        self.assertEqual(pm_gate.RISK_TIERS, weekly_audit.RISK_TIERS)


class TestCiWorkflowSafety(unittest.TestCase):
    def test_template_is_pinned_zero_secret_and_pull_request_only(self):
        tpl = TEMPLATE.read_text(encoding="utf-8")
        self.assertEqual(pm_gate.check_ci_workflow_safety(tpl), [])
        self.assertIn("repository: champagne5722/pm-core", tpl)
        self.assertIsNotNone(re.search(r"^on:\s*\n\s+pull_request:", tpl, re.M))
        self.assertIsNone(re.search(r"^\s+push:", tpl, re.M))
        self.assertIn("draft == false", tpl)
        for forbidden in ("secrets.", "DEPLOY_KEY", "ssh-key", "token:"):
            self.assertNotIn(forbidden, tpl)
        for action_ref in re.findall(r"uses:\s*\S+@(\S+)", tpl):
            self.assertRegex(action_ref, r"^[0-9a-f]{40}$")

    def test_cross_org_private_reusable_workflow_rejected(self):
        wf = "jobs:\n  check:\n    uses: champagne5722/pm-agent-playbook/.github/workflows/pm-gate.yml@v1\n"
        self.assertIn("CI-CROSS-ORG-PRIVATE-REUSABLE", ids(pm_gate.check_ci_workflow_safety(wf, caller_owner="example-org")))

    def test_mutable_or_missing_ref_rejected(self):
        for ref in ("main", "v1"):
            wf = f"steps:\n  - uses: actions/checkout@v4\n    with:\n      repository: champagne5722/pm-core\n      ref: {ref}\n"
            self.assertIn("CI-MUTABLE-REF-FORBIDDEN", ids(pm_gate.check_ci_workflow_safety(wf)), ref)
        self.assertIn("CI-MISSING-PINNED-REF", ids(pm_gate.check_ci_workflow_safety("steps: []\n")))

    def test_caller_own_checkout_ref_is_not_flagged(self):
        sha = "a" * 40
        wf = (
            "steps:\n"
            "  - name: trusted\n"
            "    uses: actions/checkout@v4\n"
            "    with:\n"
            "      ref: master\n"
            "      path: trusted\n"
            "  - name: shared\n"
            "    uses: actions/checkout@v4\n"
            "    with:\n"
            "      repository: champagne5722/pm-agent-playbook\n"
            f"      ref: {sha}\n"
            "      path: shared\n"
        )
        self.assertEqual(pm_gate.check_ci_workflow_safety(wf), [])

    def test_unpinned_core_step_rejected_even_when_other_step_is_pinned(self):
        sha = "b" * 40
        wf_missing = (
            "steps:\n"
            "  - uses: actions/checkout@v4\n"
            "    with:\n"
            "      repository: example-org/other\n"
            f"      ref: {sha}\n"
            "  - uses: actions/checkout@v4\n"
            "    with:\n"
            "      repository: champagne5722/pm-core\n"
        )
        self.assertEqual(ids(pm_gate.check_ci_workflow_safety(wf_missing)), {"CI-MISSING-PINNED-REF"})
        wf_mutable = wf_missing + "      ref: main\n"
        self.assertEqual(ids(pm_gate.check_ci_workflow_safety(wf_mutable)), {"CI-MUTABLE-REF-FORBIDDEN"})

    def test_cli_ci_gate_scans_caller_workflows(self):
        with tempfile.TemporaryDirectory() as td:
            repo = init_repo(td)
            (repo / ".github" / "workflows").mkdir(parents=True)
            (repo / ".github" / "workflows" / "pm-gate.yml").write_text(
                "steps:\n  - uses: actions/checkout@v4\n    with:\n      repository: champagne5722/pm-core\n      ref: main\n", encoding="utf-8")
            code, out = run_gate("--repo", repo, "--gate", "ci")
            self.assertEqual((code, ids(out["ci_findings"])), (1, {"CI-MUTABLE-REF-FORBIDDEN"}))


class TestZeroLockInAndZeroLeak(unittest.TestCase):
    SOURCES = ["pm-gate/bin/pm_gate.py", "pm-gate/bin/weekly_audit.py", "pm-gate/skills/pm-core/SKILL.md", "pm-gate/ci/caller-workflow-template.yml",
               "pm-gate/ci/handoff-workflow-template.yml", "pm-gate/bin/init_project.py"]

    def test_no_framework_or_pack_names_in_gates_skill_or_template(self):
        for rel in self.SOURCES:
            text = (ROOT / rel).read_text(encoding="utf-8").lower()
            for forbidden in ("matt", "pocock", "pstack", "grill-me", "diagram-design", "known_packs"):
                self.assertNotIn(forbidden, text, f"{forbidden} leaked into {rel}")

    def test_unseen_pack_plugs_in_with_zero_core_edits(self):
        with tempfile.TemporaryDirectory() as packs, tempfile.TemporaryDirectory() as repo:
            d = Path(packs) / "brand-new-pack" / "skills" / "unslop"
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text("# Unslop Skill\n\nCut AI tells from writing with concrete rules and verifiable checks so it is never a 1-line stub.\n", encoding="utf-8")
            res = pm_gate.resolve_skills(Path(repo), {"skills": {"packs": ["brand-new-pack"], "extra": ""}}, packs_dir=Path(packs))
            self.assertTrue(res["ok"])
            self.assertEqual(res["pack_skill_count"], 1)

    def test_pack_resolution_isolation_overrides_and_missing_packs(self):
        with tempfile.TemporaryDirectory() as packs, tempfile.TemporaryDirectory() as td:
            for sk in ("charts", "pages"):
                d = Path(packs) / "visual-pack" / "skills" / sk
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text("# Real Skill\n\nThis is a real cross-platform skill body with enough content to pass the non-stub length check.\n", encoding="utf-8")
            stub = Path(packs) / "stub-pack" / "skills" / "empty"
            stub.mkdir(parents=True)
            (stub / "SKILL.md").write_text("# stub\n", encoding="utf-8")
            repo = init_repo(td)
            for sk in ("pages", "backoffice-ui"):
                (repo / ".agents" / "skills" / sk).mkdir(parents=True)
            cfg = pm_gate.parse_simple_yaml("skills:\n  packs:\n    - visual-pack\n  extra: .agents/skills\n")
            res = pm_gate.resolve_skills(repo, cfg, packs_dir=Path(packs))
            self.assertTrue(res["ok"], res)
            self.assertEqual((res["pack_skill_count"], res["extra"]), (2, ["backoffice-ui", "pages"]))
            self.assertEqual(res["overrides"], [{"skill": "pages", "overrides_pack": "visual-pack"}])
            self.assertIn("SKILL-PACK-MISSING", ids(pm_gate.resolve_skills(repo, {"skills": {"packs": ["unknown-vendor"]}}, packs_dir=Path(packs))["errors"]))
            self.assertIn("SKILL-STUB-FORBIDDEN", ids(pm_gate.resolve_skills(repo, {"skills": {"packs": ["stub-pack"]}}, packs_dir=Path(packs))["errors"]))

    def test_removed_vendor_pack_stays_removed(self):
        removed = "matt" + "-pocock"
        self.assertFalse((ROOT / "pm-gate" / "packs" / removed).exists())
        res = pm_gate.resolve_skills(ROOT, {"skills": {"packs": [removed]}})
        self.assertIn("SKILL-PACK-MISSING", ids(res["errors"]))

    def test_core_ships_no_skill_pack(self):
        # Shared skills live only in the user's Home Repo; a missing or empty packs folder is normal.
        packs = ROOT / "pm-gate" / "packs"
        self.assertEqual([p.name for p in packs.iterdir() if p.is_dir()] if packs.is_dir() else [], [])
        self.assertEqual([p for p in ROOT.rglob("SKILL.md") if ".git" not in p.parts], [ROOT / "pm-gate/skills/pm-core/SKILL.md"])

    def test_empty_or_omitted_packs_are_valid_without_a_packs_folder(self):
        with tempfile.TemporaryDirectory() as td:
            empty = Path(td) / "empty"
            empty.mkdir()
            for pdir in (None, empty, Path(td) / "missing"):
                for cfg in ({"skills": {"packs": []}}, {"skills": {"extra": ""}}, {}):
                    res = pm_gate.resolve_skills(Path(td), cfg, packs_dir=pdir)
                    self.assertEqual((res["ok"], res["errors"], res["pack_skill_count"]), (True, [], 0), (pdir, cfg))

    def test_scripts_are_stdlib_only(self):
        stdlib = {"__future__", "argparse", "collections", "datetime", "fnmatch", "hashlib", "html", "io", "json", "os", "pathlib", "re",
                  "subprocess", "sys", "typing", "urllib", "zipfile", "zoneinfo"} | {p.stem for p in BIN.glob("*.py")}
        for script in sorted(BIN.glob("*.py")):
            mods = set(re.findall(r"^(?:from|import)\s+([a-zA-Z_]+)", script.read_text(encoding="utf-8"), re.M))
            self.assertLessEqual(mods, stdlib, script.name)

    def test_no_emoji_and_no_personal_handles_in_shipped_files(self):
        emoji = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")
        for p in [ROOT / "README.md", TEMPLATE, *sorted(BIN.glob("*.py")), ROOT / "pm-gate/skills/pm-core/SKILL.md"]:
            text = p.read_text(encoding="utf-8")
            self.assertIsNone(emoji.search(text), p.name)
            self.assertNotIn("/users/miles", text.lower(), p.name)

    def test_readme_states_the_role_and_documents_every_cli(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("封存", readme)
        for needle in ("pm-agent-playbook", "40", "--gate 1", "--gate a", "--gate all", "weekly_audit.py", "gh_account_guard.py", "--log-jsonl",
                       "check-push", "git_pre_push_guard.sh", "fetch_gate_logs.py", "--no-verify", "init_project.py", "--diff-files", "--pr-body", "--pr-comments", "--summary-md", "require_pr_spec", "require_pr_review"):
            self.assertIn(needle, readme)

    def test_readme_upgrade_section_names_all_four_changes(self):
        section = (ROOT / "README.md").read_text(encoding="utf-8").split("### 升級到 v4.2", 1)[-1].split("\n## ", 1)[0]
        for needle in ("pm-gate.yml", "pm-handoff-gate.yml", "handoff-workflow-template.yml", ".github/ISSUE_TEMPLATE/", "YYYY-MM-DD HH:MM",
                       "skills.packs", "SKILL-PACK-MISSING", "不會顯示錯誤"):
            self.assertIn(needle, section)

    def test_skill_covers_v4_topics(self):
        skill = (ROOT / "pm-gate/skills/pm-core/SKILL.md").read_text(encoding="utf-8")
        for needle in ("P1", "P2", "P3", "三角失效", "外部", *pm_gate.RISK_TIERS, "事前驗屍", "盲審", "每週"):
            self.assertIn(needle, skill)
        self.assertGreaterEqual(len(skill.strip()), 80)


class TestBootstrapSkill(unittest.TestCase):
    def test_blank_cloud_env_never_silently_pretends(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as repo:
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": home, "GH_CONFIG_DIR": str(Path(home) / "empty-gh")}
            cmd = ["python3", str(BIN / "bootstrap_skill.py"), "--repo", repo, "--ref", "v1"]
            boot = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30, check=False)
            data = json.loads(boot.stdout)
            self.assertIn(data["mode"], ("public-core", "offline-floor"))
            self.assertEqual(data["floor_active"], data["mode"] == "offline-floor")

            env["PM_PLAYBOOK_DIR"] = str(ROOT / "pm-gate")
            boot = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30, check=False)
            self.assertEqual((boot.returncode, json.loads(boot.stdout)["mode"]), (0, "pinned-core"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
