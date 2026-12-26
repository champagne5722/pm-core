"""Gate 3: independent cross-model blind review, evidence reconciliation, PM-report wording."""
import tempfile
import unittest
from pathlib import Path

from helpers import ids

import pm_gate

EVIDENCE_MD = """
## 證據對照

| 完成聲明 | 證據 | 缺口 |
| --- | --- | --- |
| 結帳步驟由 5 步減為 3 步 | 測試紀錄第 12 筆，錄影存於 reports/checkout.mp4 | 無 |
| 舊客折扣正確套用 | 28 筆樣本訂單逐筆比對 | 尚未驗證跨幣別訂單 |
"""


def delivery_md(builder="model-alpha-1", reviewer="model-beta-2", evidence=EVIDENCE_MD, body="本次交付結帳流程調整。"):
    head = "# 交付報告\n\n"
    head += f"- 建置者：{builder}\n" if builder is not None else ""
    head += f"- 獨立盲審者：{reviewer}\n" if reviewer is not None else ""
    return head + "\n" + body + "\n" + evidence


def pm_html(builder="model-alpha-1", reviewer="model-beta-2", svg=True, body="<p>結帳步驟由 5 步減為 3 步。</p>", evidence=True):
    parts = ["<html><head><style>.cli{color:red}</style></head><body>", "<h1>結帳流程調整成果</h1>"]
    parts.append(f"<p>建置者：{builder}</p><p>獨立盲審者：{reviewer}</p>")
    parts.append(body)
    if svg:
        parts.append('<svg role="img" aria-label="流程圖"><title>流程圖</title><text>JSON</text></svg>')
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

    def test_missing_builder_rejected(self):
        self.assertEqual(self.delivery(delivery_md(builder=None)), {"GATE-C-NO-BLIND-REVIEW"})

    def test_english_labels_and_html_meta_accepted(self):
        text = "# Delivery\n\nBuilt by: model-alpha-1\nReviewed by: model-beta-2\n\n## Evidence\n- Checkout flow verified against 28 sample orders\n\nGaps: none\n"
        self.assertEqual(self.delivery(text), set())
        meta = (
            '<html><head><meta name="builder" content="model-alpha-1"><meta name="reviewer" content="model-beta-2"></head><body>'
            "<h2>證據</h2><ul><li>28 筆樣本訂單逐筆比對通過</li></ul><p>缺口：無</p></body></html>"
        )
        self.assertEqual(self.delivery(meta, "d.html"), set())
        self.assertEqual(self.delivery(meta.replace("model-beta-2", "model-alpha-1"), "d.html"), {"GATE-C-SELF-REVIEW"})


class TestEvidenceReconciliation(Gate3Case):
    def test_bare_all_good_claim_rejected(self):
        found = self.delivery(delivery_md(evidence="", body="全部完成，一切正常。"))
        self.assertEqual(found, {"GATE-C-NO-EVIDENCE", "GATE-C-UNBACKED-CLAIM", "GATE-C-NO-GAP-STATEMENT"})

    def test_english_all_good_rejected(self):
        self.assertIn("GATE-C-UNBACKED-CLAIM", self.delivery(delivery_md(evidence="", body="All good, LGTM.")))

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

    def test_jargon_in_pm_report_rejected(self):
        found = self.report(pm_html(body="<p>已幫你跑完 webhook 跟 smoke test，JSON 沒錯。</p>"))
        self.assertEqual(found, {"GATE-C-PM-JARGON"})

    def test_pm_html_without_svg_rejected(self):
        self.assertEqual(self.report(pm_html(svg=False)), {"GATE-C-NO-DIAGRAM"})

    def test_legacy_bad_pm_html_still_caught(self):
        found = self.report("<html><body><p>已幫你跑完 webhook 跟 smoke test，JSON 沒錯。</p></body></html>")
        self.assertLessEqual({"GATE-C-NO-DIAGRAM", "GATE-C-PM-JARGON", "GATE-C-NO-BLIND-REVIEW", "GATE-C-NO-EVIDENCE"}, found)

    def test_no_false_positive_from_style_script_svg_or_model_names(self):
        # "cli" in CSS, "JSON" inside the SVG, and a reviewer id ending in "-cli" are not prose jargon.
        self.assertEqual(self.report(pm_html(reviewer="reviewer-cli-2")), set())

    def test_markdown_pm_report_needs_no_svg_but_still_no_jargon(self):
        self.assertEqual(self.report(delivery_md(), "report.md"), set())
        self.assertEqual(self.report(delivery_md(body="我們接好了 OAuth。"), "report.md"), {"GATE-C-PM-JARGON"})

    def test_engineering_delivery_may_use_jargon(self):
        self.assertEqual(self.delivery(delivery_md(body="Uses a webhook and JSON payload; CLI only.")), set())

    def test_undeclared_engineering_spec_is_never_flagged(self):
        spec = self.dir / "eng-spec.md"
        spec.write_text("# Engineering spec\nUses a webhook and JSON payload; CLI only. All good.\n", encoding="utf-8")
        self.assertEqual(pm_gate.check_gate_c(spec, is_pm_report=False), [])

    def test_missing_report_reported(self):
        self.assertEqual(ids(pm_gate.check_gate_c(self.dir / "nope.html", is_pm_report=True)), {"GATE-C-MISSING-REPORT"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
