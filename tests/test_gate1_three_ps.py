"""Gate 1: Three Ps input completeness, five-tier risk triage, Triangle Invalidation, external P3."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from helpers import STUBS, EXTERNAL_ONLY, EXTERNAL_SECTION, IMPACT, NEW_FLOW_SECTION, PREMORTEM_SECTION, TOP_THREE_SECTION, ids, make_spec, run_gate, spec_text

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

    def test_a_placeholder_never_fills_a_field(self):
        for stub in STUBS:
            for field, want in (("success", "GATE-A-NO-METRIC"), ("guardrail", "GATE-A-P1-NO-GUARDRAIL"), ("boundary", "GATE-A-P1-NO-BOUNDARY"), ("stop", "GATE-A-P1-NO-BOUNDARY"), ("verify", "GATE-A-NO-METRIC")):
                self.assertEqual(self.gate(**{field: stub}), {want}, (field, stub))
        for stub in ("待補", "TBD，之後再寫", "TODO", "尚未", "尚未整理", "還沒想到", "之後再補", "之後補上", "稍後補", "晚點補"):
            self.assertEqual(self.gate(unknowns=stub), {"GATE-A-P3-NO-UNKNOWNS"}, stub)

    def test_words_that_only_look_like_a_placeholder_pass(self):
        for text in ("尚未付款的訂單比例 < 3%", "待補貨訂單 0 件", "尚未完成付款的訂單 < 3%", "之後再購率 >= 30%", "「待確認」狀態的訂單 < 5 件", "待補償金額 < 100 元", "尚未定價的商品 0 件", "客訴率 < 1%，之後再看退款率",
                     "之後補貨的訂單 < 3%", "之後補貨訂單 0 件", "稍後補繳的款項 < 2%", "之後補寄件數 < 5 件", "之後補上的欄位 0 個", "之後完成付款的訂單 < 3%"):
            for field in ("success", "guardrail", "boundary", "stop"):
                self.assertEqual(self.gate(**{field: text}), set(), (field, text))
        self.assertEqual(self.gate(boundary="之後再做的匯出功能"), set())
        for text in ("尚未決定折扣上限", "尚未確認會員能不能疊加折扣", "還沒想到缺貨時怎麼通知", "待確認：兩張折價券能不能疊加"):
            self.assertEqual(self.gate(unknowns=text), set(), "an open question is what this list is for: " + text)

    def test_success_field_without_number_rejected(self):
        self.assertIn("GATE-A-NO-METRIC", self.gate(success="讓結帳更順暢"))

    def test_fake_metrics_rejected(self):
        # "第 1 個步驟" and "PASS" are not measurable metrics.
        self.assertIn("GATE-A-NO-METRIC", self.gate(success="第 1 個步驟 PASS 就好"))

    def test_everyday_units_and_signs_are_metrics(self):
        for success in ("每週重複詢問從 12 次降到 3 次", "36 項中的 36 項通過", "滿意度達 4.5 分", "漏件 0 件", "結帳從 5 步減為 3 步", "完成率 ≥ 92", "錯誤 ≤ 3", "少於 2 人反映"):
            self.assertEqual(self.gate(success=success), set(), success)
        for success in ("每週客訴信從 30 封降到 10 封", "客服電話每月從 20 通降到 5 通", "首頁說明縮短到 80 字", "每週誤發通知降到 2 則以下", "同時服務 3 組客人", "每天組裝 40 台", "設定檔少於 50 行", "NPS 提高 5 點", "每月 12 場說明會", "每天出貨 30 箱",
                        "每月新增 8 戶", "首頁小於 500 KB", "客單價提高 200 塊", "運費降到 60 台幣"):
            self.assertEqual(self.gate(success=success), set(), success)
        for success in ("每天 3 點寄出報表", "下午 3 點前寄出", "每天下午 3 點。", "版本 3 通過測試", "第 2 封信寄出", "第 3 則公告", "改用 v2 台灣版", "2026 行動計畫", "完成 2 組合包", "支援 iOS 17 通知", "完成 A4 格式"):
            self.assertEqual(self.gate(success=success), {"GATE-A-NO-METRIC"}, success)
        for success in ("第 1 個步驟", "完成第 12 項", "做完 P1 項目", "2026 年完成"):
            self.assertEqual(self.gate(success=success), {"GATE-A-NO-METRIC"}, success)

    def test_common_chinese_units_are_metrics_and_dates_are_not(self):
        for success in ("月營收成長 50 萬", "回應延遲降到 200 毫秒", "年營收 1.2 億", "每月多 3 千筆", "錯誤率下降 2 個百分點", "錯誤率下降 2 百分點", "新增 20 名會員", "合作店家達 30 家", "每天 15 份報表",
                        "客訴少於 5 條", "5 位客服都能獨立完成", "處理時間縮短 3 日", "退款減少 3 成"):
            self.assertEqual(self.gate(success=success), set(), success)
        for success in ("12 月 20 日上線", "2026年12月20日完成", "每月 1 日寄出報表", "第 3 名就好", "20 日前完成", "請 3 成功案例分享"):
            self.assertEqual(self.gate(success=success), {"GATE-A-NO-METRIC"}, success)

    def test_a_metric_may_mention_the_name_of_another_field(self):
        for success in ("結帳流程的例外錯誤率 <= 1%", "例外處理的成功率達 95%", "把回推時間從 30 分鐘降到 5 分鐘", "完成率 >= 92%，不低於止損線的 85%", "完成率 >= 92%；反指標：客訴率 < 1%"):
            self.assertEqual(self.gate(success=success), set(), success)
        for success in ("結帳更順暢；反指標：客訴率 < 1%", "結帳更順暢（護欄指標：客訴率 < 1%）", "結帳更順暢，止損線 85%", "結帳更順暢；例外處置：填錯 3 次就鎖住"):
            self.assertEqual(self.gate(success=success), {"GATE-A-NO-METRIC"}, success)
        section = "\n- 成功指標（例外錯誤率）：{}\n- 例外與填錯處置：填錯 3 次就鎖住\n- 反指標：客訴率 < 1%\n- 若 P 則 Q 回推鏈：少 2 步就多 5% 完成\n"
        spec = make_spec(self.repo, success="", guardrail="")
        text = spec.read_text(encoding="utf-8")
        for value, want in (("<= 1%", set()), ("越低越好", {"GATE-A-NO-METRIC"})):
            spec.write_text(text.replace("## P1 成功的定義\n", "## P1 成功的定義" + section.format(value)), encoding="utf-8")
            self.assertEqual(ids(pm_gate.check_gate_a(spec, self.repo)), want, value)

    def test_hints_inside_html_comments_are_not_content(self):
        spec = make_spec(self.repo)
        text = spec.read_text(encoding="utf-8")
        spec.write_text(text.replace("- 反指標：客訴率 < 1%", "<!--\n- 反指標：客訴率 < 1%\n-->"), encoding="utf-8")
        self.assertEqual(ids(pm_gate.check_gate_a(spec, self.repo)), {"GATE-A-P1-NO-GUARDRAIL"})
        spec.write_text("<!--\n說明\n-->\n" + text.replace("## P3 背景知識", "## P3 背景知識\n- 甲：未查證"), encoding="utf-8")
        number = next(i for i, l in enumerate(spec.read_text(encoding="utf-8").splitlines(), 1) if "未查證" in l)
        self.assertIn(f"第 {number} 行", pm_gate.check_gate_a(spec, self.repo)[0])

    def test_number_only_in_guardrail_does_not_count_as_success_metric(self):
        self.assertIn("GATE-A-NO-METRIC", self.gate(success=""))

    def test_missing_guardrail_rejected(self):
        self.assertEqual(self.gate(guardrail=""), {"GATE-A-P1-NO-GUARDRAIL"})

    def test_placeholder_guardrail_rejected(self):
        self.assertEqual(self.gate(guardrail="待定"), {"GATE-A-P1-NO-GUARDRAIL"})

    def test_missing_boundary_rejected(self):
        self.assertEqual(self.gate(boundary=""), {"GATE-A-P1-NO-BOUNDARY"})

    def test_out_of_scope_and_stop_loss_are_both_required(self):
        for kw, name in (({"stop": ""}, "止損線"), ({"stop": "待補"}, "止損線"), ({"stop": "無"}, "止損線"), ({"boundary": ""}, "不做範圍"),
                         ({"stop": "", "boundary": "不處理退款流程；連續 2 週未達 85% 即停損"}, "止損線")):
            found = pm_gate.check_gate_a(make_spec(self.repo, **kw), self.repo)
            self.assertEqual(ids(found), {"GATE-A-P1-NO-BOUNDARY"}, kw)
            self.assertIn(f"沒有寫{name}", found[0])
        self.assertEqual(len(pm_gate.check_gate_a(make_spec(self.repo, stop="", boundary=""), self.repo)), 1)

    def test_one_line_cannot_be_both_the_scope_and_the_stop_loss(self):
        for form in ("- 不做範圍或止損線：不處理退款流程", "## 不做範圍與止損線\n- 不處理退款流程"):
            self.assertEqual(self.gate(boundary="", stop="", external=f"\n{form}\n"), {"GATE-A-P1-NO-BOUNDARY"}, form)
        self.assertEqual(self.gate(boundary="", stop="", external="\n## 不做範圍與停損\n- 範圍外清單：退款流程\n- 停損條件：連續 2 週未達 85%\n"), set())

    def test_how_and_when_it_is_verified_later_is_required(self):
        for verify in ("", "待補", "無", "看結帳完成率與客訴率", "上線後 28 天", "看目前的數字對不對就好", "之後再決定怎麼驗證", "還沒決定什麼時候驗證"):
            found = pm_gate.check_gate_a(make_spec(self.repo, verify=verify), self.repo)
            self.assertEqual(ids(found), {"GATE-A-NO-METRIC"}, verify)
            self.assertIn("驗收時點", found[0])
        for verify in ("雛形做好後，請 3 位客服實際點一遍", "2027-01-31 比對退款筆數", "每週一看客訴率，連續四週"):
            self.assertEqual(self.gate(verify=verify), set(), verify)
        self.assertEqual(self.gate(verify="", external="\n### 之後怎麼驗證\n\n上線滿 28 天後看結帳完成率\n"), set())

    def test_the_time_of_verification_is_a_clear_phrase(self):
        for verify in ("上線滿兩週統計結帳轉換率", "上線後 14 天看是否需要再討論調整", "上線滿 14 天看完成率，再討論要不要擴大", "上線滿三個月比對退款筆數", "下個月底前比對退款筆數", "每兩週看一次客訴率", "隔天比對前一日的退款筆數",
                       "2027年1月31日比對退款筆數", "上線之後請客服實際點一遍", "第一批客戶回購後看客訴率", "客戶第一次付款時看有沒有卡住", "本季結束比對退款筆數", "After launch, read the completion rate", "read the completion rate in 2 weeks"):
            self.assertEqual(self.gate(verify=verify), set(), verify)
        for verify in ("請前後端工程師測試沒問題就好", "請後端工程師測試沒問題就好", "請前端工程師測試沒問題就好", "由後續團隊確認沒問題就好", "看即時數字對不對就好", "請工程師同時測試兩個畫面", "看完成率與統一日期格式對不對",
                       "請每個人都看一遍沒問題就好", "之後再討論怎麼驗證", "上線後再決定怎麼驗證結果", "上線滿兩週後看什麼再討論", "產品上線滿 28 天後，再決定", "tested by our engineers"):
            self.assertEqual(self.gate(verify=verify), {"GATE-A-NO-METRIC"}, verify)

    def test_only_an_open_way_of_verifying_is_undecided(self):
        for verify in ("上線滿 28 天後用結帳完成率驗證後再決定是否全面開放", "上線滿兩週後看哪一步流失最多再討論調整", "上線滿 28 天後看結帳完成率再決定", "上線滿 28 天比對退款筆數，再討論怎麼調整",
                       "上線滿兩週看用什麼付款的人最多，再決定預設值", "上線滿 28 天，結帳完成率達 92% 再決定擴大", "上線滿兩週後請 5 位店長試用再決定"):
            self.assertEqual(self.gate(verify=verify), set(), verify)
        for verify in ("上線滿兩週後再決定用什麼指標驗證", "上線滿兩週後再決定驗證方式", "上線滿兩週後再討論看哪個數字", "上線滿兩週後想好怎麼驗證再決定", "上線滿 28 天後再決定要不要擴大", "上線滿 28 天後請主管再決定",
                       "上線滿 28 天後看情況再決定", "上線滿 28 天後再看情況處理", "上線滿 28 天後大家再看看"):
            self.assertEqual(self.gate(verify=verify), {"GATE-A-NO-METRIC"}, verify)

    def test_short_dates_quarters_and_volumes_are_times(self):
        for verify in ("1/15 比對結帳完成率與退款筆數", "12/31 前比對退款筆數", "2027 Q1 看會員留存率", "2027Q1 看會員留存率", "Q3 結束看會員留存率", "上線滿 100 筆訂單就比對完成率", "累積 50 件客訴時看分類比例", "累積訂單 100 筆就比對完成率",
                       "滿 30 位會員使用就看留存率", "會員需要退款時看能不能自己完成"):
            self.assertEqual(self.gate(verify=verify), set(), verify)
        for verify in ("這個以後再看情況處理", "這個以後看結帳完成率", "請測試人員有空時看一下就好", "必要時請客服看結帳完成率", "有需要時比對結帳完成率", "看 1/2 的客戶能不能完成結帳", "3/4 會員完成結帳就好", "比對問卷 Q1 的答案與客訴率", "看 100 筆訂單的結帳完成率", "看客戶滿意度與結帳完成率"):
            self.assertEqual(self.gate(verify=verify), {"GATE-A-NO-METRIC"}, verify)

    def test_other_p1_numbers_never_stand_in_for_the_success_metric(self):
        for line in ("- 例外與填錯處置：填錯 3 次就鎖住", "- 若 P 則 Q 回推鏈：少 2 步就多 5% 完成"):
            spec = make_spec(self.repo, success="")
            spec.write_text(spec.read_text(encoding="utf-8").replace("- 反指標", line + "\n- 反指標", 1), encoding="utf-8")
            self.assertEqual(ids(pm_gate.check_gate_a(spec, self.repo)), {"GATE-A-NO-METRIC"}, line)

    def p1(self, section, **kw):
        """The gate on a spec whose P1 section is this text; the other required P1 fields are in sections of their own."""
        fields = {"guardrail": "客訴率 < 1%", "boundary": "不處理退款流程", "stop": "連續 2 週未達 85% 就停手", "verify": "上線滿 28 天後，看結帳完成率與客訴率", **kw}
        names = {"guardrail": "反指標", "boundary": "不做範圍", "stop": "止損線", "verify": "驗收時點"}
        spec = make_spec(self.repo, success="", guardrail="", boundary="", stop="", verify="")
        rest = "".join(f"## {names[key]}\n{value}\n\n" for key, value in fields.items() if value)
        text = re.sub(r"## P1 成功的定義\n+", lambda _: f"{section}\n\n{rest}", spec.read_text(encoding="utf-8"))
        spec.write_text(text, encoding="utf-8")
        return ids(pm_gate.check_gate_a(spec, self.repo))

    MIDDLE = "結果落在中間時：答對比例 40% 以上但未達 80%，再訪談 3 位店員"

    def test_a_custom_field_never_stands_in_for_the_success_metric(self):
        for line in (f"- {self.MIDDLE}", f"- **{self.MIDDLE.replace('：', '**：')}", f"* {self.MIDDLE}", self.MIDDLE, f"| {self.MIDDLE.replace('：', ' | ')} |", "- 結果落在中間時：\n  - 答對比例 40% 以上",
                     "### 結果落在中間時\n答對比例 40% 以上", "- 結果落在中間時（未達成功指標）：答對比例 40% 以上", "- 未達成功指標時：低於 40% 就重做", "- 成功指標的資料來源：3 份報表", "- 成功指標：\n\n- " + self.MIDDLE, "成功指標：\n\n" + self.MIDDLE,
                     "- 成功指標：待補\n- " + self.MIDDLE, "- 成功指標：讓店員更快找到\n- " + self.MIDDLE):
            spec = make_spec(self.repo, success="")
            text = spec.read_text(encoding="utf-8")
            for place in ("- 反指標", "- 驗收時點"):  # before and after the fields the gate knows
                spec.write_text(text.replace(place, f"{line}\n{place}", 1), encoding="utf-8")
                self.assertEqual(ids(pm_gate.check_gate_a(spec, self.repo)), {"GATE-A-NO-METRIC"}, (place, line))
            for head in ("## P1 成功的定義", "## P1 成功的定義（成功指標與反指標）", "成功的定義："):
                self.assertEqual(self.p1(f"{head}\n{line}"), {"GATE-A-NO-METRIC"}, (head, line))

    def test_the_finding_says_which_field_is_missing(self):
        spec = make_spec(self.repo, success="")
        found = pm_gate.check_gate_a(spec, self.repo)
        self.assertEqual(len(found), 1)
        self.assertIn("「成功指標：」", found[0])

    def test_a_section_named_after_the_metric_still_needs_the_field_when_it_holds_other_fields(self):
        fields = "\n- 反指標：客訴率 < 1%\n- 止損線：連續 2 週未達 85% 就停手"
        self.assertEqual(self.p1(f"## P1 成功指標\n- {self.MIDDLE}{fields}"), {"GATE-A-NO-METRIC"})
        self.assertEqual(self.p1(f"## P1 成功指標\n- 主要指標：結帳完成率 >= 92%\n- {self.MIDDLE}{fields}"), set())
        self.assertEqual(self.p1("## P1 成功指標\n### 結果落在中間時\n答對比例 40% 以上\n### 反指標\n客訴率 < 1%", guardrail=""), {"GATE-A-NO-METRIC"})
        self.assertEqual(self.p1("## 成功指標\n讓結帳更順暢\n\n### 反指標\n客訴率 < 1%", guardrail=""), {"GATE-A-NO-METRIC"})

    def test_ordinary_ways_to_write_the_success_metric_pass(self):
        goal = "結帳完成率從 85% 提高到 92%"
        for section in (f"## P1 成功的定義\n{goal}", f"## P1 成功的定義\n\n{goal}。\n量測區間 28 天。", f"## P1 成功的定義\n- {goal}", "## P1 成功的定義\n每天 09:30 前寄出的比例 >= 95%", "## P1 成功的定義\n「狀態：完成」的訂單比例 >= 95%",
                        f"## P1 成功的定義\n{goal}，算法見 https://example.com/a", f"- 成功定義：{goal}", f"成功的定義：\n{goal}", "## Definition of success\ncheckout completion >= 92%",
                        f"## P1 成功的定義\n- 成功指標：{goal}\n- {self.MIDDLE}", f"## P1 成功的定義\n- {self.MIDDLE}\n- 成功指標：{goal}", f"## P1 成功的定義\n- **主要成功指標（上線滿 28 天時）**：{goal}\n- {self.MIDDLE}",
                        f"## P1 成功的定義\n- 成功指標：\n  - 結帳完成率：>= 92%\n- {self.MIDDLE}", f"## P1 成功的定義\n- 成功指標：\n  - {goal}\n- {self.MIDDLE}", f"## P1 成功的定義\n**成功指標**：\n\n- {goal}\n\n{self.MIDDLE}",
                        f"## P1 成功的定義\n成功指標：\n- 結帳完成率：>= 92%\n{self.MIDDLE}", f"## P1 成功的定義\n### 成功指標\n{goal}\n### 結果落在中間時\n再觀察 14 天", f"## P1 成功的定義\n\n| 項目 | 內容 |\n| --- | --- |\n| 成功指標 | {goal} |\n| {self.MIDDLE.replace('：', ' | ')} |",
                        "## 成功指標\n- 結帳完成率：>= 92%", f"## 成功指標\n{goal}\n### 反指標\n客訴率 < 1%", f"## 目標（成功指標）\n{goal}",
                        f"## P1 成功的定義\n- 主指標：{goal}\n- {self.MIDDLE}", f"## P1 成功的定義\n\n| 項目 | 內容 |\n| --- | --- |\n| 主指標 | {goal} |\n| {self.MIDDLE.replace('：', ' | ')} |"):
            self.assertEqual(self.p1(section), set(), section)

    # The six inputs of the independent review of this rule, word for word.
    REVIEWED = (
        ("## P1 成功的定義：首波 3 家門市試辦\n- 結果落在中間時：答對比例 40% 以上\n- 反指標：客訴率 < 1%", {"GATE-A-NO-METRIC"}),
        ("## P1 成功的定義：結帳流程優化\n- 成功指標：結帳完成率 >= 92%\n- 反指標：客訴率 < 1%", set()),
        ("## P1 Definition of success: faster checkout\n- Success metric: checkout completion >= 92%\n- Guardrail: complaint rate < 1%", set()),
        ("## P1 成功的定義\n\n| 成功的定義 | 內容 |\n| --- | --- |\n| 成功指標 | 結帳完成率 >= 92% |\n| 反指標 | 客訴率 < 1% |", set()),
        ("## P1 成功的定義\n- 成功的定義：讓結帳流程更順暢\n- 成功指標：結帳完成率 >= 92%\n- 反指標：客訴率 < 1%", set()),
        ("## P1 成功的定義\n- 情境 1：40% 以下重做", {"GATE-A-NO-METRIC"}),
    )

    def test_the_inputs_of_the_independent_review(self):
        for number, (section, want) in enumerate(self.REVIEWED, 1):
            with self.subTest(number):
                own = {"guardrail": ""} if re.search("反指標|Guardrail", section) else {}
                self.assertEqual(self.p1(section, **own), want, section)

    def test_the_text_of_a_heading_is_not_a_field(self):
        other = "- 結果落在中間時：答對比例 40% 以上\n- 反指標：客訴率 < 1%"
        for section in (f"## P1 成功指標：首波 3 家門市試辦\n{other}", f"## P1 成功的定義：首波 3 家門市試辦\n- 成功指標：讓結帳更順暢\n{other}", "## P1 成功的定義：首波 3 家門市試辦\n- 反指標：客訴率 < 1%",
                        f"## P1 成功的定義\n\n| 成功的定義 | 3 家門市 |\n| --- | --- |\n| 反指標 | 客訴率 < 1% |", f"## P1 成功的定義\n- 成功的定義：首波 3 家門市試辦\n- 成功指標：讓結帳更順暢\n{other}"):
            with self.subTest(section):
                self.assertEqual(self.p1(section, guardrail=""), {"GATE-A-NO-METRIC"})
        for section in ("- 成功的定義：讓結帳更順暢\n- 結果落在中間時：答對比例 40% 以上", "- 結果落在中間時：答對比例 40% 以上\n- 成功的定義：讓結帳更順暢"):
            self.assertEqual(self.p1(f"## P1 成功指標\n{section}"), {"GATE-A-NO-METRIC"}, section)
        self.assertEqual(self.p1("## 成功指標：讓結帳更順暢\n- 結果落在中間時：答對比例 40% 以上"), {"GATE-A-NO-METRIC"})
        for section in ("## P1 成功的定義：結帳流程優化\n結帳完成率從 85% 提高到 92%", "## 成功指標：結帳完成率 >= 92%\n量測區間寫在下方報表",
                        "## P1 成功指標：結帳流程優化\n- 主要指標：結帳完成率 >= 92%\n- 結果落在中間時：再觀察 14 天"):
            with self.subTest(section):
                self.assertEqual(self.p1(section), set())
        self.assertEqual(self.p1("## 成功指標：結帳完成率 >= 92%\n- 反指標：客訴率 < 1%", guardrail=""), set())

    def test_a_note_about_the_metric_is_not_the_metric(self):
        for name in ("成功指標備註", "成功指標說明", "Success metric source", "Success metrics formula", "Primary metric calculation"):
            with self.subTest(name):
                self.assertEqual(self.gate(success="\n- " + name + "：3 份報表"), {"GATE-A-NO-METRIC"})
                self.assertEqual(self.p1(f"## P1 成功的定義\n- {name}：3 份報表\n- 成功指標：結帳完成率 >= 92%"), set())
        self.assertEqual(self.p1("## P1 成功的定義說明\n結帳完成率 >= 92%"), set())

    def test_english_labels_and_table_layout_accepted(self):
        (self.repo / "GLOSSARY.md").write_text("# Glossary\n", encoding="utf-8")
        spec = self.repo / "en.md"
        spec.write_text(
            "# Spec\n\n| Field | Value |\n| --- | --- |\n"
            "| Success metric | checkout completion >= 92% |\n"
            "| Guardrail | complaint rate < 1% |\n"
            "| Out-of-scope | refunds are not touched |\n"
            "| Stop-loss | stop when completion stays below 85% for two weeks |\n"
            "| When to verify | 28 days after launch, read the completion rate |\n"
            "| System impact | no system change: only the wording is edited |\n"
            "| Restated goal | returning buyers finish checkout in three steps |\n"
            "| Risk tier | usability-routine |\n"
            "| Unknowns | whether guests may stack two coupons |\n\nBasis: [glossary](GLOSSARY.md)\n",
            encoding="utf-8",
        )
        self.assertEqual(pm_gate.check_gate_a(spec, self.repo), [])


class TestP2RiskTriage(Gate1Case):
    def needs_approval(self, tier):
        sections = EXTERNAL_SECTION + (NEW_FLOW_SECTION if tier == "usability-new-flow" else "")
        self.assertEqual(self.gate(tier=tier, external=sections), {"GATE-A-P2-NO-DECISION-APPROVAL"})
        self.assertEqual(self.gate(tier=tier, approval="產品負責人", external=sections), {"GATE-A-P2-NO-DECISION-APPROVAL"})
        self.assertEqual(self.gate(tier=tier, approval=APPROVAL, external=sections), set())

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

    def approved(self, text):
        return "GATE-A-P2-NO-DECISION-APPROVAL" not in self.gate(tier="value", approval=text, external=EXTERNAL_SECTION)

    def test_approval_needs_a_name_and_a_date(self):
        for text in ("2026-12-27", "核准，2026-12-27", "核准人，2026-12-27", "已核准 2026-12-27 14:05", "Approved on 2026-12-27", "核准日期：2026/12/27", "王小明",
                     "2026年12月20日", "核准，2026年12月20日", "王小明，2026年12月", "王小明，12月20日"):
            self.assertFalse(self.approved(text), text)
        for text in ("王小明，2026-12-27", "王小明2026-12-27", "2026-12-27核准，王小明", "產品負責人 2026/12/27 14:05 核准", "Approved by Jason Ron, 2026-12-27",
                     "王小明，2026年12月20日", "王小明 2026 年 12 月 5 日核准", "核准日期：2026年12月20日，王小明"):
            self.assertTrue(self.approved(text), text)

    def test_a_refusal_is_not_an_approval(self):
        for text in ("王小明不核准，2026-12-27", "王小明，已駁回 2026-12-27", "王小明不同意 2026-12-27", "王小明拒絕，2026-12-27", "Rejected by Jason, 2026-12-27",
                     "王小明不核准，2026年12月20日", "還沒拿到，2026年12月20日送出"):
            self.assertFalse(self.approved(text), text)

    def test_saying_there_is_no_approval_is_not_an_approval(self):
        for text in ("還沒拿到，2026-12-27 送出", "王小明還沒回覆，2026-12-27", "沒有核准，2026-12-27", "不需要，2026-12-20", "不用核准，2026-12-20", "免核准，2026-12-20",
                     "無需核准，2026-12-20", "無人核准，2026-12-20", "毋須核准，2026-12-20", "未取得，2026-12-20", "Not required, 2026-12-20", "No approval needed, 2026-12-20"):
            self.assertFalse(self.approved(text), text)

    def test_an_approval_that_is_only_mentioned_or_shown_is_not_an_approval(self):
        spec = make_spec(self.repo, tier="value", external=EXTERNAL_SECTION)
        base, line = spec.read_text(encoding="utf-8"), f"決策者核准：{APPROVAL}"

        def found(text):
            spec.write_text(base.replace("- 風險分級：value\n", "- 風險分級：value\n" + text), encoding="utf-8")
            return ids(pm_gate.check_gate_a(spec, self.repo))
        for text in (f"- 還要補上「{line}」\n", f"- 格式是 `{line}`\n", f"- 格式是 {line}\n", f"> {line}\n", f"\n```\n{line}\n```\n"):
            self.assertEqual(found(text), {"GATE-A-P2-NO-DECISION-APPROVAL"}, text)
            self.assertEqual(found(text + f"\n- {line}\n"), set(), text)
        for text in (f"- {line}\n", f"- **決策者核准**：{APPROVAL}\n", f"\n| 項目 | 內容 |\n| --- | --- |\n| 決策者核准 | {APPROVAL} |\n"):
            self.assertEqual(found(text), set(), text)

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
        for yes in ("是", "是的", "是，會改資料結構", "Yes"):
            spec.write_text(base + f"- 變更核心範圍：{yes}\n", encoding="utf-8")
            self.assertEqual(ids(pm_gate.check_gate_a(spec, self.repo)), {"GATE-A-P2-NO-DECISION-APPROVAL"}, yes)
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
        self.assertEqual(pm_gate.check_gate_a(spec, self.repo, lock, refresh_lock=True), [])
        self.assertTrue(lock.is_file())
        self.assertEqual(pm_gate.check_gate_a(spec, self.repo, lock), [], "unchanged SSOT must stay valid")
        (self.repo / "GLOSSARY.md").write_text("# 術語表\n- 結帳 = 含分期付款\n", encoding="utf-8")
        self.assertEqual(ids(pm_gate.check_gate_a(spec, self.repo, lock)), {"GATE-A-TRIANGLE-INVALIDATED"})
        self.assertEqual(pm_gate.check_gate_a(spec, self.repo, lock, refresh_lock=True), [])
        self.assertEqual(pm_gate.check_gate_a(spec, self.repo, lock), [])

    def test_a_spec_with_a_basis_needs_a_lock_file(self):
        spec, lock = make_spec(self.repo), self.repo / "tri.lock.json"
        found = pm_gate.check_gate_a(spec, self.repo, lock)
        self.assertEqual(ids(found), {"GATE-A-TRIANGLE-INVALIDATED"})
        self.assertIn("--refresh-lock", found[0])
        self.assertFalse(lock.exists(), "a missing lock is never confirmed by a plain check")
        spec = make_spec(self.repo, basis="")
        self.assertEqual(ids(pm_gate.check_gate_a(spec, self.repo, lock)), {"GATE-A-P3-NO-INTERNAL-BASIS"}, "no basis, nothing to lock")

    def test_a_folder_or_the_spec_itself_is_not_a_basis(self):
        (self.repo / "docs").mkdir()
        lock = self.repo / "tri.lock.json"
        for basis in ("[資料夾](docs)", "[資料夾](docs/)", "[本規格](spec.md)", "[本規格](./spec.md#p1)", "[資料夾](docs)、[本規格](spec.md)"):
            self.assertEqual(ids(pm_gate.check_gate_a(make_spec(self.repo, basis=basis), self.repo, lock)), {"GATE-A-P3-NO-INTERNAL-BASIS"}, basis)
        for basis in ("[資料夾](docs)、[術語表](GLOSSARY.md)", "[本規格](spec.md)、[術語表](GLOSSARY.md)"):
            self.assertEqual(self.gate(basis=basis), set(), basis)

    def test_editing_the_spec_that_links_itself_does_not_invalidate_it(self):
        spec, lock = make_spec(self.repo, basis="[本規格](spec.md)、[術語表](GLOSSARY.md)"), self.repo / "tri.lock.json"
        pm_gate.check_gate_a(spec, self.repo, lock, refresh_lock=True)
        spec.write_text(spec.read_text(encoding="utf-8") + "\n補充說明一行。\n", encoding="utf-8")
        self.assertEqual(pm_gate.check_gate_a(spec, self.repo, lock), [])

    def test_at_least_one_basis_is_in_the_ssot_folders(self):
        (self.repo / "docs/terms").mkdir(parents=True)
        (self.repo / "docs-old").mkdir()
        for name in ("docs/terms/a.md", "docs-old/a.md", "README.md"):
            (self.repo / name).write_text("# a\n", encoding="utf-8")
        found = lambda basis, dirs: pm_gate.analyze_spec(make_spec(self.repo, basis=basis), self.repo, ssot_dirs=dirs)["findings"]
        for basis in ("[術語表](GLOSSARY.md)", "[說明](README.md)", "[舊文件](docs-old/a.md)", "[資料夾](docs/terms)", "[繞路](docs/../README.md)"):
            blocked = found(basis, ["docs"])
            self.assertEqual(ids(blocked), {"GATE-A-P3-NO-INTERNAL-BASIS"}, basis)
            self.assertIn("docs", blocked[0])
        for basis, dirs in (("[術語](docs/terms/a.md)", ["docs"]), ("[術語](docs/terms/a.md)", ["docs/"]), ("[說明](README.md)、[術語](docs/terms/a.md)", ["docs"]),
                            ("[術語表](GLOSSARY.md)", ["docs", "GLOSSARY.md"]), ("[術語表](GLOSSARY.md)", ["."]), ("[術語表](GLOSSARY.md)", []), ("[術語表](GLOSSARY.md)", None)):
            self.assertEqual(found(basis, dirs), [], (basis, dirs))

    def test_editing_spec_wording_alone_does_not_invalidate_triangle(self):
        spec = make_spec(self.repo)
        lock = self.repo / "tri.lock.json"
        pm_gate.check_gate_a(spec, self.repo, lock, refresh_lock=True)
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


class TestSystemImpact(Gate1Case):
    """Every spec says which modules are kept, changed or untouched, and where it conflicts with today's system."""
    ID = "GATE-A-P3-NO-INTERNAL-BASIS"

    def blocked(self, impact, *needles):
        found = pm_gate.check_gate_a(make_spec(self.repo, impact=impact), self.repo)
        self.assertEqual(ids(found), {self.ID}, impact)
        for needle in ("衝擊表", *needles):
            self.assertIn(needle, found[0])

    def test_missing_or_unfilled_table_is_blocked(self):
        for impact in ("", "### 系統現況衝擊表\n", "### 系統現況衝擊表\n影響不大\n", IMPACT.split("| 結帳頁")[0], IMPACT.split("| 結帳頁")[0] + "|  |  |  |\n"):
            self.blocked(impact, "不碰系統：原因")

    def test_every_row_needs_a_module_one_state_and_the_conflict(self):
        for old, new in (("| 要改 |", "|  |"), ("| 要改 |", "| 看情況 |"), ("| 要改 |", "| 沿用／要改／不影響 |"), ("折扣欄位已被會員折扣占用", " "), ("| 無 |", "| 待補 |"), ("| 付款 |", "|  |")):
            self.blocked(IMPACT.replace(old, new), "未寫模組" if old == "| 付款 |" else "付款" if old == "| 無 |" else "結帳頁")
        for state in ("沿用", "不影響", "要改（多一個欄位）", "**要改**"):
            self.assertEqual(self.gate(impact=IMPACT.replace("要改", state)), set(), state)

    def test_the_state_may_be_written_as_a_sentence(self):
        for state in ("需要修改折扣邏輯", "預計沿用現有邏輯", "會改折扣欄位", "新增一個欄位", "只調整文案", "維持不變", "不受影響", "沒有影響", "要改（可能多一個欄位）", "修改、新增欄位", "will be changed"):
            self.assertEqual(self.gate(impact=IMPACT.replace("要改", state)), set(), state)
        for state in ("可能要改", "視情況修改", "還不確定要不要改", "尚未評估是否沿用", "待改", "不一定沿用", "影響不大", "需要討論", "待補", "無", "沿用、要改、不影響", "沿用或要改"):
            self.blocked(IMPACT.replace("要改", state), "結帳頁")

    def test_the_name_of_a_status_is_not_an_open_answer(self):
        for state in ("待付款訂單沿用現有流程", "是否出貨的判斷沿用現有邏輯", "待出貨、待補貨清單沿用", "「待確認」訂單沿用現有流程", "尚未付款的訂單維持不變", "會不會逾期的判斷不變", "評估後沿用現有流程", "討論後決定沿用", "付款後再更新庫存的流程沿用"):
            self.assertEqual(self.gate(impact=IMPACT.replace("要改", state)), set(), state)
        for state in ("評估後再改", "再決定怎麼改", "討論後才決定是否修改", "討論中，可能不改", "再討論要不要調整", "之後再改", "是否沿用", "是否需要修改", "會不會影響付款", "待討論是否沿用", "待評估後修改", "待定，先沿用", "尚未決定沿用哪個流程", "還沒決定要不要改"):
            self.blocked(IMPACT.replace("要改", state), "結帳頁")

    def test_a_sentence_about_conflicts_does_not_fill_the_column(self):
        table = "### 系統現況衝擊表\n以下列出系統衝突的評估結果（尚未填完）：\n| 模組 | 影響 | 與現況衝突 |\n| --- | --- | --- |\n| 結帳頁 | 要改 | 待補 |\n| 會員模組 | 要改 | |\n"
        for after in ("", "\n以上由各組填寫，之後會再更新。\n"):
            self.blocked(table + after, "結帳頁", "會員模組")
        self.blocked(table + "\n- 與現況衝突：無\n", "結帳頁")
        self.assertEqual(self.gate(impact=table.replace("待補", "無").replace("要改 | |", "要改 | 會員折扣占用同一欄位 |")), set())

    def test_the_conflict_may_be_one_line_for_the_whole_table(self):
        table = "### 系統現況衝擊表\n\n| 模組 | 影響 |\n| --- | --- |\n| 結帳頁 | 要改 |\n\n"
        self.blocked(table, "結帳頁")
        self.blocked(table + "- 與現況衝突：\n")
        self.assertEqual(self.gate(impact=table + "- 與現況衝突：無\n"), set())

    def test_a_change_outside_any_system_gives_the_reason(self):
        for line in ("- 不碰系統：只改公司簡介的用字", "### 系統現況衝擊表\n- 不碰系統：只改公司簡介的用字", "- 系統現況衝擊：不碰系統，只改公司簡介的用字", "| 系統現況衝擊 | 不碰系統：只改公司簡介的用字 |"):
            self.assertEqual(self.gate(impact=line + "\n"), set(), line)
        for line in ("- 不碰系統", "- 不碰系統：", "- 不碰系統：原因", "- 不碰系統：待補", "- 不碰系統：無"):
            self.blocked(line + "\n")


class TestUnknowns(Gate1Case):
    """Every spec lists its unknown risks, or says there are none and why."""
    ID = "GATE-A-P3-NO-UNKNOWNS"

    def test_missing_or_unexplained_list_is_blocked(self):
        for unknowns in ("", "待補", "無", "無。", "沒有未知風險", "目前沒有", "無，原因：", "None"):
            self.assertEqual(self.gate(unknowns=unknowns), {self.ID}, unknowns)

    def test_no_unknowns_for_now_needs_a_reason_too(self):
        for unknowns in ("暫無", "目前暫無", "尚無", "暫無風險", "尚未發現", "目前未發現風險", "沒有發現任何風險"):
            self.assertEqual(self.gate(unknowns=unknowns), {self.ID}, unknowns)
        for unknowns in ("暫無，因為只改錯字", "無法確定折價券能不能疊加", "尚未確認折價券能不能疊加"):
            self.assertEqual(self.gate(unknowns=unknowns), set(), unknowns)

    def test_a_risk_that_is_only_called_small_is_not_a_reason(self):
        for unknowns in ("目前沒有特別的風險", "無重大風險", "無明顯風險", "沒有其他風險", "沒什麼風險", "沒有什麼特別需要注意的風險", "目前沒有想到其他風險", "應該沒有太大的風險", "看不出有什麼風險", "無其他未知事項"):
            self.assertEqual(self.gate(unknowns=unknowns), {self.ID}, unknowns)
        for unknowns in ("無重大風險，因為只改錯字", "沒有特別的風險（沿用既有畫面與規則）", "沒有其他裝置的測試資料", "沒有新會員的退款紀錄", "無明顯風險，原因是只改錯字"):
            self.assertEqual(self.gate(unknowns=unknowns), set(), unknowns)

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
        for words in ("未查證", "尚未查證", "還沒查證", "未經查證", "尚未確認", "待確認", "待驗證", "未驗證", "尚未驗證", "還沒驗證", "TBD", "出處tbd", "待查", "待核實", "待查核", "尚未核實"):
            found, lines = self.found(basis, basis + f"\n- 同業的完成率 90%（{words}）")
            self.assertEqual(ids(found), {self.ID}, words)
            number = next(i for i, l in enumerate(lines, 1) if words in l)
            self.assertIn(f"第 {number} 行", found[0])
            self.assertIn("同業的完成率", found[0])
        self.assertEqual(self.found(basis, basis + "\n- 同業的完成率 90%（來源：https://example.com/a）")[0], [])

    def test_words_that_only_contain_these_are_not_a_statement(self):
        basis = "- 內部依據：[術語表](GLOSSARY.md)"
        for words in ("招待查詢頁", "待查詢的訂單 0 筆", "等待查看的通知"):
            self.assertEqual(self.found(basis, basis + f"\n- 依據：{words}")[0], [], words)

    def test_link_titles_and_quoted_terms_are_names_not_statements(self):
        (self.repo / "a.md").write_text("# a\n", encoding="utf-8")
        for line in ("[待確認訂單的處理流程](a.md)", "訂單狀態「待確認」的定義見術語表"):
            self.assertEqual(self.found("## P3 背景知識", f"## P3 背景知識\n- {line}")[0], [], line)

    def test_every_unverified_line_is_named(self):
        found, _ = self.found("## P3 背景知識", "## P3 背景知識\n- 甲：未查證\n- 乙：待確認")
        self.assertEqual(len(found), 2)

    def test_basis_outside_a_p3_heading_is_checked_too(self):
        for external in ("\n## 外部對標\n- 同業甲：待確認\n", "\n## 依據\n\n- 訪談紀錄（尚未查證）\n", "\n## 附註\n\n| P3 | 訪談紀錄待確認 |\n",
                         "\n## 參考資料\n- 訪談紀錄（待驗證）\n", "\n## 補充\n- 完成率取自[術語表](GLOSSARY.md)，未驗證\n", "\n## 補充\n- 同業完成率 90%（來源：產業報告，TBD）\n"):
            self.assertEqual(ids(self.found(external=external)[0]), {self.ID}, external)

    def test_the_impact_table_is_part_of_the_basis(self):
        spec = make_spec(self.repo, impact="", external="\n## 系統\n\n" + IMPACT.replace("| 無 |", "| 無（待驗證） |"))
        self.assertEqual(ids(pm_gate.check_gate_a(spec, self.repo)), {self.ID})

    def test_a_goal_that_links_a_document_is_not_a_basis_line(self):
        found, _ = self.found("- 不做範圍：", "- 不做範圍：未驗證信箱的會員（[術語表](GLOSSARY.md)）；")
        self.assertEqual(found, [])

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
            self.assertEqual(self.found(EXTERNAL_SECTION + NEW_FLOW_SECTION, tier), [], tier)

    def new_flow(self, section, *needles):
        found = self.found(EXTERNAL_SECTION + section, "usability-new-flow")
        self.assertEqual(ids(found), {self.PRE} if needles else set(), section)
        for needle in needles:
            self.assertIn(needle, found[0])

    def test_only_a_new_flow_needs_a_prototype_and_a_walked_case(self):
        self.new_flow("", "可點擊雛形", "案例推演")
        self.new_flow(NEW_FLOW_SECTION)
        for tier in ("value", "viability-irreversible"):
            self.assertEqual(self.found(EXTERNAL_SECTION, tier), [], tier)
        self.assertEqual(self.gate(tier="usability-routine"), set())

    def test_the_prototype_must_be_a_url_or_an_existing_file(self):
        (self.repo / "prototype").mkdir()
        (self.repo / "prototype/checkout.html").write_text("<p>x</p>", encoding="utf-8")
        for name in ("project.yaml", "app.py", "notes.txt", "prototype/checkout.fig"):
            (self.repo / name).write_text("x\n", encoding="utf-8")
        url = "https://example.com/prototype/checkout"
        for good in ("prototype/checkout.html", "[結帳雛形](prototype/checkout.html)", "`prototype/checkout.html`，從購物車開始點", "prototype/checkout.fig"):
            self.new_flow(NEW_FLOW_SECTION.replace(url, good))
        for bad in ("", "待補", "已經做好了", "prototype/nope.html", "GLOSSARY.md", "../outside.html", "project.yaml", "[設定](project.yaml)", "app.py", "notes.txt"):
            self.new_flow(NEW_FLOW_SECTION.replace(url, bad), "可點擊雛形")

    def test_at_least_one_case_was_walked_and_has_a_result(self):
        head, table = NEW_FLOW_SECTION.split("\n### 實際案例推演\n")
        for bad in ("", "\n### 實際案例推演\n\n之後會走一遍\n", "\n### 實際案例推演\n" + table.replace("三步完成，沒有迷路", " "), "\n### 實際案例推演\n" + table.replace("三步完成，沒有迷路", "待補"),
                    "\n### 實際案例推演\n" + table.replace("王小姐回購同一款咖啡豆", " "), "\n### 實際案例推演\n- 案例：王小姐回購\n"):
            self.new_flow(head + bad, "案例推演")
        for good in ("\n- 實際案例推演：\n  - 案例：王小姐回購；結果：三步完成\n", "\n### 案例推演\n1. 案例：王小姐回購\n   - 結果：三步完成\n"):
            self.new_flow(head + good)

    def test_the_ordinary_fields_are_still_required(self):
        # The pre-mortem's business guardrail is not the P1 guardrail metric.
        for field, check_id in (("guardrail", "GATE-A-P1-NO-GUARDRAIL"), ("boundary", "GATE-A-P1-NO-BOUNDARY"), ("stop", "GATE-A-P1-NO-BOUNDARY"), ("verify", "GATE-A-NO-METRIC"), ("impact", "GATE-A-P3-NO-INTERNAL-BASIS"), ("success", "GATE-A-NO-METRIC"),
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

    def test_a_label_followed_by_its_own_fields_on_the_next_line_is_filled(self):
        pre, cases = PREMORTEM_SECTION.replace("## 事前驗屍", "事前驗屍："), "案例推演：\n案例：王小姐回購\n結果：三步完成\n"
        head = NEW_FLOW_SECTION.split("\n### 實際案例推演")[0]
        rest = EXTERNAL_ONLY + TOP_THREE_SECTION
        for section in (pre.replace("\n- ", "\n"), pre.replace("事前驗屍", "- 事前驗屍")):
            self.assertEqual(self.found(rest + section), [], section)
            self.only(rest + re.sub("極端例外：.*", "極端例外：", section), self.PRE, "極端例外")
        for section in (cases, "- " + cases.strip().replace("\n", "\n- ") + "\n"):
            self.assertEqual(self.found(rest + PREMORTEM_SECTION + head + "\n" + section, "usability-new-flow"), [], section)
            self.assertIn("案例推演", self.found(rest + PREMORTEM_SECTION + head + "\n" + section.replace("三步完成", ""), "usability-new-flow")[0])

    def test_an_empty_parent_label_does_not_hide_the_next_field(self):
        found = self.found(EXTERNAL_SECTION + "\n## 其他\n- 事前驗屍：\n- 依據：訪談紀錄未查證\n")
        self.assertEqual(ids(found), {"GATE-A-P3-UNVERIFIED"})

    def test_the_first_column_keeps_its_header(self):
        rows = [f"| 王小姐用了第 {n} 張券 | 少收 200 元 | A 禁止、B 上限 | 選 A |\n" for n in (1, 2, 3)]
        head = EXTERNAL_ONLY + PREMORTEM_SECTION + "\n## 前三大未知\n| 案例 | 不處理會怎樣 | 選項 | 建議 |\n| --- | --- | --- | --- |\n"
        self.assertEqual(self.found(head + "".join(rows)), [])
        self.only(head + "".join(rows[:2]), self.PRE, "只有 2 項")
        self.only(head + "".join(rows).replace("王小姐用了第 3 張券", "  "), self.PRE, "案例（只有 2 項")
        table = "\n## 外部對標\n| 來源 | 做法 |\n| --- | --- |\n| 2026 產業報告 | 免填地址 |\n| {} | 一個按鈕 |\n\n## 換賽道替代方案\n改成每月自動出貨的訂閱制。\n"
        rest = PREMORTEM_SECTION + TOP_THREE_SECTION
        self.assertEqual(self.found(table.format("官網說明頁") + rest), [])
        for bad in ("", "待補"):
            self.only(table.format(bad) + rest, self.EXT, "只有 1 個")
        roles = "\n## 事前驗屍\n| 一線反對者 | 極端例外 | 現況衝突 | 商業護欄 |\n| --- | --- | --- | --- |\n| {} | 兩台裝置 | 欄位重複 | 超過毛利 |\n"
        self.assertEqual(self.found(EXTERNAL_ONLY + TOP_THREE_SECTION + roles.format("客服嫌多")), [])
        self.only(EXTERNAL_ONLY + TOP_THREE_SECTION + roles.format(" "), self.PRE, "一線反對者")

    def test_missing_external_comparison_is_blocked(self):
        self.only(PREMORTEM_SECTION + TOP_THREE_SECTION, self.EXT, "外部對標", "換賽道")

    def test_two_sourced_practices_are_required(self):
        rest = PREMORTEM_SECTION + TOP_THREE_SECTION
        self.only(re.sub("- 同業乙.*\n", "", EXTERNAL_ONLY) + rest, self.EXT, "只有 1 個")
        for bad in ("（來源：待補）", "（來源：）", ""):
            self.only(EXTERNAL_ONLY.replace("（來源：2026 產業調查報告第 12 頁）", bad) + rest, self.EXT, "只有 1 個")

    def test_one_practice_with_two_sources_is_still_one(self):
        rest = "\n- 換賽道替代方案：改成每月自動出貨的訂閱制\n" + PREMORTEM_SECTION + TOP_THREE_SECTION
        a, b = "https://example.com/a", "https://example.com/b"
        table = "| 外部做法 | 怎麼做 | 來源 |\n| --- | --- | --- |\n"
        for one in (f"- 同業甲：免填地址，{a}、{b}\n", f"- 同業甲：免填地址\n  - 來源：{a}\n  - 來源：{b}\n", f"- 同業甲：免填地址（來源：{a}）\n  - {b}\n", f"1. 同業甲：免填地址\n   1. 來源：{a}\n   2. 參考連結：{b}\n",
                    f"### 同業甲免填地址\n來源：{a}\n來源：{b}\n", f"- 同業甲：免填地址（來源：{a}）\n- 同業甲：免填地址（來源：{b}）\n",
                    f"- 同業甲：免填地址（來源：{a}）\n  - 官方文件：{b}\n", f"- 同業甲：免填地址\n  - 官方說明：流程只有三步（來源：{a}）\n  - 產業報告：完成率 90%（來源：{b}）\n",
                    f"- 同業甲\n  - 做法：免填地址（來源：{a}）\n  - 官方文件：{b}\n", f"- 同業甲：免填地址（來源：{a}）\n\t- [官方文件]({b})\n",
                    f"{table}| 同業甲 | 免填地址 | {a} |\n| 同業甲 | 免填地址 | {b} |\n", f"{table}| 同業甲 | 免填地址 | 產業報告 |\n|  |  | 官網說明頁 |\n"):
            self.only("\n## 外部對標\n" + one + rest, self.EXT, "只有 1 個")
        for none in (f"- {a}\n- {b}\n", f"{a}\n{b}\n", f"- 來源：{a}\n- 來源：{b}\n", f"- 來源：{a}，{b}\n", "- 來源：甲公司官網\n- 來源：乙公司官網\n"):
            self.only("\n## 外部對標\n" + none + rest, self.EXT, "只有 0 個")
        for two in (f"- 電商同業：\n  - 同業甲：免填地址（來源：{a}）\n  - 同業乙：一個按鈕（來源：{b}）\n", f"- 電商同業\n  - 同業甲：免填地址（來源：{a}）\n  - 同業乙：一個按鈕（來源：{b}）\n",
                    f"- 同業甲：免填地址（來源：{a}）\n  - 官方文件：{b}\n- 同業乙：一個按鈕（來源：{b}）\n", f"- 同業甲：{a}\n- 同業乙：{b}\n",f"- 同業甲：免填地址\n  - 來源：{a}\n- 同業乙：一個按鈕\n  - 來源：{b}\n", f"- 同業甲：免填地址（來源：{a}）\n- 同業乙：一個按鈕（來源：{a}）\n", f"1. {a} 甲的單頁結帳\n2. {b} 乙的一鍵結帳\n",
                    f"- [甲的單頁結帳]({a})\n- [乙的一鍵結帳]({b})\n", f"{table}| 同業 | 免填地址 | {a} |\n| 同業 | 一個按鈕 | {b} |\n", f"- 來源：{a}；做法：免填地址\n- 來源：{b}；做法：一個按鈕\n",
                    "- 來源：甲公司官網，免填地址\n- 來源：乙公司官網，一個按鈕\n"):
            self.assertEqual(self.found("\n## 外部對標\n" + two + rest), [], two)

    def test_quoted_titles_and_project_links_are_sources(self):
        rest = PREMORTEM_SECTION + TOP_THREE_SECTION
        for good in ("《2026 電商白皮書》第 12 頁", "[競品研究](GLOSSARY.md)", "「同業訪談」2026-12-01", "無障礙規範 2.2 版", "未來商務報告"):
            self.assertEqual(self.found(EXTERNAL_ONLY.replace("2026 產業調查報告第 12 頁", good) + rest), [], good)
        found = self.found(EXTERNAL_ONLY.replace("2026 產業調查報告第 12 頁", "TBD") + rest)
        self.assertEqual(ids(found), {self.EXT, "GATE-A-P3-UNVERIFIED"})
        for bad in ("無", "沒有來源", "「待補」", "[待補]", "未提供", "尚未查到"):
            self.only(EXTERNAL_ONLY.replace("2026 產業調查報告第 12 頁", bad) + rest, self.EXT, "只有 1 個")

    def test_the_pivot_alternative_is_required_and_is_not_an_outside_practice(self):
        rest = PREMORTEM_SECTION + TOP_THREE_SECTION
        for bad in ("", "- 換賽道替代方案：", "- 換賽道替代方案：無", "- 替代方案：維持現狀不處理", "- 備註：本案沒有換賽道，直接沿用原方案", "- 本案沒有換賽道，直接沿用原方案", "- 換賽道替代方案：沒有換賽道，直接沿用原方案",
                    "- 換賽道替代方案：不需要，直接沿用原方案", "- 換賽道替代方案：無替代方案可用", "- 換賽道替代方案：暫不換賽道，照原方案",
                    "- 換賽道替代方案：這次不打算換賽道", "- 換賽道替代方案：維持原方案，不換", "- 備註：本案不打算換賽道，維持原案", "- 備註：沒有必要換賽道，因為時程太趕", "- 換賽道替代方案：目前沒有考慮其他方案",
                    "- 換賽道替代方案：我們決定沿用現有做法", "- 換賽道替代方案：不會再換賽道，因為時程太趕", "- 換賽道替代方案：仍維持原案，因為時程太趕"):
            self.only(re.sub("- 換賽道.*", bad, EXTERNAL_ONLY) + rest, self.EXT, "換賽道")
        for good in ("- 換賽道替代方案：沒有網路時改用電話下單", "- 換賽道替代方案：無人商店自取，不經過結帳頁", "- 換賽道替代方案：不改結帳頁，改成訂閱制", "- 換賽道替代方案：維持原有結帳頁，另外加上每月自動出貨",
                     "- 換賽道替代方案：不考慮換付款方式，改成訂閱制", "- 換賽道替代方案：目前不打算換賽道，備案是每月自動出貨", "- 換賽道替代方案：沿用原本的會員資料做訂閱制", "- 換賽道替代方案：不需要登入的訪客結帳"):
            self.assertEqual(self.found(re.sub("- 換賽道.*", good, EXTERNAL_ONLY) + rest), [], good)
        self.only(re.sub("- 同業乙.*\n", "", EXTERNAL_ONLY).replace("訂閱制", "訂閱制（來源：https://example.com/c）") + rest, self.EXT, "只有 1 個")

    def test_external_table_and_separate_pivot_heading(self):
        table = "\n## 外部基準\n| 外部做法 | 怎麼做 | 來源 |\n| --- | --- | --- |\n| 同業甲 | 免填地址 | 官網說明頁 |\n| 同業乙 | 一個按鈕 | {} |\n\n## 換賽道替代方案\n改成每月自動出貨的訂閱制。\n"
        rest = PREMORTEM_SECTION + TOP_THREE_SECTION
        self.assertEqual(self.found(table.format("2026 產業報告") + rest), [])
        self.only(table.format("") + rest, self.EXT, "只有 1 個")


class TestSpecFixture(unittest.TestCase):
    def test_fixture_is_not_trivially_passing(self):
        self.assertIn("風險分級：value", spec_text(tier="value"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
