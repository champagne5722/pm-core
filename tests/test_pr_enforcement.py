"""PR layer: changed-file filter, mandatory spec and review, plain-language summary, and the two workflow templates."""
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import CHAIN, CLOSING, NO_PROBLEMS, NUMBERS, OLD_SHA, ROOT, VERDICT, ids, init_repo, lock, review, reviews_json, run_gate, spec_text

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

    def gate(self, gate="all", changed=None, body=None, reviews=None, *extra):
        self.inputs.mkdir(exist_ok=True)
        args = ["--repo", self.repo, "--gate", gate, *extra]
        for flag, text in (("--diff-files", None if changed is None else "\n".join(changed) + "\n"),
                           ("--pr-body", body), ("--pr-reviews", None if reviews is None else reviews_json(*reviews))):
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
        self.assertIn("GATE-C-NO-EVIDENCE", ids(out["gate_c"]))
        code, out = self.gate(changed=["docs/reports/old.html"])
        self.assertIn("GATE-C-NO-DIAGRAM", ids(out["gate_c"]))

    def test_explicit_spec_is_always_checked(self):
        spec = self.write("notes/draft.md", "# 草稿\n")
        code, out = self.gate("1", [], None, None, "--spec", spec)
        self.assertEqual((code, len(out["gate_a_specs"])), (1, 1))

    def test_only_the_folder_guide_is_skipped(self):
        self.write("docs/specs/README.md", "# 規格說明\n")
        self.assertEqual(self.gate("1")[0], 0)
        self.write("docs/specs/checkout/README.md", "# 不完整的規格\n")
        self.assertEqual([s["spec"] for s in self.gate("1")[1]["gate_a_specs"]], ["README.md"])

    def test_missing_input_files_fail_instead_of_skipping_checks(self):
        for flag in ("--diff-files", "--pr-body", "--pr-reviews"):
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
        self.assertEqual(self.found("無連結", ["docs/specs/checkout.md"]), ({"GATE-A-TRIANGLE-INVALIDATED"}, ["checkout.md"]), "no lock file yet")
        lock(self.repo, "docs/specs/checkout.md")
        self.assertEqual(self.found("無連結", ["docs/specs/checkout.md"]), (set(), ["checkout.md"]))

    def test_linked_existing_spec_is_analyzed(self):
        self.write("docs/specs/checkout.md", SPEC)
        self.write("docs/specs/bad.md", "# 不完整\n")
        self.write("docs/specs/結帳.md", SPEC)
        lock(self.repo, "docs/specs/checkout.md", "docs/specs/結帳.md")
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
    """Only the latest formal review counts: on the current commit, by an account that can write, saying it passed, by another model."""
    NO_REVIEW, SELF = "GATE-C-NO-BLIND-REVIEW", "GATE-C-SELF-REVIEW"

    def setUp(self):
        super().setUp()
        self.config("require_pr_review")

    def gate_c(self, body, *reviews, changed=("src/app.py",)):
        code, out = self.gate("3", list(changed), body, reviews)
        self.assertEqual(code, 1 if out["gate_c"] else 0)
        return out["gate_c"]

    def found(self, body, *reviews, **kw):
        return ids(self.gate_c(body, *reviews, **kw))

    def test_a_passing_review_of_the_current_commit_by_another_model_counts(self):
        self.assertEqual(self.found(BODY), {self.NO_REVIEW})
        for permission in ("write", "admin"):
            self.assertEqual(self.found(BODY, review(permission=permission)), set())
        self.assertEqual(self.found(BODY, review(state="APPROVED")), set())
        for body in ("看過購物車與結帳頁。\n\n- **獨立盲審者：** model-beta-2\n- **審查結論：** 通過。\n- **漏了：** 無。\n- **多了：** 無\n- **不符：** 無\n",
                     "| 獨立盲審者 | model-beta-2 |\n| 審查結論 | 通過 |\n| 漏了 | 無 |\n| 多了 | 無 |\n| 不符 | 無 |\n",
                     "Reviewed by: model-beta-2\r\nReview verdict: passed\r\nMissing: none\r\nExtra: none\r\nMismatch: none\r\n"):
            self.assertEqual(self.found(BODY, review(body)), set(), body)

    def test_a_review_of_an_older_commit_does_not_count(self):
        found = self.gate_c(BODY, review(commit=OLD_SHA))
        self.assertEqual(ids(found), {self.NO_REVIEW})
        self.assertIn("審查的是舊版本，請對目前版本重新審查", found[0])
        self.assertEqual(self.found(BODY, review(commit=OLD_SHA), review(at="2026-12-20T11:00:00Z")), set())

    def test_a_verdict_that_is_not_a_plain_pass_does_not_count(self):
        name = NO_PROBLEMS + "獨立盲審者：model-beta-2\n"
        for verdict in ("", "審查結論：", "審查結論：不通過", "審查結論：要修改", "審查結論：未通過", "審查結論：修好後通過", "審查結論：通過或不通過", "通過", "審查結論：通過\n審查結論：不通過",
                        "> 審查結論：通過", "<!-- 審查結論：通過 -->", "上次的審查結論：通過", "都修好的話，審查結論：通過", "審查結論\n：通過"):
            self.assertEqual(self.found(BODY, review(name + verdict)), {self.NO_REVIEW}, verdict)
        self.assertEqual(self.found(BODY, review(state="CHANGES_REQUESTED")), {self.NO_REVIEW})

    def test_a_second_verdict_that_is_not_a_pass_blocks_wherever_it_is_written(self):
        for other in ("最終審查結論：不通過", "第二輪審查結論：不通過", "1) 審查結論：不通過", "## 審查結論\n\n不通過", "## 審查結論\n---\n- 要修改",
                      "審查結論（第二輪）：不通過", "Final review verdict: rejected", "**最終審查結論**：不通過", "**最終審查結論：** 不通過", "二、審查結論：要修改",
                      "整體來看，審查結論：不通過", "| 最終審查結論 | 不通過 |", "**審查結論**\n不通過", "審查結論：\n不通過", "## 三、審查結論：不通過"):
            for body in (VERDICT + other + "\n", other + "\n\n" + VERDICT):
                self.assertEqual(self.found(BODY, review(body)), {self.NO_REVIEW}, body)
        for body in ("## 審查結論\n\n" + VERDICT, "## 審查結論\n\n" + NO_PROBLEMS + "審查結論：通過\n獨立盲審者：model-beta-2\n", "## 審查結論\n\n審查結論：通過\n獨立盲審者：model-beta-2\n" + NO_PROBLEMS, VERDICT + "\n## 最終審查結論\n\n**通過**\n",
                     VERDICT + "審查結論（第二輪）：通過\n", VERDICT + "\n看過結帳頁，不通過的項目都已修好。\n"):
            self.assertEqual(self.found(BODY, review(body)), set(), body)

    def test_a_sentence_that_mentions_the_verdict_is_not_a_verdict(self):
        for line in ("補充：上次審查結論提到的三個問題都已修好。", "審查結論的依據是測試紀錄第 12 筆。", "這份審查結論只看結帳頁", "審查結論是依規格逐條比對後寫的", "以下補充審查結論的理由：結帳頁已逐項看過",
                     "還有問題時要寫「審查結論：不通過」，這次沒有。", "範本寫著 `審查結論：不通過`，這次不適用", "## 審查結論的說明\n\n逐項看過結帳頁"):
            for body in (VERDICT + "\n" + line + "\n", line + "\n\n" + VERDICT):
                self.assertEqual(self.found(BODY, review(body)), set(), body)
            self.assertEqual(self.found(BODY, review(NO_PROBLEMS + "獨立盲審者：model-beta-2\n" + line + "\n")), {self.NO_REVIEW}, "a mention is not a pass either")
            self.assertEqual(self.found(BODY, review(VERDICT + line + "\n最終審查結論：不通過\n")), {self.NO_REVIEW}, "the real verdict still counts")

    def test_the_verdict_of_an_earlier_round_is_not_this_verdict(self):
        for line in ("上一輪審查結論：不通過，三項都已修好", "- 上次的審查結論：不通過", "## 前一輪審查結論\n\n不通過，三項都已修好", "上一版審查結論：不通過"):
            for body in (line + "\n\n" + VERDICT, VERDICT + "\n" + line + "\n"):
                self.assertEqual(self.found(BODY, review(body)), set(), body)
            self.assertEqual(self.found(BODY, review(line.replace("不通過", "通過") + "\n\n" + NO_PROBLEMS + "獨立盲審者：model-beta-2\n")), {self.NO_REVIEW}, "an earlier pass is no pass")
            self.assertEqual(self.found(BODY, review(line + "\n\n" + VERDICT.replace("通過", "不通過"))), {self.NO_REVIEW}, line)

    def test_a_quoted_line_does_not_name_the_builder(self):
        for quote in ("> 建置者：model-beta-2\n\n", "> - **建置者：** model-beta-2\n\n", "  > > 建置者：model-beta-2\n\n"):
            self.assertEqual(self.found(quote + BODY, review()), set(), quote)
            self.assertEqual(self.found(quote + BODY.replace("- 建置者：model-alpha-1\n", ""), review()), {self.NO_REVIEW}, "a quote alone names nobody")
        self.assertEqual(self.found(BODY.replace("model-alpha-1", "model-beta-2"), review()), {self.SELF})

    def test_only_the_latest_review_decides(self):
        late = {"at": "2026-12-20T11:00:00Z"}
        for body in (VERDICT.replace("通過", "不通過"), "結帳頁還有錯，先不要合併"):
            self.assertEqual(self.found(BODY, review(), review(body, **late)), {self.NO_REVIEW}, body)
            self.assertEqual(self.found(BODY, review(**late), review(body)), set(), "order comes from the time, not the list")
        self.assertEqual(self.found(BODY, review(), review("", state="CHANGES_REQUESTED", **late)), {self.NO_REVIEW})
        for ignored in (review("", **late), review("", state="APPROVED", **late), review("不要合併", permission="read", **late), review("不要合併", permission="read", state="DISMISSED", **late)):
            self.assertEqual(self.found(BODY, review(), ignored), set(), "a reply to a line comment and an outsider decide nothing")

    def test_withdrawing_the_latest_review_does_not_revive_an_older_pass(self):
        late, later = {"at": "2026-12-20T11:00:00Z"}, {"at": "2026-12-20T12:00:00Z"}
        for body in ("", VERDICT.replace("通過", "不通過"), VERDICT):
            found = self.gate_c(BODY, review(), review(body, state="DISMISSED", **late))
            self.assertEqual(ids(found), {self.NO_REVIEW}, body)
            self.assertIn("已撤銷", found[0])
            self.assertEqual(self.found(BODY, review(), review(body, state="DISMISSED", **late), review(**later)), set())

    def test_an_example_in_a_code_block_is_not_the_verdict(self):
        example = "獨立盲審者：model-beta-2\n審查結論：通過\n"
        name = NO_PROBLEMS + "獨立盲審者：model-beta-2\n\n"
        for block in ("```\n" + example + "```\n", "~~~text\n" + example + "~~~\n", "````\n```\n" + example + "```\n````\n", "> ```\n> 審查結論：通過\n> ```\n",
                      "```\n" + example, "    審查結論：通過\n", "\t審查結論：通過\n", "- 範例：\n  ```\n  審查結論：通過\n  ```\n"):
            self.assertEqual(self.found(BODY, review(name + "還沒看完，格式如下：\n\n" + block)), {self.NO_REVIEW}, block)
        bad = "```\n審查結論：不通過\n```\n"
        self.assertEqual(self.found(BODY, review("不合格時會寫：\n" + bad + "\n" + VERDICT)), set(), "an example of a refusal does not refuse")
        self.assertEqual(self.found(BODY, review(bad + "\n" + VERDICT.replace("通過", "不通過"))), {self.NO_REVIEW})

    def test_an_html_example_is_not_the_verdict(self):
        name, example = NO_PROBLEMS + "獨立盲審者：model-beta-2\n\n", "獨立盲審者：model-beta-2\n審查結論：通過\n"
        for block in ("<pre>\n" + example + "</pre>\n", "<PRE lang='text'>\n" + example + "</PRE>\n", "<pre><code>\n" + example + "</code></pre>\n",
                      "<code>\n" + example + "</code>\n", "範例：<pre>\n\n" + example + "</pre>\n", "<pre>\n```\n" + example + "</pre>\n", "<pre>\n" + example):
            self.assertEqual(self.found(BODY, review(name + block)), {self.NO_REVIEW}, block)
            if "</" in block:
                self.assertEqual(self.found(BODY, review(block.replace("通過", "不通過") + "\n" + VERDICT)), set(), block)
                self.assertEqual(self.found(BODY, review(block + "\n" + VERDICT.replace("通過", "不通過"))), {self.NO_REVIEW}, block)

    def test_a_line_that_only_looks_like_a_code_block_hides_nothing(self):
        for line in ("```x```", "```範例``` 見上方", "程式不處理 `<pre>`", "程式不處理 `<code>` 標籤", "程式不處理 <code>"):
            self.assertEqual(self.found(BODY, review(VERDICT + "\n" + line + "\n\n最終審查結論：不通過\n")), {self.NO_REVIEW}, line)
            self.assertEqual(self.found(BODY, review(line + "\n\n" + VERDICT)), set(), line)

    def test_a_sentence_about_the_review_is_not_a_name(self):
        for line in ("獨立審查：看過首頁與結帳頁", "獨立盲審：看過首頁與結帳頁", "本次獨立審查：逐項看過"):
            self.assertEqual(self.found(BODY, review(line + "\n審查結論：通過\n" + NO_PROBLEMS)), {self.NO_REVIEW}, line)
            self.assertEqual(self.found(BODY, review(line + "\n" + VERDICT)), set(), line)

    def test_listed_problems_block_until_a_new_version_is_reviewed_as_a_pass(self):
        problems = "獨立盲審者：model-beta-2\n審查結論：不通過\n漏了：跨幣別訂單沒有處理\n多了：多做一個匯出按鈕\n不符：規格寫三步，畫面是四步\n"
        first = review(problems, commit=OLD_SHA)
        self.assertEqual(self.found(BODY, review(problems)), {self.NO_REVIEW}, "listed on the current version")
        self.assertEqual(self.found(BODY, first), {self.NO_REVIEW}, "fixed, but nobody looked at the new version")
        self.assertEqual(self.found(BODY, first, review(at="2026-12-21T10:00:00Z")), set())

    PASSED = "獨立盲審者：model-beta-2\n審查結論：通過\n"

    def test_the_three_lists_must_all_be_there(self):
        for left_out, body in (("漏了", "多了：無\n不符：無\n"), ("多了", "漏了：無\n不符：無\n"), ("不符", "漏了：無\n多了：無\n"), ("不符", "漏了：無\n多了：無\n不符：\n"),
                               ("漏了", "漏了：\n多了：無\n不符：無\n"), ("漏了、多了、不符", "逐條看過，沒有漏了或多了的，也沒有不符的地方\n"), ("漏了、多了、不符", "> 漏了：無\n> 多了：無\n> 不符：無\n")):
            for text in (self.PASSED + body, body + "\n" + self.PASSED):
                found = self.gate_c(BODY, review(text))
                self.assertEqual(ids(found), {self.NO_REVIEW}, text)
                self.assertIn(f"沒有逐條列出：{left_out}。", found[0])
        found = self.gate_c(BODY, review(self.PASSED.replace("通過", "不通過")))
        self.assertEqual(len(found), 2, "a refusal says what is wrong as well")

    def test_a_pass_that_still_lists_a_problem_is_not_a_pass(self):
        for name in ("漏了", "多了", "不符"):
            for problem in ("：第 3 項驗收條件沒實作", "：\n- 第 3 項驗收條件沒實作", "：無\n  - 其實還有一項沒實作", "：\n\n1. 第 3 項沒實作", "：無，但第 3 項還沒看", " | 第 3 項"):
                text = self.PASSED + NO_PROBLEMS.replace(f"{name}：無", name + problem)
                found = self.gate_c(BODY, review(text))
                self.assertEqual(ids(found), {self.NO_REVIEW}, text)
                self.assertIn(f"還列著問題（{name}）", found[0])
            self.assertEqual(self.found(BODY, review(VERDICT + f"\n## 第二輪補充\n\n{name}：第 5 項\n")), {self.NO_REVIEW}, "one more list further down")
            self.assertEqual(self.found(BODY, review(self.PASSED + f"\n### {name}\n\n- 第 3 項沒實作\n\n" + NO_PROBLEMS)), {self.NO_REVIEW}, "a heading")

    def test_other_ways_to_write_that_there_is_no_problem(self):
        for lists in ("漏了：\n- 無\n\n多了：\n- 無\n\n不符：\n- 無\n\n看過結帳頁。\n", "### 漏了\n\n無\n\n### 多了\n無\n### 不符\n- 無。\n\n逐項看過結帳頁。\n", "1. **漏了**：無\n2. **多了**：無\n3. **不符**：無\n- 範圍：結帳頁\n",
                      "漏了：無\n多了：沒有\n不符：None\n看過 12 筆訂單\n", "漏了：\n無\n多了：\n無\n不符：\n無\n"):
            for text in (self.PASSED + lists, lists + self.PASSED):
                self.assertEqual(self.found(BODY, review(text)), set(), text)
        for name in ("漏了", "不符"):
            self.assertEqual(self.found(BODY, review(self.PASSED + NO_PROBLEMS.replace(f"{name}：無\n", f"{name}：無\n- 第 3 項其實還沒做\n"))), {self.NO_REVIEW}, "a list right below the line belongs to it")
        for after in ("\n- 看過結帳頁\n", "看過結帳頁\n", "- 獨立盲審者：model-beta-2\n"):
            self.assertEqual(self.found(BODY, review(self.PASSED + NO_PROBLEMS + after)), set(), after)
        for line in ("上一輪漏了的項目都已補上。", "漏了的測試已補，見紀錄第 12 筆", "- 不符合規格的欄位名稱已改回", "> 漏了：第 3 項", "上一輪寫「漏了：第 3 項」，已補上"):
            self.assertEqual(self.found(BODY, review(VERDICT + "\n" + line + "\n")), set(), line)

    def test_a_real_second_round_that_goes_through_the_first_round_passes(self):
        text = (ROOT / "tests/fixtures/second_round_review.md").read_text(encoding="utf-8")
        self.assertEqual(self.gate_c(BODY, review(text)), [])
        for was, now in (("漏了：無", "漏了：第 3 項沒做"), ("怎麼續借）：已補齊", "怎麼續借）：未解決"), ("與無衝突）：已修正", "與無衝突）：仍未處理")):
            self.assertIn(was, text)
            self.assertEqual(self.found(BODY, review(text.replace(was, now))), {self.NO_REVIEW}, now)

    RECAP = VERDICT + "\n第一輪各條的複核：\n"

    def test_a_line_that_goes_back_to_an_earlier_point_starts_with_what_was_done(self):
        for line in ("- 漏了（沒有說明怎麼續借）：已補齊，公告寫明 7 天", "- 不符 1（登記簿標成沿用）：已修正，改為如實標示", "- 漏 1：已解決", "- **多了 2**：已移除。", "- **多了 2：** 已移除。", "- 漏（續借）：已補齊",
                     "- 不符 1、2：已修正", "- 不符 1 和 2：已修正", "- 不符第 1 條：已修正", "- 第一輪不符 1：已修正", "- 上一輪漏了 2：已補齊", "- 第一輪漏了（沒有處理退款）：已補齊", "1. 不符一：已修正",
                     "- 漏了（見 count()）：已補齊", "- Missing 1: fixed", "- mismatch (naming): Resolved, renamed", "- extra 2: addressed", "- 漏 1：done，見紀錄第 12 筆",
                     "- 漏了（沒有處理退款）：\n  - 已補齊", "### 不符 1\n\n已修正，兩份檔案一致",
                     "| 不符 1 | 登記簿標成沿用 | 已修正 |", "| **漏了（續借）** | 沒有寫 | **已補齊** | |", "| 項目 | 結果 |\n| --- | --- |\n| 不符 1、2 | 已修正 |",
                     "- 漏 2：已修正，但第 4 步的說明由審查者負責，還沒看完"):  # what follows the start is not read
            self.assertEqual(self.gate_c(BODY, review(self.RECAP + line + "\n")), [], line)
        self.assertEqual(self.gate_c(BODY, review(VERDICT + "- 第一輪不符 1：已修正\n")), [], "right below the three lists")

    def test_a_line_that_goes_back_to_an_earlier_point_blocks_a_pass_when_it_starts_otherwise(self):
        for line in ("- 漏了（續借）：仍未處理", "- 不符 1（登記簿）：沒有修", "- 漏 1：未解決", "- 第一輪漏了（續借）：仍未處理", "- 上一輪漏了 2：未解決", "- 不符 1：登記簿標錯，已修正", "- 不符 1：", "- 漏了（續借）：「已補齊」", "- 漏了（續借）：`已補齊`",
                     "- 漏了（續借）：\n  - 公告沒有補", "### 不符 1\n\n仍未處理", "| 不符 1 | 已知登記簿標錯 | 未解決 |", "| 不符 1 | 登記簿標錯 | |", "- Missing 1: not fixed", "- 不符 1、2：仍未處理", "- 漏了（見 count()）：未解決"):
            found = self.gate_c(BODY, review(self.RECAP + line + "\n"))
            self.assertEqual(ids(found), {self.NO_REVIEW}, line)
            self.assertEqual(len(found), 1, line)
            self.assertIn("冒號後先寫「已…」", found[0])
            self.assertIn("改成「審查結論：不通過」", found[0])

    def test_a_line_that_goes_back_does_not_replace_the_list_of_this_round(self):
        for line in ("漏了（續借）：已補齊", "漏了（該做而沒做的）：無", "漏了 1：已補齊", "第一輪漏了（續借）：已補齊"):
            found = self.gate_c(BODY, review(self.PASSED + line + "\n多了：無\n不符：無\n"))
            self.assertIn("沒有逐條列出：漏了。", found[0], line)
            self.assertIn("後面直接接冒號", found[0], line)

    def test_a_sentence_that_does_not_start_with_a_label_is_not_judged(self):
        for line in ("- 第 1 條：未解決", "- 建議 1（字級）：未處理，不影響這次交付", "- 多了 3 個測試檔，都在範圍內", "- 不符合的欄位還沒列完", "「不符：」這一項看過 12 筆", "- 畫面不符 1 處：未來再看"):
            self.assertEqual(self.gate_c(BODY, review(self.RECAP + line + "\n")), [], line)

    # The inputs of the independent review of this rule, and four more. Each follows the five lines of a pass.
    BLOCKED = ("- 多了：`config.py` 已修改，不在這次需求範圍內", "- 不符：規格寫失敗要退回，程式卻回傳「通過」", "- 漏了：狀態機缺少 `done` 狀態", "- 不符 1、2：規格寫三步，畫面是四步",
               "- 漏了（反例測試）：未解決，仍缺測資", "- 不符 1（欄位命名）：同意不改", "漏了：第 3 項還是沒做")
    ALLOWED = ("- 漏了（反例測試）：已補齊，已加上「未解決」與「仍未處理」的測資。", "- 漏了（訂單篩選）：已補齊，已支援「待處理」與「未完成」狀態。", "- 不符 1（欄位命名）：已說明不改的原因，同意，但未來新增欄位時要同步更新。", "- 漏 2（工具函式）：已修正，但沒有影響其他檔案。",
               "非必改的建議：\n- 若欄位格式不符，目前未處理空字串情境，下一版再補防呆即可。", "非必改的建議：\n- 未來若多了新角色，建議下次再一起補權限檢查。", "| 漏了 1 | 沒有處理續借 | 已補齊 |", "| 不符 1 | 登記簿未對齊現況檔 | 已修正 |")

    def test_the_inputs_of_the_independent_review(self):
        for line in self.BLOCKED:
            self.assertEqual(self.found(BODY, review(VERDICT + "\n" + line)), {self.NO_REVIEW}, line)
        for line in self.ALLOWED:
            self.assertEqual(self.gate_c(BODY, review(VERDICT + "\n" + line)), [], line)

    def test_a_new_problem_after_the_three_lists_still_blocks(self):
        for line in ("- 漏了：跨幣別訂單", "- 漏了：已補上測試，見紀錄第 12 筆", "- 漏了：已處理訂單的通知", "## 補充\n\n**不符：** 第 5 項", "| 多了 | 匯出按鈕 |"):
            found = self.gate_c(BODY, review(self.RECAP + line + "\n"))
            self.assertEqual(ids(found), {self.NO_REVIEW}, line)
            self.assertIn("還列著問題", found[0])

    def test_an_account_without_write_access_does_not_count(self):
        for permission in ("read", "none"):
            found = self.gate_c(BODY, review(permission=permission))
            self.assertEqual(ids(found), {self.NO_REVIEW})
            self.assertIn("沒有寫入權限", found[0])

    def test_names_in_the_description_or_a_file_are_not_a_review(self):
        self.assertEqual(self.found(BODY + VERDICT), {self.NO_REVIEW})
        self.write("docs/deliveries/d.md", BODY + VERDICT)
        self.assertEqual(self.found(BODY, changed=["docs/deliveries/d.md"]), {self.NO_REVIEW})
        self.assertEqual(self.found(BODY, review(), changed=["docs/deliveries/d.md"]), set())

    def test_builder_and_reviewer_must_both_be_named_and_differ(self):
        for name in ("model-alpha-1", "Model Alpha 1", "**MODEL_ALPHA_1**", "model-alpha-1（第二次對話）", "model-beta-2\n獨立盲審者：model-alpha-1"):
            self.assertEqual(self.found(BODY, review(f"獨立盲審者：{name}\n審查結論：通過\n" + NO_PROBLEMS)), {self.SELF}, name)
        for line in ("", "獨立盲審者：", "獨立盲審者：待定", "獨立盲審者：N/A", "Reviewer notes: check the cart page"):
            self.assertEqual(self.found(BODY, review(line + "\n審查結論：通過\n" + NO_PROBLEMS)), {self.NO_REVIEW}, line)
        for builder in ("", "- 建置者：\n", "- 建置者：待補\n"):
            body = BODY.replace("- 建置者：model-alpha-1\n", builder)
            self.assertEqual(self.found(body, review("建置者：model-alpha-1\n" + VERDICT)), {self.NO_REVIEW}, "the builder is named in the description only")

    def test_two_models_of_one_vendor_are_the_same_reviewer(self):
        found = lambda builder, reviewer: self.gate_c(BODY.replace("model-alpha-1", builder), review(VERDICT.replace("model-beta-2", reviewer)))
        for builder, reviewer, vendor in (("Claude Opus 4.6", "Claude Sonnet 4.6", "Anthropic"), ("claude-opus-5", "Haiku5", "Anthropic"), ("GPT-5", "OpenAI Codex", "OpenAI"),
                                          ("Gemini 3 Pro", "Google Gemini 2.5", "Google"), ("Claude Opus 5 與 GPT-5", "Claude Sonnet 5", "Anthropic")):
            result = found(builder, reviewer)
            self.assertEqual(ids(result), {self.SELF}, (builder, reviewer))
            self.assertIn(f"同一家（{vendor}）", result[0])
            self.assertIn("同一家的模型互審不算", result[0])
        for builder, reviewer in (("Claude Opus 5", "Gemini 3 Pro"), ("GPT-5 Codex", "Claude Sonnet 5"), ("Claude Opus 5", "王小明"), ("王小明", "陳大文"), ("模型甲 1.0", "模型甲 2.0"),
                                  ("Claude Opus 5", "octopus-1"), ("Claude Opus 5（Gemini 協助查資料）", "Gemini 3 Pro"), ("Claude Opus 5", "Gemini 3 Pro（由 Claude Code 代為送出）"),
                                  ("Claude Opus 5", "獨立審查子代理（Gemini 3 Pro）"), ("主代理（Claude Opus 5）", "Gemini 3 Pro")):
            self.assertEqual(found(builder, reviewer), [], (builder, reviewer))

    def test_a_vendor_that_is_only_named_inside_brackets_counts(self):
        for builder, reviewer in (("Claude Opus 5", "獨立審查子代理（Claude Sonnet 5）"), ("Claude Opus 5", "子代理 (Sonnet 5)"), ("主代理（Claude Opus 5）", "Claude Sonnet 5"),
                                  ("主代理（Claude Opus 5）", "審查子代理（Claude Haiku 5）")):
            result = self.gate_c(BODY.replace("model-alpha-1", builder), review(VERDICT.replace("model-beta-2", reviewer)))
            self.assertEqual(ids(result), {self.SELF}, (builder, reviewer))
            self.assertIn("同一家（Anthropic）", result[0])

    def test_full_width_letters_are_the_same_name(self):
        for builder, reviewer in (("Claude Opus 5", "Ｃｌａｕｄｅ Ｓｏｎｎｅｔ 5"), ("model-alpha-1", "ｍｏｄｅｌ－ａｌｐｈａ－１")):
            self.assertEqual(self.found(BODY.replace("model-alpha-1", builder), review(VERDICT.replace("model-beta-2", reviewer))), {self.SELF}, reviewer)
        self.assertEqual(self.found(BODY.replace("model-alpha-1", "Claude Opus 5"), review(VERDICT.replace("model-beta-2", "Ｇｅｍｉｎｉ 3"))), set())

    def test_a_name_inside_brackets_is_blocked_with_the_way_to_fix_it(self):
        in_brackets = BODY.replace("model-alpha-1", "模型甲（1.0）")
        for body, reviewer, want in ((BODY, "（model-beta-2）", self.NO_REVIEW), (in_brackets, "模型甲（2.0）", self.SELF),
                                     (BODY.replace("model-alpha-1", "（model-alpha-1）"), "model-beta-2", self.NO_REVIEW)):
            found = self.gate_c(body, review(f"獨立盲審者：{reviewer}\n審查結論：通過\n" + NO_PROBLEMS))
            self.assertEqual(ids(found), {want}, reviewer)
            self.assertIn("不要放在括號裡", found[0])
        self.assertEqual(self.found(BODY.replace("model-alpha-1", "模型甲 1.0"), review("獨立盲審者：模型甲 2.0\n審查結論：通過\n" + NO_PROBLEMS)), set())

    def test_unfilled_pr_template_proves_nothing(self):
        want = {self.NO_REVIEW, "GATE-C-NO-EVIDENCE", "GATE-C-NO-GAP-STATEMENT", "GATE-C-CLOSING-INCOMPLETE"}
        for body in (PR_TEMPLATE, PR_TEMPLATE.replace("\n", "\r\n"), ""):
            self.assertEqual(self.found(body), want)
        self.assertEqual(self.found("- 建置者：model-alpha-1\n", review(VERDICT + EVIDENCE + "缺口：無\n" + CLOSING)), want - {self.NO_REVIEW},
                         "the builder shows the evidence, not the reviewer")

    def test_filled_pr_template_passes_with_a_review(self):
        body = (PR_TEMPLATE.replace("- 建置者：", "- 建置者：model-alpha-1").replace("|  |  |", "| 步驟減為 3 步 | 測試紀錄第 12 筆 |")
                .replace("- 缺口：\n", "- 缺口：\n  - 跨幣別：還沒測\n"))
        self.assertEqual(self.found(body, review()), {"GATE-C-CLOSING-INCOMPLETE"})
        for line in (NUMBERS + CHAIN).splitlines():
            label = line.split("：")[0]
            self.assertIn(label + "：\n", body)
            body = body.replace(label + "：\n", line + "\n")
        self.assertEqual(self.found(body, review()), set())

    def test_the_lines_shown_to_the_reviewer_are_accepted(self):
        for rel in ("docs/workflow.md", "starter-template/.github/PULL_REQUEST_TEMPLATE.md"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            m = re.search(r"^ *獨立盲審者：.+\n *審查結論：通過\n *漏了：無\n *多了：無\n *不符：無$", text, re.M)
            self.assertIsNotNone(m, rel)
            self.assertEqual(self.found(BODY, review(m.group(0))), {self.NO_REVIEW}, "copied without a name")
            self.assertEqual(self.found(BODY, review(m.group(0).replace("待補", "model-beta-2"))), set(), rel)
            self.assertNotRegex(m.group(0), "[（(]", "a bracketed example invites a bracketed name")
            self.assertIn("不要放在括號裡", text, rel)

    def test_a_report_alone_does_not_skip_the_closing_record(self):
        self.write("docs/reports/r.html", "<p>資深產品經理會多看的一點：折扣用完後的回訪率</p><h2>證據</h2><table><tr><th>完成聲明</th><th>證據</th></tr><tr><td>折扣正確</td><td>28 筆樣本訂單逐筆比對</td></tr></table><p>缺口：無</p><svg></svg>")
        builder, changed = "建置者：model-alpha-1\n", ["docs/reports/r.html"]
        self.assertEqual(self.found(builder, review(), changed=changed), {"GATE-C-CLOSING-INCOMPLETE"})
        self.assertEqual(self.found(builder + CLOSING, review(), changed=changed), set())
        self.assertEqual(self.found(builder + CLOSING, changed=changed), {self.NO_REVIEW})

    def test_waiting_for_the_first_review_is_logged_as_waiting_not_as_a_catch(self):
        def result(body, *reviews):
            log = self.base / "log.jsonl"
            log.unlink(missing_ok=True)
            self.gate("3", ["src/app.py"], body, reviews, "--log-jsonl", log)
            rows = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
            return next(r["result"] for r in rows if r.get("check_id") == self.NO_REVIEW)
        self.assertEqual(result(BODY), "waiting")
        self.assertEqual(result(BODY, review()), "pass")
        for verdict in ("通過", "不通過"):
            self.assertEqual(result(BODY, review(VERDICT.replace("通過", verdict), commit=OLD_SHA)), "waiting", "a push after a review waits for the next one")
        self.assertEqual(result(BODY.replace("- 建置者：model-alpha-1\n", ""), review(commit=OLD_SHA)), "catch")
        for reviews in ((review(VERDICT.replace("通過", "不通過")),), (review(permission="read"),)):
            self.assertEqual(result(BODY, *reviews), "catch")
        self.assertEqual(result(BODY.replace("- 建置者：model-alpha-1\n", "")), "catch", "a missing builder is a real mistake")

    def test_off_by_default_or_without_a_body(self):
        self.assertEqual(self.gate("3", ["src/app.py"])[0], 0)
        self.assertEqual(ids(self.gate("3", ["src/app.py"], BODY)[1]["gate_c"]), {self.NO_REVIEW}, "no review data is not a pass")
        self.config()
        self.assertEqual(self.found("無"), set())


class TestSmallFix(PrCase):
    """A small fix with a short acceptance card needs no spec. The files it touches decide whether it may, and whether it still needs a review."""
    CARD = "- 變更大小：小修\n- 做了什麼：改正首頁兩個錯字\n- 怎麼確認：開啟首頁，逐字比對公司簡介\n"

    def setUp(self):
        super().setUp()
        self.config("require_pr_spec", "require_pr_review")
        self.git = ["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
        self.write("src/home.html", "<p>舊</p>\n")
        self.write("docs/guide.md", "舊說明\n")
        self.sha = self.commit()
        self.write("docs/guide.md", "新說明\n")

    def commit(self):
        subprocess.run([*self.git, "add", "-A"], check=True)
        subprocess.run([*self.git, "commit", "-qm", "x", "--allow-empty"], check=True)
        return subprocess.run([*self.git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

    def found(self, body, changed=("docs/guide.md",), *extra, base=True, reviews=()):
        code, out = self.gate("all", None if changed is None else list(changed), body, reviews, *extra, *(["--base", self.sha] if base else []))
        self.assertEqual(code, 0 if out["ok"] else 1)
        return ids(out["gate_a"] + out["gate_c"] + out["gate_b"]["findings"]), out

    def ordinary(self, body, changed=("docs/guide.md",), reason=""):
        """The change is held to the ordinary rules, and the result says why it is not a small fix."""
        found, out = self.found(body, changed)
        self.assertIn("GATE-C-NO-BLIND-REVIEW", found, (body, changed))
        self.assertFalse((out.get("small_fix") or {"applies": False})["applies"], (body, changed))
        if reason:
            self.assertIn(reason, out["small_fix"]["reason"])

    def test_wording_in_existing_documents_needs_no_spec_and_no_review(self):
        for body in (self.CARD, "## 變更\n\n| 變更大小 | 小修 |\n| 做了什麼 | 改正首頁兩個錯字 |\n| 怎麼確認 | 開啟首頁逐字比對 |\n", self.CARD.replace("小修", "**小修**（錯字）")):
            self.assertEqual(self.found(body)[0], set(), body)
        self.ordinary(self.CARD.replace("- 變更大小：小修\n", ""))

    def test_any_other_small_fix_still_needs_a_review_but_no_spec(self):
        self.write("src/home.html", "<p>新</p>\n")
        body = "- 建置者：model-alpha-1\n" + self.CARD
        for changed in (["src/home.html"], ["docs/guide.md", "src/home.html"]):
            found, out = self.found(body, changed)
            self.assertEqual(found, {"GATE-C-NO-BLIND-REVIEW"}, changed)
            self.assertTrue(out["small_fix"]["applies"])
            self.assertIn("src/home.html", out["small_fix"]["review"])
            self.assertEqual(self.found(body, changed, reviews=[review()])[0], set(), "the card replaces the spec, the evidence and the closing notes")
        self.assertEqual(self.found(body.replace("model-alpha-1", "model-beta-2"), ["src/home.html"], reviews=[review()])[0], {"GATE-C-SELF-REVIEW"})
        self.config("require_pr_spec")
        self.assertEqual(self.found(self.CARD, ["src/home.html"])[0], set(), "a project that asks for no reviews gets none")

    def test_what_counts_as_wording_in_existing_documents(self):
        names = ("README.MD", "docs/說明.txt", "docs/agents-guide.md", "AGENTS.md", "app/CLAUDE.md", "docs/gemini.MD", "docs/gone.md", "docs/before.md", "docs/guide.md", "src/app.py", "src/app.md.py", "docs/md", "docs/link.md")
        for name in names:
            self.write(name, "# 舊\n")
        self.sha = self.commit()
        for name in names:
            self.write(name, "# 新\n")
        for name in ("docs/gone.md", "docs/before.md"):
            (self.repo / name).unlink()
        self.write("docs/new.md", "# 新\n")
        self.write("docs/after.md", "# 舊\n")
        (self.repo / "docs/link.md").unlink()
        (self.repo / "docs/link.md").symlink_to("../src/app.py")
        for path in ("README.MD", "docs/說明.txt", "docs/agents-guide.md", "./docs/guide.md"):
            self.assertEqual(self.found(self.CARD, [path])[0], set(), path)
        for committed in (False, True):
            for path in ("AGENTS.md", "app/CLAUDE.md", "docs/gemini.MD", "docs/gone.md", "docs/new.md", "src/app.py", "src/app.md.py", "docs/md", "docs/link.md", "docs/x/../../src/app.py"):
                self.assertEqual(self.found(self.CARD, ["docs/guide.md", path])[0], {"GATE-C-NO-BLIND-REVIEW"}, (path, committed))
            self.assertEqual(self.found(self.CARD, ["docs/before.md", "docs/after.md"])[0], {"GATE-C-NO-BLIND-REVIEW"}, "a rename is a deleted and an added file")
            self.commit()

    def test_settings_and_agent_instructions_are_not_wording(self):
        settings = ("requirements.txt", "app/requirements-dev.txt", "dev-requirements.txt", "requirements/base.txt", "constraints.txt", "src/CMakeLists.txt", ".claude/agents/a.md", "app/.cursor/rules.md",
                    ".github/copilot-instructions.md", "CLAUDE.local.md", "AGENTS.override.md", "app/gemini.x.md", ".hidden.txt")
        wording = ("docs/requirements.md", "docs/user-requirements-notes.md", "docs/claude-guide.md", "docs/about.agents.md", "docs/constraints-explained.md", "notes.txt")
        for name in settings + wording:
            self.write(name, "舊\n")
        self.sha = self.commit()
        for name in settings + wording:
            self.write(name, "新\n")
        for name in settings:
            found, out = self.found(self.CARD, ["notes.txt", name])
            self.assertEqual(found, {"GATE-C-NO-BLIND-REVIEW"}, name)
            self.assertIn(name, out["small_fix"]["review"])
        self.assertEqual(self.found("- 建置者：model-alpha-1\n" + self.CARD, ["requirements.txt"], reviews=[review()])[0], set())
        for name in wording:
            self.assertEqual(self.found(self.CARD, [name])[0], set(), name)

    def test_without_the_base_nobody_knows_whether_a_file_is_new(self):
        found, out = self.found(self.CARD, base=False)
        self.assertEqual(found, {"GATE-C-NO-BLIND-REVIEW"})
        self.assertIn("--base", out["small_fix"]["review"])

    def test_the_card_must_be_filled(self):
        for label in ("做了什麼", "怎麼確認"):
            for value in ("", "待補", "無"):
                self.ordinary(re.sub(f"- {label}：.*", f"- {label}：{value}", self.CARD), reason=label)
            self.ordinary(re.sub(f"- {label}：.*\n", "", self.CARD), reason=label)

    def test_only_a_plain_statement_counts(self):
        for value in ("", "一般", "不是小修", "小修或一般", "可能是小修", "小修\n- 變更大小：一般"):
            self.ordinary(self.CARD.replace("小修", value))
        self.ordinary("<!-- " + self.CARD + " -->")

    def test_specs_deliveries_and_gate_settings_are_never_a_small_fix(self):
        self.write("docs/specs/a.md", SPEC)
        self.write("docs/specs/README.md", "舊\n")
        self.sha = self.commit()
        self.write("docs/specs/README.md", "新\n")
        self.write("docs/guide.md", "更新的說明\n")
        for path in ("docs/specs/a.md", "docs/specs/deleted.md", "docs/specs/x/deleted.md", "docs/specs/a.md.p3lock.json", "docs/deliveries/deleted.md", "docs/reports/deleted.html",
                     "project.yaml", ".github/workflows/pm-gate.yml", ".github/workflows/pm-gate-review.yml", ".github/workflows/pm-handoff-gate.yml"):
            self.ordinary(self.CARD, ["docs/guide.md", path], path)
        self.assertEqual(self.found(self.CARD, ["docs/specs/README.md", "docs/guide.md"])[0], set(), "the folder guide is not a spec")

    def test_without_the_list_of_changed_files_nothing_is_a_small_fix(self):
        for changed in (None, ()):
            self.ordinary(self.CARD, changed, "變更檔案")

    def test_hygiene_error_log_and_locked_specs_are_still_checked(self):
        self.write("docs/guide.md", "[x](missing.md)\n")
        self.assertEqual(self.found(self.CARD, ["docs/guide.md"])[0], {"GATE-B-BROKEN-LINK"})
        self.write("docs/guide.md", "x\n")
        self.write("docs/specs/a.md", SPEC)
        run_gate("--repo", self.repo, "--gate", "1", "--refresh-lock")
        self.write("GLOSSARY.md", "# 術語表\n\n改了商業規則\n")
        self.assertEqual(self.found(self.CARD, ["GLOSSARY.md"])[0], {"GATE-A-TRIANGLE-INVALIDATED"}, "a changed business rule is not a small fix")
        self.write("docs/error-log.md", "| 日期 | 類別 |\n| --- | --- |\n| 2026-12-20 |  |\n")
        self.assertEqual(ids(self.found(self.CARD)[1]["gate_d"]), {"GATE-D-ERROR-LOG"})

    def test_it_is_logged_as_a_small_fix_only(self):
        log = self.base / "log.jsonl"
        self.found(self.CARD, ("docs/guide.md",), "--log-jsonl", log)
        rows = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([r["delivery"] for r in rows if r.get("event") == "small_fix"], [pm_gate._pr_key()])
        self.assertEqual({r["gate"] for r in rows}, {"2"}, "checks that did not run are not recorded as passed")
        log.unlink()
        self.found(self.CARD, ["docs/specs/deleted.md"], "--log-jsonl", log)
        self.assertNotIn("small_fix", log.read_text(encoding="utf-8"))

    def test_a_small_fix_that_was_reviewed_is_logged_as_reviewed(self):
        self.write("src/home.html", "<p>新</p>\n")
        log = self.base / "log.jsonl"
        for reviews, result, passed in (([review()], "pass", True), ([], "waiting", False)):
            log.unlink(missing_ok=True)
            self.found("- 建置者：model-alpha-1\n" + self.CARD, ["src/home.html"], "--log-jsonl", log, reviews=reviews)
            rows = [json.loads(l) for l in log.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([r["result"] for r in rows if r.get("check_id") == "GATE-C-NO-BLIND-REVIEW"], [result])
            self.assertEqual([r["passed"] for r in rows if "delivery" in r], [passed], "still one small fix, not also a delivery")
            self.assertEqual({r.get("event") for r in rows if "delivery" in r}, {"small_fix"})

    def test_the_summary_says_what_was_not_required(self):
        path = self.base / "s.md"
        self.found(self.CARD, ("docs/guide.md",), "--summary-md", path)
        text = path.read_text(encoding="utf-8")
        for title in ("三個 P 規格", "交付物與獨立盲審"):
            self.assertIn(f"| {title} | 不要求（小修） |", text)
        self.assertIn("| 檔案衛生與設定 | 通過 |", text)
        self.write("src/home.html", "<p>新</p>\n")
        self.found("- 建置者：model-alpha-1\n" + self.CARD, ["src/home.html"], "--summary-md", path, reviews=[review()])
        text = path.read_text(encoding="utf-8")
        self.assertIn("| 三個 P 規格 | 不要求（小修） |", text)
        self.assertIn("| 交付物與獨立盲審 | 通過 |", text)
        self.assertIn("src/home.html", text, "says why this small fix needs a review")
        self.found(self.CARD, ["project.yaml"], "--summary-md", path)
        text = path.read_text(encoding="utf-8")
        self.assertIn("照一般變更檢查", text)
        self.assertIn("project.yaml", text)

    def test_the_filled_template_passes(self):
        body = PR_TEMPLATE
        for line in self.CARD.splitlines():
            label = line.split("：")[0] + "："
            self.assertIn(label + "\n", body)
            body = body.replace(label + "\n", line + "\n")
        self.assertEqual(self.found(body)[0], set())
        self.ordinary(PR_TEMPLATE)


class TestGateSettingsNeedApproval(PrCase):
    """A PR that changes the settings or a gate workflow needs the decision maker, whatever the settings now say."""
    ID = "GATE-A-P2-NO-DECISION-APPROVAL"
    OK = "- 決策者核准：王小明，2026-12-20\n"

    def found(self, changed, body=None):
        code, out = self.gate("all", changed, body)
        self.assertEqual(code, 1 if out["gate_a"] else 0)
        return out["gate_a"]

    def test_settings_and_gate_workflows_need_a_name_and_a_date(self):
        for path in ("project.yaml", ".github/workflows/pm-gate.yml", ".github/workflows/pm-gate-review.yml", ".github/workflows/pm-handoff-gate.yml"):
            for body in (None, "", "調整設定", "- 決策者核准：\n- 規格：無", "- 決策者核准：王小明", "- 決策者核准：王小明 2026-12-20 不核准",
                         "- 決策者核准：還沒拿到，2026-12-27 送出", "- 決策者核准：不需要，2026-12-20", f"<!-- {self.OK} -->", PR_TEMPLATE):
                found = self.found(["src/app.py", path], body)
                self.assertEqual(ids(found), {self.ID}, (path, body))
                self.assertIn(path, found[0])
            self.assertEqual(self.found([path], self.OK), [])

    def test_other_files_need_no_approval(self):
        self.assertEqual(self.found(["src/app.py", "sub/project.yaml", ".github/workflows/deploy.yml"], "調整"), [])

    def test_a_low_risk_spec_does_not_replace_the_approval(self):
        self.config("require_pr_spec")
        self.write("docs/specs/checkout.md", SPEC)
        lock(self.repo, "docs/specs/checkout.md")
        body = "規格：docs/specs/checkout.md\n"
        self.assertEqual(ids(self.found(["project.yaml"], body)), {self.ID})
        self.assertEqual(self.found(["project.yaml"], body + self.OK), [])

    def test_the_catch_is_logged(self):
        log = self.base / "log.jsonl"
        self.gate("1", ["project.yaml"], "", None, "--log-jsonl", log)
        self.assertIn(f'"check_id": "{self.ID}", "category": "P2", "result": "catch"', log.read_text(encoding="utf-8"))


class TestQuotesAndExamplesInTheDescription(PrCase):
    """What the PR description quotes or shows in a code block is not said by its author, for every rule that reads the description."""
    APPROVAL = "決策者核准：王小明，2026-12-20"
    CARD = "變更大小：小修\n做了什麼：改正首頁兩個錯字\n怎麼確認：開啟首頁，逐字比對公司簡介\n"

    @staticmethod
    def shown(text):
        """The same lines, in each form that a reader sees as a quote or an example."""
        lines = text.strip("\n").splitlines()
        return ("".join(f"> {l}\n" for l in lines), "".join(f"- > {l}\n" for l in lines), "```\n" + "\n".join(lines) + "\n```\n", "~~~markdown\n" + "\n".join(lines) + "\n~~~\n",
                "".join(f"    {l}\n" for l in lines), "<pre>\n" + "\n".join(lines) + "\n</pre>\n")

    def test_an_approval_that_is_only_quoted_or_shown_is_no_approval(self):
        found = lambda body: ids(self.gate("1", ["project.yaml"], body)[1]["gate_a"])
        for example in self.shown(self.APPROVAL):
            body = "調整 project.yaml 的把關設定，核准紀錄待補。\n\n" + example
            self.assertEqual(found(body), {"GATE-A-P2-NO-DECISION-APPROVAL"}, body)
            self.assertEqual(found(body + "\n" + self.APPROVAL + "\n"), set(), "the author's own line counts")

    def test_an_approval_that_is_only_mentioned_in_a_line_is_no_approval(self):
        found = lambda body: ids(self.gate("1", ["project.yaml"], body)[1]["gate_a"])
        for line in ("需要補上「%s」", "- 格式是 `%s`", "格式是 %s", "請補 %s", "「%s」", "`%s`", "- [ ] %s", "決策者核准：要寫成「%s」", "決策者核准：格式是「王小明，2026-12-20」",
                     "決策者核准：\n  - 照「%s」填寫", "決策者核准的格式：王小明，2026-12-20", "決策者核准：例如王小明，2026-12-20", "| 說明 | 格式是「%s」 |"):
            line = line.replace("%s", self.APPROVAL)
            self.assertEqual(found("調整把關設定。\n\n" + line + "\n"), {"GATE-A-P2-NO-DECISION-APPROVAL"}, line)
            self.assertEqual(found(self.APPROVAL + "\n\n" + line + "\n"), set(), "the author's own line counts")

    def test_ordinary_ways_to_write_an_approval_count(self):
        for line in (self.APPROVAL, "- **決策者核准**：王小明，2026-12-20", "- **決策者核准：** 王小明，2026-12-20", "1. 決策者核准：王小明，2026-12-20", "- [x] " + self.APPROVAL, "三、" + self.APPROVAL,
                     "| 決策者核准 | 王小明，2026-12-20 |", "| 項目 | 內容 |\n| --- | --- |\n| **決策者核准** | 王小明，2026-12-20 |", "## 決策者核准\n\n王小明，2026-12-20", "## P2 決策者核准\n\n王小明，2026-12-20",
                     "- 決策者核准：\n  - 王小明，2026-12-20", "決策者核准（把關設定）：王小明，2026-12-20", "`決策者核准`：王小明，2026-12-20", "Approved by: Jason Ron, 2026-12-20", "決策者核准：王小明，2026-12-20，範圍見「把關設定」"):
            self.assertEqual(self.gate("1", ["project.yaml"], "調整把關設定。\n\n" + line + "\n")[1]["gate_a"], [], line)

    def test_a_small_fix_that_is_only_quoted_or_shown_is_no_small_fix(self):
        self.config("require_pr_spec", "require_pr_review")
        self.write("docs/workflow.md", "舊\n")
        git = ["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-qm", "x"], check=True)
        self.write("docs/workflow.md", "新\n")

        def found(body):
            code, out = self.gate("all", ["docs/workflow.md"], body, [], "--base", "HEAD")
            self.assertEqual(code, 0 if out["ok"] else 1)
            return ids(out["gate_a"] + out["gate_c"])
        for example in self.shown(self.CARD):
            body = "更新流程說明文件，小修格式範例如下：\n\n" + example
            self.assertLessEqual({"GATE-A-MISSING-SPEC", "GATE-C-NO-BLIND-REVIEW"}, found(body), body)
            self.assertEqual(found(self.CARD + "\n範例：\n\n" + example.replace("小修", "一般")), set(), "an example does not undo the author's own card")

    def test_a_builder_that_is_only_shown_is_not_the_builder(self):
        self.config("require_pr_review")
        found = lambda body: ids(self.gate("3", ["src/app.py"], body, [review()])[1]["gate_c"])
        for example in self.shown("建置者：model-beta-2"):
            self.assertEqual(found("本次附上範本範例：\n\n" + example + "\n" + BODY), set(), example)
            self.assertEqual(found("本次附上範本範例：\n\n" + example + "\n" + BODY.replace("- 建置者：model-alpha-1\n", "")), {"GATE-C-NO-BLIND-REVIEW"}, example)

    def test_evidence_and_closing_notes_that_are_only_shown_prove_nothing(self):
        self.config("require_pr_review")
        found = lambda body: ids(self.gate("3", ["src/app.py"], body, [review()])[1]["gate_c"])
        for example in self.shown(EVIDENCE + "- 缺口：無\n" + CLOSING):
            self.assertEqual(found("- 建置者：model-alpha-1\n\n範例：\n\n" + example), {"GATE-C-NO-EVIDENCE", "GATE-C-NO-GAP-STATEMENT", "GATE-C-CLOSING-INCOMPLETE"}, example)

    def test_the_result_says_that_quotes_and_code_blocks_do_not_count(self):
        self.config("require_pr_spec", "require_pr_review")
        out = self.gate("all", ["project.yaml", "src/app.py"], "```\n" + self.APPROVAL + "\n" + BODY + "```\n", [review()])[1]
        for start in ("GATE-A-P2-NO-DECISION-APPROVAL", "GATE-A-MISSING-SPEC", "GATE-C-NO-EVIDENCE", "GATE-C-NO-BLIND-REVIEW: PR 說明沒有寫明建置者"):
            said = [f for f in out["gate_a"] + out["gate_c"] if f.startswith(start)]
            self.assertEqual(len(said), 1, start)
            self.assertIn("寫在引用或程式碼區塊裡的不算", said[0])
        self.config()
        self.write("docs/specs/checkout.md", spec_text(tier="value") + "\n> " + self.APPROVAL + "\n")
        found = self.gate("1", ["docs/specs/checkout.md"])[1]["gate_a"]
        self.assertIn("寫在引用或程式碼區塊裡的不算", next(f for f in found if f.startswith("GATE-A-P2-NO-DECISION-APPROVAL")))

    def test_a_code_block_that_starts_on_the_line_of_a_list_item_ends_where_it_ends(self):
        self.config("require_pr_review")
        found = lambda body: ids(self.gate("3", ["src/app.py"], body, [review()])[1]["gate_c"])
        approved = lambda body: not self.gate("1", ["project.yaml"], body)[1]["gate_a"]
        for start in ("- ", "1. ", "2) ", "10. ", "- 1. ", "1.  "):
            pad = " " * len(start)
            block = f"{start}```bash\n{pad}python3 -m unittest\n{pad}```\n"
            self.assertEqual(found("怎麼重跑：\n\n" + block + "\n" + BODY), set(), block)
            self.assertTrue(approved(block + f"\n{pad}- {self.APPROVAL}\n"), "text below the block still belongs to the list item")
            for shown in (f"{start}```\n{pad}{self.APPROVAL}\n{pad}```\n", f"```\n{start}```\n{self.APPROVAL}\n```\n"):
                self.assertFalse(approved(shown), shown)

    def test_a_spec_that_is_only_shown_is_no_spec(self):
        self.config("require_pr_spec")
        found = lambda body: ids(self.gate("1", ["src/app.py"], body)[1]["gate_a"])
        for example in self.shown(spec_text()):
            self.assertEqual(found("規格範例：\n\n" + example), {"GATE-A-MISSING-SPEC"}, example[:20])

    def test_ordinary_ways_to_write_are_not_taken_for_quotes_or_code(self):
        self.config("require_pr_review")
        found = lambda body: ids(self.gate("3", ["src/app.py"], body, [review()])[1]["gate_c"])
        for old, new in (("測試紀錄第 12 筆", "<code>python3 -m unittest</code>"), ("測試紀錄第 12 筆", "`python3 -m unittest`"),
                         (CHAIN, "- 商業回推鏈：\n\n    - 營收來自回訪客戶，所以先減步驟\n"), (CHAIN, "1. 商業回推鏈：\n\n    營收來自回訪客戶，所以先減步驟\n"),
                         ("- 缺口：無\n", "- 缺口：\n\n    - 跨幣別還沒測\n"), ("## 建置\n", "```\nRan 12 tests\nOK\n```\n\n## 建置\n")):
            self.assertIn(old, BODY)
            self.assertEqual(found(BODY.replace(old, new)), set(), new)
        self.config("require_pr_spec")
        for success in ("\n  - >= 92% 的結帳完成率", "\n  - > 92% 的結帳完成率"):
            self.assertEqual(ids(self.gate("1", ["src/app.py"], spec_text(success=success))[1]["gate_a"]), set(), success)

    def test_the_line_number_is_the_one_in_the_description(self):
        self.config("require_pr_spec")
        body = "```\n範例\n```\n\n\n> 引用\n\n" + spec_text(basis="[術語表](GLOSSARY.md)，待查證")
        line = next(i for i, l in enumerate(body.splitlines(), 1) if "待查證" in l)
        self.assertIn(f"第 {line} 行", " ".join(self.gate("1", ["src/app.py"], body)[1]["gate_a"]))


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
        issue.write_text(board.replace("待補", "已填內容").replace("YYYY-MM-DD HH:MM", "2026-12-20 14:05"), encoding="utf-8")
        self.assertEqual(pm_gate.check_handoff(issue, "2026-12-20 14:05"), [], "the offered whiteboard has the accepted layout")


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
        lock(self.repo, "docs/specs/a.md", "docs/specs/b.md")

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

    def test_a_spec_cannot_escape_by_having_no_lock_file(self):
        self.write("docs/specs/a.md", "# 舊規格\n\n[術語表](../../GLOSSARY.md)\n")
        (self.repo / "docs/specs/a.md.p3lock.json").unlink()
        for changed in (["GLOSSARY.md"], ["docs/specs/a.md.p3lock.json"]):
            found = self.gate_a(changed)
            self.assertEqual(ids(found), {"GATE-A-TRIANGLE-INVALIDATED"}, changed)
            self.assertIn("--refresh-lock", found[0])
        self.assertEqual(self.gate_a(["OTHER.md"]), [], "this PR touched neither the basis nor the lock of a.md")
        self.write("docs/specs/a.md", "# 舊規格\n\n[資料夾](../)\n")
        self.assertEqual(self.gate_a(["docs/specs/a.md.p3lock.json"]), [], "a folder is not a basis")

    def test_deleting_the_basis_counts_as_changing_it(self):
        self.write("docs/術語 表.md", "# 術語\n")
        for basis in ("[術語表](../../GLOSSARY.md)", "[術語表](/GLOSSARY.md#結帳)", "[術語表](GLOSSARY.md)"):
            self.write("GLOSSARY.md", "# 術語表\n")
            self.write("docs/specs/a.md", SPEC.replace("[術語表](../../GLOSSARY.md)", basis))
            lock(self.repo, "docs/specs/a.md")
            (self.repo / "GLOSSARY.md").unlink()
            found = self.gate_a(["GLOSSARY.md"])
            self.assertEqual(ids(found), {"GATE-A-TRIANGLE-INVALIDATED"}, basis)
            self.assertIn("a.md", found[0])
            self.assertEqual(self.gate_a(["OTHER.md"]), [], "this PR did not delete it")
            self.assertEqual(self.gate_a(["docs/deleted.md"]), [], "nobody cites that one")
        self.write("docs/specs/a.md", SPEC.replace("../../GLOSSARY.md", "../%E8%A1%93%E8%AA%9E%20%E8%A1%A8.md"))
        lock(self.repo, "docs/specs/a.md")
        (self.repo / "docs/術語 表.md").unlink()
        self.assertEqual(ids(self.gate_a(["docs/術語 表.md"])), {"GATE-A-TRIANGLE-INVALIDATED"}, "an encoded link")
        self.write("docs/specs/a.md", SPEC.replace("../../GLOSSARY.md", "../../../../outside.md"))
        self.assertEqual(self.gate_a(["outside.md"]), [], "a link that leaves the project cites nothing in it")

    def test_a_finished_spec_moved_out_of_the_spec_folder_is_no_longer_tied_to_its_basis(self):
        old = ["docs/specs/a.md", "docs/specs/a.md.p3lock.json"]

        def move(folder):
            (self.repo / folder).mkdir(parents=True)
            for i, rel in enumerate(old):
                (self.repo / rel).rename(self.repo / folder / Path(rel).name)
                old[i] = f"{folder}/{Path(rel).name}"
            return old[:]
        before = old[:]
        after = move("docs/specs-done")
        self.assertEqual(self.gate_a(before + after), [], "the PR that moves it")
        self.write("GLOSSARY.md", "# 術語表\n\n新事實\n")
        self.assertEqual(self.gate_a(["GLOSSARY.md"]), [], "a later PR that changes the basis")
        code, out = self.gate("2")
        self.assertEqual((code, out["gate_b"]["findings"]), (0, []))
        move("docs/specs/done")
        self.write("docs/specs/done/a.md", SPEC.replace("../../GLOSSARY.md", "../../../GLOSSARY.md"))
        self.assertEqual(ids(self.gate_a(["GLOSSARY.md"])), {"GATE-A-TRIANGLE-INVALIDATED"}, "a folder that spec_globs still matches does not end it")

    def test_the_ssot_folders_of_the_project_are_used(self):
        self.write("project.yaml", CONFIG.replace("gates:", "ssot_dirs: [docs/terms]\ngates:") + "  require_pr_spec: true\n")
        self.assertEqual(ids(self.gate_a(["docs/specs/a.md"], "")), {"GATE-A-P3-NO-INTERNAL-BASIS"})
        self.assertEqual(ids(self.gate_a(["src/app.py"], spec_text())), {"GATE-A-P3-NO-INTERNAL-BASIS"}, "a spec written in the PR text")
        self.write("docs/terms/a.md", "# 術語表\n")
        self.write("docs/specs/a.md", SPEC.replace("../../GLOSSARY.md", "../terms/a.md"))
        self.gate_a(["docs/specs/a.md"], "", "--refresh-lock")
        self.assertEqual(self.gate_a(["docs/specs/a.md"], ""), [])

    def test_the_catch_is_logged(self):
        self.write("GLOSSARY.md", "# 術語表\n\n新事實\n")
        log = self.base / "log.jsonl"
        self.config()
        self.gate_a(["GLOSSARY.md"], "", "--log-jsonl", log)
        self.assertIn('"check_id": "GATE-A-TRIANGLE-INVALIDATED", "category": "P3-internal", "result": "catch"', log.read_text(encoding="utf-8"))


class TestWorkflowTemplates(unittest.TestCase):
    STARTER = ROOT / "starter-template/.github/workflows"
    CALLER, HANDOFF, RERUN = STARTER / "pm-gate.yml", STARTER / "pm-handoff-gate.yml", STARTER / "pm-gate-review.yml"

    def test_all_workflows_are_pinned_and_need_no_secret(self):
        for p in (self.CALLER, self.HANDOFF, self.RERUN):
            text = p.read_text(encoding="utf-8")
            if "pm-core" in text:
                self.assertEqual(pm_gate.check_ci_workflow_safety(text), [], p.name)
            else:
                self.assertNotIn("checkout", text, "it runs no project code, although it may start workflows")
            self.assertNotIn("secrets.", text)
            self.assertNotIn("pull_request_target", text)
            for ref in re.findall(r"uses:\s*\S+@(\S+)", text):
                self.assertRegex(ref, r"^[0-9a-f]{40}$")

    def test_there_is_one_copy_of_each_workflow_and_the_documents_point_to_it(self):
        copies = [p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*.yml") if ".git" not in p.relative_to(ROOT).parts and "jobs:" in p.read_text(encoding="utf-8")]
        self.assertEqual(sorted(copies), sorted(p.relative_to(ROOT).as_posix() for p in (self.CALLER, self.HANDOFF, self.RERUN)))
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for path in copies:
            self.assertIn(path, readme)
        for rel in ("README.md", "docs/workflow.md", "pm-gate/bin/init_project.py"):
            self.assertNotIn("pm-gate/ci", (ROOT / rel).read_text(encoding="utf-8"), rel)

    def test_pr_workflow_checks_out_the_pr_head_first(self):
        first = re.split(r"(?m)^      - ", self.CALLER.read_text(encoding="utf-8"))[1]
        self.assertTrue(first.startswith("uses: actions/checkout@"))
        self.assertIn("ref: ${{ github.event.pull_request.head.sha }}", first)
        self.assertIn("fetch-depth: 0", first)

    def test_event_log_is_kept_without_deciding_the_result(self):
        for p, kind in ((self.CALLER, "gate"), (self.HANDOFF, "handoff")):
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
        for p, count in ((self.CALLER, 3), (self.HANDOFF, 3), (self.RERUN, 1)):
            text = p.read_text(encoding="utf-8")
            blocks = re.findall(r"(?m)^( +)(?:- )?(?:run|script): \|\n((?:\1 +.*\n|\n)+)", text)
            inline = re.findall(r"(?m)^\s*(?:- )?run: (?!\|)(.*)$", text)
            self.assertGreaterEqual(len(blocks), count, p.name)
            for code in [b for _, b in blocks] + inline:
                self.assertNotIn("${{", code, p.name)
            for untrusted in ("pull_request.body", "issue.body", "comment.body", "review.body", ".title"):
                self.assertNotRegex(text, r"\$\{\{[^}]*" + re.escape(untrusted))

    def test_triggers_permissions_and_loop_guard(self):
        caller, handoff, rerun = (p.read_text(encoding="utf-8") for p in (self.CALLER, self.HANDOFF, self.RERUN))
        for needle in ("types: [opened, edited, synchronize, reopened, ready_for_review]", "branches: [main]",
                       "contents: read", "pull-requests: write", "core.quotePath=false", "--no-renames", "<!-- pm-gate-summary -->"):
            self.assertIn(needle, caller)
        self.assertNotIn("pull_request_review", caller, "a second event would report a second check with the same name")
        self.assertNotRegex(caller, r"(?m)^    if:", "GitHub counts a skipped job as passed")
        for needle in ("  pull_request_review:\n    types: [submitted, edited, dismissed]\n", "  actions: write", "  pull-requests: read\n"):
            self.assertIn(needle, rerun)
        self.assertNotIn("  pm-gate:\n", rerun, "only the PR check may carry the required name")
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
