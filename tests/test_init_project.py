"""init_project.py: new projects, adding the gates to an existing project, and the self-check."""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, ids, init_repo, run_gate

import pm_gate

STARTER = ROOT / "starter-template"
EXPECTED = {
    "AGENTS.md", "README.md", "project.yaml", "docs/specs/README.md", "docs/deliveries/README.md", "docs/reports/README.md",
    "docs/error-log.md",
    ".github/workflows/pm-gate.yml", ".github/workflows/pm-gate-review.yml", ".github/workflows/pm-handoff-gate.yml",
    ".github/ISSUE_TEMPLATE/work-item.md", ".github/PULL_REQUEST_TEMPLATE.md",
}


class InitCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.base = Path(self._td.name).resolve()
        self.target = self.base / "my-app"

    def files(self):
        return {p.relative_to(self.target).as_posix() for p in self.target.rglob("*") if p.is_file()}


FAKE_GH = r'''#!%s
import os, sys
from pathlib import Path
d = Path(os.environ["FAKE_GH_DIR"])
with (d / "calls").open("a") as fh:
    fh.write(" ".join(sys.argv[1:]) + "\\n")
path = sys.argv[2].split("?")[0].replace("/", "_") if sys.argv[1:2] == ["api"] else "none"
if "--method" in sys.argv:
    path = sys.argv[sys.argv.index("--method") + 1] + "_" + path
    (d / "sent").write_text(sys.stdin.read())
    if (d / path).exists():
        # GitHub now reports the new rule for the main branch.
        import json
        rules = d / "repos_acme-org_shop_rules_branches_main"
        old = json.loads(rules.read_text()) if rules.exists() else []
        rules.write_text(json.dumps(old + json.loads((d / "sent").read_text())["rules"]))
f = d / path
if f.exists():
    print(f.read_text())
    sys.exit(0)
err = d / "error"
sys.stderr.write(err.read_text() if err.exists() else "gh: Not Found (HTTP 404)")
sys.exit(1)
''' % sys.executable
FREE_PLAN = "gh: Upgrade to GitHub Pro or make this repository public to enable this feature. (HTTP 403)"
# The example response in GitHub's API description, docs.github.com/rest/repos/rules#get-rules-for-a-branch
DOC_RULES = [
    {"type": "commit_message_pattern", "ruleset_source_type": "Repository", "ruleset_source": "monalisa/my-repo", "ruleset_id": 42,
     "parameters": {"operator": "starts_with", "pattern": "issue"}},
    {"type": "commit_author_email_pattern", "ruleset_source_type": "Organization", "ruleset_source": "my-org", "ruleset_id": 73,
     "parameters": {"operator": "contains", "pattern": "github"}},
]
ITEMS = ("設定檔", "PR 檢查流程檔", "審查後重跑流程檔", "交接白板流程檔", "入口檔", "主線必過檢查")


class CoreCase(InitCase):
    """Runs the script from a committed copy of pm-core, so the version comparison has a real commit to look at."""

    def setUp(self):
        super().setUp()
        self.core = init_repo(self.base / "core")
        for part in ("pm-gate", "starter-template"):
            shutil.copytree(ROOT / part, self.core / part, ignore=shutil.ignore_patterns("__pycache__"))
        self.ref = self.commit()
        for path in (self.core / "starter-template/.github/workflows").glob("*.yml"):  # then the commit that only pins, as this repo does it
            path.write_text(re.sub(r"(?m)^(\s*ref: )[0-9a-f]{40}", rf"\g<1>{self.ref}", path.read_text(encoding="utf-8")), encoding="utf-8")
        self.commit()
        self.gh = self.base / "gh-bin"
        self.gh.mkdir()
        (self.gh / "gh").write_text(FAKE_GH, encoding="utf-8")
        (self.gh / "gh").chmod(0o755)

    def commit(self):
        git = ["git", "-C", str(self.core), "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-qm", "x"], check=True)
        return subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

    def run_core(self, *args):
        env = dict(os.environ, PATH=f"{self.gh}{os.pathsep}{os.environ['PATH']}", FAKE_GH_DIR=str(self.gh))
        return subprocess.run([sys.executable, str(self.core / "pm-gate/bin/init_project.py"), "--target", str(self.target), *args],
                              env=env, capture_output=True, text=True, check=False)

    def remote(self, contexts=(), rules=(), level="everyone", merged=True):
        """The project has a GitHub remote whose main branch requires these checks (branch protection, ruleset). merged: the PR workflow is on that branch."""
        init_repo(self.target)
        subprocess.run(["git", "-C", str(self.target), "remote", "add", "origin", "https://github.com/acme-org/shop.git"], check=False, capture_output=True)
        api = {"repos_acme-org_shop": {"default_branch": "main"},
               "repos_acme-org_shop_branches_main": {"protection": {"required_status_checks": {"enforcement_level": level, "contexts": list(contexts)}}}}
        if rules is not None:
            api["repos_acme-org_shop_rules_branches_main"] = [
                *DOC_RULES, {"type": "deletion", "ruleset_source_type": "Repository", "ruleset_source": "acme-org/shop", "ruleset_id": 7},
                {"type": "required_status_checks", "ruleset_source_type": "Repository", "ruleset_source": "acme-org/shop", "ruleset_id": 7,
                 "parameters": {"strict_required_status_checks_policy": False, "do_not_enforce_on_create": False,
                                "required_status_checks": [{"context": c, "integration_id": 15368} for c in rules]}}]
        for name in ("rules_branches_main", "contents_.github_workflows_pm-gate.yml"):
            (self.gh / f"repos_acme-org_shop_{name}").unlink(missing_ok=True)
        if merged:
            api["repos_acme-org_shop_contents_.github_workflows_pm-gate.yml"] = {"type": "file"}
        for name, data in api.items():
            (self.gh / name).write_text(json.dumps(data), encoding="utf-8")

    def results(self, proc):
        found = {}
        for line in proc.stdout.splitlines():
            m = re.match(r"(通過|不通過)：(" + "|".join(ITEMS) + r")", line)
            if m:
                found[m.group(2)] = m.group(1)
        return found


class TestInitProject(CoreCase):
    def init(self, *extra, project="my-app"):
        return self.run_core("--project", project, *extra)

    def test_dry_run_lists_files_and_writes_nothing(self):
        proc = self.init("--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        for rel in EXPECTED:
            self.assertIn(f"建立：{rel}", proc.stdout)
        self.assertFalse(self.target.exists())

    def test_new_project_passes_every_gate(self):
        proc = self.init("--pm-core-ref", self.ref)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.files(), EXPECTED)
        for rel in EXPECTED:
            self.assertNotIn("__PROJECT_NAME__", (self.target / rel).read_text(encoding="utf-8"), rel)
        for name in ("pm-gate.yml", "pm-handoff-gate.yml"):
            text = (self.target / ".github/workflows" / name).read_text(encoding="utf-8")
            self.assertEqual(re.findall(r"(?m)^\s*ref:\s*([0-9a-f]{40})\b", text), [self.ref])
            self.assertEqual(pm_gate.check_ci_workflow_safety(text), [])
        code, out = run_gate("--repo", self.target, "--gate", "all")
        self.assertEqual((code, out["ok"], out["project"]), (0, True, "my-app"), out)

    def test_a_template_pinned_to_another_version_is_refused_before_anything_is_written(self):
        with (self.core / "pm-gate/bin/pm_gate.py").open("a", encoding="utf-8") as fh:
            fh.write("# newer rule\n")
        new = self.commit()
        for mode in ((), ("--existing",), ("--dry-run",)):
            proc = self.init(*mode)
            self.assertEqual(proc.returncode, 1, mode)
            for needle in (self.ref, "檢查程式", "--pm-core-ref", "推送"):
                self.assertIn(needle, proc.stdout)
            self.assertNotIn(new, proc.stdout, "GitHub may not have this commit yet")
            self.assertFalse(self.target.exists(), mode)
        subprocess.run(["git", "-C", str(self.core), "update-ref", "refs/remotes/origin/main", new], check=True)
        self.assertIn(f"--pm-core-ref {new}", self.init().stdout, "a pushed commit is named")
        for ref, code in (("b" * 40, 1), (self.ref, 1), (new, 0)):
            self.assertEqual(self.init("--pm-core-ref", ref).returncode, code, ref)
        self.assertEqual(self.init().returncode, 1)
        for name in ("pm-gate.yml", "pm-handoff-gate.yml"):
            self.assertIn(new, (self.target / ".github/workflows" / name).read_text(encoding="utf-8"))
        self.assertEqual(self.init("--existing").returncode, 0, "workflows that are already there are not written, so their pin is not judged here")

    def test_the_result_of_the_self_check_decides_the_exit_code_of_a_new_project(self):
        proc = self.init()
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertEqual(set(self.results(proc)), set(ITEMS) - {"主線必過檢查"})
        self.assertIn("--require-check", proc.stdout, "what is left to do is said")
        self.assertFalse((self.gh / "calls").exists(), "GitHub is not asked when nobody asked to require the check")
        with (self.core / "starter-template/AGENTS.md").open("w", encoding="utf-8") as fh:
            fh.write("# 規則\n")
        proc = self.init("--force")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual({k for k, v in self.results(proc).items() if v == "不通過"}, {"入口檔"})

    def template(self, folder):
        text = (self.target / f"docs/{folder}/README.md").read_text(encoding="utf-8")
        return re.search(r"```markdown\n([\s\S]*?)```", text).group(1)

    def gates(self, spec=None, delivery=None):
        """Findings for a spec and a delivery written from the starter templates."""
        for folder, text in (("specs", spec), ("deliveries", delivery)):
            if text is not None:
                (self.target / f"docs/{folder}/x.md").write_text(text, encoding="utf-8")
        if spec is not None:  # the command the template tells people to run
            run_gate("--repo", self.target, "--gate", "1", "--spec", self.target / "docs/specs/x.md", "--refresh-lock")
        out = run_gate("--repo", self.target, "--gate", "all")[1]
        return ids(out["gate_a"]), ids(out["gate_c"])

    LOW = {"GATE-A-NO-METRIC", "GATE-A-P1-NO-GUARDRAIL", "GATE-A-P1-NO-BOUNDARY", "GATE-A-P2-NO-RESTATED-GOAL", "GATE-A-P2-NO-RISK-TIER",
           "GATE-A-P3-NO-INTERNAL-BASIS", "GATE-A-P3-NO-UNKNOWNS"}
    HIGH = {"GATE-A-P2-NO-DECISION-APPROVAL", "GATE-A-P3-PREMORTEM-INCOMPLETE", "GATE-A-P3-EXTERNAL-INCOMPLETE"}

    def test_untouched_templates_prove_nothing(self):
        self.init()
        spec, delivery = self.template("specs"), self.template("deliveries")
        self.assertEqual(self.gates(spec, delivery), (self.LOW, {"GATE-C-NO-EVIDENCE", "GATE-C-NO-GAP-STATEMENT", "GATE-C-CLOSING-INCOMPLETE"}))
        self.assertEqual(self.gates(spec.replace("風險分級：", "風險分級：value"))[0], self.LOW - {"GATE-A-P2-NO-RISK-TIER"} | self.HIGH)

    def fill(self, text, values, tables):
        for label, value in values.items():
            self.assertIn(f"- {label}：\n", text)
            text = text.replace(f"- {label}：\n", f"- {label}：{value}\n")
        for rows in tables:
            text = re.sub(r"(?m)(?:^\|(?:  \|)+\n)+", lambda m: rows, text, count=1)
        return text

    def test_filled_templates_pass_the_first_time(self):
        self.init()
        (self.target / "docs/glossary.md").write_text("# 術語表\n", encoding="utf-8")
        spec = self.fill(self.template("specs"), {
            "成功指標": "結帳完成率 >= 92%", "反指標": "客訴率 < 1%", "不做範圍": "退款流程", "止損線": "連續 2 週未達 85%", "驗收時點": "上線滿 28 天後看結帳完成率", "目標重述": "讓回訪客戶三步內完成結帳", "風險分級": "value",
            "決策者核准": "王小明，2026-12-20", "內部依據": "[術語表](../glossary.md)", "一線反對者": "客服嫌多一種折扣", "極端例外": "兩台裝置同時結帳",
            "現況衝突": "會員折扣占用同一欄位", "商業護欄": "折扣超過毛利", "可點擊雛形": "https://example.com/prototype"}, [
            "| 結帳頁 | 要改 | 無 |\n",
            "".join(f"| 未知{n} | 王小姐用兩張券 | 少收 200 元 | A 禁止、B 上限；建議 A |\n" for n in "甲乙丙"),
            "| 同業甲 | 免填地址 | 官網說明頁 |\n| 同業乙 | 一個按鈕 | 《2026 產業報告》 |\n", "| 王小姐回購 | 訂單頁點再買一次 | 三步完成 |\n"])
        spec = re.sub(r"(## 未知風險\n(?:<!--.*-->\n)?)- *\n", r"\1- 折價券能不能疊加\n", spec)
        spec = re.sub(r"(### 換賽道替代方案\n(?:<!--.*-->\n)?)- *\n", r"\1- 改成每月自動出貨的訂閱制\n", spec)
        delivery = self.fill(self.template("deliveries"), {
            "看不懂次數": "0", "親自抓漏次數": "0", "介入回合數": "1", "沒講清楚的卡點數": "0", "設計條目對回目標句的比例": "3/3",
            "商業回推鏈": "營收來自回訪客戶，所以先減步驟", "缺口": "匯出功能尚未驗證"}, ["| 步驟減為 3 步 | 測試紀錄第 12 筆 |\n"])
        self.assertEqual(self.gates(spec, delivery), (set(), set()))
        self.assertEqual(self.gates(spec.replace("風險分級：value", "風險分級：usability-new-flow"))[0], set())
        for part in ("### 只有新動線才要填", "### 系統現況衝擊表"):
            self.assertIn(part, spec)
        untested = re.sub(r"### 只有新動線才要填[\s\S]*", "", spec)
        self.assertEqual(self.gates(untested)[0], set())
        self.assertEqual(self.gates(untested.replace("風險分級：value", "風險分級：usability-new-flow"))[0], {"GATE-A-P3-PREMORTEM-INCOMPLETE"})
        low = spec.split("## 高風險", 1)[0]
        self.assertEqual(self.gates(low)[0], {"GATE-A-P3-PREMORTEM-INCOMPLETE", "GATE-A-P3-EXTERNAL-INCOMPLETE"})
        self.assertEqual(self.gates(re.sub("- 決策者核准：.*\n", "- 決策者核准：\n", low).replace("風險分級：value", "風險分級：feasibility"))[0], set())

    def test_the_delivery_template_asks_for_the_same_evidence_and_gaps_as_the_pr_template(self):
        self.init()
        delivery, pr = self.template("deliveries"), (self.target / ".github/PULL_REQUEST_TEMPLATE.md").read_text(encoding="utf-8")
        for part in ("| 完成聲明 | 證據 |\n| --- | --- |\n|  |  |\n", "## 缺口聲明\n", "- 缺口：\n"):
            self.assertIn(part, pr)
            self.assertIn(part, delivery)
        done = delivery.replace("|  |  |\n", "| 登入頁可正常開啟 | 測試紀錄第 3 筆 |\n")
        self.assertEqual(self.gates(delivery=done)[1], {"GATE-C-NO-GAP-STATEMENT", "GATE-C-CLOSING-INCOMPLETE"}, "the gap has its own line")
        self.assertIn("GATE-C-NO-EVIDENCE", self.gates(delivery=done.replace("## 缺口聲明", "| 匯出功能未測 |  |\n\n## 缺口聲明").replace("筆 |\n\n|", "筆 |\n|"))[1])

    def test_markdown_reports_are_checked_too(self):
        self.init()
        (self.target / "docs/reports/r.md").write_text("# 報告\n", encoding="utf-8")
        self.assertIn("GATE-C-NO-SENIOR-NOTE", self.gates()[1])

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


class TestSelfCheck(CoreCase):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.run_core("--project", "my-app", "--pm-core-ref", self.ref).returncode, 0)
        self.remote(["pm-gate"])

    def failed(self):
        proc = self.run_core("--check")
        res = self.results(proc)
        self.assertEqual(set(res), set(ITEMS), proc.stdout + proc.stderr)
        bad = {k for k, v in res.items() if v == "不通過"}
        self.assertEqual(proc.returncode, 1 if bad else 0)
        self.assertEqual(proc.stdout.count("下一步："), len(bad))
        return bad, proc.stdout

    def test_a_connected_project_passes_with_either_kind_of_protection(self):
        self.assertEqual(self.failed()[0], set())
        self.remote([], ["pm-gate"])
        self.assertEqual(self.failed()[0], set())

    def test_a_missing_or_wrong_config(self):
        (self.target / "project.yaml").write_text("project: x\nnope: 1\n", encoding="utf-8")
        self.assertEqual(self.failed()[0], {"設定檔"})
        (self.target / "project.yaml").unlink()
        self.assertEqual(self.failed()[0], {"設定檔"})

    def test_a_config_that_switches_gates_off_is_not_connected(self):
        path = self.target / "project.yaml"
        good = path.read_text(encoding="utf-8")
        for old, new in (("require_pr_spec: true", "require_pr_spec: false"), ("  require_pr_review: true\n", ""), ("spec_globs: [\"docs/specs/**/*.md\"]", "spec_globs: []")):
            self.assertIn(old, good)
            path.write_text(good.replace(old, new), encoding="utf-8")
            bad, text = self.failed()
            self.assertEqual(bad, {"設定檔"}, new)
            self.assertIn(old.split(":")[0].strip(), text)
        path.write_text(good, encoding="utf-8")
        (self.target / "docs/error-log.md").rename(self.target / "docs/mistakes.md")
        bad, text = self.failed()
        self.assertEqual(bad, {"設定檔"})
        self.assertIn("docs/error-log.md", text)
        path.write_text(good + "  error_log: docs/mistakes.md\n", encoding="utf-8")
        self.assertEqual(self.failed()[0], set())

    def test_a_workflow_that_only_changed_its_pin_is_not_connected(self):
        for name, item, needles in (("pm-gate.yml", "PR 檢查流程檔", ("--pr-body", "--pr-reviews", "--diff-files", "--base", "branches:")),
                                    ("pm-handoff-gate.yml", "交接白板流程檔", ("minute: '2-digit'", "--latest-comment-date"))):
            path = self.target / ".github/workflows" / name
            good = path.read_text(encoding="utf-8")
            if name == "pm-gate.yml":
                for old in ("  pull_request:\n", "  pull_request_review:\n  pull_request:\n"), ("    runs-on:", "    if: github.event.pull_request.draft == false\n    runs-on:"):
                    self.assertIn(old[0], good)
                    path.write_text(good.replace(*old, 1), encoding="utf-8")
                    bad, text = self.failed()
                    self.assertEqual(bad, {item}, old)
                    self.assertIn("整份取代", text)
            for needle in needles:
                path.write_text(good.replace(needle, "") + f"# {needle}\n", encoding="utf-8")
                bad, text = self.failed()
                self.assertEqual(bad, {item}, needle)
                self.assertIn("整份取代", text)
                path.write_text(good.replace(needle, "").replace(self.ref, "b" * 40), encoding="utf-8")
                self.assertIn("整份取代", self.failed()[1], "an old file with an old pin is replaced in one step")
            path.write_text(good.replace("Asia/Taipei", "Asia/Tokyo").replace("timeout-minutes: 5", "timeout-minutes: 9"), encoding="utf-8")
            self.assertEqual(self.failed()[0], set())

    def test_missing_unpinned_or_old_workflows(self):
        gate, handoff = (self.target / ".github/workflows" / n for n in ("pm-gate.yml", "pm-handoff-gate.yml"))
        good = gate.read_text(encoding="utf-8")
        handoff.unlink()
        self.assertEqual(self.failed()[0], {"交接白板流程檔"})
        gate.write_text(good.replace(self.ref, "main"), encoding="utf-8")
        self.assertEqual(self.failed()[0], {"PR 檢查流程檔", "交接白板流程檔"})
        gate.write_text(good.replace(self.ref, "b" * 40), encoding="utf-8")
        self.assertIn("找不到", self.failed()[1])
        gate.write_text(good.replace("champagne5722/pm-core #", "acme-org/other #"), encoding="utf-8")
        self.assertEqual(self.failed()[0], {"PR 檢查流程檔", "交接白板流程檔"})

    def test_the_rerun_workflow_is_part_of_the_connection(self):
        path = self.target / ".github/workflows/pm-gate-review.yml"
        good = path.read_text(encoding="utf-8")
        for text in (None, "name: x\n", good.replace("actions: write", "actions: read"), good.replace("reRunWorkflow", "getWorkflowRun")):
            path.unlink() if text is None else path.write_text(text, encoding="utf-8")
            self.assertEqual(self.failed()[0], {"審查後重跑流程檔"}, text)

    def test_version_is_judged_by_the_check_program_not_by_the_commit(self):
        (self.core / "note.md").write_text("only a document changed\n", encoding="utf-8")
        self.commit()
        self.assertEqual(self.failed()[0], set())
        with (self.core / "pm-gate/bin/pm_gate.py").open("a", encoding="utf-8") as fh:
            fh.write("# newer rule\n")
        new = self.commit()
        bad, text = self.failed()
        self.assertEqual(bad, {"PR 檢查流程檔", "交接白板流程檔"})
        self.assertIn(new, text, "the next step names the commit to pin")
        for ref, want in ((self.ref, bad), (new, set())):  # a quoted pin is compared like a plain one
            for name in ("pm-gate.yml", "pm-handoff-gate.yml"):
                path = self.target / ".github/workflows" / name
                path.write_text(re.sub(r"(?m)^(\s*ref: )['\"]?[0-9a-f]{40}['\"]?", rf'\g<1>"{ref}"', path.read_text(encoding="utf-8")), encoding="utf-8")
            self.assertEqual(self.failed()[0], want, ref)

    def test_entry_file_must_say_what_each_change_delivers(self):
        for text in ("# 規則\n", "# 規則\n\n## 每個變更要交什麼\n\n## 其他\n\n內容內容\n"):
            (self.target / "AGENTS.md").write_text(text, encoding="utf-8")
            self.assertEqual(self.failed()[0], {"入口檔"}, text)
        (self.target / "AGENTS.md").unlink()
        self.assertEqual(self.failed()[0], {"入口檔"})

    def test_the_entry_section_points_to_the_rules_instead_of_repeating_them(self):
        path = self.target / "AGENTS.md"
        rules = "https://github.com/champagne5722/pm-core/blob/main/docs/workflow.md"
        path.write_text(f"# 規則\n\n正本是 {rules}\n\n## 每個變更要交什麼\n\n開工前交規格：三個 P 與風險分級。\n", encoding="utf-8")
        bad, text = self.failed()
        self.assertEqual(bad, {"入口檔"}, "the section itself has to say where the rules are")
        self.assertIn("docs/workflow.md", text)
        path.write_text(f"# 規則\n\n## 每個變更要交什麼\n\n寫法見[工作流程]({rules})。\n\n- 規格：`plans/`\n", encoding="utf-8")
        self.assertEqual(self.failed()[0], set())

    def test_a_rule_that_spares_administrators_is_not_enough(self):
        self.remote(["pm-gate"], level="non_admins")
        bad, text = self.failed()
        self.assertEqual(bad, {"主線必過檢查"})
        self.assertIn("管理者", text)
        self.remote(["pm-gate"], ["pm-gate"], level="non_admins")
        self.assertEqual(self.failed()[0], set(), "the ruleset covers administrators")

    def test_a_protection_that_is_switched_off_requires_nothing(self):
        self.remote(["pm-gate"], level="off")
        bad, text = self.failed()
        self.assertEqual(bad, {"主線必過檢查"})
        self.assertNotIn("管理者可以略過", text)
        self.remote(["pm-gate"], ["pm-gate"], level="off")
        self.assertEqual(self.failed()[0], set(), "the ruleset still requires it")

    def test_the_rerun_workflow_has_to_be_safe_too(self):
        path = self.target / ".github/workflows/pm-gate-review.yml"
        good = path.read_text(encoding="utf-8")
        checkout = "    steps:\n      - uses: actions/checkout@b4ffde65f46336ab88eb53be808477a3936bae11\n        with:\n          repository: champagne5722/%s\n          ref: %s\n"
        for repo, ref in (("pm-agent-playbook", "c" * 40), ("pm-core", "main")):
            path.write_text(good.replace("    steps:\n", checkout % (repo, ref), 1), encoding="utf-8")
            bad, text = self.failed()
            self.assertEqual(bad, {"審查後重跑流程檔"}, repo)
            self.assertIn("CI-", text)
        path.write_text(good.replace("    steps:\n", "    steps: # never pm-agent-playbook or pm-core\n", 1), encoding="utf-8")
        self.assertEqual(self.failed()[0], set(), "a comment fetches nothing")

    def test_protection_problems_are_told_as_they_are(self):
        self.remote(["build"], ["test"])
        self.assertEqual(self.failed()[0], {"主線必過檢查"})
        self.remote([], None)
        (self.gh / "error").write_text(FREE_PLAN, encoding="utf-8")
        bad, text = self.failed()
        self.assertEqual(bad, {"主線必過檢查"})
        self.assertIn("免費方案的私有 repo 不能設定", text)
        (self.gh / "repos_acme-org_shop").unlink()
        (self.gh / "error").write_text("gh: Not Found (HTTP 404)", encoding="utf-8")
        bad, text = self.failed()
        self.assertEqual(bad, {"主線必過檢查"})
        self.assertIn("查不到", text)
        subprocess.run(["git", "-C", str(self.target), "remote", "remove", "origin"], check=True)
        self.assertEqual(self.failed()[0], {"主線必過檢查"})

    def test_the_check_only_reads(self):
        before = {p: p.read_bytes() for p in self.target.rglob("*") if p.is_file() and ".git" not in p.parts}
        self.failed()
        self.assertEqual({p: p.read_bytes() for p in self.target.rglob("*") if p.is_file() and ".git" not in p.parts}, before)
        self.assertEqual({l.split()[0] for l in (self.gh / "calls").read_text().splitlines()}, {"api"})


class TestExistingProject(CoreCase):
    ADDED = {"AGENTS.md", "project.yaml", ".github/workflows/pm-gate.yml", ".github/workflows/pm-gate-review.yml", ".github/workflows/pm-handoff-gate.yml",
             ".github/ISSUE_TEMPLATE/work-item.md", ".github/PULL_REQUEST_TEMPLATE.md", "docs/error-log.md"}

    def setUp(self):
        super().setUp()
        self.target.mkdir()

    def write(self, rel, text):
        p = self.target / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def tracked(self):
        return {p.relative_to(self.target).as_posix() for p in self.target.rglob("*") if p.is_file() and ".git" not in p.relative_to(self.target).parts}

    def test_adds_only_missing_files_and_never_overwrites(self):
        old = {"README.md": "既有說明\n", "AGENTS.md": "# 既有規則\n", "project.yaml": "project: old\n", ".github/workflows/build.yml": "name: build\n"}
        for rel, text in old.items():
            self.write(rel, text)
        proc = self.run_core("--project", "my-app", "--existing", "--pm-core-ref", self.ref)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.tracked(), set(old) | self.ADDED)
        for rel, text in old.items():
            now = (self.target / rel).read_text(encoding="utf-8")
            self.assertTrue(now.startswith(text) if rel == "AGENTS.md" else now == text, rel)
        self.assertIn("保留既有檔案：project.yaml", proc.stdout)
        todo = proc.stdout.split("這個專案還要自己改的地方", 1)[1]
        for needle in ("project.yaml", "require_pr_spec", "主線必過檢查", "--gate all", "舊規格"):
            self.assertIn(needle, todo)
        self.assertNotIn("PR 檢查流程檔", todo, "only what still fails is listed")

    def connect(self, *extra, mode=("--existing",)):
        proc = self.run_core("--project", "my-app", *mode, "--pm-core-ref", self.ref, "--require-check", *extra)
        return proc.returncode, proc.stdout + proc.stderr

    def allow_rulesets(self):
        (self.gh / "POST_repos_acme-org_shop_rulesets").write_text("{}", encoding="utf-8")

    def test_one_command_connects_a_project_and_the_self_check_passes(self):
        for mode, entry in ((("--existing",), "# 既有規則\n\n- 用自己的流程\n"), (("--existing",), None), ((), None)):
            shutil.rmtree(self.target)
            self.target.mkdir()
            if entry:
                self.write("AGENTS.md", entry)
            self.remote(["build"], ["lint"])
            self.allow_rulesets()
            code, text = self.connect(mode=mode)
            self.assertEqual(code, 0, text)
            check = self.run_core("--check")
            self.assertEqual(check.returncode, 0, check.stdout)
            code, out = run_gate("--repo", self.target, "--gate", "all")
            self.assertEqual(code, 0, out)
            if entry:
                self.assertTrue((self.target / "AGENTS.md").read_text(encoding="utf-8").startswith(entry))

    def test_the_check_is_added_next_to_the_existing_ones_for_everyone(self):
        self.remote(["build"], ["lint"])
        self.allow_rulesets()
        self.assertEqual(self.connect()[0], 0)
        sent = json.loads((self.gh / "sent").read_text(encoding="utf-8"))
        self.assertEqual(sent["bypass_actors"], [], "nobody may skip it, administrators included")
        self.assertEqual((sent["target"], sent["enforcement"], sent["conditions"]), ("branch", "active", {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}}))
        (rule,) = sent["rules"]
        self.assertEqual((rule["type"], rule["parameters"]["required_status_checks"]), ("required_status_checks", [{"context": "pm-gate", "integration_id": 15368}]), "only GitHub Actions may report it")
        writes = [l for l in (self.gh / "calls").read_text().splitlines() if "--method" in l]
        self.assertEqual(len(writes), 1, "no existing protection or ruleset is touched")
        self.assertIn("--method POST", writes[0])
        self.assertIn("已經", self.connect()[1])
        self.assertEqual(len([l for l in (self.gh / "calls").read_text().splitlines() if "--method" in l]), 1, "a second run adds nothing")

    def test_the_check_is_not_required_before_the_workflow_is_on_the_main_branch(self):
        for mode in (("--existing",), ()):
            shutil.rmtree(self.target)
            self.target.mkdir()
            self.remote(["build"], merged=False)
            self.allow_rulesets()
            code, text = self.connect(mode=mode)
            self.assertEqual(code, 1, text)
            self.assertFalse((self.gh / "sent").exists(), "every other open PR would wait for a check that never starts")
            for needle in ("沒有把 pm-gate 設為主線的必過檢查", ".github/workflows/pm-gate.yml", "合併進主線", "成功執行"):
                self.assertIn(needle, text)
            self.assertTrue((self.target / ".github/workflows/pm-gate.yml").is_file(), "the files are in place, ready for the PR")
        self.assertIn("contents/.github/workflows/pm-gate.yml?ref=main", (self.gh / "calls").read_text(encoding="utf-8"), "asked on GitHub, not in the local folder")
        self.remote(["build"])  # the PR has been merged
        self.assertEqual(self.connect()[0], 0)
        self.assertTrue((self.gh / "sent").exists())

    def test_a_check_that_is_already_required_needs_no_question(self):
        self.remote(["pm-gate"], merged=False)
        code, text = self.connect()
        self.assertEqual(code, 0, text)
        self.assertIn("已經要求", text)

    def test_an_unreadable_main_branch_is_not_taken_for_a_missing_workflow(self):
        self.remote(["build"], merged=False)
        self.allow_rulesets()
        (self.gh / "error").write_text("gh: Server Error (HTTP 502)", encoding="utf-8")
        code, text = self.connect()
        self.assertEqual(code, 1)
        self.assertIn("HTTP 502", text)
        self.assertFalse((self.gh / "sent").exists())

    def test_a_repo_without_a_first_commit_can_be_connected(self):
        self.remote(merged=False)
        self.allow_rulesets()
        (self.gh / "repos_acme-org_shop_branches_main").unlink()
        self.assertEqual(self.connect(mode=())[0], 0)
        self.assertTrue(json.loads((self.gh / "sent").read_text())["rules"][0]["parameters"]["do_not_enforce_on_create"], "the first push creates the branch")
        self.assertEqual(self.run_core("--check").returncode, 0)

    def test_the_reason_is_told_when_the_check_cannot_be_required(self):
        self.remote([], None)
        for error, reason in ((FREE_PLAN, "免費方案的私有 repo 不能設定"), ("gh: Not Found (HTTP 404)", "管理者權限")):
            (self.gh / "error").write_text(error, encoding="utf-8")
            code, text = self.connect()
            self.remote()  # the second time the settings can be read, but not written
            self.assertEqual(code, 1, text)
            self.assertIn("沒有把 pm-gate 設為主線的必過檢查", text)
            self.assertIn(reason, text)
            self.assertTrue((self.target / "project.yaml").is_file(), "the files are still in place")
        subprocess.run(["git", "-C", str(self.target), "remote", "remove", "origin"], check=True)
        code, text = self.connect()
        self.assertEqual(code, 1)
        self.assertIn("origin", text)

    def test_the_pr_check_listens_to_the_real_main_branch(self):
        self.remote()
        self.allow_rulesets()
        self.assertEqual(self.connect()[0], 0)
        path = self.target / ".github/workflows/pm-gate.yml"
        self.assertIn("branches: [main]", path.read_text(encoding="utf-8"))
        for name in list(self.gh.glob("repos_*_main")):  # the same project with another main branch
            name.rename(name.with_name(name.name.replace("_main", "_trunk")))
        (self.gh / "repos_acme-org_shop").write_text(json.dumps({"default_branch": "trunk"}), encoding="utf-8")
        check = self.run_core("--check")
        self.assertEqual({k for k, v in self.results(check).items() if v == "不通過"}, {"主線必過檢查"})
        self.assertIn("branches", check.stdout)
        self.assertIn("trunk", check.stdout)
        path.unlink()
        subprocess.run(["git", "-C", str(self.target), "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk"], check=True)
        self.assertEqual(self.connect()[0], 0)
        self.assertIn("branches: [trunk]", path.read_text(encoding="utf-8"))
        self.assertEqual(self.run_core("--check").returncode, 0)

    def test_github_is_only_changed_when_asked(self):
        self.remote()
        self.allow_rulesets()
        self.run_core("--project", "my-app", "--existing", "--pm-core-ref", self.ref)
        self.assertEqual(self.connect("--dry-run")[0], 0)
        self.assertFalse((self.gh / "sent").exists())
        self.assertEqual(self.run_core("--check", "--require-check").returncode, 2)

    def test_the_added_entry_section_has_no_broken_link(self):
        self.write("AGENTS.md", "# 既有規則\n")
        self.run_core("--project", "my-app", "--existing")
        text = (self.target / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("## 每個變更要交什麼", text)
        self.assertNotIn("## 本專案的界線", text, "only the section that was missing")
        self.assertIn("pm-core/blob/main/docs/workflow.md", text)
        for rule in ("事前驗屍", "風險分級", "小修", "獨立盲審者", "同一類錯誤"):
            self.assertNotIn(rule, text, "the rules stay in docs/workflow.md")
        for place in ("docs/specs/", "docs/deliveries/", "docs/reports/", "docs/error-log.md"):
            self.assertIn(f"`{place}`", text)
        self.assertEqual(run_gate("--repo", self.target, "--gate", "2")[1]["gate_b"]["findings"], [])
        self.run_core("--project", "my-app", "--existing")
        self.assertEqual((self.target / "AGENTS.md").read_text(encoding="utf-8"), text, "added once")

    def test_a_configured_error_log_is_not_doubled(self):
        self.write("project.yaml", "project: old\ngates:\n  error_log: notes/mistakes.md\n")
        self.run_core("--project", "my-app", "--existing")
        self.assertNotIn("docs/error-log.md", self.tracked())

    def test_old_issues_are_left_alone_from_the_day_the_project_is_connected(self):
        def since():
            return pm_gate.parse_simple_yaml((self.target / "project.yaml").read_text(encoding="utf-8"))["gates"].get("handoff_since")
        days = {dt.date.today().isoformat()}
        self.run_core("--project", "my-app", "--existing")
        days.add(dt.date.today().isoformat())
        self.assertIn(since(), days)
        self.write("project.yaml", (self.target / "project.yaml").read_text(encoding="utf-8").replace(since(), "2026-01-02"))
        proc = self.run_core("--project", "my-app", "--existing")
        self.assertIn("跳過（內容相同）：project.yaml", proc.stdout, "a second run keeps the first date")
        self.assertEqual(since(), "2026-01-02")
        self.write("project.yaml", "project: old\n")
        self.assertIn("handoff_since", self.run_core("--project", "my-app", "--existing").stdout.split("這個專案還要自己改的地方", 1)[1])
        (self.target / "project.yaml").unlink()
        shutil.rmtree(self.target)
        self.assertEqual(self.run_core("--project", "my-app").returncode, 0)
        self.assertIsNone(since(), "a new project has no old issues")

    def test_templates_in_other_accepted_places_count_as_existing(self):
        self.write("docs/pull_request_template.md", "既有範本\n")
        self.run_core("--project", "my-app", "--existing")
        self.assertEqual(self.tracked(), self.ADDED - {".github/PULL_REQUEST_TEMPLATE.md"} | {"docs/pull_request_template.md"})

    def test_dry_run_writes_nothing_and_force_is_refused(self):
        proc = self.run_core("--project", "my-app", "--existing", "--dry-run")
        self.assertEqual((proc.returncode, self.tracked()), (0, set()), proc.stderr)
        self.assertEqual(self.run_core("--project", "my-app", "--existing", "--force").returncode, 2)
        self.assertEqual(self.tracked(), set())

    def test_a_link_to_another_place_is_kept(self):
        self.write("shared/pr.md", "共用範本\n")
        (self.target / ".github").mkdir()
        (self.target / ".github/PULL_REQUEST_TEMPLATE.md").symlink_to("../shared/pr.md")
        self.assertEqual(self.run_core("--project", "my-app", "--existing").returncode, 0)
        self.assertEqual((self.target / "shared/pr.md").read_text(encoding="utf-8"), "共用範本\n")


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
            issue.write_text(body.replace("YYYY-MM-DD HH:MM", "2026-12-20 14:05", 1).replace("待補", "已填內容"), encoding="utf-8")
            self.assertEqual(pm_gate.check_handoff(issue), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
