"""Gate 3 on delivery files and PM reports: evidence reconciliation, closing record, diagram. The review itself belongs to the PR."""
import re
import tempfile
import time
import unittest
from pathlib import Path

from helpers import STUBS, CHAIN, CLOSING, NUMBERS, ids

import pm_gate

EVIDENCE_MD = """
## 證據對照

| 完成聲明 | 證據 | 缺口 |
| --- | --- | --- |
| 結帳步驟由 5 步減為 3 步 | 測試紀錄第 12 筆，錄影存於 reports/checkout.mp4 | 無 |
| 舊客折扣正確套用 | 28 筆樣本訂單逐筆比對 | 尚未驗證跨幣別訂單 |
"""


SENIOR = "\n資深產品經理會多看的一點：舊客折扣用完後的回訪率。\n"


def delivery_md(evidence=EVIDENCE_MD, body="本次交付結帳流程調整。", closing=CLOSING):
    return "# 交付報告\n\n" + body + "\n" + evidence + closing


def pm_html(svg=True, body="<p>結帳步驟由 5 步減為 3 步。</p>", evidence=True, senior="舊客折扣用完後，回訪率會不會掉回原點。"):
    parts = ["<html><head></head><body>", "<h1>結帳流程調整成果</h1>"]
    parts.append(body)
    if senior is not None:
        parts.append(f"<p>資深產品經理會多看的一點：{senior}</p>")
    if svg:
        parts.append('<svg role="img" aria-label="流程圖"><title>流程圖</title></svg>')
    if evidence:
        parts.append(
            "<h2>證據對照</h2><table><tr><th>完成聲明</th><th>證據</th><th>缺口</th></tr>"
            "<tr><td>步驟減為 3 步</td><td>測試紀錄第 12 筆</td><td>無</td></tr></table>"
        )
    parts.append("</body></html>")
    return "".join(parts)


class Gate3Case(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.dir = Path(self._td.name)

    def delivery(self, text, name="delivery.md"):
        p = self.dir / name
        p.write_text(text, encoding="utf-8")
        return ids(pm_gate.check_gate_c(p, is_pm_report=False, is_delivery=True))

    def report(self, text, name="report.html"):
        p = self.dir / name
        p.write_text(text, encoding="utf-8")
        return ids(pm_gate.check_gate_c(p, is_pm_report=True))


class TestDeliveryFile(Gate3Case):
    def test_a_file_is_not_a_source_of_the_review(self):
        for names in ("", "- 建置者：model-alpha-1\n- 獨立盲審者：model-alpha-1\n"):
            self.assertEqual(self.delivery(names + delivery_md()), set(), names)

    def test_english_labels_and_html_accepted(self):
        text = ("# Delivery\n\n## Evidence\n\n| Claim | Evidence |\n| --- | --- |\n| Checkout takes three steps | 28 sample orders |\n\nGaps: none\n\n"
                "Confusion count: 0\nUser-caught count: 1\nIntervention rounds: 2\nUnclear points: 0\nDesign items traced to the goal: 7/7\nBusiness chain: revenue comes from returning buyers\n")
        self.assertEqual(self.delivery(text), set())
        page = (
            "<html><body><h2>證據</h2><table><tr><th>完成聲明</th><th>證據</th></tr><tr><td>折扣正確</td><td>28 筆樣本訂單逐筆比對</td></tr></table><p>缺口：無</p>"
            "<table><tr><td>看不懂次數</td><td>0</td></tr><tr><td>親自抓漏次數</td><td>0</td></tr><tr><td>介入回合數</td><td>1</td></tr>"
            "<tr><td>沒講清楚的卡點數</td><td>0</td></tr><tr><td>設計條目對回目標句的比例</td><td>7/7</td></tr></table><h2>商業回推鏈</h2><p>營收來自回訪客戶，所以先減步驟</p></body></html>"
        )
        self.assertEqual(self.delivery(page, "d.html"), set())


class TestEvidenceReconciliation(Gate3Case):
    def test_bare_all_good_claim_rejected(self):
        found = self.delivery(delivery_md(evidence="", body="全部完成，一切正常。"))
        self.assertEqual(found, {"GATE-C-NO-EVIDENCE", "GATE-C-NO-GAP-STATEMENT"})

    def test_english_all_good_rejected(self):
        path = self.dir / "d.md"
        path.write_text(delivery_md(evidence="", body="All good, LGTM."), encoding="utf-8")
        found = [f for f in pm_gate.check_gate_c(path, is_pm_report=False, is_delivery=True) if f.startswith("GATE-C-NO-EVIDENCE")]
        self.assertEqual(len(found), 1)
        self.assertIn("宣稱完成", found[0])

    def test_evidence_heading_with_empty_body_rejected(self):
        self.assertIn("GATE-C-NO-EVIDENCE", self.delivery(delivery_md(evidence="\n## 證據對照\n\n缺口：無\n".replace("缺口：無", "## 缺口\n無"))))

    def test_evidence_table_with_header_only_rejected(self):
        header_only = "\n## 證據對照\n\n| 完成聲明 | 證據 | 缺口 |\n| --- | --- | --- |\n"
        self.assertIn("GATE-C-NO-EVIDENCE", self.delivery(delivery_md(evidence=header_only)))

    def test_evidence_without_gap_statement_rejected(self):
        no_gap = "\n## 證據\n\n| 完成聲明 | 證據 |\n| --- | --- |\n| 折扣正確 | 28 筆樣本訂單逐筆比對 |\n"
        self.assertEqual(self.delivery(delivery_md(evidence=no_gap)), {"GATE-C-NO-GAP-STATEMENT"})

    def test_completion_claim_backed_by_evidence_passes(self):
        self.assertEqual(self.delivery(delivery_md(body="全部完成。")), set())

    def test_evidence_table_without_heading_accepted(self):
        table = "\n| 證據 | 缺口 |\n| --- | --- |\n| 28 筆樣本訂單逐筆比對 | 無 |\n"
        self.assertEqual(self.delivery(delivery_md(evidence=table)), set())


class TestEveryClaimNeedsItsOwnEvidence(Gate3Case):
    ID = "GATE-C-NO-EVIDENCE"
    GOOD = "| 折扣正確套用 | 28 筆樣本訂單逐筆比對 | 無 |\n"

    def found(self, evidence, name="d.md"):
        path = self.dir / name
        path.write_text(delivery_md(evidence=evidence), encoding="utf-8")
        return pm_gate.check_gate_c(path, is_pm_report=False, is_delivery=True)

    def table(self, *rows, head="| 完成聲明 | 證據 | 缺口 |\n| --- | --- | --- |\n"):
        return "\n## 證據對照\n\n" + head + "".join(rows)

    def test_a_blank_or_placeholder_cell_is_blocked_and_the_claim_is_named(self):
        for cell in ("", "待補", "未驗證", "無", "尚未驗證", "還沒測試", "待驗證", "沒有證據", "待補充", "**待補**", "待補（下週）", "待補上", "待補件", "稍後補", "之後補上", "未執行", "尚未執行", "TBA", "not tested", "untested", "進行中", "測試中", "-", "N/A", "TBD", "todo", "&nbsp;", "<br>"):
            for rows in ((f"| 步驟減為 3 步 | {cell} | 無 |\n", self.GOOD), (self.GOOD, f"| 步驟減為 3 步 | {cell} | 尚未驗證跨幣別 |\n")):
                found = self.found(self.table(*rows))
                self.assertEqual(ids(found), {self.ID}, cell)
                self.assertIn("步驟減為 3 步", found[0])
                self.assertNotIn("折扣正確套用", found[0])
        self.assertEqual(ids(self.found(self.table("| 甲項完成 |  |  |\n", "| 乙項完成 |  |  |\n") + "\n缺口：無\n")), {self.ID}, "every cell blank")

    def test_a_cell_that_starts_with_a_placeholder_is_blocked(self):
        for cell in STUBS + ("尚未驗證跨幣別", "尚未測試，預計 12-20", "還沒驗證，等客服資料", "稍後再補"):
            self.assertEqual(ids(self.found(self.table(self.GOOD, f"| 步驟減為 3 步 | {cell} | 無 |\n"))), {self.ID}, cell)
        for cell in ("尚未付款的訂單 28 筆比對", "尚未驗證的 3 筆已補測，見紀錄 8", "待補貨清單第 3 頁", "todo.md 第 3 行"):
            self.assertEqual(self.found(self.table(f"| 步驟減為 3 步 | {cell} | 無 |\n")), [], cell)

    def test_the_gap_statement_must_say_something(self):
        table = "\n## 證據對照\n\n| 完成聲明 | 證據 |\n| --- | --- |\n| 折扣正確套用 | 28 筆比對 |\n"
        for gap in ("待補", "待補，之後再寫", "TBD", "TODO", "尚未", "尚未整理", "之後再補", "之後補上", "晚點補", ""):
            for form in (f"\n- 缺口：{gap}\n", f"\n缺口說明：{gap}\n", f"\n## 缺口\n\n{gap}\n", f"\n| 缺口 | {gap} |\n", f"\n- 缺口：\n  - {gap}\n"):
                self.assertEqual(ids(self.found(table + form)), {"GATE-C-NO-GAP-STATEMENT"}, form)
        self.assertEqual(ids(self.found(self.table("| 步驟減為 3 步 | 測試紀錄第 12 筆 | 待補 |\n"))), {"GATE-C-NO-GAP-STATEMENT"})
        for gap in ("無", "無。", "**無**", "沒有", "尚未驗證跨幣別訂單", "尚未決定要不要支援外幣", "跨幣別待補測", "待補測跨幣別訂單", "None"):
            for form in (f"\n- 缺口：{gap}\n", f"\n## 缺口\n\n{gap}\n", f"\n| 缺口 | {gap} |\n", f"\n- 缺口：\n  - {gap}\n"):
                self.assertEqual(self.found(table + form), [], form)
        self.assertEqual(self.found(self.table("| 步驟減為 3 步 | 測試紀錄第 12 筆 |  |\n") + "\n缺口：無\n"), [], "one statement for the whole table")
        self.assertEqual(self.found(table + "\n跨幣別訂單尚未驗證。\n"), [], "a sentence that names what is open")

    def test_real_evidence_that_mentions_these_words_passes(self):
        for cell in ("測試紀錄第 12 筆", "（測試紀錄第 12 筆）", "原本未驗證的 3 筆已補測，見紀錄 8", "[紀錄](https://example.com/a)", "<https://example.com/a>", "無障礙檢查 0 項錯誤", "待補的 3 筆已於 12-20 補上，見紀錄 9", "之後補測 3 筆，結果見紀錄 10"):
            self.assertEqual(self.found(self.table(f"| 步驟減為 3 步 | {cell} | 無 |\n")), [], cell)

    def test_the_evidence_column_is_found_by_its_name(self):
        head = "| 缺口 | 佐證 | 完成聲明 |\n|---|---|---|\n"
        self.assertEqual(self.found(self.table("| 無 | 測試紀錄第 12 筆 | 步驟減為 3 步 |\n", head=head)), [])
        self.assertEqual(ids(self.found(self.table("| 無 |  | 步驟減為 3 步 |\n", head=head))), {self.ID})
        head = "| 完成聲明 | 證據 | 驗證結果 | 缺口 |\n|---|---|---|---|\n"
        self.assertEqual(ids(self.found(self.table("| 步驟減為 3 步 |  | 通過 | 無 |\n", head=head))), {self.ID}, "a result is not evidence")
        for kind in ("證據類型", "證據狀態", "Evidence type"):
            head = f"| 完成聲明 | {kind} | 證據 |\n|---|---|---|\n"
            self.assertEqual(ids(self.found(self.table("| 步驟減為 3 步 | 測試紀錄 |  |\n", head=head) + "\n缺口：無\n")), {self.ID}, kind)
            self.assertEqual(self.found(self.table("| 步驟減為 3 步 |  | 測試紀錄第 12 筆 |\n", head=head) + "\n缺口：無\n"), [], kind)
        for head in ("| 完成聲明 | 狀態 |\n|---|---|\n", "| 完成聲明 | 證據類型 |\n|---|---|\n", "| 項目 | 狀態 |\n|---|---|\n"):
            found = self.found(self.table("| 步驟減為 3 步 | 完成 |\n", head=head) + "\n缺口：無\n")
            self.assertEqual(ids(found), {self.ID}, "no evidence column at all: " + head)
            self.assertIn("步驟減為 3 步", found[0])

    def test_a_table_with_one_field_per_row(self):
        for value, want in (("測試紀錄第 12 筆", set()), ("", {self.ID}), ("待補", {self.ID})):
            self.assertEqual(ids(self.found(f"\n| 證據 | {value} |\n| 缺口 | 無 |\n")), want, value)

    def test_a_second_table_is_checked_too(self):
        second = "\n## 其他完成項目\n\n| 完成聲明 | 證據 |\n| --- | --- |\n| 匯出按鈕 |  |\n"
        found = self.found(self.table(self.GOOD) + second)
        self.assertEqual(ids(found), {self.ID})
        self.assertIn("匯出按鈕", found[0])
        for header in ("項目", "交付內容"):  # it need not be called a claim
            self.assertEqual(ids(self.found(self.table(self.GOOD) + second.replace("完成聲明", header))), {self.ID}, header)
        self.assertEqual(self.found(self.table(self.GOOD) + "\n## 前後數字\n\n| 指標 | 之前 | 之後 |\n| --- | --- | --- |\n| 步驟 |  | 3 |\n"), [])

    def test_a_list_is_not_evidence(self):
        good = "- 折扣正確套用：28 筆樣本訂單逐筆比對\n"
        for items in ("- 步驟減為 3 步，證據：\n\n", good + "- 匯出按鈕，證據：\n", "- 步驟減為 3 步\n", good, "證據：測試紀錄第 12 筆\n"):
            found = self.found("\n## 證據對照\n\n" + items + "\n- 缺口：無\n")
            self.assertEqual(ids(found), {self.ID}, items)
            self.assertIn("對帳表", found[0])
        self.assertEqual(ids(self.found("\n證據：測試紀錄第 12 筆\n缺口：無\n")), {self.ID})

    def test_a_blank_list_item_next_to_a_filled_table_is_blocked(self):
        for item in ("- 匯出按鈕，證據：\n", "- 匯出按鈕，**證據：**\n", "- 匯出按鈕；證據：未驗證\n", "匯出按鈕，證據：待補\n"):
            for rest in ("", "\n- 缺口：無\n", "- 其他項目，證據：測試紀錄第 13 筆\n", "\n## 其他\n\n內容\n"):
                found = self.found(self.table(self.GOOD) + "\n" + item + rest)
                self.assertEqual(ids(found), {self.ID}, item + rest)
                self.assertIn("匯出按鈕", found[0])
        for item in ("- 匯出按鈕，證據：測試紀錄第 13 筆\n", "- 匯出按鈕，證據：\n  - 測試紀錄第 13 筆\n", "測試都在本機執行。\n", "以下各項都已完成，證據：\n\n| 完成聲明 | 證據 |\n| --- | --- |\n| 匯出按鈕 | 測試紀錄第 13 筆 |\n", "- 缺口：\n  - 跨幣別，證據：待補\n"):
            self.assertEqual(self.found(self.table(self.GOOD) + "\n" + item), [], item)

    def test_a_very_long_line_is_read_quickly(self):
        start = time.monotonic()
        for text in ("甲，" * 5000, "甲" * 10000, "a <pre> " * 2000):
            self.assertEqual(self.found(self.table(self.GOOD) + "\n" + text + "\n"), [])
            pm_gate._drop_code(text)
        self.assertLess(time.monotonic() - start, 5)

    def test_an_honest_gap_next_to_the_evidence_is_not_a_claim(self):
        good = "\n## 證據與缺口\n\n### 證據\n\n| 完成聲明 | 證據 |\n| --- | --- |\n| 折扣正確套用 | 28 筆比對 |\n"
        for gap in ("### 缺口\n\n| 項目 | 說明 |\n| --- | --- |\n| 跨幣別 | 尚未驗證 |\n", "### 缺口\n\n| 項目 | 證據 |\n| --- | --- |\n| 跨幣別 | 尚未驗證 |\n",
                    "### 缺口\n\n- 跨幣別：尚未驗證\n", "### 尚未驗證\n\n#### 付款\n\n| 項目 | 說明 |\n| --- | --- |\n| 跨幣別 | 待補 |\n"):
            self.assertEqual(self.found(good + "\n" + gap), [], gap)
        self.assertEqual(ids(self.found(good.replace("28 筆比對", "") + "\n### 缺口\n\n無\n")), {self.ID})
        only_gap = good.split("### 證據")[0] + "### 缺口\n\n| 項目 | 說明 |\n| --- | --- |\n| 跨幣別 | 下週用 3 筆訂單測試 |\n"
        self.assertEqual(ids(self.found(only_gap)), {self.ID}, "a gap is not evidence")
        hidden = "\n## 已補上的缺口\n\n| 完成聲明 | 證據 |\n| --- | --- |\n| 匯出按鈕 |  |\n"
        self.assertEqual(ids(self.found(self.table(self.GOOD) + hidden)), {self.ID}, "a table of claims is checked under any heading")

    def test_html_reports_follow_the_same_rule(self):
        for cell, ok in (("測試紀錄第 12 筆", True), ("", False), ("未驗證", False)):
            page = ("<h2>證據對照</h2>\n<table>\n<thead>\n<tr>\n<th>完成聲明</th>\n<th>證據</th>\n<th>缺口</th>\n</tr>\n</thead>\n<tbody>\n"
                    f"<tr>\n<td>步驟<br>減為 3 步</td>\n<td>{cell}</td>\n<td>無</td>\n</tr>\n<tr><td>折扣</td><td><p>28 筆比對</p></td><td></td></tr>\n</tbody></table>")
            self.assertEqual(self.report(pm_html(evidence=False, body=page)), set() if ok else {self.ID}, cell)

    def test_the_pr_description_follows_the_same_rule(self):
        self.assertEqual(ids(pm_gate._proof_findings("PR 說明", self.table("| 步驟減為 3 步 |  | 無 |\n"))), {self.ID})


class TestPmReportOnlyChecks(Gate3Case):
    def test_good_pm_html_report_passes(self):
        self.assertEqual(self.report(pm_html()), set())

    def test_technical_words_in_pm_report_prose_pass(self):
        # Plain wording is judged by the blind reviewer, not by a word list.
        prose = "客戶可以用 OAuth 登入，並把訂單匯出成 JSON 檔。"
        self.assertEqual(self.report(pm_html(body=f"<p>{prose}</p>")), set())
        self.assertEqual(self.report(delivery_md(body=prose + SENIOR), "report.md"), set())

    def test_pm_html_without_svg_rejected(self):
        self.assertEqual(self.report(pm_html(svg=False)), {"GATE-C-NO-DIAGRAM"})

    def test_legacy_bad_pm_html_still_caught(self):
        found = self.report("<html><body><p>已幫你跑完 webhook 跟 smoke test，JSON 沒錯。</p></body></html>")
        self.assertLessEqual({"GATE-C-NO-DIAGRAM", "GATE-C-NO-EVIDENCE"}, found)

    def test_markdown_pm_report_needs_no_svg(self):
        self.assertEqual(self.report(delivery_md(body=SENIOR), "report.md"), set())

    def test_undeclared_engineering_spec_is_never_flagged(self):
        spec = self.dir / "eng-spec.md"
        spec.write_text("# Engineering spec\nUses a webhook and JSON payload; CLI only. All good.\n", encoding="utf-8")
        self.assertEqual(pm_gate.check_gate_c(spec, is_pm_report=False), [])

    def test_senior_note_is_required(self):
        for senior in (None, "", "無", *STUBS):
            self.assertEqual(self.report(pm_html(senior=senior)), {"GATE-C-NO-SENIOR-NOTE"}, senior)
        self.assertEqual(self.report(delivery_md(), "report.md"), {"GATE-C-NO-SENIOR-NOTE"})
        self.assertEqual(self.report(pm_html(senior=None, body="<p>資深 PM 會多看的一點：折扣用完後的回訪率</p>")), set())
        heading = "<h2>資深產品經理會多看的一點</h2><p>舊客折扣用完後的回訪率。</p>"
        self.assertEqual(self.report(pm_html(senior=None, body=heading)), set())

    def test_senior_note_is_only_for_reports_and_closing_numbers_only_for_deliveries(self):
        self.assertEqual(self.delivery(delivery_md()), set())
        self.assertEqual(self.report(pm_html()), set())


class TestClosingRecord(Gate3Case):
    """A delivery records four whole numbers, how many design items trace back to the goal, and the business chain."""
    ID = "GATE-C-CLOSING-INCOMPLETE"
    LABELS = ("看不懂次數", "親自抓漏次數", "介入回合數", "沒講清楚的卡點數")

    def found(self, closing):
        path = self.dir / "d.md"
        path.write_text(delivery_md(closing=closing), encoding="utf-8")
        return pm_gate.check_gate_c(path, is_pm_report=False, is_delivery=True)

    def test_each_number_is_required_as_a_whole_number(self):
        self.assertEqual(self.found(CLOSING), [])
        for label in self.LABELS:
            for value in (None, "", "無", "很少", "-1", "1.5", "約 3 次", "1-2"):
                bad = re.sub(f"- {label}：.*\n", "" if value is None else f"- {label}：{value}\n", CLOSING)
                found = self.found(bad)
                self.assertEqual(ids(found), {self.ID}, (label, value))
                self.assertIn(label, found[0])

    def test_a_number_may_be_explained(self):
        for value, want in (("0 - 沒有發生", 0), ("0。", 0), ("0.", 0), ("0，沒有發生", 0), ("2 — 都在第一天", 2), ("3（都是同一題）", 3), ("1 次。", 1), ("**0** - 無", 0)):
            for label in self.LABELS:
                self.assertEqual(self.found(re.sub(f"- {label}：.*\n", f"- {label}：{value}\n", CLOSING)), [], (label, value))
            self.assertEqual(pm_gate._closing("x", CLOSING.replace("看不懂次數：1", f"看不懂次數：{value}"))[1]["confusion_count"], want, value)
        for value in ("1 - 2", "1 – 2 次", "1~2", "1 到 2", "0 .5", "50 %"):
            self.assertEqual(ids(self.found(CLOSING.replace("看不懂次數：1", f"看不懂次數：{value}"))), {self.ID}, value)

    def test_the_share_may_be_named_in_other_words(self):
        for label in ("設計條目對得回目標句的比例", "設計條目對回目標的比例", "設計條目能對回目標句的比例", "**設計條目對得回目標句的比例**（條數）"):
            for value, want in (("12/12", []), ("12/12。", []), ("11/12 - 第 4 條是多做的", []), ("100%", [self.ID]), ("", [self.ID])):
                self.assertEqual(list(ids(self.found(CLOSING.replace("設計條目對回目標句的比例：12/12", f"{label}：{value}")))), want, (label, value))
        self.assertEqual(ids(self.found(CLOSING.replace("設計條目對回目標句的比例", "設計條目的比例"))), {self.ID})

    def test_the_share_of_design_items_traced_to_the_goal_is_required(self):
        label = "設計條目對回目標句的比例"
        for value in (None, "", "待補", "全部", "100%", "12", "13/12", "0/0", "12/12/2026", "12/12.5"):
            found = self.found(re.sub(f"- {label}：.*\n", "" if value is None else f"- {label}：{value}\n", CLOSING))
            self.assertEqual(ids(found), {self.ID}, value)
            self.assertIn(label, found[0])
        for value, want in (("12/12", (12, 12)), ("11 / 12（第 4 條沒有對應的目標句）", (11, 12)), ("**7／8**", (7, 8)), ("0/3", (0, 3))):
            path = self.dir / "d.md"
            path.write_text(delivery_md(closing=CLOSING.replace("12/12", value)), encoding="utf-8")
            found, record = pm_gate.analyze_delivery(path, False, True)
            self.assertEqual((found, (record["traced_items"], record["design_items"])), ([], want), value)

    def test_business_chain_is_required(self):
        for chain in ("", "- 商業回推鏈：\n", "- 商業回推鏈：待補\n", "- 商業回推鏈：無\n", "- 商業回推鏈：\n  - 商業結果：待補\n  - 所以：TBD\n", *(f"- 商業回推鏈：{stub}\n" for stub in STUBS), "- 商業回推鏈：\n- 備註：這是別的欄位內容\n"):
            found = self.found("\n" + NUMBERS + chain)
            self.assertEqual(ids(found), {self.ID}, chain)
            self.assertIn("商業回推鏈", found[0])

    def test_a_label_may_be_followed_by_its_own_fields(self):
        for mark in ("", "- "):
            child = f"{mark}商業結果：營收來自回訪客戶\n{mark}所以：先減結帳步驟\n"
            self.assertEqual(self.found("\n" + NUMBERS + f"\n{mark}商業回推鏈：\n" + child), [], mark)
            self.assertEqual(ids(self.found(f"\n{mark}商業回推鏈：\n" + NUMBERS.replace("- ", mark))), {self.ID}, mark)
            self.assertEqual(self.report(delivery_md(body=f"\n{mark}資深產品經理會多看的一點：\n" + child), "report.md"), set(), mark)
            self.assertEqual(self.report(delivery_md(body=f"\n{mark}資深產品經理會多看的一點：\n{mark}缺口：跨幣別訂單還沒看\n"), "report.md"), {"GATE-C-NO-SENIOR-NOTE"}, mark)

    def test_table_and_heading_forms(self):
        table = "\n| 項目 | 數字 |\n| --- | --- |\n" + "".join(f"| {l} | 0 |\n" for l in self.LABELS) + "| 設計條目對回目標句的比例 | 3/4 |\n"
        self.assertEqual(self.found(table + "\n## 商業回推鏈\n\n1. 營收來自回訪客戶\n2. 回訪客戶卡在結帳\n"), [])
        self.assertEqual(self.found(CHAIN + "".join(f"\n### {l}\n\n0\n" for l in self.LABELS) + "\n### 設計條目對回目標句的比例\n\n3/4\n"), [])

    def test_an_evidence_row_about_the_field_is_not_its_value(self):
        row = EVIDENCE_MD + "| 看不懂次數已補上欄位 | 測試紀錄第 13 筆 | 無 |\n"
        self.assertEqual(self.delivery(delivery_md(evidence=row)), set())


if __name__ == "__main__":
    unittest.main(verbosity=2)
