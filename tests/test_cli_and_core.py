"""CLI contract (backward-compatible aliases, end-to-end CI command, event log) and core guardrails."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import BIN, CLOSING, EXTERNAL_SECTION, NEW_FLOW_SECTION, REAL_HOME, ROOT, VERDICT, ids, init_repo, lock, make_spec, review, reviews_json, run_cli, run_gate, spec_text

import pm_gate
import weekly_audit

TEMPLATE = ROOT / "starter-template/.github/workflows/pm-gate.yml"
GOOD_DELIVERY = (
    "# 交付報告\n\n"
    "## 證據對照\n\n| 完成聲明 | 證據 | 缺口 |\n| --- | --- | --- |\n| 步驟減為 3 步 | 測試紀錄第 12 筆 | 無 |\n" + CLOSING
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


class TestGateNumbers(CliCase):
    def test_gates_are_named_by_number_only(self):
        spec = make_spec(self.repo)
        lock(self.repo, spec)
        self.write("project.yaml", "project: demo\ngates:\n  delivery_globs:\n    - deliveries/*.md\n")
        self.write("deliveries/d1.md", GOOD_DELIVERY)
        for letter, number, key in (("a", "1", "gate_a"), ("b", "2", "gate_b"), ("c", "3", "gate_c"), ("d", "4", "gate_d")):
            code, out = run_gate("--repo", self.repo, "--gate", number, *(["--spec", spec] if number == "1" else []))
            self.assertEqual((code, out["gate"]), (0, number), out)
            self.assertIn(key, out)
            self.assertEqual(run_cli("pm_gate.py", "--repo", self.repo, "--gate", letter).returncode, 2, letter)

    def test_each_gate_fails_on_its_own_violation_only(self):
        self.write("project.yaml", "project: demo\ngates:\n  delivery_globs:\n    - deliveries/*.md\n")
        self.write("deliveries/d1.md", GOOD_DELIVERY.replace("缺口", "備註"))
        self.write("notes.md", f"at {REAL_HOME}\n")
        self.write("GLOSSARY.md", "# 術語表\n")
        bad_spec = self.write("spec.md", spec_text(tier="value"))
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "1", "--spec", bad_spec)[0], 1)
        code, out = run_gate("--repo", self.repo, "--gate", "2")
        self.assertEqual((code, ids(out["gate_b"]["findings"])), (1, {"GATE-B-LOCAL-PATH"}))
        self.assertNotIn("gate_c", out)
        code, out = run_gate("--repo", self.repo, "--gate", "3")
        self.assertEqual((code, ids(out["gate_c"])), (1, {"GATE-C-NO-GAP-STATEMENT"}))
        self.assertNotIn("gate_b", out)

    def test_gate_all_runs_everything_and_flags_without_effect_are_gone(self):
        self.write("project.yaml", "project: demo\n")
        for flag in ("--ci", "--fail-on-broken-links"):
            self.assertEqual(run_cli("pm_gate.py", "--repo", self.repo, flag).returncode, 2, flag)
        code, out = run_gate("--repo", self.repo, "--config", self.repo / "project.yaml", "--gate", "all")
        self.assertEqual(code, 0, out)
        for key in ("config_findings", "gate_a", "gate_b", "gate_c", "ci_findings", "ok"):
            self.assertIn(key, out)

    def test_config_is_optional_and_missing_explicit_config_fails_cleanly(self):
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "2")[0], 0)
        code, out = run_gate("--repo", self.repo, "--config", self.repo / "nope.yaml", "--gate", "2")
        self.assertEqual((code, ids(out["config_findings"])), (1, {"CFG-MISSING"}))

    def test_spec_globs_with_committed_sibling_lock(self):
        self.write("project.yaml", "project: demo\ngates:\n  spec_globs:\n    - specs/*.md\n")
        self.write("GLOSSARY.md", "# 術語表\n")
        self.write("specs/checkout.md", spec_text(basis="[術語表](../GLOSSARY.md)"))
        code, out = run_gate("--repo", self.repo, "--gate", "1")
        self.assertEqual((code, ids(out["gate_a"])), (1, {"GATE-A-TRIANGLE-INVALIDATED"}), "a basis without a lock file")
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "1", "--refresh-lock")[0], 0)
        code, out = run_gate("--repo", self.repo, "--gate", "1")
        self.assertEqual((code, out["gate_a_specs"]), (0, [{"spec": "checkout.md", "risk_tier": "feasibility", "findings": 0}]))
        self.assertEqual(list(json.loads((self.repo / "specs/checkout.md.p3lock.json").read_text(encoding="utf-8"))), ["p3_hash"], "only what is compared later")
        self.write("GLOSSARY.md", "# 術語表\n- 新增一條定義\n")
        code, out = run_gate("--repo", self.repo, "--gate", "1")
        self.assertEqual((code, ids(out["gate_a"])), (1, {"GATE-A-TRIANGLE-INVALIDATED"}))
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "1", "--refresh-lock")[0], 0)
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "1")[0], 0)


    def test_a_named_spec_that_the_globs_also_match_is_checked_once(self):
        self.write("project.yaml", "project: demo\ngates:\n  spec_globs:\n    - specs/*.md\n")
        self.write("GLOSSARY.md", "# 術語表\n")
        for name in ("a", "b"):
            self.write(f"specs/{name}.md", spec_text(basis="[術語表](../GLOSSARY.md)", guardrail=""))
        run_gate("--repo", self.repo, "--gate", "1", "--refresh-lock")
        named = ["--spec", self.repo / "specs/a.md"]
        for args in (named, named * 2, ["--spec", "specs/../specs/a.md"]):
            out = run_gate("--repo", self.repo, "--gate", "1", *args, cwd=self.repo)[1]
            self.assertEqual([s["spec"] for s in out["gate_a_specs"]], ["a.md", "b.md"], args)
            self.assertEqual(len(out["gate_a"]), 2)

    def test_refreshing_one_spec_never_confirms_the_others(self):
        self.write("project.yaml", "project: demo\ngates:\n  spec_globs:\n    - specs/*.md\n")
        self.write("GLOSSARY.md", "# 術語表\n")
        for name in ("a", "b"):
            self.write(f"specs/{name}.md", spec_text(basis="[術語表](../GLOSSARY.md)"))
        run_gate("--repo", self.repo, "--gate", "1", "--refresh-lock")
        self.write("GLOSSARY.md", "# 術語表\n- 新增一條定義\n")
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "1", "--spec", self.repo / "specs/a.md", "--refresh-lock")[0], 0)
        found = run_gate("--repo", self.repo, "--gate", "1")[1]["gate_a"]
        self.assertEqual((ids(found), len(found)), ({"GATE-A-TRIANGLE-INVALIDATED"}, 1))
        self.assertIn("b.md", found[0])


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
        self.assertLessEqual({"GATE-C-NO-DIAGRAM", "GATE-C-NO-EVIDENCE", "GATE-C-NO-SENIOR-NOTE"}, found)


class TestEventLog(CliCase):
    def test_log_jsonl_feeds_weekly_audit(self):
        log = self.repo.parent / (self.repo.name + "-log") / "gate.jsonl"
        self.addCleanup(shutil.rmtree, log.parent, True)
        self.write("project.yaml", "project: demo\ngates:\n  delivery_globs:\n    - deliveries/*.md\n")
        self.write("deliveries/d1.md", GOOD_DELIVERY.replace("缺口", "備註"))
        spec = make_spec(self.repo, tier="value", approval="產品負責人，2026-12-20", external=EXTERNAL_SECTION, guardrail="")
        lock(self.repo, spec)
        with mock.patch.dict(os.environ, {"GITHUB_REF": "refs/pull/7/merge"}):
            code, _ = run_gate("--repo", self.repo, "--gate", "all", "--spec", spec, "--log-jsonl", log)
        self.assertEqual(code, 1)
        rows = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
        by_id = {r["check_id"]: r for r in rows if "check_id" in r}
        gate_checks = {cid for cid, (gate, _cat) in pm_gate.CHECKS.items() if gate in ("1", "2", "3")}
        self.assertEqual(set(by_id), gate_checks, "every registered check of an executed gate logs catch or pass")
        self.assertEqual({cid for cid, r in by_id.items() if r["result"] == "catch"}, {"GATE-A-P1-NO-GUARDRAIL", "GATE-C-NO-GAP-STATEMENT"})
        self.assertEqual(by_id["GATE-A-P1-NO-GUARDRAIL"]["category"], "P1")
        spec_rows = [r for r in rows if r.get("event") == "spec"]
        self.assertEqual([(r["risk_tier"], r["escalated"]) for r in spec_rows], [("value", True)])

        self.assertEqual([{k: v for k, v in r.items() if k != "ts"} for r in rows if r.get("event") == "delivery"], [
            {"project": "demo", "gate": "3", "change": "refs/pull/7/merge", "event": "delivery", "delivery": "deliveries/d1.md", "passed": False, "builder": "", "reviewer": "",
             "confusion_count": 1, "user_caught_count": 0, "intervention_rounds": 2, "unclear_points": 0,
             "traced_items": 12, "design_items": 12}])

        p = run_cli("weekly_audit.py", "--input", log, "--json")
        rep = json.loads(p.stdout)
        self.assertEqual((rep["failure_distribution"]["P1"], rep["failure_distribution"]["report"]), (1, 1))
        self.assertEqual(rep["attention_bill"]["by_tier"]["value"], 1)
        self.assertEqual(rep["check_total"], len(gate_checks))

    def test_pr_text_logs_the_closing_record_with_a_key_per_pr(self):
        self.write("project.yaml", "project: demo\ngates:\n  require_pr_review: true\n")
        body = self.write("in/body.md", "- 建置者：Model Alpha 1（主要）\n" + CLOSING.replace("- 介入回合數：2 回合\n", ""))
        reviews = self.write("in/reviews.json", reviews_json(review()))
        log = self.repo / "out" / "gate.jsonl"
        with mock.patch.dict(os.environ, {"GITHUB_REF": "refs/pull/7/merge"}):
            run_gate("--repo", self.repo, "--gate", "3", "--pr-body", body, "--pr-reviews", reviews, "--log-jsonl", log)
        row = next(r for r in map(json.loads, log.read_text(encoding="utf-8").splitlines()) if r.get("event") == "delivery")
        self.assertEqual((row["delivery"], row["change"], row["builder"], row["reviewer"]), ("refs/pull/7/merge", "refs/pull/7/merge", "Model Alpha 1", "model-beta-2"))
        self.assertEqual((row["confusion_count"], row["intervention_rounds"]), (1, None), "a missing number is null, never zero")

    def test_a_delivery_record_says_whether_the_whole_check_passed(self):
        self.write("project.yaml", "project: demo\ngates:\n  delivery_globs:\n    - deliveries/*.md\n")
        self.write("deliveries/d1.md", GOOD_DELIVERY)
        def passed():
            log = self.repo / "out" / "gate.jsonl"
            log.unlink(missing_ok=True)
            run_gate("--repo", self.repo, "--gate", "all", "--log-jsonl", log)
            deliveries = json.loads(run_cli("weekly_audit.py", "--input", log, "--json").stdout)["weekly_numbers"]["deliveries"]
            return [r["passed"] for r in map(json.loads, log.read_text(encoding="utf-8").splitlines()) if r.get("event") == "delivery"], deliveries
        self.assertEqual(passed(), ([True], 1))
        self.write("docs/error-log.md", "| 日期 | 類別 |\n| --- | --- |\n| 2026-12-20 |  |\n")
        self.assertEqual(passed(), ([False], 0), "a later gate blocked the same change")

    def test_two_prs_that_update_one_delivery_file_are_two_deliveries(self):
        self.write("project.yaml", "project: demo\ngates:\n  delivery_globs:\n    - deliveries/*.md\n")
        self.write("deliveries/release.md", GOOD_DELIVERY)
        log = self.repo / "out" / "gate.jsonl"
        for ref in ("refs/pull/7/merge", "refs/pull/7/merge", "refs/pull/8/merge"):
            with mock.patch.dict(os.environ, {"GITHUB_REF": ref}):
                self.assertEqual(run_gate("--repo", self.repo, "--gate", "3", "--log-jsonl", log)[0], 0)
        self.assertEqual(json.loads(run_cli("weekly_audit.py", "--input", log, "--json").stdout)["weekly_numbers"]["deliveries"], 2)

    def test_a_shared_id_says_which_of_its_checks_caught_something(self):
        log = self.repo / "out" / "gate.jsonl"
        def items(cid, *args, **spec):
            log.unlink(missing_ok=True)
            extra = ["--spec", make_spec(self.repo, **spec)] if spec else []
            run_gate("--repo", self.repo, *args, *extra, "--log-jsonl", log)
            row = next(r for r in map(json.loads, log.read_text(encoding="utf-8").splitlines()) if r.get("check_id") == cid)
            self.assertEqual(set(row["items"]), set(pm_gate.CHECK_ITEMS[cid]))
            return {name for name, result in row["items"].items() if result == "catch"}
        flow = dict(tier="usability-new-flow", approval="產品負責人，2026-12-20", external=EXTERNAL_SECTION + NEW_FLOW_SECTION)
        premortem = "GATE-A-P3-PREMORTEM-INCOMPLETE"
        for want, cid, change in (
            (set(), premortem, flow), ({"可點擊雛形", "實際案例推演"}, premortem, {**flow, "external": EXTERNAL_SECTION}),
            ({"事前驗屍"}, premortem, {**flow, "external": flow["external"].replace("一線反對者", "旁人")}),
            ({"前三大未知"}, premortem, {**flow, "external": flow["external"].replace("前三大未知", "其他")}),
            ({"驗收時點"}, "GATE-A-NO-METRIC", {"verify": ""}), ({"成功指標", "驗收時點"}, "GATE-A-NO-METRIC", {"verify": "", "success": "更好用"}),
            ({"止損線"}, "GATE-A-P1-NO-BOUNDARY", {"stop": ""}), ({"系統現況衝擊表"}, "GATE-A-P3-NO-INTERNAL-BASIS", {"impact": ""}),
            ({"依據文件存在"}, "GATE-A-P3-NO-INTERNAL-BASIS", {"basis": "[舊文件](nope.md)"}),
            ({"換賽道替代方案"}, "GATE-A-P3-EXTERNAL-INCOMPLETE", {**flow, "external": flow["external"].replace("換賽道", "其他做法")}),
        ):
            self.assertEqual(items(cid, "--gate", "1", **change), want, (cid, change))
        triangle = "GATE-A-TRIANGLE-INVALIDATED"
        self.assertEqual(items(triangle, "--gate", "1", guardrail="客訴率 < 1%"), {"沒有鎖定檔"})
        self.write("spec.md.p3lock.json", '{"p3_hash": "old"}')
        self.assertEqual(items(triangle, "--gate", "1", guardrail="客訴率 < 1%"), {"依據已變動"})
        self.write("project.yaml", "project: demo\ngates:\n  require_pr_review: true\n")
        body = self.write("in/body.md", "- 建置者：model-alpha-1\n" + CLOSING.replace("- 介入回合數：2 回合\n", ""))
        for want, verdict in (({"審查結論"}, VERDICT.replace("通過", "不通過")), ({"漏了、多了、不符"}, VERDICT.replace("漏了：無", "漏了：第 3 項"))):
            args = ("--gate", "3", "--pr-body", body, "--pr-reviews", self.write("in/reviews.json", reviews_json(review(verdict))))
            self.assertEqual(items("GATE-C-NO-BLIND-REVIEW", *args), want)
            self.assertEqual(items("GATE-C-CLOSING-INCOMPLETE", *args), {"結案數字"})

    def test_every_finding_of_a_shared_id_names_its_item(self):
        source = (ROOT / "pm-gate/bin/pm_gate.py").read_text(encoding="utf-8")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertLessEqual(set(pm_gate.CHECK_ITEMS), set(pm_gate.CHECKS))
        for cid, items in pm_gate.CHECK_ITEMS.items():
            self.assertIn(f"| `{cid}` | {'；'.join(items)} |", readme)
            for m in re.finditer(rf'f?"{cid}: ', source):
                before = source[:m.start()].rstrip(" \n")
                self.assertTrue(before.endswith("_finding(") or re.search(r"\n(?:REVIEW_OUTDATED|WAITING_FOR_REVIEW) =$", before), source[m.start():m.start() + 90])

    def test_approvals_written_in_two_prs_are_two_interruptions(self):
        self.write("project.yaml", "project: demo\ngates:\n  require_pr_spec: true\n")
        make_spec(self.repo)
        body = self.write("in/body.md", spec_text(tier="value", approval="產品負責人，2026-12-20", external=EXTERNAL_SECTION))
        log = self.repo / "out" / "gate.jsonl"
        for ref in ("refs/pull/7/merge", "refs/pull/7/merge", "refs/pull/8/merge"):
            with mock.patch.dict(os.environ, {"GITHUB_REF": ref}):
                run_gate("--repo", self.repo, "--gate", "1", "--pr-body", body, "--log-jsonl", log)
        rep = json.loads(run_cli("weekly_audit.py", "--input", log, "--json").stdout)
        self.assertEqual(rep["attention_bill"]["by_tier"]["value"], 2)

    def test_same_file_name_in_two_folders_is_two_interruptions(self):
        self.write("project.yaml", "project: demo\ngates:\n  spec_globs: [\"docs/specs/**/*.md\"]\n")
        self.write("GLOSSARY.md", "# 術語表\n")
        text = spec_text(tier="value", approval="產品負責人，2026-12-20", external=EXTERNAL_SECTION, basis="[術語表](../../../GLOSSARY.md)")
        for folder in ("checkout", "refund"):
            self.write(f"docs/specs/{folder}/spec.md", text)
            lock(self.repo, f"docs/specs/{folder}/spec.md")
        log = self.repo / "out" / "gate.jsonl"
        for _ in range(2):
            self.assertEqual(run_gate("--repo", self.repo, "--gate", "1", "--log-jsonl", log)[0], 0)
        rep = json.loads(run_cli("weekly_audit.py", "--input", log, "--json").stdout)
        self.assertEqual(rep["attention_bill"]["by_tier"]["value"], 2)

    def test_gates_without_inputs_log_nothing(self):
        log = self.repo / "out" / "gate.jsonl"
        run_gate("--repo", self.repo, "--gate", "1", "--log-jsonl", log)
        run_gate("--repo", self.repo, "--gate", "3", "--log-jsonl", log)
        self.assertFalse(log.exists())

    def test_check_registry_and_audit_agree_on_categories(self):
        for cid, (_gate, category) in pm_gate.CHECKS.items():
            self.assertEqual(weekly_audit.category_of({"check_id": cid}), category, cid)
        self.assertEqual(pm_gate.RISK_TIERS, weekly_audit.RISK_TIERS)


class TestAWrongSettingIsReported(CliCase):
    """A field of the wrong type is a finding with a plain-language summary, never a crash."""

    def found(self, setting, gate="all"):
        self.write("project.yaml", "project: demo\n" + setting)
        self.write("AGENTS.md", "x\n" * 151)
        self.write("docs/a.md", "# 依據\n")
        spec, summary = self.write("spec.md", spec_text(basis="[依據](docs/a.md)")), self.repo / "summary.md"
        summary.unlink(missing_ok=True)
        code, out = run_gate("--repo", self.repo, "--gate", gate, "--spec", spec, "--summary-md", summary)
        self.assertEqual(code, 0 if out["ok"] else 1)
        return [f for f in out.get("config_findings", []) if f.startswith("CFG-")], summary.read_text(encoding="utf-8"), out

    def test_every_wrong_type_is_named(self):
        lists = ("ssot_dirs", "gates.spec_globs", "gates.delivery_globs", "gates.pm_report_globs", "gates.local_path_ignore_globs")
        bad = [("gates.agents_max_lines", v) for v in ("150行", "many", "[1]", "true", "''", "1.5")] + [(key, v) for key in lists for v in ("[123]", "[docs/*.md, true]", "docs")]
        bad += [(key, v) for key in lists[1:4] for v in ("['']", "[/docs/*.md]", "[docs/**.md]")]
        for key, value in bad:
            name = key.split(".")[-1]
            cfg, summary, _ = self.found(f"gates:\n  {name}: {value}\n" if "." in key else f"{name}: {value}\n")
            self.assertEqual(ids(cfg), {"CFG-BAD-TYPE"}, (key, value))
            self.assertIn(key, cfg[0])
            self.assertIn(key, summary)

    def test_the_other_checks_go_on_with_the_default(self):
        for value, limit in (("150行", 150), ("151", 151)):
            cfg, _, out = self.found(f"gates:\n  agents_max_lines: {value}\n", "2")
            self.assertEqual((out["gate_b"]["agents_md_max_lines"], bool(out["gate_b"]["agents_md_findings"]), bool(cfg)), (limit, limit == 150, limit == 150), value)

    def test_a_single_gate_that_reads_the_setting_reports_it_too(self):
        for gate in ("1", "3"):
            for setting in ("gates:\n  spec_globs: [/docs/*.md]\n", "ssot_dirs: [123]\n"):
                cfg, summary, _ = self.found(setting, gate)
                self.assertEqual(ids(cfg), {"CFG-BAD-TYPE"}, (gate, setting))
                self.assertIn("CFG-BAD-TYPE", summary)

    def test_right_settings_are_not_reported(self):
        for setting in ("ssot_dirs: [docs, \"2024\"]\n", "gates:\n  agents_max_lines: 200\n  spec_globs: [\"docs/specs/**/*.md\", \"**/*.spec.md\"]\n  local_path_ignore_globs: [vendor/**.js]\n", "gates:\n  spec_globs: []\n"):
            self.assertEqual(self.found(setting)[0], [], setting)


class TestCiWorkflowSafety(CliCase):
    def test_template_is_pinned_zero_secret_and_pull_request_only(self):
        tpl = TEMPLATE.read_text(encoding="utf-8")
        self.assertEqual(pm_gate.check_ci_workflow_safety(tpl), [])
        self.assertIn("repository: champagne5722/pm-core", tpl)
        self.assertIsNotNone(re.search(r"^on:\s*\n\s+pull_request:", tpl, re.M))
        self.assertIsNone(re.search(r"^\s+push:", tpl, re.M))
        for forbidden in ("secrets.", "DEPLOY_KEY", "ssh-key", "token:"):
            self.assertNotIn(forbidden, tpl)
        for action_ref in re.findall(r"uses:\s*\S+@(\S+)", tpl):
            self.assertRegex(action_ref, r"^[0-9a-f]{40}$")

    def test_cross_org_private_reusable_workflow_rejected(self):
        wf = "jobs:\n  check:\n    uses: champagne5722/pm-agent-playbook/.github/workflows/pm-gate.yml@v1\n"
        self.assertIn("CI-CROSS-ORG-PRIVATE-REUSABLE", ids(pm_gate.check_ci_workflow_safety(wf)))

    def test_the_private_handbook_is_never_fetched(self):
        sha, name = "c" * 40, "champagne5722/pm-agent-playbook"
        for line in (f"repository: {name}", f'repository: "{name}"  # x', "repository: Champagne5722/PM-Agent-Playbook", f"with: {{ repository: {name}, ref: {sha} }}",
                     f"- run: git clone https://github.com/{name}.git", f"- run: gh repo clone {name}", f"- run: gh api repos/{name}/contents/x",
                     f"- run: |\n          git clone \\\n            https://github.com/{name}.git", f"- run: pip install git+https://github.com/{name}", f"- run: npm i github:{name}#main",
                     f"- run: echo ' # ' && git -C x clone https://github.com/{name}", f"- env: {{ URL: 'https://github.com/{name}' }}", "- run: gh repo clone pm-agent-playbook"):
            for core in ("", f"  - uses: actions/checkout@v4\n    with:\n      repository: champagne5722/pm-core\n      ref: {sha}\n"):
                wf = f"steps:\n{core}  - uses: actions/checkout@v4\n    with:\n      {line}\n      ref: {sha}\n"
                self.assertEqual(ids(pm_gate.check_ci_workflow_safety(wf)), {"CI-CROSS-ORG-PRIVATE-REUSABLE"}, line)
                self.write(".github/workflows/x.yml", wf)
                self.assertEqual(ids(run_gate("--repo", self.repo, "--gate", "ci")[1]["ci_findings"]), {"CI-CROSS-ORG-PRIVATE-REUSABLE"}, line)
        for line in (f"# repository: {name}", f"if: github.repository != '{name}'", f"repository: {name}-public", f"name: x  # 不可取用 {name}", f'name: "x"  # 不可取用 {name}', "path: my-pm-agent-playbook"):
            self.write(".github/workflows/x.yml", f"jobs:\n  a:\n    {line}\n    runs-on: ubuntu-latest\n")
            self.assertEqual(run_gate("--repo", self.repo, "--gate", "ci")[1]["ci_findings"], [], line)

    def test_a_comment_about_pm_core_is_not_a_use_of_it(self):
        def found(text):
            self.write(".github/workflows/deploy.yml", text)
            code, out = run_gate("--repo", self.repo, "--gate", "ci")
            self.assertEqual(code, 1 if out["ci_findings"] else 0)
            return out["ci_findings"]
        steps = "steps:\n  - uses: actions/checkout@v4\n    with:\n      ref: main\n"
        for comment in ("# 規範參考 pm-core\n", "name: 部署  # 規範參考 champagne5722/pm-core\n", "    # repository: champagne5722/pm-core\n"):
            self.assertEqual(found(comment + steps), [], comment)
            self.assertEqual(found(comment + "steps: []\n"), [], comment)
        for name in ("champagne5722/pm-core", "'champagne5722/pm-core'  # 共用檢查"):
            self.assertEqual(ids(found(steps + f"      repository: {name}\n")), {"CI-MUTABLE-REF-FORBIDDEN"}, name)
        self.assertEqual(ids(found("steps:\n  - run: git clone https://github.com/champagne5722/pm-core  # 共用檢查\n")), {"CI-MISSING-PINNED-REF"})

    def test_the_finding_names_the_workflow_file(self):
        use = "steps:\n  - uses: actions/checkout@v4\n    with:\n      repository: champagne5722/pm-core\n"
        self.write(".github/workflows/a.yml", use + "      ref: main\n")
        self.write(".github/workflows/b.yml", use)
        self.write(".github/workflows/c.yml", use + f"      ref: {'a' * 40}\n")
        self.write(".github/workflows/d.yml", "steps:\n  - run: gh repo clone champagne5722/pm-agent-playbook\n")
        found = run_gate("--repo", self.repo, "--gate", "ci")[1]["ci_findings"]
        self.assertEqual([(f.split(":")[0], f.split(": ")[1].split("：")[0]) for f in found],
                         [("CI-MUTABLE-REF-FORBIDDEN", "a.yml"), ("CI-MISSING-PINNED-REF", "b.yml"), ("CI-CROSS-ORG-PRIVATE-REUSABLE", "d.yml")])

    def test_mutable_or_missing_ref_rejected(self):
        for ref in ("main", "v1"):
            wf = f"steps:\n  - uses: actions/checkout@v4\n    with:\n      repository: champagne5722/pm-core\n      ref: {ref}\n"
            self.assertIn("CI-MUTABLE-REF-FORBIDDEN", ids(pm_gate.check_ci_workflow_safety(wf)), ref)
        self.assertIn("CI-MISSING-PINNED-REF", ids(pm_gate.check_ci_workflow_safety("steps: []\n")))

    def test_a_quoted_ref_is_read_like_a_plain_one(self):
        for checkout in ("      repository: champagne5722/pm-core\n", "      path: x\n"):
            head = "steps:\n  - uses: actions/checkout@v4\n    with:\n" + checkout
            for quote in ("'", '"'):
                pinned, moving = (pm_gate.check_ci_workflow_safety(f"{head}      ref: {quote}{ref}{quote}  # note\n") for ref in ("a" * 40, "main"))
                self.assertEqual((pinned, ids(moving)), ([], {"CI-MUTABLE-REF-FORBIDDEN"}), checkout + quote)
                self.assertEqual(ids(pm_gate.check_ci_workflow_safety(f"{head}      ref: {quote}{quote}\n")), {"CI-MISSING-PINNED-REF"})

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
            "      repository: champagne5722/pm-core\n"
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
    SOURCES = ["pm-gate/bin/pm_gate.py", "pm-gate/bin/weekly_audit.py", "docs/workflow.md", "starter-template/.github/workflows/pm-gate.yml",
               "starter-template/.github/workflows/pm-handoff-gate.yml", "starter-template/.github/workflows/pm-gate-review.yml", "pm-gate/bin/init_project.py"]

    def test_no_framework_or_pack_names_in_gates_docs_or_template(self):
        for rel in self.SOURCES:
            text = (ROOT / rel).read_text(encoding="utf-8").lower()
            for forbidden in ("matt", "pocock", "pstack", "grill-me", "diagram-design", "known_packs"):
                self.assertNotIn(forbidden, text, f"{forbidden} leaked into {rel}")

    def test_shipped_files_are_not_bound_to_any_skill(self):
        # The only mentions left explain the skipped third-party folders, whatever the tool is called, and the removed setting.
        allowed = re.compile(r"\.工具名稱/skills/|TOOL_SKILLS_RE|installed in skills/|CFG-REMOVED-SKILLS|`skills`|cfg\.pop\(")
        rels = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-co", "--exclude-standard"], capture_output=True, text=True, check=True).stdout.split()
        found = [f"{rel}: {line.strip()}" for rel in rels if not rel.startswith("tests/") and (ROOT / rel).is_file()
                 for line in [rel, *(ROOT / rel).read_text(encoding="utf-8").splitlines()]
                 if re.search("skill|技能", line, re.I) and not allowed.search(line)]
        self.assertEqual(found, [])

    def test_installed_skills_never_change_the_result(self):
        with tempfile.TemporaryDirectory() as td:
            repo = init_repo(td)
            spec = make_spec(repo, guardrail="")
            before = run_gate("--repo", repo, "--gate", "all", "--spec", spec)
            (repo / ".claude/skills/any").mkdir(parents=True)
            (repo / ".claude/skills/any/SKILL.md").write_text("# any\n[x](missing.md)\n", encoding="utf-8")
            self.assertEqual(run_gate("--repo", repo, "--gate", "all", "--spec", spec), before)
            self.assertEqual(before[0], 1)

    def test_scripts_are_stdlib_only(self):
        stdlib = {"__future__", "argparse", "collections", "datetime", "fnmatch", "hashlib", "html", "io", "json", "os", "pathlib", "re",
                  "subprocess", "sys", "typing", "urllib", "zipfile", "unicodedata", "zlib"} | {p.stem for p in BIN.glob("*.py")}
        for script in sorted(BIN.glob("*.py")):
            mods = set(re.findall(r"^(?:from|import)\s+([a-zA-Z_]+)", script.read_text(encoding="utf-8"), re.M))
            self.assertLessEqual(mods, stdlib, script.name)

    def test_no_emoji_and_no_personal_handles_in_shipped_files(self):
        emoji = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")
        for p in [ROOT / "README.md", ROOT / "docs/workflow.md", TEMPLATE, *sorted(BIN.glob("*.py")), Path(__file__)]:
            text = p.read_text(encoding="utf-8")
            self.assertIsNone(emoji.search(text), p.name)
            self.assertNotRegex(text, r"(?i)/(?:users|home)/[a-z]", p.name)

    def test_readme_states_the_role_and_documents_every_cli(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("封存", readme)
        for needle in ("pm-agent-playbook", "40", "--gate 1", "--gate all", "weekly_audit.py", "gh_account_guard.py", "--log-jsonl",
                       "check-push", "git_pre_push_guard.sh", "fetch_gate_logs.py", "--no-verify", "init_project.py", "--existing", "--check", "--require-check", "--base", "--repos", "--gate 4", "error_log", "--diff-files", "--pr-body", "--pr-reviews", "--summary-md", "require_pr_spec", "require_pr_review"):
            self.assertIn(needle, readme)

    def test_workflow_doc_is_the_only_copy_of_the_rules(self):
        doc = (ROOT / "docs/workflow.md").read_text(encoding="utf-8")
        for needle in ("P1", "P2", "P3", "三角失效", "外部", *pm_gate.RISK_TIERS, "事前驗屍", "一線反對者", "極端例外", "現況衝突", "商業護欄", "前三大未知", "外部對標", "換賽道", "未知風險", "未查證",
                       "看不懂次數", "親自抓漏次數", "介入回合數", "沒講清楚的卡點數", "設計條目對回目標句的比例", "商業回推鏈", "止損線", "驗收時點", "系統現況衝擊表",
                       "漏了", "多了", "不符", "可點擊雛形", "案例推演", "小修", "短驗收卡", "每個新對話", "特批逃生門", "例外與填錯處置", "若 P 則 Q", "四本帳", "資深產品經理會多看的一點", "盲審", "每週", "關卡 1", "關卡 2", "關卡 3", "關卡 4"):
            self.assertIn(needle, doc)
        self.assertFalse(doc.startswith("---"), "a plain document has no tool-specific header")
        for rel in ("README.md", "starter-template/AGENTS.md", "starter-template/README.md", "starter-template/docs/specs/README.md"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("docs/workflow.md", text, rel)
            self.assertNotRegex(text, r"(?m)^\| `(?:feasibility|value)`", f"{rel} repeats the risk table")


if __name__ == "__main__":
    unittest.main(verbosity=2)
