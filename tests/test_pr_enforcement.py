"""PR layer: changed-file filter, mandatory spec and review, plain-language summary, and the two workflow templates."""
import datetime as dt
import re
import tempfile
import unittest
from pathlib import Path

from helpers import CHAIN, CLOSING, NUMBERS, ROOT, ids, init_repo, run_gate, spec_text

import pm_gate

EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")
CONFIG = (
    "project: my-app\ngates:\n"
    "  spec_globs: [\"docs/specs/**/*.md\"]\n"
    "  delivery_globs: [\"docs/deliveries/**/*.md\"]\n"
    "  pm_report_globs: [\"docs/reports/**/*.html\"]\n"
)
SPEC = spec_text(basis="[術語表](../../GLOSSARY.md)")
EVIDENCE = "## 證據對照\n\n| 完成聲明 | 證據 |\n| --- | --- |\n| 步驟減為 3 步 | 測試紀錄第 12 筆 |\n\n"
BODY = "## 建置\n\n- 建置者：model-alpha-1\n\n" + EVIDENCE + "- 缺口：無\n" + CLOSING
REVIEW = "獨立盲審者：model-beta-2\n"
PR_TEMPLATE = (ROOT / "starter-template/.github/PULL_REQUEST_TEMPLATE.md").read_text(encoding="utf-8")


class PrCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.base = Path(self._td.name).resolve()
        self.repo = init_repo(self.base / "repo")
        self.inputs = self.base / "inputs"
        self.write("GLOSSARY.md", "# 術語表\n")
        self.config()

    def write(self, rel, text):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def config(self, *flags):
        self.write("project.yaml", CONFIG + "".join(f"  {f}: true\n" for f in flags))

    def gate(self, gate="all", changed=None, body=None, comments=None, *extra):
        self.inputs.mkdir(exist_ok=True)
        args = ["--repo", self.repo, "--gate", gate, *extra]
        for flag, text in (("--diff-files", None if changed is None else "\n".join(changed) + "\n"),
                           ("--pr-body", body), ("--pr-comments", comments)):
            if text is not None:
                p = self.inputs / (flag.strip("-") + ".txt")
                p.write_text(text, encoding="utf-8")
                args += [flag, p]
        return run_gate(*args)


class TestDiffFiles(PrCase):
    def test_only_changed_specs_deliveries_and_reports_are_checked(self):
        self.write("docs/specs/old.md", "# 舊規格\n")
        self.write("docs/deliveries/old.md", "# 舊交付\n")
        self.write("docs/reports/old.html", "<p>舊報告</p>")
        self.assertEqual(self.gate()[0], 1, "without --diff-files every matching file is checked")
        code, out = self.gate(changed=["src/app.py"])
        self.assertEqual((code, out["gate_a_specs"]), (0, []))

        self.write("docs/specs/新規格.md", "# 新規格\n")
        self.write("docs/deliveries/new.md", "# 新交付\n")
        code, out = self.gate(changed=["./docs/specs/新規格.md", "docs/deliveries/new.md", "docs/specs/deleted.md"])
        self.assertEqual((code, [s["spec"] for s in out["gate_a_specs"]]), (1, ["新規格.md"]))
        self.assertTrue(all("new.md" in f for f in out["gate_c"]))
        self.assertIn("GATE-C-NO-BLIND-REVIEW", ids(out["gate_c"]))
        code, out = self.gate(changed=["docs/reports/old.html"])
        self.assertIn("GATE-C-NO-DIAGRAM", ids(out["gate_c"]))

    def test_explicit_spec_is_always_checked(self):
        spec = self.write("notes/draft.md", "# 草稿\n")
        code, out = self.gate("a", [], None, None, "--spec", spec)
        self.assertEqual((code, len(out["gate_a_specs"])), (1, 1))

    def test_only_the_folder_guide_is_skipped(self):
        self.write("docs/specs/README.md", "# 規格說明\n")
        self.assertEqual(self.gate("a")[0], 0)
        self.write("docs/specs/checkout/README.md", "# 不完整的規格\n")
        self.assertEqual([s["spec"] for s in self.gate("a")[1]["gate_a_specs"]], ["README.md"])

    def test_missing_input_files_fail_instead_of_skipping_checks(self):
        for flag in ("--diff-files", "--pr-body", "--pr-comments"):
            summary = self.base / "s.md"
            code, out = run_gate("--repo", self.repo, flag, self.base / "nope.txt", "--summary-md", summary)
            self.assertEqual((code, ids(out["config_findings"])), (1, {"CFG-MISSING"}), flag)
            self.assertIn("未執行", summary.read_text(encoding="utf-8"))


class TestRequirePrSpec(PrCase):
    def setUp(self):
        super().setUp()
        self.config("require_pr_spec")

    def found(self, body, changed=("src/app.py",)):
        code, out = self.gate("1", list(changed), body)
        self.assertEqual(code, 1 if out["gate_a"] else 0)
        return ids(out["gate_a"]), [s["spec"] for s in out["gate_a_specs"]]

    def test_missing_spec_is_blocked_only_when_enabled_with_a_body(self):
        self.assertEqual(self.found("修正錯字"), ({"GATE-A-MISSING-SPEC"}, []))
        self.assertEqual(self.found(""), ({"GATE-A-MISSING-SPEC"}, []))
        self.assertEqual(self.gate("1", ["src/app.py"])[0], 0)
        self.config()
        self.assertEqual(self.found("修正錯字"), (set(), []))

    def test_changed_spec_satisfies_the_requirement(self):
        self.write("docs/specs/checkout.md", SPEC)
        self.assertEqual(self.found("無連結", ["docs/specs/checkout.md"]), (set(), ["checkout.md"]))

    def test_linked_existing_spec_is_analyzed(self):
        self.write("docs/specs/checkout.md", SPEC)
        self.write("docs/specs/bad.md", "# 不完整\n")
        self.write("docs/specs/結帳.md", SPEC)
        blob = "https://github.com/acme-org/my-app/blob/feature/x/docs/specs/"
        for ref in ("docs/specs/checkout.md", "規格見docs/specs/checkout.md。", "[規格](docs/specs/checkout.md)", "`./docs/specs/checkout.md`",
                    "[規格](/docs/specs/checkout.md#p1)", blob + "checkout.md"):
            self.assertEqual(self.found(ref), (set(), ["checkout.md"]), ref)
        self.assertEqual(self.found(blob + "%E7%B5%90%E5%B8%B3.md"), (set(), ["結帳.md"]))
        findings, specs = self.found("規格：docs/specs/bad.md")
        self.assertEqual(specs, ["bad.md"])
        self.assertIn("GATE-A-NO-METRIC", findings)
        for ref in ("docs/specs/checkout.md.bak", "old/docs/specs/checkout.md", "docs/specs/nope.md", "<!-- docs/specs/checkout.md -->", "GLOSSARY.md"):
            self.assertEqual(self.found(ref), ({"GATE-A-MISSING-SPEC"}, []), ref)

    def test_three_ps_inside_the_body_are_analyzed(self):
        self.assertEqual(self.found(spec_text()), (set(), ["PR 說明"]))
        self.assertEqual(self.found(spec_text(guardrail=""))[0], {"GATE-A-P1-NO-GUARDRAIL"})

    def test_paths_outside_the_repo_are_never_read(self):
        (self.base / "outside.md").write_text(SPEC, encoding="utf-8")
        self.assertEqual(self.found("[規格](../outside.md)"), ({"GATE-A-MISSING-SPEC"}, []))
        for target in ("../outside.md", str(self.base / "outside.md"), "x" * 5000):
            self.assertEqual(self.found(spec_text(basis=f"[依據]({target})"))[0], {"GATE-A-P3-NO-INTERNAL-BASIS"}, target[:40])
        (self.repo / "docs" / "specs").mkdir(parents=True)
        (self.repo / "docs" / "specs" / "link.md").symlink_to(self.base / "outside.md")
        self.assertEqual(self.found("docs/specs/link.md"), ({"GATE-A-MISSING-SPEC"}, []))


class TestRequirePrReview(PrCase):
    def setUp(self):
        super().setUp()
        self.config("require_pr_review")

    def found(self, body, comments=None, changed=("src/app.py",)):
        code, out = self.gate("3", list(changed), body, comments)
        self.assertEqual(code, 1 if out["gate_c"] else 0)
        return ids(out["gate_c"])

    def test_builder_only_is_blocked_until_a_reviewer_attests(self):
        self.assertEqual(self.found(BODY), {"GATE-C-NO-BLIND-REVIEW"})
        self.assertEqual(self.found(BODY, REVIEW), set())
        self.assertEqual(self.found(BODY + "- 獨立盲審者：待補\n", "看過了\n\n" + REVIEW), set())
        self.assertEqual(self.found("建置者：model-alpha-1", REVIEW + "\n" + EVIDENCE + "缺口：無\n" + CLOSING), set())

    def test_self_review_is_blocked_and_a_later_independent_review_clears_it(self):
        self.assertEqual(self.found(BODY, "獨立盲審者：Model Alpha-1（自審）"), {"GATE-C-SELF-REVIEW"})
        self.assertEqual(self.found(BODY + "- 獨立盲審者：model-alpha-1\n", REVIEW), set())

    def test_prose_and_verdicts_are_not_a_reviewer(self):
        for text in ("Reviewer notes: check the cart page", "獨立盲審結果：通過", "獨立盲審：通過", "獨立盲審者：尚未進行", "<!-- 獨立盲審者：model-beta-2 -->"):
            self.assertEqual(self.found(BODY, text), {"GATE-C-NO-BLIND-REVIEW"}, text)

    def test_unfilled_pr_template_proves_nothing(self):
        want = {"GATE-C-NO-BLIND-REVIEW", "GATE-C-NO-EVIDENCE", "GATE-C-NO-GAP-STATEMENT", "GATE-C-CLOSING-INCOMPLETE"}
        self.assertEqual(self.found(PR_TEMPLATE), want)
        self.assertEqual(self.found(PR_TEMPLATE.replace("\n", "\r\n")), want)
        self.assertEqual(self.found(""), want)

    def test_filled_pr_template_passes_with_a_review(self):
        body = (PR_TEMPLATE.replace("- 建置者：", "- 建置者：model-alpha-1").replace("|  |  |", "| 步驟減為 3 步 | 測試紀錄第 12 筆 |")
                .replace("- 缺口：\n", "- 缺口：\n  - 跨幣別：還沒測\n"))
        self.assertEqual(self.found(body, REVIEW), {"GATE-C-CLOSING-INCOMPLETE"})
        for line in (NUMBERS + CHAIN).splitlines():
            label = line.split("：")[0]
            self.assertIn(label + "：\n", body)
            body = body.replace(label + "：\n", line + "\n")
        self.assertEqual(self.found(body, REVIEW), set())

    def test_changed_delivery_file_is_checked_directly(self):
        self.write("docs/deliveries/d.md", BODY)
        self.assertEqual(self.found("無", REVIEW, ["docs/deliveries/d.md"]), {"GATE-C-NO-BLIND-REVIEW"})
        self.write("docs/deliveries/d.md", BODY + REVIEW)
        self.assertEqual(self.found("無", None, ["docs/deliveries/d.md"]), set())

    def test_a_report_alone_does_not_skip_the_closing_record(self):
        self.write("docs/reports/r.html", "<p>建置者：model-alpha-1</p><p>獨立盲審者：model-beta-2</p><p>資深產品經理會多看的一點：折扣用完後的回訪率</p>"
                   "<h2>證據</h2><ul><li>28 筆樣本訂單逐筆比對</li></ul><p>缺口：無</p><svg></svg>")
        self.assertEqual(self.found("無", None, ["docs/reports/r.html"]), {"GATE-C-CLOSING-INCOMPLETE"})
        self.assertEqual(self.found(CLOSING, None, ["docs/reports/r.html"]), set())

    def test_off_by_default_or_without_a_body(self):
        self.assertEqual(self.gate("3", ["src/app.py"])[0], 0)
        self.config()
        self.assertEqual(self.found("無"), set())


class TestSummary(PrCase):
    def summary(self, *args):
        path = self.base / "out" / "summary.md"
        code, out = run_gate("--repo", self.repo, *args, "--summary-md", path)
        text = path.read_text(encoding="utf-8")
        self.assertIsNone(EMOJI.search(text))
        return code, out, text

    def test_all_mode_lists_every_item_in_plain_words(self):
        code, _, text = self.summary("--gate", "all")
        self.assertEqual(code, 0)
        self.assertTrue(text.startswith("<!-- pm-gate-summary -->\n"))
        for title in ("檔案衛生與設定", "三個 P 規格", "交付物與獨立盲審", "錯誤紀錄", "CI 安全"):
            self.assertIn(f"| {title} | 通過 |", text)

        self.config("require_pr_spec", "require_pr_review")
        body = self.base / "body.md"
        body.write_text("建置者：model-alpha-1", encoding="utf-8")
        code, _, text = self.summary("--gate", "all", "--pr-body", body)
        self.assertEqual(code, 1)
        self.assertIn("| 檔案衛生與設定 | 通過 |", text)
        self.assertIn("| 三個 P 規格 | 未通過 |", text)
        self.assertIn("本次變更缺少符合三個 P 的規格文件", text)
        self.assertIn("| 交付物與獨立盲審 | 未通過 |", text)

    def test_single_gate_marks_the_rest_as_not_run(self):
        _, _, text = self.summary("--gate", "2")
        self.assertIn("| 三個 P 規格 | 未執行 |", text)

    def test_quoted_project_text_cannot_mention_or_inject(self):
        self.write("a.md", "[x](@alice/<b>\U0001F600.txt) [y](@alice/\U0001F600[z].md)\n")
        _, out, text = self.summary("--gate", "2")
        self.assertIn("GATE-B-BROKEN-LINK", ids(out["gate_b"]["findings"]))
        self.assertNotIn("@alice", text)
        self.assertNotIn("<b>", text)
        self.assertNotIn(str(self.repo), text)

    def test_handoff_pass_and_failure_with_copyable_whiteboard(self):
        issue = self.base / "issue.md"
        issue.write_text("狀態：待評估 2026-12-20\n目標與三個 P：P1 完成率 >= 92%；P2 三步內結帳；P3 docs/a.md\n已定案決定：無\n下一步：補規格\n", encoding="utf-8")
        code, _, text = self.summary("--gate", "handoff", "--handoff", issue)
        self.assertEqual(code, 0)
        self.assertTrue(text.startswith("<!-- pm-handoff-gate -->\n## 交接白板檢查：通過"))

        code, _, text = self.summary("--gate", "handoff", "--handoff", issue, "--latest-comment-date", "2999-01-02")
        self.assertEqual(code, 1)
        self.assertIn("白板已過期", text)
        issue.write_text("", encoding="utf-8")
        code, _, text = self.summary("--gate", "handoff", "--handoff", issue)
        self.assertEqual(code, 1)
        self.assertIn("交接白板檢查：未通過", text)
        board = re.search(r"```\n([\s\S]*?)```", text).group(1)
        self.assertEqual(len(board.splitlines()), 4)
        issue.write_text(board.replace("待補", "已填內容"), encoding="utf-8")
        self.assertEqual(pm_gate.check_handoff(issue, dt.date.today().isoformat()), [], "the offered whiteboard has the accepted layout")


class TestBasisWrittenBack(PrCase):
    """A surprise written back to a basis file makes every locked spec that cites it need re-confirmation, on the PR path that CI runs."""

    def gate_a(self, changed, body="規格：docs/specs/b.md", *extra):
        code, out = self.gate("1", changed, body, None, *extra)
        self.assertEqual(code, 1 if out["gate_a"] else 0)
        return out["gate_a"]

    def setUp(self):
        super().setUp()
        self.config("require_pr_spec")
        self.write("OTHER.md", "# 其他\n")
        self.write("docs/specs/a.md", SPEC)
        self.write("docs/specs/b.md", SPEC.replace("GLOSSARY.md", "OTHER.md"))
        self.gate_a(["docs/specs/a.md"], "", "--refresh-lock")

    def test_a_locked_spec_blocks_until_it_is_confirmed_again(self):
        self.assertEqual(self.gate_a(["GLOSSARY.md"]), [])
        self.write("GLOSSARY.md", "# 術語表\n\n實測發現：分期付款也算結帳\n")
        found = self.gate_a(["GLOSSARY.md"])
        self.assertEqual(ids(found), {"GATE-A-TRIANGLE-INVALIDATED"}, "the PR text only links b.md")
        self.assertIn("a.md", found[0])
        self.assertEqual(len(self.gate_a(["GLOSSARY.md"], "規格：docs/specs/a.md")), 1, "a linked spec is not reported twice")
        self.assertEqual(self.gate_a(["docs/specs/a.md"], "", "--refresh-lock"), [])
        self.assertEqual(self.gate_a(["GLOSSARY.md"]), [])

    def test_only_the_basis_is_compared_and_only_for_citing_specs(self):
        self.write("docs/specs/a.md", "# 舊規格\n\n[術語表](../../GLOSSARY.md)\n")
        self.assertEqual(self.gate_a(["GLOSSARY.md"]), [], "an old spec is not held to new fields")
        self.write("GLOSSARY.md", "# 術語表\n\n新事實\n")
        self.assertEqual(self.gate_a(["OTHER.md"]), [], "this PR did not touch the basis of a.md")
        self.assertEqual(ids(self.gate_a(["GLOSSARY.md"])), {"GATE-A-TRIANGLE-INVALIDATED"})
        (self.repo / "docs/specs/a.md.p3lock.json").unlink()
        self.assertEqual(self.gate_a(["GLOSSARY.md"]), [], "without a lock file nothing is linked")

    def test_the_catch_is_logged(self):
        self.write("GLOSSARY.md", "# 術語表\n\n新事實\n")
        log = self.base / "log.jsonl"
        self.config()
        self.gate_a(["GLOSSARY.md"], "", "--log-jsonl", log)
        self.assertIn('"check_id": "GATE-A-TRIANGLE-INVALIDATED", "category": "P3-internal", "result": "catch"', log.read_text(encoding="utf-8"))


class TestWorkflowTemplates(unittest.TestCase):
    CALLER = ROOT / "pm-gate/ci/caller-workflow-template.yml"
    HANDOFF = ROOT / "pm-gate/ci/handoff-workflow-template.yml"
    STARTER = ROOT / "starter-template/.github/workflows"

    def test_all_workflows_are_pinned_and_need_no_secret(self):
        for p in (self.CALLER, self.HANDOFF, *sorted(self.STARTER.glob("*.yml"))):
            text = p.read_text(encoding="utf-8")
            self.assertEqual(pm_gate.check_ci_workflow_safety(text), [], p.name)
            self.assertNotIn("secrets.", text)
            self.assertNotIn("pull_request_target", text)
            for ref in re.findall(r"uses:\s*\S+@(\S+)", text):
                self.assertRegex(ref, r"^[0-9a-f]{40}$")

    def test_starter_workflows_match_the_templates(self):
        self.assertEqual((self.STARTER / "pm-gate.yml").read_bytes(), self.CALLER.read_bytes())
        self.assertEqual((self.STARTER / "pm-handoff-gate.yml").read_bytes(), self.HANDOFF.read_bytes())

    def test_pr_workflow_checks_out_the_pr_head_first(self):
        for p in (self.CALLER, self.STARTER / "pm-gate.yml"):
            first = re.split(r"(?m)^      - ", p.read_text(encoding="utf-8"))[1]
            self.assertTrue(first.startswith("uses: actions/checkout@"), p.name)
            self.assertIn("ref: ${{ github.event.pull_request.head.sha }}", first)
            self.assertIn("fetch-depth: 0", first)

    def test_event_log_is_kept_without_deciding_the_result(self):
        for p, kind in ((self.CALLER, "gate"), (self.STARTER / "pm-gate.yml", "gate"),
                        (self.HANDOFF, "handoff"), (self.STARTER / "pm-handoff-gate.yml", "handoff")):
            text = p.read_text(encoding="utf-8")
            self.assertIn(f"--log-jsonl /tmp/pm-{kind}-events.jsonl", text)
            steps = re.split(r"(?m)^      - ", text)
            upload = [i for i, s in enumerate(steps) if re.search(r"uses: actions/upload-artifact@[0-9a-f]{40}\b", s)]
            self.assertEqual(len(upload), 1, p.name)
            for needle in ("if: ${{ !cancelled() }}", "continue-on-error: true", f"path: /tmp/pm-{kind}-events.jsonl", "retention-days: 35",
                           "if-no-files-found: ignore", f"name: pm-{kind}-events-${{{{ github.run_id }}}}-${{{{ github.run_attempt }}}}"):
                self.assertIn(needle, steps[upload[0]])
            self.assertIn('exit "${GATE_EXIT_CODE:-1}"', steps[-1], "the gate result is returned last")
            self.assertLess(upload[0], len(steps) - 1)

    def test_no_expression_is_interpolated_into_scripts(self):
        for p in (self.CALLER, self.HANDOFF):
            text = p.read_text(encoding="utf-8")
            blocks = re.findall(r"(?m)^( +)(?:- )?(?:run|script): \|\n((?:\1 +.*\n|\n)+)", text)
            inline = re.findall(r"(?m)^\s*(?:- )?run: (?!\|)(.*)$", text)
            self.assertGreaterEqual(len(blocks), 3, p.name)
            for code in [b for _, b in blocks] + inline:
                self.assertNotIn("${{", code, p.name)
            for untrusted in ("pull_request.body", "issue.body", "comment.body", "review.body", ".title"):
                self.assertNotRegex(text, r"\$\{\{[^}]*" + re.escape(untrusted))

    def test_triggers_permissions_and_loop_guard(self):
        caller, handoff = self.CALLER.read_text(encoding="utf-8"), self.HANDOFF.read_text(encoding="utf-8")
        for needle in ("types: [opened, edited, synchronize, reopened, ready_for_review]", "pull_request_review:", "types: [submitted]",
                       "contents: read", "pull-requests: write", "fetch-depth: 0", "core.quotePath=false", "draft == false", "<!-- pm-gate-summary -->"):
            self.assertIn(needle, caller)
        for needle in ("types: [opened, edited]", "types: [created]", "contents: read", "issues: write", "!github.event.issue.pull_request",
                       "github.actor != 'github-actions[bot]'", "<!-- pm-handoff-gate -->"):
            self.assertIn(needle, handoff)


class TestRegistryDoesNotGrow(unittest.TestCase):
    def test_at_most_28_checks_and_readme_names_the_merged_ones(self):
        self.assertLessEqual(len(pm_gate.CHECKS), 28)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for gone, kept in (("GATE-A-P3-NO-EXTERNAL", "GATE-A-P3-EXTERNAL-INCOMPLETE"), ("GATE-A-MISSING-BASIS", "GATE-A-P3-NO-INTERNAL-BASIS"),
                           ("GATE-C-UNBACKED-CLAIM", "GATE-C-NO-EVIDENCE"), ("HANDOFF-MISSING", "HANDOFF-INCOMPLETE"), ("GATE-C-MISSING-REPORT", ""),
                           ("HANDOFF-BAD-STATUS", "HANDOFF-INCOMPLETE")):
            self.assertNotIn(gone, pm_gate.CHECKS)
            row = next((l for l in readme.splitlines() if l.startswith(f"| `{gone}`")), "")
            self.assertIn(kept or "刪除", row, gone)


if __name__ == "__main__":
    unittest.main(verbosity=2)
