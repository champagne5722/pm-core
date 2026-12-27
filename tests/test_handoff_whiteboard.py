"""Handoff whiteboard: four plain lines at the top of a ticket, zero label dependency, staleness check."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import ROOT, STUBS, ids, run_gate

import pm_gate

LINE2 = "目標與三個 P：P1 結帳完成率 >= 92%；P2 回訪客戶三步內完成結帳；P3 docs/checkout.md 與同業流失率基準"
LINE3 = "已定案決定：不改付款方式；折扣只給回訪客戶"
LINE4 = "下一步：AI 補齊外部基準後交獨立盲審"


def board(status="狀態：AI 可自動執行 2026-12-20", goal=LINE2, decided=LINE3, nxt=LINE4, tail="\n\n後續討論紀錄寫在這裡。\n"):
    return "\n".join(l for l in (status, goal, decided, nxt) if l is not None) + tail


class HandoffCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.path = Path(self._td.name) / "ticket.md"

    def check(self, text, latest=""):
        self.path.write_text(text, encoding="utf-8")
        return pm_gate.check_handoff(self.path, latest)


class TestFourLineWhiteboard(HandoffCase):
    def test_complete_whiteboard_passes(self):
        self.assertEqual(self.check(board()), [])

    def test_all_five_states_and_the_personal_wording_pass(self):
        for state in (*pm_gate.HANDOFF_STATES, "待你拍板"):
            self.assertEqual(self.check(board(status=f"狀態：{state} 2026-12-20")), [], state)

    def test_only_the_five_states_of_the_workflow_are_offered(self):
        listed = "、".join(("待評估", "等資訊", "AI 可自動執行", "待決策者拍板", "不做"))
        self.assertIn(f"狀態只用五種白話：{listed}。", (ROOT / "docs/workflow.md").read_text(encoding="utf-8"))
        found = self.check(board(status="狀態：進行中 2026-12-20"))
        for text in (found[0], pm_gate.render_handoff_summary(found, self.path.parent)):
            self.assertIn(listed, text)
            self.assertNotIn("待你拍板", text)

    def test_heading_list_markers_and_bold_are_tolerated(self):
        text = "# 結帳流程調整\n\n- **狀態**：待你拍板（2026-12-20）\n- **" + LINE2.replace("：", "**：", 1) + "\n- " + LINE3 + "\n- " + LINE4 + "\n"
        self.assertEqual(self.check(text), [])
        numbered = "\n".join(f"{i}. {l}" for i, l in enumerate(("狀態：不做 2026-12-20", LINE2, LINE3, "下一步：無"), 1))
        self.assertEqual(self.check(numbered), [])

    def test_no_decisions_yet_may_be_written_as_none(self):
        self.assertEqual(self.check(board(status="狀態：待評估 2026-12-20", decided="已定案決定：無")), [])

    def test_unknown_or_label_style_state_rejected(self):
        for status in ("狀態：進行中 2026-12-20", "狀態：needs-triage 2026-12-20", "狀態：ready-for-agent 2026-12-20", "狀態： 2026-12-20"):
            self.assertEqual(ids(self.check(board(status=status))), {"HANDOFF-INCOMPLETE"}, status)

    def test_two_states_at_once_rejected(self):
        self.assertEqual(ids(self.check(board(status="狀態：待評估 / 不做 2026-12-20"))), {"HANDOFF-INCOMPLETE"})

    def test_missing_or_non_iso_date_rejected(self):
        for status in ("狀態：待評估", "狀態：待評估 12/20", "狀態：待評估 2026/12/20", "狀態：待評估 2026-13-45"):
            self.assertEqual(ids(self.check(board(status=status))), {"HANDOFF-INCOMPLETE"}, status)

    def test_status_must_be_the_first_line(self):
        text = "\n".join((LINE2, "狀態：待評估 2026-12-20", LINE3, LINE4)) + "\n"
        self.assertLessEqual({"HANDOFF-INCOMPLETE"}, ids(self.check(text)))

    def test_goal_line_must_name_all_three_ps(self):
        found = self.check(board(goal="目標與三個 P：把結帳做好，P1 結帳完成率 >= 92%"))
        self.assertEqual(ids(found), {"HANDOFF-INCOMPLETE"})
        self.assertIn("第 2 行", found[0])
        self.assertNotIn("第 3 行", found[0])

    def test_a_placeholder_for_any_p_is_unfilled(self):
        for goal in ("P1 待補；P2 待補；P3 待補", "P1 完成率 >= 92%；P2 三步內結帳；P3：待補"):
            self.assertEqual(ids(self.check(board(goal="目標與三個 P：" + goal))), {"HANDOFF-INCOMPLETE"}, goal)
        self.assertEqual(self.check(board(goal="目標與三個 P：P1 待補貨訂單 0 件；P2 三步內結帳；P3 docs/a.md")), [])

    def test_every_p_must_say_something(self):
        for goal in ("P1 ；P2 ；P3", "P1；P2；P3", "P1：；P2：；P3：", "P1、P2、P3", "P1 完成率 >= 92%；P2 ；P3 docs/a.md", "P1 無；P2 三步內結帳；P3 docs/a.md",
                     *(f"P1 {stub}；P2 三步內結帳；P3 docs/a.md" for stub in STUBS)):
            found = self.check(board(goal="目標與三個 P：" + goal))
            self.assertEqual(ids(found), {"HANDOFF-INCOMPLETE"}, goal)
            self.assertIn("第 2 行", found[0])
        for goal in ("P1 尚未付款訂單 < 3%；P2 三步內結帳；P3 docs/a.md", "**P1**：完成率 >= 92%，**P2**：三步內結帳，**P3**：docs/a.md", "P1 完成率 >= 92% P2 三步內結帳 P3 docs/a.md，數字沿用 P1"):
            self.assertEqual(self.check(board(goal="目標與三個 P：" + goal)), [], goal)

    def test_no_next_step_is_only_for_work_that_will_not_be_done(self):
        for state in pm_gate.HANDOFF_STATES:
            for none in ("無", "無。", "無（目前）"):
                found = self.check(board(status=f"狀態：{state} 2026-12-20", nxt=f"下一步：{none}"))
                self.assertEqual(ids(found), set() if state == "不做" else {"HANDOFF-INCOMPLETE"}, (state, none))
        self.assertIn("第 4 行", self.check(board(nxt="下一步：無"))[0])
        self.assertIn("不做", self.check(board(nxt="下一步：無"))[0])
        self.assertEqual(ids(self.check(board(status="狀態：不做 2026-12-20", nxt="下一步："))), {"HANDOFF-INCOMPLETE"})
        self.assertEqual(self.check(board(nxt="下一步：無障礙檢查交獨立盲審")), [])

    def test_a_comment_before_the_board_is_not_a_line_of_it(self):
        for note in ("<!-- 請保持四行在最前面 -->\n", "<!--\n說明\n\n狀態：不做 2020-01-01\n-->\n\n", "<!-- a --> "):
            self.assertEqual(self.check(note + board()), [], note)
        self.assertEqual(self.check(board().replace("\n", "\n<!-- 說明 -->\n", 1)), [])
        self.assertEqual(ids(self.check("<!--\n" + board(tail="") + "\n-->\n")), {"HANDOFF-INCOMPLETE"}, "a hidden board is no board")

    def test_each_missing_or_placeholder_line_is_named(self):
        for kw, lineno in (({"goal": None}, 2), ({"decided": "已定案決定："}, 3), ({"nxt": "下一步：待定"}, 4), ({"nxt": None}, 4)):
            found = self.check(board(tail="\n", **kw))
            self.assertIn("HANDOFF-INCOMPLETE", ids(found), kw)
            self.assertIn(f"第 {lineno} 行", " ".join(found), kw)

    def test_whiteboard_buried_below_other_text_rejected(self):
        text = "先講一段背景。\n\n" + board()
        self.assertLessEqual({"HANDOFF-INCOMPLETE"}, ids(self.check(text)))

    def test_empty_and_missing_files(self):
        self.assertEqual(ids(self.check("")), {"HANDOFF-INCOMPLETE"})
        self.assertEqual(ids(pm_gate.check_handoff(self.path.with_name("nope.md"))), {"HANDOFF-INCOMPLETE"})

    def test_check_never_depends_on_labels(self):
        # Tracker labels anywhere in the export change nothing: only the four lines count.
        self.assertEqual(self.check(board(tail="\n\nLabels: needs-triage, wontfix, ready-for-human\n")), [])
        self.assertEqual(ids(self.check("Labels: ready-for-agent\n" + board())), {"HANDOFF-INCOMPLETE"})


class TestStaleness(HandoffCase):
    def test_newer_comment_makes_whiteboard_stale(self):
        found = self.check(board(), latest="2026-12-21")
        self.assertEqual(ids(found), {"HANDOFF-STALE"})
        self.assertIn("最新留言", found[0])
        self.assertIn("決策者確認", found[0])

    def test_same_day_or_older_comment_is_fresh(self):
        for latest in ("2026-12-20", "2026-12-01", "2025-01-01"):
            self.assertEqual(self.check(board(), latest=latest), [], latest)

    def test_no_comment_date_skips_staleness(self):
        self.assertEqual(self.check(board(), latest=""), [])

    def test_undated_whiteboard_with_comments_is_stale(self):
        self.assertEqual(ids(self.check(board(status="狀態：待評估"), latest="2026-12-21")), {"HANDOFF-INCOMPLETE", "HANDOFF-STALE"})

    def test_malformed_comment_date_fails_closed(self):
        for latest in ("yesterday", "12/21/2026", "2026-02-30"):
            self.assertEqual(ids(self.check(board(), latest=latest)), {"HANDOFF-STALE"}, latest)


class TestMinutePrecision(HandoffCase):
    AT = "狀態：AI 可自動執行 2026-12-27 14:05"

    def test_same_day_newer_comment_is_stale_and_shows_both_values(self):
        for latest in ("2026-12-27 14:20", "2026-12-27T14:20", "2026-12-27T14:20:33", "2026-12-27 14:06"):
            found = self.check(board(status=self.AT), latest=latest)
            self.assertEqual(ids(found), {"HANDOFF-STALE"}, latest)
            self.assertIn("2026-12-27 14:05", found[0])
            self.assertIn(latest[:16].replace("T", " "), found[0])

    def test_same_minute_or_older_comment_is_fresh(self):
        for latest in ("2026-12-27 14:05", "2026-12-27T14:05:59", "2026-12-27 09:00", "2026-12-26 23:59"):
            self.assertEqual(self.check(board(status=self.AT), latest=latest), [], latest)

    def test_comment_time_with_a_timezone_is_refused_with_a_hint(self):
        for latest in ("2026-12-27T06:20:33Z", "2026-12-27T14:20:33+08:00", "2026-12-27 01:00Z", "2026-12-27T01:00-0500"):
            found = self.check(board(status=self.AT), latest=latest)
            self.assertEqual(ids(found), {"HANDOFF-STALE"}, latest)
            self.assertIn("先換算成白板的時區", found[0])

    def test_unread_time_after_the_date_is_a_format_error(self):
        for tail in ("，14:05", ", 14:05", "（14:05）", " (14:05)", " 下午 2：05", " 14:055", " 14 時 05 分"):
            found = self.check(board(status=f"狀態：待評估 2026-12-27{tail}"), latest="2026-12-27 14:00")
            self.assertEqual(ids(found), {"HANDOFF-INCOMPLETE"}, tail)
        self.assertEqual(self.check(board(status="狀態：待評估 2026-12-27，第 2 版")), [])

    def test_whiteboard_accepts_iso_and_bracketed_time(self):
        for status in ("狀態：待評估 2026-12-27T14:05", "狀態：待評估（2026-12-27 14:05）", "狀態：待評估 2026-12-27T14:05:00+08:00"):
            self.assertEqual(self.check(board(status=status), latest="2026-12-27 14:05"), [], status)
            self.assertEqual(ids(self.check(board(status=status), latest="2026-12-27 14:20")), {"HANDOFF-STALE"}, status)

    def test_date_only_on_either_side_compares_dates(self):
        self.assertEqual(self.check(board(status=self.AT), latest="2026-12-27"), [])
        self.assertEqual(ids(self.check(board(status=self.AT), latest="2026-12-28")), {"HANDOFF-STALE"})
        self.assertEqual(ids(self.check(board(status="狀態：待評估 2026-12-27"), latest="2026-12-28 00:01")), {"HANDOFF-STALE"})

    def test_a_date_only_whiteboard_must_add_the_time_when_a_comment_came_the_same_day(self):
        found = self.check(board(status="狀態：待評估 2026-12-27"), latest="2026-12-27 23:59")
        self.assertEqual(ids(found), {"HANDOFF-STALE"})
        self.assertIn("HH:MM", found[0])
        self.assertEqual(self.check(board(status="狀態：待評估 2026-12-27"), latest="2026-12-26 23:59"), [])

    def test_impossible_time_fails_closed(self):
        self.assertEqual(ids(self.check(board(status="狀態：待評估 2026-12-27 25:99"))), {"HANDOFF-INCOMPLETE"})
        for latest in ("2026-12-27 25:99", "2026-12-27 14:20 later", "x 2026-12-27 14:20"):
            self.assertEqual(ids(self.check(board(status=self.AT), latest=latest)), {"HANDOFF-STALE"}, latest)

    def test_offered_template_is_fresh_against_the_comment_it_answers(self):
        self.path.write_text("沒有白板\n", encoding="utf-8")
        summary = self.path.with_name("summary.md")
        latest = "2099-12-27 14:20"
        run_gate("--repo", self.path.parent, "--gate", "handoff", "--handoff", self.path, "--latest-comment-date", latest, "--summary-md", summary)
        offered = summary.read_text(encoding="utf-8").split("```\n")[1]
        self.assertIn(latest, offered)
        self.assertEqual(ids(self.check(offered, latest=latest)), {"HANDOFF-INCOMPLETE"}, "fresh, but still to be filled in")
        self.assertEqual(self.check(offered.replace("待補", "已填內容"), latest=latest), [])

    def test_the_offered_time_never_comes_from_the_clock_of_the_host(self):
        self.path.write_text("沒有白板\n", encoding="utf-8")
        summary = self.path.with_name("summary.md")
        for latest, want in (("2020-01-02 03:04", "狀態：待評估 2020-01-02 03:04\n"), ("", "狀態：待評估 YYYY-MM-DD HH:MM\n")):
            for zone in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):
                with mock.patch.dict(os.environ, {"TZ": zone}):
                    run_gate("--repo", self.path.parent, "--gate", "handoff", "--handoff", self.path, "--latest-comment-date", latest, "--summary-md", summary)
                text = summary.read_text(encoding="utf-8")
                self.assertIn(want, text, (latest, zone))
                self.assertIn("專案所在時區", text)

    def test_workflows_send_minutes_and_issue_template_asks_for_them(self):
        for rel in ("pm-gate/ci/handoff-workflow-template.yml", "starter-template/.github/workflows/pm-handoff-gate.yml"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            for needle in ("'en-CA'", "'en-GB'", "hour: '2-digit', minute: '2-digit', hour12: false", "BOARD_TIMEZONE: Asia/Taipei",
                           "`${day(new Date(latest))} ${clock(new Date(latest))}`", "core.setOutput('latest_comment_date', stamp)"):
                self.assertIn(needle, text, rel)
        self.assertIn("狀態：待評估 YYYY-MM-DD HH:MM\n", (ROOT / "starter-template/.github/ISSUE_TEMPLATE/work-item.md").read_text(encoding="utf-8"))


class TestHandoffCli(HandoffCase):
    def test_only_issues_from_the_start_date_on_are_checked(self):
        repo = self.path.parent
        config, log, summary = repo / "project.yaml", repo / "log.jsonl", repo / "summary.md"
        self.path.write_text("沒有白板\n", encoding="utf-8")

        def gate(since, *extra):
            config.write_text("project: demo\n" + (f"gates:\n  handoff_since: {since}\n" if since else ""), encoding="utf-8")
            return run_gate("--repo", repo, "--gate", "handoff", "--handoff", self.path, "--log-jsonl", log, "--summary-md", summary, *extra)

        code, out = gate("2026-12-20", "--issue-created", "2026-12-19")
        self.assertEqual((code, out["handoff"]), (0, []))
        self.assertIn("2026-12-20", out["handoff_skipped"])
        self.assertFalse(log.exists() or summary.exists(), "neither a comment nor a record")
        for since, extra in (("2026-12-20", ("--issue-created", "2026-12-20")), ("2026-12-20", ()), ("", ("--issue-created", "2020-01-01")),
                             ("2026-12-20", ("--issue-created", "19 Dec"))):
            self.assertEqual(gate(since, *extra)[0], 1, (since, extra))

    def test_a_start_date_that_is_not_a_date_is_a_config_mistake(self):
        for value, ok in (("2026-12-20", True), ('"2026-12-20"', True), ("2026-13-45", False), ("昨天", False), ("20261220", False), ("2026-12-20 10:00", False)):
            found = pm_gate.check_config_schema(f"project: demo\ngates:\n  handoff_since: {value}\n")
            self.assertEqual(ids(found), set() if ok else {"CFG-BAD-TYPE"}, value)

    def test_cli_pass_fail_and_stale(self):
        self.path.write_text(board(), encoding="utf-8")
        repo = self.path.parent
        code, out = run_gate("--repo", repo, "--gate", "handoff", "--handoff", self.path)
        self.assertEqual((code, out["handoff"], out["ok"]), (0, [], True))
        self.assertNotIn("gate_b", out)
        code, out = run_gate("--repo", repo, "--gate", "handoff", "--handoff", self.path, "--latest-comment-date", "2026-12-25")
        self.assertEqual((code, ids(out["handoff"])), (1, {"HANDOFF-STALE"}))
        self.path.write_text(board(status="狀態：進行中 2026-12-20"), encoding="utf-8")
        code, out = run_gate("--repo", repo, "--gate", "handoff", "--handoff", self.path)
        self.assertEqual((code, ids(out["handoff"])), (1, {"HANDOFF-INCOMPLETE"}))

    def test_handoff_rides_along_with_other_gates_and_is_optional(self):
        self.path.write_text(board(status="狀態：進行中 2026-12-20"), encoding="utf-8")
        repo = Path(self._td.name) / "repo"
        repo.mkdir()
        code, out = run_gate("--repo", repo, "--gate", "2")
        self.assertEqual(code, 0)
        self.assertNotIn("handoff", out)
        code, out = run_gate("--repo", repo, "--gate", "2", "--handoff", self.path)
        self.assertEqual((code, out["gate_b"]["findings"], ids(out["handoff"])), (1, [], {"HANDOFF-INCOMPLETE"}))

    def test_gate_handoff_without_file_fails_cleanly(self):
        code, out = run_gate("--repo", self.path.parent, "--gate", "handoff")
        self.assertEqual((code, ids(out["handoff"])), (1, {"HANDOFF-INCOMPLETE"}))

    def test_handoff_results_are_logged_for_the_weekly_audit(self):
        self.path.write_text(board(), encoding="utf-8")
        log = self.path.parent / "log.jsonl"
        run_gate("--repo", self.path.parent, "--gate", "handoff", "--handoff", self.path, "--latest-comment-date", "2026-12-25", "--log-jsonl", log)
        rows = {r["check_id"]: r["result"] for r in map(json.loads, log.read_text(encoding="utf-8").splitlines())}
        self.assertEqual(rows, {"HANDOFF-INCOMPLETE": "pass", "HANDOFF-STALE": "catch"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
