"""Gate 4: a mistake that happens again must leave a check behind. The first time is only recorded."""
import json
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
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "d")[1]["gate_d"], out["gate_d"])

    def test_one_check_id_and_the_starter_log_is_ready_to_fill(self):
        self.assertEqual([cid for cid, (gate, _) in pm_gate.CHECKS.items() if gate == "4"], [ID])
        text = (ROOT / "starter-template/docs/error-log.md").read_text(encoding="utf-8")
        self.assertEqual(self.gate(head=text), [])
        self.assertEqual(self.gate(row(), head=text), [])
        self.assertEqual(len(self.gate(row(cause=""), head=text)), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
