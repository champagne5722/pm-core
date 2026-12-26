"""Gate 1: Three Ps input completeness, five-tier risk triage, Triangle Invalidation, external P3."""
import tempfile
import unittest
from pathlib import Path

from helpers import EXTERNAL_SECTION, ids, make_spec, spec_text

import pm_gate

APPROVAL = "產品負責人，2026-12-20"


class Gate1Case(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.repo = Path(self._td.name)

    def gate(self, **kw):
        return ids(pm_gate.check_gate_a(make_spec(self.repo, **kw), self.repo))


class TestP1SuccessDefinition(Gate1Case):
    def test_complete_low_risk_spec_passes(self):
        self.assertEqual(self.gate(), set())

    # What any spec without a single recognised field must report.
    EMPTY_SPEC_IDS = {"GATE-A-NO-METRIC", "GATE-A-P1-NO-GUARDRAIL", "GATE-A-P1-NO-BOUNDARY", "GATE-A-P2-NO-RESTATED-GOAL",
                      "GATE-A-P2-NO-RISK-TIER", "GATE-A-P3-NO-INTERNAL-BASIS"}

    def test_empty_or_tiny_spec_fails_the_three_ps_checks(self):
        stub = self.repo / "stub.md"
        for text in ("", "ok\n"):
            stub.write_text(text, encoding="utf-8")
            self.assertEqual(ids(pm_gate.check_gate_a(stub, self.repo)), self.EMPTY_SPEC_IDS, repr(text))

    def test_missing_spec_reported(self):
        self.assertEqual(ids(pm_gate.check_gate_a(self.repo / "nope.md", self.repo)), {"GATE-A-MISSING-SPEC"})

    def test_metric_free_fluff_rejected(self):
        fluff = self.repo / "fluff.md"
        fluff.write_text("# 計畫\n\n目標是全面升級並優化體驗，讓大家更好用，細節之後再討論。\n", encoding="utf-8")
        self.assertEqual(ids(pm_gate.check_gate_a(fluff, self.repo)), self.EMPTY_SPEC_IDS)

    def test_success_field_without_number_rejected(self):
        self.assertIn("GATE-A-NO-METRIC", self.gate(success="讓結帳更順暢"))

    def test_fake_metrics_rejected(self):
        # "第 1 個步驟" and "PASS" are not measurable metrics.
        self.assertIn("GATE-A-NO-METRIC", self.gate(success="第 1 個步驟 PASS 就好"))

    def test_number_only_in_guardrail_does_not_count_as_success_metric(self):
        self.assertIn("GATE-A-NO-METRIC", self.gate(success=""))

    def test_missing_guardrail_rejected(self):
        self.assertEqual(self.gate(guardrail=""), {"GATE-A-P1-NO-GUARDRAIL"})

    def test_placeholder_guardrail_rejected(self):
        self.assertEqual(self.gate(guardrail="待定"), {"GATE-A-P1-NO-GUARDRAIL"})

    def test_missing_boundary_rejected(self):
        self.assertEqual(self.gate(boundary=""), {"GATE-A-P1-NO-BOUNDARY"})

    def test_english_labels_and_table_layout_accepted(self):
        (self.repo / "GLOSSARY.md").write_text("# Glossary\n", encoding="utf-8")
        spec = self.repo / "en.md"
        spec.write_text(
            "# Spec\n\n| Field | Value |\n| --- | --- |\n"
            "| Success metric | checkout completion >= 92% |\n"
            "| Guardrail | complaint rate < 1% |\n"
            "| Out-of-scope | refunds are not touched |\n"
            "| Restated goal | returning buyers finish checkout in three steps |\n"
            "| Risk tier | usability-routine |\n\nBasis: [glossary](GLOSSARY.md)\n",
            encoding="utf-8",
        )
        self.assertEqual(pm_gate.check_gate_a(spec, self.repo), [])


class TestP2RiskTriage(Gate1Case):
    def test_low_risk_tiers_pass_without_human_approval(self):
        for tier in pm_gate.LOW_RISK_TIERS:
            self.assertEqual(self.gate(tier=tier), set(), tier)

    def test_escalation_tiers_fail_without_decision_maker_approval(self):
        for tier in pm_gate.ESCALATION_TIERS:
            self.assertEqual(self.gate(tier=tier, external=EXTERNAL_SECTION), {"GATE-A-P2-NO-DECISION-APPROVAL"}, tier)

    def test_escalation_tiers_pass_with_approval_and_external_benchmark(self):
        for tier in pm_gate.ESCALATION_TIERS:
            self.assertEqual(self.gate(tier=tier, approval=APPROVAL, external=EXTERNAL_SECTION), set(), tier)

    def test_pending_or_undated_approval_does_not_count(self):
        for fake in ("待定", "尚未核准，預計 2026-12-30", "產品負責人口頭說可以"):
            self.assertIn("GATE-A-P2-NO-DECISION-APPROVAL", self.gate(tier="value", approval=fake, external=EXTERNAL_SECTION), fake)

    def test_missing_unknown_or_multiple_tiers_rejected(self):
        for tier in ("", "medium", "feasibility / value"):
            self.assertIn("GATE-A-P2-NO-RISK-TIER", self.gate(tier=tier), tier)

    def test_missing_restated_goal_rejected(self):
        spec = make_spec(self.repo)
        spec.write_text(spec.read_text(encoding="utf-8").replace("目標重述", "備註"), encoding="utf-8")
        self.assertEqual(ids(pm_gate.check_gate_a(spec, self.repo)), {"GATE-A-P2-NO-RESTATED-GOAL"})

    def test_low_risk_overriding_core_scope_needs_approval(self):
        spec = make_spec(self.repo)
        base = spec.read_text(encoding="utf-8")
        spec.write_text(base + "- 變更核心範圍：是\n", encoding="utf-8")
        self.assertEqual(ids(pm_gate.check_gate_a(spec, self.repo)), {"GATE-A-P2-NO-DECISION-APPROVAL"})
        spec.write_text(base + "- 變更核心範圍：否\n", encoding="utf-8")
        self.assertEqual(pm_gate.check_gate_a(spec, self.repo), [])
        spec.write_text(base + f"- 變更核心範圍：是\n- 決策者核准：{APPROVAL}\n", encoding="utf-8")
        self.assertEqual(pm_gate.check_gate_a(spec, self.repo), [])

    def test_analyze_spec_reports_tier_and_escalation(self):
        res = pm_gate.analyze_spec(make_spec(self.repo, tier="value", approval=APPROVAL, external=EXTERNAL_SECTION), self.repo)
        self.assertEqual((res["risk_tier"], res["escalated"], res["findings"]), ("value", True, []))
        res = pm_gate.analyze_spec(make_spec(self.repo), self.repo)
        self.assertEqual((res["risk_tier"], res["escalated"]), ("feasibility", False))


class TestP3InternalAndExternal(Gate1Case):
    def test_nonexistent_basis_link_rejected(self):
        self.assertEqual(self.gate(basis="[不存在](docs/missing.md)"), {"GATE-A-MISSING-BASIS"})

    def test_spec_without_any_internal_basis_rejected(self):
        self.assertEqual(self.gate(basis=""), {"GATE-A-P3-NO-INTERNAL-BASIS"})

    def test_external_url_alone_is_not_internal_basis(self):
        self.assertEqual(self.gate(basis="[文章](https://example.com/post)"), {"GATE-A-P3-NO-INTERNAL-BASIS"})

    def test_triangle_invalidation_on_ssot_edit_and_refresh(self):
        spec = make_spec(self.repo)
        lock = self.repo / "tri.lock.json"
        self.assertEqual(pm_gate.check_gate_a(spec, self.repo, lock), [])
        self.assertTrue(lock.is_file())
        self.assertEqual(pm_gate.check_gate_a(spec, self.repo, lock), [], "unchanged SSOT must stay valid")
        (self.repo / "GLOSSARY.md").write_text("# 術語表\n- 結帳 = 含分期付款\n", encoding="utf-8")
        self.assertEqual(ids(pm_gate.check_gate_a(spec, self.repo, lock)), {"GATE-A-TRIANGLE-INVALIDATED"})
        self.assertEqual(pm_gate.check_gate_a(spec, self.repo, lock, refresh_lock=True), [])
        self.assertEqual(pm_gate.check_gate_a(spec, self.repo, lock), [])

    def test_editing_spec_wording_alone_does_not_invalidate_triangle(self):
        spec = make_spec(self.repo)
        lock = self.repo / "tri.lock.json"
        pm_gate.check_gate_a(spec, self.repo, lock)
        spec.write_text(spec.read_text(encoding="utf-8") + "\n補充說明一行。\n", encoding="utf-8")
        self.assertEqual(pm_gate.check_gate_a(spec, self.repo, lock), [])

    def test_corrupt_lock_fails_closed(self):
        spec = make_spec(self.repo)
        lock = self.repo / "tri.lock.json"
        lock.write_text("not json", encoding="utf-8")
        self.assertEqual(ids(pm_gate.check_gate_a(spec, self.repo, lock)), {"GATE-A-TRIANGLE-INVALIDATED"})

    def test_escalation_tiers_require_external_benchmark(self):
        for tier in pm_gate.ESCALATION_TIERS:
            self.assertEqual(self.gate(tier=tier, approval=APPROVAL), {"GATE-A-P3-NO-EXTERNAL"}, tier)

    def test_low_risk_tiers_do_not_require_external_benchmark(self):
        for tier in pm_gate.LOW_RISK_TIERS:
            self.assertNotIn("GATE-A-P3-NO-EXTERNAL", self.gate(tier=tier))

    def test_imagined_external_section_without_source_or_alternatives_rejected(self):
        imagined = "\n## 外部基準\n我們覺得業界應該都是這樣做的，所以這個方向一定沒有問題，大家都會喜歡。\n"
        found = pm_gate.check_gate_a(make_spec(self.repo, tier="value", approval=APPROVAL, external=imagined), self.repo)
        self.assertEqual(ids(found), {"GATE-A-P3-EXTERNAL-INCOMPLETE"})
        self.assertIn("資料來源", found[0])
        self.assertIn("替代方案", found[0])

    def test_placeholder_external_section_rejected(self):
        self.assertEqual(self.gate(tier="value", approval=APPROVAL, external="\n## 外部基準\n待補\n"), {"GATE-A-P3-NO-EXTERNAL"})


class TestSpecFixture(unittest.TestCase):
    def test_fixture_is_not_trivially_passing(self):
        self.assertIn("風險分級：value", spec_text(tier="value"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
