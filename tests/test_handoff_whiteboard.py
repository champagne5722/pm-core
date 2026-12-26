"""Handoff whiteboard: four plain lines at the top of a ticket, zero label dependency, staleness check."""
import json
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, ids, run_cli, run_gate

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
        for state in pm_gate.HANDOFF_STATES:
            self.assertEqual(self.check(board(status=f"狀態：{state} 2026-12-20")), [], state)
        self.assertEqual(len(pm_gate.HANDOFF_STATES), 6, "five states; 待你拍板 is the second wording of 待決策者拍板")

    def test_heading_list_markers_and_bold_are_tolerated(self):
        text = "# 結帳流程調整\n\n- **狀態**：待你拍板（2026-12-20）\n- **" + LINE2.replace("：", "**：", 1) + "\n- " + LINE3 + "\n- " + LINE4 + "\n"
        self.assertEqual(self.check(text), [])
        numbered = "\n".join(f"{i}. {l}" for i, l in enumerate(("狀態：不做 2026-12-20", LINE2, LINE3, "下一步：無"), 1))
        self.assertEqual(self.check(numbered), [])

    def test_no_decisions_yet_may_be_written_as_none(self):
        self.assertEqual(self.check(board(status="狀態：待評估 2026-12-20", decided="已定案決定：無")), [])

    def test_unknown_or_label_style_state_rejected(self):
        for status in ("狀態：進行中 2026-12-20", "狀態：needs-triage 2026-12-20", "狀態：ready-for-agent 2026-12-20", "狀態： 2026-12-20"):
            self.assertEqual(ids(self.check(board(status=status))), {"HANDOFF-BAD-STATUS"}, status)

    def test_two_states_at_once_rejected(self):
        self.assertEqual(ids(self.check(board(status="狀態：待評估 / 不做 2026-12-20"))), {"HANDOFF-BAD-STATUS"})

    def test_missing_or_non_iso_date_rejected(self):
        for status in ("狀態：待評估", "狀態：待評估 12/20", "狀態：待評估 2026/12/20", "狀態：待評估 2026-13-45"):
            self.assertEqual(ids(self.check(board(status=status))), {"HANDOFF-BAD-STATUS"}, status)

    def test_status_must_be_the_first_line(self):
        text = "\n".join((LINE2, "狀態：待評估 2026-12-20", LINE3, LINE4)) + "\n"
        self.assertLessEqual({"HANDOFF-BAD-STATUS", "HANDOFF-INCOMPLETE"}, ids(self.check(text)))

    def test_goal_line_must_name_all_three_ps(self):
        found = self.check(board(goal="目標與三個 P：把結帳做好，P1 結帳完成率 >= 92%"))
        self.assertEqual(ids(found), {"HANDOFF-INCOMPLETE"})
        self.assertIn("第 2 行", found[0])
        self.assertNotIn("第 3 行", found[0])

    def test_each_missing_or_placeholder_line_is_named(self):
        for kw, lineno in (({"goal": None}, 2), ({"decided": "已定案決定："}, 3), ({"nxt": "下一步：待定"}, 4), ({"nxt": None}, 4)):
            found = self.check(board(tail="\n", **kw))
            self.assertIn("HANDOFF-INCOMPLETE", ids(found), kw)
            self.assertIn(f"第 {lineno} 行", " ".join(found), kw)

    def test_whiteboard_buried_below_other_text_rejected(self):
        text = "先講一段背景。\n\n" + board()
        self.assertLessEqual({"HANDOFF-BAD-STATUS", "HANDOFF-INCOMPLETE"}, ids(self.check(text)))

    def test_empty_and_missing_files(self):
        self.assertEqual(ids(self.check("")), {"HANDOFF-BAD-STATUS", "HANDOFF-INCOMPLETE"})
        self.assertEqual(ids(pm_gate.check_handoff(self.path.with_name("nope.md"))), {"HANDOFF-MISSING"})

    def test_check_never_depends_on_labels(self):
        # Tracker labels anywhere in the export change nothing: only the four lines count.
        self.assertEqual(self.check(board(tail="\n\nLabels: needs-triage, wontfix, ready-for-human\n")), [])
        self.assertEqual(ids(self.check("Labels: ready-for-agent\n" + board())), {"HANDOFF-BAD-STATUS", "HANDOFF-INCOMPLETE"})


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
        self.assertEqual(ids(self.check(board(status="狀態：待評估"), latest="2026-12-21")), {"HANDOFF-BAD-STATUS", "HANDOFF-STALE"})

    def test_malformed_comment_date_fails_closed(self):
        for latest in ("yesterday", "12/21/2026", "2026-02-30"):
            self.assertEqual(ids(self.check(board(), latest=latest)), {"HANDOFF-STALE"}, latest)


class TestMinutePrecision(HandoffCase):
    AT = "狀態：AI 可自動執行 2026-12-27 14:05"

    def test_same_day_newer_comment_is_stale_and_shows_both_values(self):
        for latest in ("2026-12-27 14:20", "2026-12-27T14:20", "2026-12-27T14:20:33+08:00", "2026-12-27 14:06"):
            found = self.check(board(status=self.AT), latest=latest)
            self.assertEqual(ids(found), {"HANDOFF-STALE"}, latest)
            self.assertIn("2026-12-27 14:05", found[0])
            self.assertIn(latest[:16].replace("T", " "), found[0])

    def test_same_minute_or_older_comment_is_fresh(self):
        for latest in ("2026-12-27 14:05", "2026-12-27T14:05:59", "2026-12-27 09:00", "2026-12-26 23:59"):
            self.assertEqual(self.check(board(status=self.AT), latest=latest), [], latest)

    def test_whiteboard_accepts_iso_and_bracketed_time(self):
        for status in ("狀態：待評估 2026-12-27T14:05", "狀態：待評估（2026-12-27 14:05）", "狀態：待評估 2026-12-27T14:05:00+08:00"):
            self.assertEqual(self.check(board(status=status), latest="2026-12-27 14:05"), [], status)
            self.assertEqual(ids(self.check(board(status=status), latest="2026-12-27 14:20")), {"HANDOFF-STALE"}, status)

    def test_date_only_on_either_side_compares_dates(self):
        self.assertEqual(self.check(board(status=self.AT), latest="2026-12-27"), [])
        self.assertEqual(self.check(board(status="狀態：待評估 2026-12-27"), latest="2026-12-27 23:59"), [])
        self.assertEqual(ids(self.check(board(status=self.AT), latest="2026-12-28")), {"HANDOFF-STALE"})
        self.assertEqual(ids(self.check(board(status="狀態：待評估 2026-12-27"), latest="2026-12-28 00:01")), {"HANDOFF-STALE"})

    def test_impossible_time_fails_closed(self):
        self.assertEqual(ids(self.check(board(status="狀態：待評估 2026-12-27 25:99"))), {"HANDOFF-BAD-STATUS"})
        for latest in ("2026-12-27 25:99", "2026-12-27 14:20 later", "x 2026-12-27 14:20"):
            self.assertEqual(ids(self.check(board(status=self.AT), latest=latest)), {"HANDOFF-STALE"}, latest)

    def test_offered_template_is_fresh_against_the_comment_it_answers(self):
        self.path.write_text("沒有白板\n", encoding="utf-8")
        summary = self.path.with_name("summary.md")
        latest = "2099-12-27 14:20"
        run_gate("--repo", self.path.parent, "--gate", "handoff", "--handoff", self.path, "--latest-comment-date", latest, "--summary-md", summary)
        offered = summary.read_text(encoding="utf-8").split("```\n")[1]
        self.assertIn(latest, offered)
        self.assertEqual(self.check(offered, latest=latest), [])

    def test_workflows_send_minutes_and_issue_template_asks_for_them(self):
        for rel in ("pm-gate/ci/handoff-workflow-template.yml", "starter-template/.github/workflows/pm-handoff-gate.yml"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            for needle in ("'en-CA'", "'en-GB'", "hour: '2-digit', minute: '2-digit', hour12: false", "BOARD_TIMEZONE: Asia/Taipei"):
                self.assertIn(needle, text, rel)
        self.assertIn("狀態：待評估 YYYY-MM-DD HH:MM\n", (ROOT / "starter-template/.github/ISSUE_TEMPLATE/work-item.md").read_text(encoding="utf-8"))


def comment(at, login="alice", body="補充一點"):
    return {"author": {"login": login}, "body": body, "createdAt": at}


def issue(number, body, comments=(), title=None):
    return {"number": number, "title": title or f"工作 {number}", "body": body, "comments": list(comments), "url": f"https://github.com/acme-org/demo/issues/{number}"}


class TestHandoffBoard(HandoffCase):
    """handoff_board.py: one table for every open work item."""

    def render(self, issues, *extra, tz="Asia/Taipei"):
        src = Path(self._td.name) / "issues.json"
        src.write_text(json.dumps(issues, ensure_ascii=False), encoding="utf-8")
        proc = run_cli("handoff_board.py", "--issues-json", src, *(("--timezone", tz) if tz else ()), *extra)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def row(self, out, number):
        return next(l for l in out.splitlines() if l.startswith(f"| [#{number}]("))

    def test_counts_order_and_columns(self):
        out = self.render([
            issue(1, board(status="狀態：AI 可自動執行 2026-12-27 14:05"), [comment("2026-12-27T06:00:00Z")]),
            issue(2, board(status="狀態：待你拍板 2026-12-27 14:05")),
            issue(3, board(status="狀態：AI 可自動執行 2026-12-27 14:05"), [comment("2026-12-27T06:20:00Z")]),
            issue(4, "只有一句話"),
            issue(5, board(status="狀態：待決策者拍板 2026-12-27")),
        ])
        self.assertIn("# 進行中工作總表", out)
        for label, n in (("進行中", 5), ("白板需修復或更新（過期/缺漏）", 2), ("等決策者拍板", 2), ("AI 可自動執行（只計白板正常的工作）", 1)):
            self.assertIn(f"- {label}：{n}\n", out)
        self.assertIn("| 編號/標題 | 狀態與更新時間 | 最新留言時間 | 下一步 | 檢查 |", out)
        order = [int(l.split("#")[1].split("]")[0]) for l in out.splitlines() if l.startswith("| [#")]
        self.assertEqual(set(order[:2]), {3, 4}, "items that need attention come first")
        self.assertEqual(order[-1], 1)
        self.assertIn("過期", self.row(out, 3))
        self.assertIn("2026-12-27 14:20", self.row(out, 3), "comment time is converted to the board timezone")
        self.assertIn("缺漏", self.row(out, 4))
        self.assertTrue(self.row(out, 1).endswith("| 正常 |"))
        self.assertIn("AI 補齊外部基準後交獨立盲審", self.row(out, 1))
        self.assertIn("P1 結帳完成率", out.split("## 目標與三個 P", 1)[1])

    def test_timezone_changes_the_verdict_and_defaults_to_utc(self):
        items = [issue(1, board(status="狀態：待評估 2026-12-27 14:05"), [comment("2026-12-27T06:20:00Z")])]
        self.assertIn("過期", self.row(self.render(items), 1))
        out = self.render(items, tz=None)
        self.assertIn("2026-12-27 06:20", self.row(out, 1))
        self.assertTrue(self.row(out, 1).endswith("| 正常 |"))

    def test_bot_comments_are_ignored_and_order_does_not_matter(self):
        late = "2026-12-27T09:00:00Z"
        out = self.render([issue(1, board(status="狀態：待評估 2026-12-27 14:05"), [
            comment("2026-12-27T06:01:00Z"), comment("2026-12-27T05:00:00Z"), comment(late, "github-actions"), comment(late, "helper[bot]"),
            comment(late, body="<!-- pm-handoff-gate -->\n結果"), {"author": {"login": "app", "is_bot": True}, "body": "x", "createdAt": late}])])
        self.assertIn("2026-12-27 14:01", self.row(out, 1))
        self.assertTrue(self.row(out, 1).endswith("| 正常 |"))

    def test_unreadable_comment_time_and_truncated_export_need_attention(self):
        fresh = board(status="狀態：待評估 2026-12-27 14:05")
        out = self.render([issue(1, fresh, [comment("yesterday")]), issue(2, fresh, [comment("2026-12-01T00:00:00Z")] * 100)])
        self.assertIn("（過期/缺漏）：2\n", out)
        self.assertIn("100", self.row(out, 2).rsplit("|", 2)[1])

    def test_untrusted_text_cannot_break_the_table(self):
        nasty = "下一步：看 a|b <img src=x> @alice [x](javascript:1) `code`"
        out = self.render([dict(issue(1, board(nxt=nasty), title="標題 | 有\n換行 @bob"), url="javascript:alert(1)")])
        line = next(l for l in out.splitlines() if "有 換行" in l)
        self.assertEqual(line.count("|"), 6)
        for bad in ("<img", "@", "](", "javascript:alert"):
            self.assertNotIn(bad, line)

    def test_null_body_and_empty_list(self):
        self.assertIn("缺漏", self.row(self.render([dict(issue(1, ""), body=None, comments=None)]), 1))
        out = self.render([])
        self.assertIn("- 進行中：0\n", out)
        self.assertIn("目前沒有進行中的工作", out)

    def test_folder_input_and_output_file(self):
        folder = Path(self._td.name) / "issues"
        folder.mkdir()
        (folder / "a.md").write_text("# 結帳調整\n\n" + board(), encoding="utf-8")
        (folder / "b.md").write_text("# 沒有白板\n\n內容\n", encoding="utf-8")
        (folder / "notes.txt").write_text("略過", encoding="utf-8")
        dest = Path(self._td.name) / "out" / "board.md"
        proc = run_cli("handoff_board.py", "--dir", folder, "--output", dest)
        self.assertEqual((proc.returncode, proc.stdout), (0, ""), proc.stderr)
        text = dest.read_text(encoding="utf-8")
        self.assertIn("- 進行中：2\n", text)
        self.assertLess(text.index("| b.md 沒有白板 |"), text.index("| a.md 結帳調整 |"))

    def test_bad_input_exits_2(self):
        bad = Path(self._td.name) / "bad.json"
        bad.write_text('{"a": 1}', encoding="utf-8")
        nope = Path(self._td.name) / "nope"
        for args in ((), ("--issues-json", bad), ("--issues-json", nope), ("--dir", nope), ("--dir", self._td.name, "--issues-json", bad),
                     ("--dir", self._td.name, "--timezone", "Mars/Base")):
            proc = run_cli("handoff_board.py", *args)
            self.assertEqual(proc.returncode, 2, args)
            self.assertNotIn("Traceback", proc.stderr)


class TestHandoffCli(HandoffCase):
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
        self.assertEqual((code, ids(out["handoff"])), (1, {"HANDOFF-BAD-STATUS"}))

    def test_handoff_rides_along_with_other_gates_and_is_optional(self):
        self.path.write_text(board(status="狀態：進行中 2026-12-20"), encoding="utf-8")
        repo = Path(self._td.name) / "repo"
        repo.mkdir()
        code, out = run_gate("--repo", repo, "--gate", "b")
        self.assertEqual(code, 0)
        self.assertNotIn("handoff", out)
        code, out = run_gate("--repo", repo, "--gate", "b", "--handoff", self.path)
        self.assertEqual((code, out["gate_b"]["findings"], ids(out["handoff"])), (1, [], {"HANDOFF-BAD-STATUS"}))

    def test_gate_handoff_without_file_fails_cleanly(self):
        code, out = run_gate("--repo", self.path.parent, "--gate", "handoff")
        self.assertEqual((code, ids(out["handoff"])), (1, {"HANDOFF-MISSING"}))

    def test_handoff_results_are_logged_for_the_weekly_audit(self):
        self.path.write_text(board(), encoding="utf-8")
        log = self.path.parent / "log.jsonl"
        run_gate("--repo", self.path.parent, "--gate", "handoff", "--handoff", self.path, "--latest-comment-date", "2026-12-25", "--log-jsonl", log)
        rows = {r["check_id"]: r["result"] for r in map(json.loads, log.read_text(encoding="utf-8").splitlines())}
        self.assertEqual(rows, {"HANDOFF-MISSING": "pass", "HANDOFF-BAD-STATUS": "pass", "HANDOFF-INCOMPLETE": "pass", "HANDOFF-STALE": "catch"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
