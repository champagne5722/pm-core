"""Gate 3: independent cross-model blind review, evidence reconciliation, PM-report diagram."""
import re
import tempfile
import unittest
from pathlib import Path

from helpers import CHAIN, CLOSING, NUMBERS, ids

import pm_gate

EVIDENCE_MD = """
## 證據對照

| 完成聲明 | 證據 | 缺口 |
| --- | --- | --- |
| 結帳步驟由 5 步減為 3 步 | 測試紀錄第 12 筆，錄影存於 reports/checkout.mp4 | 無 |
| 舊客折扣正確套用 | 28 筆樣本訂單逐筆比對 | 尚未驗證跨幣別訂單 |
"""


SENIOR = "\n資深產品經理會多看的一點：舊客折扣用完後的回訪率。\n"


def delivery_md(builder="model-alpha-1", reviewer="model-beta-2", evidence=EVIDENCE_MD, body="本次交付結帳流程調整。", closing=CLOSING):
    head = "# 交付報告\n\n"
    head += f"- 建置者：{builder}\n" if builder is not None else ""
    head += f"- 獨立盲審者：{reviewer}\n" if reviewer is not None else ""
    return head + "\n" + body + "\n" + evidence + closing


def pm_html(builder="model-alpha-1", reviewer="model-beta-2", svg=True, body="<p>結帳步驟由 5 步減為 3 步。</p>", evidence=True, senior="舊客折扣用完後，回訪率會不會掉回原點。"):
    parts = ["<html><head></head><body>", "<h1>結帳流程調整成果</h1>"]
    parts.append(f"<p>建置者：{builder}</p><p>獨立盲審者：{reviewer}</p>")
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


class TestBlindReviewAttestation(Gate3Case):
    def test_distinct_reviewer_with_evidence_table_passes(self):
        self.assertEqual(self.delivery(delivery_md()), set())

    def test_same_builder_and_reviewer_rejected(self):
        self.assertEqual(self.delivery(delivery_md(reviewer="model-alpha-1")), {"GATE-C-SELF-REVIEW"})

    def test_self_review_disguised_by_formatting_rejected(self):
        for disguise in ("Model Alpha 1", "MODEL_ALPHA_1", "model-alpha-1（第二次對話）", "model-alpha-1 (fresh session)"):
            self.assertEqual(self.delivery(delivery_md(reviewer=disguise)), {"GATE-C-SELF-REVIEW"}, disguise)

    def test_missing_or_placeholder_reviewer_rejected(self):
        for reviewer in (None, "待定", "N/A", ""):
            self.assertEqual(self.delivery(delivery_md(reviewer=reviewer)), {"GATE-C-NO-BLIND-REVIEW"}, reviewer)

    def test_a_blank_builder_never_borrows_the_reviewer_line(self):
        self.assertEqual(self.delivery(delivery_md(builder="")), {"GATE-C-NO-BLIND-REVIEW"})

    def test_missing_builder_rejected(self):
        self.assertEqual(self.delivery(delivery_md(builder=None)), {"GATE-C-NO-BLIND-REVIEW"})

    def test_english_labels_and_html_meta_accepted(self):
        text = ("# Delivery\n\nBuilt by: model-alpha-1\nReviewed by: model-beta-2\n\n## Evidence\n- Checkout flow verified against 28 sample orders\n\nGaps: none\n\n"
                "Confusion count: 0\nUser-caught count: 1\nIntervention rounds: 2\nUnclear points: 0\nBusiness chain: revenue comes from returning buyers\n")
        self.assertEqual(self.delivery(text), set())
        meta = (
            '<html><head><meta name="builder" content="model-alpha-1"><meta name="reviewer" content="model-beta-2"></head><body>'
            "<h2>證據</h2><ul><li>28 筆樣本訂單逐筆比對通過</li></ul><p>缺口：無</p>"
            "<table><tr><td>看不懂次數</td><td>0</td></tr><tr><td>親自抓漏次數</td><td>0</td></tr><tr><td>介入回合數</td><td>1</td></tr>"
            "<tr><td>沒講清楚的卡點數</td><td>0</td></tr></table><h2>商業回推鏈</h2><p>營收來自回訪客戶，所以先減步驟</p></body></html>"
        )
        self.assertEqual(self.delivery(meta, "d.html"), set())
        self.assertEqual(self.delivery(meta.replace("model-beta-2", "model-alpha-1"), "d.html"), {"GATE-C-SELF-REVIEW"})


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
        no_gap = "\n## 證據\n- 28 筆樣本訂單逐筆比對通過\n"
        self.assertEqual(self.delivery(delivery_md(evidence=no_gap)), {"GATE-C-NO-GAP-STATEMENT"})

    def test_completion_claim_backed_by_evidence_passes(self):
        self.assertEqual(self.delivery(delivery_md(body="全部完成。")), set())

    def test_evidence_table_without_heading_accepted(self):
        table = "\n| 證據 | 缺口 |\n| --- | --- |\n| 28 筆樣本訂單逐筆比對 | 無 |\n"
        self.assertEqual(self.delivery(delivery_md(evidence=table)), set())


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
        self.assertLessEqual({"GATE-C-NO-DIAGRAM", "GATE-C-NO-BLIND-REVIEW", "GATE-C-NO-EVIDENCE"}, found)

    def test_markdown_pm_report_needs_no_svg(self):
        self.assertEqual(self.report(delivery_md(body=SENIOR), "report.md"), set())

    def test_undeclared_engineering_spec_is_never_flagged(self):
        spec = self.dir / "eng-spec.md"
        spec.write_text("# Engineering spec\nUses a webhook and JSON payload; CLI only. All good.\n", encoding="utf-8")
        self.assertEqual(pm_gate.check_gate_c(spec, is_pm_report=False), [])

    def test_senior_note_is_required(self):
        for senior in (None, "", "待補", "無"):
            self.assertEqual(self.report(pm_html(senior=senior)), {"GATE-C-NO-SENIOR-NOTE"}, senior)
        self.assertEqual(self.report(delivery_md(), "report.md"), {"GATE-C-NO-SENIOR-NOTE"})
        self.assertEqual(self.report(pm_html(senior=None, body="<p>資深 PM 會多看的一點：折扣用完後的回訪率</p>")), set())
        heading = "<h2>資深產品經理會多看的一點</h2><p>舊客折扣用完後的回訪率。</p>"
        self.assertEqual(self.report(pm_html(senior=None, body=heading)), set())

    def test_senior_note_is_only_for_reports_and_closing_numbers_only_for_deliveries(self):
        self.assertEqual(self.delivery(delivery_md()), set())
        self.assertEqual(self.report(pm_html()), set())


class TestClosingRecord(Gate3Case):
    """A delivery records four whole numbers and the business chain."""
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

    def test_business_chain_is_required(self):
        for chain in ("", "- 商業回推鏈：\n", "- 商業回推鏈：待補\n", "- 商業回推鏈：無\n", "- 商業回推鏈：\n- 備註：這是別的欄位內容\n"):
            found = self.found("\n" + NUMBERS + chain)
            self.assertEqual(ids(found), {self.ID}, chain)
            self.assertIn("商業回推鏈", found[0])

    def test_table_and_heading_forms(self):
        table = "\n| 項目 | 數字 |\n| --- | --- |\n" + "".join(f"| {l} | 0 |\n" for l in self.LABELS)
        self.assertEqual(self.found(table + "\n## 商業回推鏈\n\n1. 營收來自回訪客戶\n2. 回訪客戶卡在結帳\n"), [])
        self.assertEqual(self.found(CHAIN + "".join(f"\n### {l}\n\n0\n" for l in self.LABELS)), [])

    def test_an_evidence_row_about_the_field_is_not_its_value(self):
        row = EVIDENCE_MD + "| 看不懂次數已補上欄位 | 測試紀錄第 13 筆 | 無 |\n"
        self.assertEqual(self.delivery(delivery_md(evidence=row)), set())


if __name__ == "__main__":
    unittest.main(verbosity=2)
