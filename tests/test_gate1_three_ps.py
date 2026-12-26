"""Gate 1: Three Ps input completeness, five-tier risk triage, Triangle Invalidation, external P3."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from helpers import EXTERNAL_ONLY, EXTERNAL_SECTION, PREMORTEM_SECTION, TOP_THREE_SECTION, ids, make_spec, run_gate, spec_text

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
                      "GATE-A-P2-NO-RISK-TIER", "GATE-A-P3-NO-INTERNAL-BASIS", "GATE-A-P3-NO-UNKNOWNS"}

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
            "| Risk tier | usability-routine |\n"
            "| Unknowns | whether guests may stack two coupons |\n\nBasis: [glossary](GLOSSARY.md)\n",
            encoding="utf-8",
        )
        self.assertEqual(pm_gate.check_gate_a(spec, self.repo), [])


class TestP2RiskTriage(Gate1Case):
    def needs_approval(self, tier):
        self.assertEqual(self.gate(tier=tier, external=EXTERNAL_SECTION), {"GATE-A-P2-NO-DECISION-APPROVAL"})
        self.assertEqual(self.gate(tier=tier, approval="產品負責人", external=EXTERNAL_SECTION), {"GATE-A-P2-NO-DECISION-APPROVAL"})
        self.assertEqual(self.gate(tier=tier, approval=APPROVAL, external=EXTERNAL_SECTION), set())

    def test_feasibility_passes_without_approval(self):
        self.assertEqual(self.gate(tier="feasibility"), set())

    def test_usability_routine_passes_without_approval(self):
        self.assertEqual(self.gate(tier="usability-routine"), set())

    def test_usability_new_flow_needs_approval(self):
        self.needs_approval("usability-new-flow")

    def test_value_needs_approval(self):
        self.needs_approval("value")

    def test_viability_irreversible_needs_approval(self):
        self.needs_approval("viability-irreversible")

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
        self.assertEqual(self.gate(basis="[不存在](docs/missing.md)"), {"GATE-A-P3-NO-INTERNAL-BASIS"})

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

    def test_low_risk_tiers_need_none_of_the_escalation_sections(self):
        for tier in pm_gate.LOW_RISK_TIERS:
            self.assertEqual(self.gate(tier=tier), set(), tier)


class TestUnknowns(Gate1Case):
    """Every spec lists its unknown risks, or says there are none and why."""
    ID = "GATE-A-P3-NO-UNKNOWNS"

    def test_missing_or_unexplained_list_is_blocked(self):
        for unknowns in ("", "待補", "無", "無。", "沒有未知風險", "目前沒有", "無，原因：", "None"):
            self.assertEqual(self.gate(unknowns=unknowns), {self.ID}, unknowns)

    def test_an_item_or_none_with_a_reason_passes(self):
        for unknowns in ("折價券能不能疊加", "無，因為只改錯字", "無（沿用既有畫面與規則）", "none, because it only fixes a typo"):
            self.assertEqual(self.gate(unknowns=unknowns), set(), unknowns)

    def test_label_forms(self):
        for form in ("未知風險：折價券能不能疊加", "- **未知風險**：\n  - 折價券能不能疊加", "| 未知風險 | 折價券能不能疊加 |", "### Unknowns\n\n1. coupon stacking", "## 未知的未知\n- 折價券能不能疊加"):
            self.assertEqual(self.gate(unknowns="", external="\n" + form + "\n"), set(), form)
        for form in ("| 未知風險 |  |\n| 備註 | 折價券規則 |", "- 未知風險：\n- 備註：折價券規則", "## 前三大未知風險\n- 折價券"):
            self.assertEqual(self.gate(unknowns="", external="\n" + form + "\n"), {self.ID}, form)

    def test_an_empty_label_never_borrows_the_next_field(self):
        spec = make_spec(self.repo)
        good = spec.read_text(encoding="utf-8")
        spec.write_text(good.replace("- 反指標：客訴率 < 1%", "- 反指標："), encoding="utf-8")
        self.assertEqual(ids(pm_gate.check_gate_a(spec, self.repo)), {"GATE-A-P1-NO-GUARDRAIL"})
        spec.write_text(good.replace("- 反指標：客訴率 < 1%\n", "\n| 反指標 |  |\n| 備註 | 其他 |\n\n"), encoding="utf-8")
        self.assertEqual(ids(pm_gate.check_gate_a(spec, self.repo)), {"GATE-A-P1-NO-GUARDRAIL"})


class TestUnverifiedBasis(Gate1Case):
    ID = "GATE-A-P3-UNVERIFIED"

    def found(self, old="", new="", external=""):
        spec = make_spec(self.repo, external=external)
        spec.write_text("\n\n" + spec.read_text(encoding="utf-8").replace(old, new, 1), encoding="utf-8")
        return pm_gate.check_gate_a(spec, self.repo), spec.read_text(encoding="utf-8").splitlines()

    def test_unverified_basis_is_blocked_with_its_line_and_passes_once_verified(self):
        basis = "- 內部依據：[術語表](GLOSSARY.md)"
        for words in ("未查證", "尚未查證", "待確認"):
            found, lines = self.found(basis, basis + f"\n- 同業的完成率 90%（{words}）")
            self.assertEqual(ids(found), {self.ID}, words)
            number = next(i for i, l in enumerate(lines, 1) if words in l)
            self.assertIn(f"第 {number} 行", found[0])
            self.assertIn("同業的完成率", found[0])
        self.assertEqual(self.found(basis, basis + "\n- 同業的完成率 90%（來源：https://example.com/a）")[0], [])

    def test_every_unverified_line_is_named(self):
        found, _ = self.found("## P3 背景知識", "## P3 背景知識\n- 甲：未查證\n- 乙：待確認")
        self.assertEqual(len(found), 2)

    def test_basis_outside_a_p3_heading_is_checked_too(self):
        for external in ("\n## 外部對標\n- 同業甲：待確認\n", "\n## 依據\n\n- 訪談紀錄（尚未查證）\n", "\n## 附註\n\n| P3 | 訪談紀錄待確認 |\n"):
            self.assertEqual(ids(self.found(external=external)[0]), {self.ID}, external)

    def test_other_sections_and_the_unknowns_list_may_use_the_words(self):
        for old, new in (("- 目標重述：", "- 備註：訂單狀態待確認時不出貨\n- 目標重述："), ("## 未知風險", "## 未知風險\n- 折價券規則待確認"),
                         ("## P3 背景知識", "## P3 背景知識\n- 未知風險：\n  - 折價券規則未查證")):
            self.assertEqual(self.found(old, new)[0], [], new)


class TestEscalationSections(Gate1Case):
    """Escalation tiers also need a pre-mortem, the top three unknowns, and an outside comparison."""
    PRE, EXT = "GATE-A-P3-PREMORTEM-INCOMPLETE", "GATE-A-P3-EXTERNAL-INCOMPLETE"

    def found(self, sections, tier="value"):
        return pm_gate.check_gate_a(make_spec(self.repo, tier=tier, approval=APPROVAL, external=sections), self.repo)

    def only(self, sections, check_id, *needles):
        found = self.found(sections)
        self.assertEqual(ids(found), {check_id}, sections)
        for needle in needles:
            self.assertIn(needle, "\n".join(found))

    def test_all_three_tiers_need_every_section(self):
        for tier in pm_gate.ESCALATION_TIERS:
            self.assertEqual(ids(self.found("", tier)), {self.PRE, self.EXT}, tier)
            self.assertEqual(self.found(EXTERNAL_SECTION, tier), [], tier)

    def test_the_ordinary_fields_are_still_required(self):
        # The pre-mortem's business guardrail is not the P1 guardrail metric.
        for field, check_id in (("guardrail", "GATE-A-P1-NO-GUARDRAIL"), ("boundary", "GATE-A-P1-NO-BOUNDARY"), ("success", "GATE-A-NO-METRIC"),
                                ("unknowns", "GATE-A-P3-NO-UNKNOWNS"), ("basis", "GATE-A-P3-NO-INTERNAL-BASIS")):
            self.assertEqual(self.gate(tier="value", approval=APPROVAL, external=EXTERNAL_SECTION, **{field: ""}), {check_id}, field)

    def test_missing_premortem_is_blocked(self):
        self.only(EXTERNAL_ONLY + TOP_THREE_SECTION, self.PRE, "事前驗屍")

    def test_each_of_the_four_roles_is_required(self):
        for role in ("一線反對者", "極端例外", "現況衝突", "商業護欄"):
            for bad in (EXTERNAL_SECTION.replace(f"- {role}：", "- 備註："), re.sub(f"- {role}：.*", f"- {role}：", EXTERNAL_SECTION),
                        re.sub(f"- {role}：.*", f"- {role}：待補", EXTERNAL_SECTION)):
                self.only(bad, self.PRE, role)

    def test_roles_accept_synonyms_tables_and_headings(self):
        for section in ("\n## 事前驗屍\n| 角色 | 失敗原因 |\n| --- | --- |\n| 第一線的反對者 | 客服嫌多 |\n| 極端情境 | 兩台裝置 |\n| 與現況的衝突 | 欄位重複 |\n| 商業風險 | 折扣超過毛利 |\n",
                        "\n## Pre-mortem\n### Front-line objector\nMore tickets\n### Edge case\nTwo devices\n### Conflict with today\nSame field\n### Business guardrail\nMargin loss\n",
                        "\n- 事前驗屍：一線反對者：客服嫌多；極端例外：兩台裝置；現況衝突：欄位重複；商業護欄：折扣超過毛利\n"):
            self.assertEqual(self.found(EXTERNAL_ONLY + TOP_THREE_SECTION + section), [], section)

    def test_role_names_in_the_heading_or_an_empty_table_row_do_not_count(self):
        self.only(EXTERNAL_ONLY + TOP_THREE_SECTION + "\n## 事前驗屍（一線反對者、極端例外、現況衝突、商業護欄）\n\n大家都覺得沒有問題。\n", self.PRE, "商業護欄")
        self.only(EXTERNAL_ONLY + TOP_THREE_SECTION + "\n## 事前驗屍\n| 角色 | 失敗原因 |\n| --- | --- |\n| 一線反對者 |  |\n| 極端例外 | 甲 |\n| 現況衝突 | 乙 |\n| 商業護欄 | 丙 |\n", self.PRE, "一線反對者")

    def test_missing_top_three_is_blocked(self):
        self.only(EXTERNAL_ONLY + PREMORTEM_SECTION, self.PRE, "前三大未知")

    def test_two_unknowns_are_not_enough(self):
        self.only(re.sub(r"\| 缺貨 .*\n", "", EXTERNAL_SECTION), self.PRE, "只有 2 項")

    def test_each_unknown_needs_a_case_a_consequence_options_and_a_recommendation(self):
        for part, name in ((" 林小姐付款後才知道缺貨 ", "案例"), (" 客訴率上升 ", "不處理會怎樣"), (" A 先扣庫存，B 事後通知；建議 A ", "選項")):
            self.only(EXTERNAL_SECTION.replace(part, "  "), self.PRE, name, "只有 2 項")

    def test_top_three_as_a_list(self):
        item = "{n}. 折扣{n}\n   - 案例：王小姐用兩張券\n   - 不處理：少收 200 元\n   - 選項：A 禁止、B 上限\n   - 建議：A\n"
        inline = "- 未知{n}：案例：王小姐用兩張券；不處理會少收 200 元；選項：A 禁止、B 上限，建議 A\n"
        for style in (item, inline):
            rows = [style.format(n=n) for n in (1, 2, 3)]
            head = EXTERNAL_ONLY + PREMORTEM_SECTION + "\n## 前三大未知\n"
            self.assertEqual(self.found(head + "".join(rows)), [], style)
            self.only(head + "".join(rows[:2]), self.PRE, "前三大未知")
            self.only(head + "".join(rows[:2]) + re.sub(r"(?m)   - 建議：A\n|，建議 A", "", rows[2]), self.PRE, "建議")

    def test_missing_external_comparison_is_blocked(self):
        self.only(PREMORTEM_SECTION + TOP_THREE_SECTION, self.EXT, "外部對標", "換賽道")

    def test_two_sourced_practices_are_required(self):
        rest = PREMORTEM_SECTION + TOP_THREE_SECTION
        self.only(re.sub("- 同業乙.*\n", "", EXTERNAL_ONLY) + rest, self.EXT, "只有 1 個")
        for bad in ("（來源：待補）", "（來源：）", ""):
            self.only(EXTERNAL_ONLY.replace("（來源：2026 產業調查報告第 12 頁）", bad) + rest, self.EXT, "只有 1 個")

    def test_the_pivot_alternative_is_required_and_is_not_an_outside_practice(self):
        rest = PREMORTEM_SECTION + TOP_THREE_SECTION
        for bad in ("", "- 換賽道替代方案：", "- 換賽道替代方案：無", "- 替代方案：維持現狀不處理"):
            self.only(re.sub("- 換賽道.*", bad, EXTERNAL_ONLY) + rest, self.EXT, "換賽道")
        self.only(re.sub("- 同業乙.*\n", "", EXTERNAL_ONLY).replace("訂閱制", "訂閱制（來源：https://example.com/c）") + rest, self.EXT, "只有 1 個")

    def test_external_table_and_separate_pivot_heading(self):
        table = "\n## 外部基準\n| 外部做法 | 怎麼做 | 來源 |\n| --- | --- | --- |\n| 同業甲 | 免填地址 | 官網說明頁 |\n| 同業乙 | 一個按鈕 | {} |\n\n## 換賽道替代方案\n改成每月自動出貨的訂閱制。\n"
        rest = PREMORTEM_SECTION + TOP_THREE_SECTION
        self.assertEqual(self.found(table.format("2026 產業報告") + rest), [])
        self.only(table.format("") + rest, self.EXT, "只有 1 個")


class TestP3BasisUpdatedAfterVerification(Gate1Case):
    """A basis document updated after the spec's verification date invalidates the triangle."""
    ID = "GATE-A-P3-NO-INTERNAL-BASIS"

    def found(self, spec_line="- 驗證日期：2026-12-20", basis_line="更新日期：2026-12-21", basis="[結帳規則](docs/checkout.md)", spec_name="spec.md"):
        (self.repo / "docs").mkdir(exist_ok=True)
        (self.repo / "docs/checkout.md").write_text(f"# 結帳規則\n\n{basis_line}\n", encoding="utf-8")
        spec = self.repo / spec_name
        spec.parent.mkdir(exist_ok=True)
        spec.write_text(spec_text(basis=basis) + spec_line + "\n", encoding="utf-8")
        return pm_gate.check_gate_a(spec, self.repo)

    def test_newer_basis_is_reported_with_both_dates(self):
        want = [f"{self.ID}: 三角連動失效：spec.md 驗證日期 2026-12-20 早於內部依據 docs/checkout.md 更新日期 2026-12-21，底層變更後需重新核對 P1/P2/P3"]
        for line in ("驗證日期：2026-12-20", "- 最後驗證：2026-12-20", "- **驗證日期**：2026-12-20", "最後驗證: 2026-12-20"):
            self.assertEqual(self.found(spec_line=line), want, line)
        self.assertEqual(self.found(basis_line="- **更新日期**：2026-12-21"), want)

    def test_same_day_or_older_basis_passes(self):
        for day in ("2026-12-20", "2026-12-19", "2025-12-31"):
            self.assertEqual(self.found(basis_line=f"更新日期：{day}"), [], day)

    def test_missing_or_invalid_dates_change_nothing(self):
        self.assertEqual(self.found(spec_line=""), [])
        self.assertEqual(self.found(basis_line="沒有日期"), [])
        self.assertEqual(self.found(spec_line="驗證日期：YYYY-MM-DD"), [])
        self.assertEqual(self.found(basis_line="更新日期：2026-13-45"), [])

    def test_only_the_updated_on_label_at_line_start_counts(self):
        for line in ("更新日期：2026-12-21", "最後更新日期：2026-12-21", "| 更新日期 | 2026-12-21 |", "> - 最後更新日期: 2026-12-21"):
            self.assertEqual(ids(self.found(basis_line=line)), {self.ID}, line)
        for line in ("下次預計更新日期：2026-12-21", "- 預計更新日期：2026-12-21", "規則見更新日期：2026-12-21"):
            self.assertEqual(self.found(basis_line=line), [], line)

    def test_latest_of_several_dates_counts(self):
        self.assertEqual(self.found(spec_line="驗證日期：2026-12-01\n最後驗證：2026-12-22"), [])
        self.assertEqual(ids(self.found(basis_line="更新日期：2026-01-01\n更新日期：2026-12-21")), {self.ID})

    def test_links_in_nested_list_heading_and_table_are_read(self):
        for basis in ("[無日期](GLOSSARY.md)、[結帳規則](docs/checkout.md#rules)", "\n  - [結帳規則](docs/checkout.md)", "[無日期](GLOSSARY.md)\n  - [結帳規則](docs/checkout.md)",
                      "見下方\n\n### 內部依據\n\n- [結帳規則](docs/checkout.md)", "見表\n\n| 內部依據 | [結帳規則](docs/checkout.md) |"):
            (self.repo / "GLOSSARY.md").write_text("# 術語表\n", encoding="utf-8")
            self.assertEqual(ids(self.found(basis=basis)), {self.ID}, basis)

    def test_link_relative_to_a_nested_spec(self):
        found = self.found(basis="[結帳規則](../docs/checkout.md)", spec_name="specs/spec.md")
        self.assertEqual(ids(found), {self.ID})
        self.assertIn("內部依據 docs/checkout.md ", found[0])

    def test_only_internal_basis_lines_are_compared(self):
        (self.repo / "GLOSSARY.md").write_text("# 術語表\n", encoding="utf-8")
        self.assertEqual(self.found(basis="[術語表](GLOSSARY.md)\n- 相關文件：[結帳規則](docs/checkout.md)"), [])

    def test_urls_and_paths_outside_the_repo_are_never_read(self):
        outer = self.repo
        (outer / "outside.md").write_text("更新日期：2026-12-31\n", encoding="utf-8")
        self.repo = outer / "repo"
        self.repo.mkdir()
        (self.repo / "link.md").symlink_to(outer / "outside.md")
        ok = "[結帳規則](docs/checkout.md)"
        for extra in ("[外](../outside.md)", f"[外]({outer / 'outside.md'})", "[外](link.md)", "[外](https://example.com/a.md)", "[外](http://example.com/a.md)", "[外](#basis)"):
            self.assertEqual(self.found(basis_line="更新日期：2026-12-01", basis=f"{ok}、{extra}"), [], extra)

    def test_event_log_records_the_catch_under_the_existing_check(self):
        self.found()
        log = self.repo / "log.jsonl"
        code, _ = run_gate("--repo", self.repo, "--gate", "1", "--spec", self.repo / "spec.md", "--log-jsonl", log)
        rows = {r["check_id"]: r["result"] for r in map(json.loads, log.read_text(encoding="utf-8").splitlines()) if "check_id" in r}
        self.assertEqual((code, rows[self.ID], len(pm_gate.CHECKS)), (1, "catch", 28))


class TestSpecFixture(unittest.TestCase):
    def test_fixture_is_not_trivially_passing(self):
        self.assertIn("風險分級：value", spec_text(tier="value"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
