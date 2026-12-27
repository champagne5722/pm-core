"""Gate 4: a mistake that happens again must leave a check behind. The first time is only recorded."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, ids, init_repo, run_gate

import pm_gate

HEAD = "# 錯誤紀錄\n\n| 日期 | 類別 | 觸發條件 | 根本原因 | 補了什麼檢查 |\n| --- | --- | --- | --- | --- |\n"
ID = "GATE-D-ERROR-LOG"


def row(category="金額單位寫錯", trigger="報告從試算表複製", cause="沒有標單位", check="只記錄", date="2026-12-20"):
    return f"| {date} | {category} | {trigger} | {cause} | {check} |\n"


class Gate4Case(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.repo = init_repo(self._td.name)

    def write(self, rel, text):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def gate(self, *rows, head=HEAD, rel="docs/error-log.md"):
        self.write(rel, head + "".join(rows))
        code, out = run_gate("--repo", self.repo, "--gate", "4")
        self.assertEqual(code, 1 if out["gate_d"] else 0)
        self.assertLessEqual(ids(out["gate_d"]), {ID})
        return out["gate_d"]


class TestRepeatNeedsANewCheck(Gate4Case):
    """With the list of changed files, a repeat added by this change must name a check that this change adds or edits."""

    def commit(self):
        git = ["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-qm", "x", "--allow-empty"], check=True)
        return subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

    def base(self, *rows, rel="docs/error-log.md"):
        self.write("tests/test_old.py", "")
        self.write(".github/workflows/pm-gate.yml", "name: x\n")
        self.write(rel, HEAD + "".join(rows))
        self.sha = self.commit()

    def change(self, *rows, files=(), rel="docs/error-log.md", base=True):
        self.write(rel, HEAD + "".join(rows))
        listed = Path(self._td.name) / ".git/changed.txt"
        listed.write_text("\n".join([rel, *files]) + "\n", encoding="utf-8")
        code, out = run_gate("--repo", self.repo, "--gate", "4", "--diff-files", listed, *(["--base", self.sha] if base else []))
        self.assertEqual(code, 1 if out["gate_d"] else 0)
        return out["gate_d"]

    def test_a_file_that_was_already_there_is_not_a_new_check(self):
        self.base(row())
        for check in ("tests/test_old.py", ".github/workflows/pm-gate.yml"):
            found = self.change(row(), row(check=check))
            self.assertEqual(ids(found), {ID}, check)
            self.assertIn("這次變更新增或修改", found[0])
            self.assertEqual(self.change(row(), row(check=check), files=[check]), [], "edited in this change")
        self.write("tests/test_new.py", "")
        self.assertEqual(self.change(row(), row(check="tests/test_new.py"), files=["tests/test_new.py"]), [])

    def test_older_rows_are_not_asked_again(self):
        old = [row(), row(check="tests/test_old.py")]
        self.base(*old)
        self.assertEqual(self.change(*old, row(category="連結失效")), [], "another category, for the first time")
        self.assertEqual(self.change(old[0].replace("沒有標單位", "沒有標示單位"), old[1]), [], "a typo in an old row is not a new mistake")
        third = row(check="tests/test_old.py", date="2026-12-28")
        self.assertEqual(len(self.change(*old, third)), 1, "the third time needs a change to the check as well")
        self.assertEqual(self.change(*old, third, files=["tests/test_old.py"]), [])

    def test_the_first_time_is_known_from_the_main_branch(self):
        self.base(row(check="tests/test_old.py"))
        self.assertEqual(len(self.change(row(check="tests/test_old.py"), row())), 1, "the repeat may not go back to a note")
        self.base()
        self.assertEqual(self.change(row()), [])
        self.assertEqual(self.change(row(check="tests/test_old.py")), [], "the first time is free")
        self.assertEqual(len(self.change(row(), row())), 1)
        self.assertEqual(len(self.change(row(), row(check="tests/test_old.py"))), 1)

    def test_a_renamed_category_is_not_a_new_mistake(self):
        old = [row(date="2026-12-20"), row(date="2026-12-21", trigger="換了試算表", check="tests/test_old.py")]
        self.base(*old)
        renamed = [r.replace("金額單位寫錯", "單位錯誤") for r in old]
        self.assertEqual(self.change(*renamed), [])
        new = row(category="單位錯誤", date="2026-12-28", check="tests/test_old.py")
        self.assertEqual(len(self.change(*renamed, new)), 1, "a repeat added while renaming still needs its check")
        self.assertEqual(self.change(*renamed, new, files=["tests/test_old.py"]), [])
        self.assertEqual(len(self.change(renamed[0], old[1], row(date="2026-12-28", check="tests/test_old.py"))), 1, "renaming an old row away makes no room for a new one")

    def test_two_file_names_that_look_alike_are_two_checks(self):
        self.write("tests/testold.py", "")
        self.base(row(), row(date="2026-12-21", check="tests/test_old.py"))
        self.assertEqual(self.change(row(), row(date="2026-12-21", check="tests/testold.py"), files=["tests/testold.py"]), [])
        third = row(date="2026-12-29", check="tests/testold.py")
        self.assertEqual(self.change(row(), row(date="2026-12-21", check="tests/test_old.py"), third, files=["tests/testold.py"]), [])

    def test_a_check_added_to_the_older_row_counts(self):
        self.base(row())
        self.write("tests/test_new.py", "")
        rows = [row(check="tests/test_new.py"), row(date="2026-12-28")]
        self.assertEqual(self.change(*rows, files=["tests/test_new.py"]), [])

    def test_an_unchanged_log_and_a_moved_log_add_nothing(self):
        rows = [row(), row(check="tests/test_old.py")]
        self.base(*rows)
        listed = Path(self._td.name) / ".git/changed.txt"
        listed.write_text("src/a.py\n", encoding="utf-8")
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "4", "--diff-files", listed)[0], 0)
        self.write("project.yaml", "project: demo\ngates:\n  error_log: notes/log.md\n")
        self.assertEqual(self.change(*rows, rel="notes/log.md", files=["project.yaml"]), [])

    def test_without_the_base_every_row_counts_as_new_and_a_wrong_base_fails(self):
        self.base(row())
        self.assertEqual(len(self.change(row(), row(check="tests/test_old.py"), base=False)), 1)
        code, out = run_gate("--repo", self.repo, "--gate", "4", "--base", "0" * 40)
        self.assertEqual((code, ids(out["config_findings"])), (1, {"CFG-MISSING"}))

    def test_commits_made_on_main_in_the_meantime_do_not_count(self):
        self.base(row())
        fork = self.sha
        git = ["git", "-C", str(self.repo)]
        self.write("docs/error-log.md", HEAD + row() + row(category="別的") + row(category="別的", check="tests/test_old.py"))
        newer = self.commit()
        subprocess.run([*git, "checkout", "-q", fork], check=True)
        self.sha = newer
        self.assertEqual(len(self.change(row(), row(check="tests/test_old.py"))), 1)


class TestErrorLog(Gate4Case):
    def test_missing_file_or_no_rows_passes(self):
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "4")[0], 0)
        self.assertEqual(self.gate(), [])
        self.assertEqual(self.gate("|  |  |  |  |  |\n"), [], "an unfilled row is not a mistake")

    def test_first_time_may_only_be_recorded(self):
        self.assertEqual(self.gate(row(), row(category="連結失效")), [])

    def test_each_blank_cell_is_blocked_and_named(self):
        for field, name in (("trigger", "觸發條件"), ("cause", "根本原因"), ("check", "補了什麼檢查"), ("category", "類別"), ("date", "日期")):
            for blank in ("", "待補"):
                found = self.gate(row(**{field: blank}))
                self.assertEqual(len(found), 1, (field, found))
                self.assertIn(name, found[0])
                self.assertIn("第 5 行", found[0])

    def test_a_missing_column_is_blocked(self):
        found = self.gate("| 2026-12-20 | 單位 | 複製 |\n", head="| 日期 | 類別 | 觸發條件 |\n| --- | --- | --- |\n")
        self.assertIn("根本原因", found[0])

    def test_second_time_needs_an_existing_check_file(self):
        second = row(date="2026-12-27")
        found = self.gate(row(), second)
        self.assertEqual(len(found), 1)
        self.assertIn("金額單位寫錯", found[0])
        self.assertIn("第 2 次", found[0])
        fixed = row(date="2026-12-27", check="tests/test_unit.py")
        self.assertEqual(len(self.gate(row(), fixed)), 1, "the file does not exist yet")
        self.write("tests/test_unit.py", "")
        self.assertEqual(self.gate(row(), fixed), [])
        self.assertIn("第 3 次", self.gate(row(), row(), row())[0])

    def test_every_repeat_needs_a_check_in_either_row_order(self):
        self.write("tests/test_unit.py", "")
        checked = row(check="tests/test_unit.py")
        self.assertEqual(len(self.gate(row(), checked, row())), 1, "the third time may not go back to a note")
        self.assertEqual(self.gate(row(), checked, checked), [])
        self.assertEqual(self.gate(checked, checked, row()), [], "newest first")

    def test_blank_lines_and_text_inside_the_table_hide_nothing(self):
        for gap in ("\n", "\n補充說明\n\n"):
            found = self.gate(gap, row(trigger="", cause="", check=""))
            self.assertEqual(len(found), 1, found)
            self.assertIn("觸發條件、根本原因、補了什麼檢查", found[0])
            self.assertEqual(len(self.gate(row(), gap, row())), 1)
        self.assertEqual(self.gate(row(), "\n" + HEAD.split("\n\n", 1)[1], row(category="連結失效")), [], "a second header is still a header")

    def test_another_table_in_the_file_is_not_the_log(self):
        guides = ("| 欄位 | 怎麼寫 |\n| --- | --- |\n| 類別 | 同一類用同一個名稱 |\n| 根本原因 |  |\n", "| 類別 | 說明 |\n|---|---|\n| 金額單位寫錯 | 沒有標單位 |\n| 連結失效 | 待補 |\n",
                  "| 類別 | 對應的檢查 |\n|---|---|\n| 金額單位寫錯 | 人工核對 |\n| 金額單位寫錯 | 人工核對 |\n")
        self.write("tests/test_unit.py", "")
        for guide in guides:
            for good in ((guide + "\n", HEAD, row()), (HEAD, row(), "\n", guide), (HEAD, row(), "\n## 說明\n\n", guide, "\n", HEAD, row(check="tests/test_unit.py"))):
                self.assertEqual(self.gate(*good, head=""), [], good)
            for bad in ((guide + "\n", HEAD, row(cause="")), (HEAD, row(cause=""), "\n", guide), (HEAD, "\n", guide, "\n", row(cause="")), (HEAD, row(), "\n", guide, "\n", HEAD, row())):
                found = self.gate(*bad, head="")
                self.assertEqual(len(found), 1, (bad, found))

    def test_a_history_of_edits_next_to_the_log_is_not_the_log(self):
        for guide in ("| 日期 | 修改內容 | 原因 |\n|---|---|---|\n| 2026-12-20 | 補上欄位說明 | 有人看不懂 |\n", "| 日期 | 類別 | 觸發條件 | 件數 |\n|---|---|---|---|\n| 2026-12 | 金額單位寫錯 | 複製 | 2 |\n"):
            for good in ((guide, "\n", HEAD, row()), (HEAD, row(), "\n", guide)):
                self.assertEqual(self.gate(*good, head=""), [], good)
            self.assertEqual(len(self.gate(HEAD, row(cause=""), "\n", guide, head="")), 1, "the log itself is still checked")
            self.assertEqual(len(self.gate(guide, "\n", HEAD, row(cause=""), row(category="連結失效", check=""), head="")), 2)

    def test_a_table_with_missing_columns_is_still_the_log(self):
        for head, cells in (("| 類別 | 觸發條件 | 根本原因 |\n|---|---|---|\n", "| 單位 | 複製 | 沒標 |\n"), ("| 日期 | 觸發條件 |\n|---|---|\n", "| 2026-12-20 | 複製 |\n"), ("| 日期 | 事件 |\n|---|---|\n", "| 2026-12-20 | 複製 |\n")):
            self.assertIn("沒有填", self.gate(cells, head=head)[0], head)
        self.assertEqual(len(self.gate(row(cause=""), "| - | - | - | - | - |\n", row())), 1 + 1, "a row of dashes does not turn the row above it into a header")

    def test_ways_to_name_the_file(self):
        self.write("tests/test_unit.py", "")
        for check in ("`tests/test_unit.py`", "[單位測試](../tests/test_unit.py)", "新增 tests/test_unit.py，核對單位", "tests/test_unit.py::test_a", "./tests/test_unit.py"):
            self.assertEqual(self.gate(row(), row(check=check)), [], check)

    def test_a_workflow_file_counts_and_a_settings_file_does_not(self):
        self.write(".github/workflows/unit.yml", "name: unit\n")
        self.write("package.json", "{}\n")
        self.assertEqual(self.gate(row(), row(check=".github/workflows/unit.yml")), [])
        self.assertEqual(len(self.gate(row(), row(check="package.json"))), 1)

    def test_a_folder_a_document_or_an_outside_file_is_not_a_check(self):
        self.write("tests/test_unit.py", "")
        self.write("README.md", "# x\n")
        outside = Path(self._td.name).resolve().parent / "outside-check.py"
        outside.write_text("", encoding="utf-8")
        self.addCleanup(outside.unlink)
        for check in ("tests", "README.md", "docs/error-log.md", "../outside-check.py", str(outside)):
            self.assertEqual(len(self.gate(row(), row(check=check))), 1, check)

    def test_same_category_ignores_spacing_bold_and_case(self):
        self.assertEqual(len(self.gate(row(category="API 錯誤"), row(category="**api錯誤**"))), 1)

    def test_examples_and_escaped_pipes_are_read_as_written(self):
        self.assertEqual(self.gate("\n```markdown\n" + HEAD + row(cause="") + "```\n<!--\n" + HEAD + row(cause="") + "-->\n"), [])
        self.assertEqual(self.gate(row(trigger=r"輸入 a \| b")), [])

    def test_location_comes_from_project_yaml(self):
        self.write("project.yaml", "project: demo\ngates:\n  error_log: notes/mistakes.md\n")
        self.assertEqual(len(self.gate(row(cause=""), rel="notes/mistakes.md")), 1)
        self.write("notes/mistakes.md", HEAD)
        self.assertEqual(self.gate(row(cause="")), [], "the default location is not read when another one is set")
        self.write("project.yaml", "project: demo\ngates:\n  error_log: [a.md]\n")
        code, out = run_gate("--repo", self.repo, "--gate", "config")
        self.assertEqual((code, ids(out["config_findings"])), (1, {"CFG-BAD-TYPE"}))

    def test_runs_in_all_with_a_summary_line_and_a_log_record(self):
        self.write("docs/error-log.md", HEAD + row() + row())
        summary, log = self.repo / "out/s.md", self.repo / "out/l.jsonl"
        code, out = run_gate("--repo", self.repo, "--gate", "all", "--summary-md", summary, "--log-jsonl", log)
        self.assertEqual((code, ids(out["gate_d"])), (1, {ID}))
        self.assertIn("| 錯誤紀錄 | 未通過 |", summary.read_text(encoding="utf-8"))
        records = [r for r in map(json.loads, log.read_text(encoding="utf-8").splitlines()) if r["gate"] == "4"]
        self.assertEqual([(r["check_id"], r["result"]) for r in records], [(ID, "catch")])
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "4")[1]["gate_d"], out["gate_d"])

    def test_one_check_id_and_the_starter_log_is_ready_to_fill(self):
        self.assertEqual([cid for cid, (gate, _) in pm_gate.CHECKS.items() if gate == "4"], [ID])
        text = (ROOT / "starter-template/docs/error-log.md").read_text(encoding="utf-8")
        self.assertEqual(self.gate(head=text), [])
        self.assertEqual(self.gate(row(), head=text), [])
        self.assertEqual(len(self.gate(row(cause=""), head=text)), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
