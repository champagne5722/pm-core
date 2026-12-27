"""Gate 4: weekly anti-rot health audit."""
import datetime as dt
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import ROOT, run_cli

import weekly_audit as wa

NOW = dt.datetime(2026, 12, 26, tzinfo=dt.timezone.utc)


def rec(days_ago, **fields):
    return {"ts": (NOW - dt.timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ"), **fields}


def run_audit(rows, window_days=28):
    records = []
    for r in rows:
        r = dict(r)
        r["_ts"] = wa.parse_ts(r["ts"])
        records.append(r)
    return wa.audit(records, NOW, window_days)


SAMPLE = [
    # Useful check: 3 catches, 1 later judged a false positive.
    rec(40, check_id="GATE-A-NO-METRIC", result="pass"),
    rec(20, check_id="GATE-A-NO-METRIC", result="catch", change="refs/pull/1/merge"),
    rec(12, check_id="GATE-A-NO-METRIC", result="catch", change="refs/pull/2/merge"),
    rec(5, check_id="GATE-A-NO-METRIC", result="catch", change="refs/pull/3/merge"),
    rec(4, check_id="GATE-A-NO-METRIC", result="false_positive", change="refs/pull/4/merge"),
    # Dead check: observed for the whole window, never caught anything.
    rec(35, check_id="GATE-B-SCRATCH-TRACKED", result="pass"),
    rec(10, check_id="GATE-B-SCRATCH-TRACKED", result="pass"),
    # Noisy check: more false positives than real catches.
    rec(9, check_id="GATE-C-NO-DIAGRAM", result="catch", change="refs/pull/5/merge"),
    rec(8, check_id="GATE-C-NO-DIAGRAM", result="catch", change="refs/pull/6/merge"),
    rec(8, check_id="GATE-C-NO-DIAGRAM", result="catch", change="refs/pull/7/merge"),
    rec(7, check_id="GATE-C-NO-DIAGRAM", result="false_positive", change="refs/pull/8/merge"),
    rec(7, check_id="GATE-C-NO-DIAGRAM", result="false_positive", change="refs/pull/9/merge"),
    # New check: only 3 days of history, zero catches so far.
    rec(3, check_id="GATE-A-P3-NO-EXTERNAL", result="pass"),
    # Other categories.
    rec(6, check_id="GATE-A-P2-NO-RISK-TIER", result="catch", change="refs/pull/10/merge"),
    rec(6, check_id="GATE-A-TRIANGLE-INVALIDATED", result="catch", change="refs/pull/11/merge"),
    rec(6, check_id="GATE-A-P3-EXTERNAL-INCOMPLETE", result="catch", change="refs/pull/12/merge"),
    # Decision-maker interruptions.
    rec(11, event="spec", spec="a.md", risk_tier="value", escalated=True),
    rec(10, event="spec", spec="a.md", risk_tier="value", escalated=True),  # rerun of the same spec
    rec(9, event="spec", spec="b.md", risk_tier="viability-irreversible", escalated=True),
    rec(8, event="spec", spec="c.md", risk_tier="feasibility", escalated=True),
    rec(8, event="spec", spec="d.md", risk_tier="usability-routine", escalated=False),
    rec(3, escalated=True, risk_tier="usability-routine"),
    rec(3, escalated=True, risk_tier="usability-routine"),
    rec(3, escalated=True),
    # Outside the window: must not count.
    rec(60, check_id="GATE-A-P1-NO-BOUNDARY", result="catch", change="refs/pull/13/merge"),
    rec(60, escalated=True, risk_tier="value"),
]


class TestAudit(unittest.TestCase):
    def setUp(self):
        self.rep = run_audit(SAMPLE)

    def check(self, cid):
        return next(c for c in self.rep["checks"] if c["check_id"] == cid)

    def test_three_p_failure_distribution(self):
        self.assertEqual(self.rep["failure_distribution"], {"P1": 3, "P2": 1, "P3-internal": 1, "P3-external": 1, "report": 3, "other": 0})

    def test_per_check_roi(self):
        c = self.check("GATE-A-NO-METRIC")
        self.assertEqual((c["catches"], c["false_positives"], c["real_catches"], c["net_value"]), (3, 1, 2, 1))
        c = self.check("GATE-C-NO-DIAGRAM")
        self.assertEqual((c["catches"], c["false_positives"], c["real_catches"], c["net_value"]), (3, 2, 1, -1))
        self.assertNotIn("GATE-A-P1-NO-BOUNDARY", [c["check_id"] for c in self.rep["checks"]], "records outside the window are excluded")

    def test_attention_bill_groups_by_tier_and_flags_low_risk_over_escalation(self):
        bill = self.rep["attention_bill"]
        self.assertEqual(bill["by_tier"], {
            "feasibility": 1, "usability-routine": 2, "usability-new-flow": 0, "value": 1, "viability-irreversible": 1, "未分級": 1,
        })
        self.assertEqual(bill["total"], 6)
        self.assertEqual(bill["low_risk_over_escalations"], {"feasibility": 1, "usability-routine": 2})

    def test_zero_catch_over_full_window_is_pruning_candidate(self):
        cand = {p["check_id"]: p for p in self.rep["pruning_candidates"]}
        self.assertIn("GATE-B-SCRATCH-TRACKED", cand)
        self.assertEqual(cand["GATE-B-SCRATCH-TRACKED"]["advice"], "建議檢討移除或合併")
        self.assertIn("28 天", cand["GATE-B-SCRATCH-TRACKED"]["reason"])

    def test_false_positives_above_real_catches_is_pruning_candidate(self):
        cand = {p["check_id"]: p for p in self.rep["pruning_candidates"]}
        self.assertIn("GATE-C-NO-DIAGRAM", cand)
        self.assertIn("誤判", cand["GATE-C-NO-DIAGRAM"]["reason"])

    def test_useful_and_too_new_checks_are_not_pruning_candidates(self):
        cand = {p["check_id"] for p in self.rep["pruning_candidates"]}
        self.assertNotIn("GATE-A-NO-METRIC", cand)
        self.assertNotIn("GATE-A-P3-NO-EXTERNAL", cand, "3 days of history is not a full window")
        self.assertFalse(self.check("GATE-A-P3-NO-EXTERNAL")["observed_full_window"])

    def test_mistakes_are_kept_in_the_error_log_of_the_project_only(self):
        rep = run_audit([rec(d, result="error", error_class="報告金額單位寫錯", category="report") for d in (9, 2)])
        self.assertNotIn("hardening_candidates", rep)
        self.assertEqual(rep["failure_distribution"]["report"], 0, "gate 4 is the one place that counts mistakes")
        self.assertNotIn("硬閘門", wa.render_md(rep))
        for rel in ("README.md", "docs/workflow.md", "pm-gate/bin/weekly_audit.py"):
            self.assertNotIn("error_class", (ROOT / rel).read_text(encoding="utf-8"), rel)

    def test_window_days_changes_the_verdict(self):
        rep = run_audit(SAMPLE, window_days=7)
        self.assertEqual(rep["failure_distribution"]["P1"], 1)
        rep = run_audit(SAMPLE, window_days=90)
        self.assertIn("GATE-A-P1-NO-BOUNDARY", [c["check_id"] for c in rep["checks"]])

    def test_category_is_derived_from_check_id(self):
        expected = {
            "GATE-A-P1-NO-GUARDRAIL": "P1", "GATE-A-NO-METRIC": "P1", "GATE-A-P2-NO-DECISION-APPROVAL": "P2",
            "GATE-A-MISSING-BASIS": "P3-internal", "GATE-A-P3-NO-INTERNAL-BASIS": "P3-internal",
            "GATE-A-P3-NO-EXTERNAL": "P3-external", "GATE-C-SELF-REVIEW": "report", "GATE-B-BROKEN-LINK": "other", "": "other",
        }
        for cid, cat in expected.items():
            self.assertEqual(wa.category_of({"check_id": cid}), cat, cid)
        self.assertEqual(wa.category_of({"check_id": "GATE-B-X", "category": "P2"}), "P2")


def delivery(days_ago, name, builder="Claude Opus", reviewer="Gemini Pro", numbers=(1, 0, 2, 0), passed=True, **extra):
    keys = ("confusion_count", "user_caught_count", "intervention_rounds", "unclear_points")
    return rec(days_ago, event="delivery", project="demo", delivery=name, builder=builder, reviewer=reviewer, passed=passed, **dict(zip(keys, numbers)), **extra)


class TestModelSplitAndWeeklyNumbers(unittest.TestCase):
    def test_each_delivery_counts_once_with_its_latest_record(self):
        rep = run_audit([
            delivery(3, "a.md", reviewer="", numbers=(9, 9, 9, None)),
            delivery(2, "a.md"),
            delivery(1, "b.md", numbers=(0, 1, 3, None)),
            delivery(9, "old.md", numbers=(50, 50, 50, 50)),  # inside the audit window, but not this week
        ])
        week = rep["weekly_numbers"]
        self.assertEqual(week["deliveries"], 2)
        self.assertEqual(week["totals"], {"confusion_count": 1, "user_caught_count": 1, "intervention_rounds": 5, "unclear_points": 0, "traced_items": 0, "design_items": 0})
        self.assertEqual(week["unfilled"], {"confusion_count": 0, "user_caught_count": 0, "intervention_rounds": 0, "unclear_points": 1, "traced_items": 2, "design_items": 2})
        self.assertEqual(sum(m["count"] for m in rep["model_split"]), 3)

    def test_only_a_change_that_passed_is_a_delivery(self):
        old = delivery(1, "old.md")
        del old["passed"]
        rep = run_audit([delivery(3, "a.md", passed=False, numbers=(9, 9, 9, 9)), delivery(1, "a.md"),  # blocked first, passed in the end
                         delivery(3, "b.md"), delivery(1, "b.md", passed=False),  # a later push has not passed yet
                         delivery(1, "c.md", reviewer="", passed=False), old])
        self.assertEqual((rep["weekly_numbers"]["deliveries"], rep["weekly_numbers"]["totals"]["confusion_count"]), (1, 1))
        self.assertEqual([(m["reviewer"], m["count"]) for m in rep["model_split"]], [("Gemini Pro", 1)])
        self.assertIn("只算檢查通過的", wa.render_md(rep))

    def test_same_path_in_two_repos_is_two_deliveries(self):
        rep = run_audit([delivery(1, "refs/pull/7/merge", repo="a/x"), delivery(1, "refs/pull/7/merge", repo="a/y")])
        self.assertEqual(rep["weekly_numbers"]["deliveries"], 2)

    def test_one_pr_is_counted_by_its_newest_check_and_two_prs_are_never_merged(self):
        one, two = {"change": "refs/pull/7/merge"}, {"change": "refs/pull/8/merge"}
        small = lambda days, pr: rec(days, event="small_fix", project="demo", delivery=pr["change"], passed=True, **pr)
        for name, rows, want in (
            ("a small fix that grew into a delivery", [small(3, one), delivery(1, "a.md", **one)], (1, 0)),
            ("a delivery that shrank to a small fix", [delivery(3, "a.md", **one), small(1, one)], (0, 1)),
            ("two PRs that update the same file", [delivery(3, "a.md", **one), delivery(1, "a.md", **two)], (2, 0)),
            ("two files in one PR", [delivery(1, "a.md", **one), delivery(1, "b.md", **one)], (2, 0)),
            ("the same PR checked twice", [delivery(2, "a.md", **one), delivery(1, "a.md", **one)], (1, 0)),
            ("the description first, a file later", [delivery(2, one["change"], **one), delivery(1, "a.md", **one)], (1, 0)),
            ("blocked again after it passed", [delivery(2, "a.md", **one), delivery(1, "a.md", passed=False, **one)], (0, 0)),
        ):
            rep = run_audit(rows)
            week = rep["weekly_numbers"]
            self.assertEqual((week["deliveries"], week["small_fixes"]), want, name)
            self.assertEqual(sum(m["count"] for m in rep["model_split"]), want[0], name)

    def test_whether_another_vendor_reviewed(self):
        for builder, reviewer, verdict in (
            ("Claude Opus 5", "Gemini 3 Pro", "是"), ("GPT-5 Codex", "claude-sonnet", "是"),
            ("Claude Opus 5", "Claude Sonnet 5", "否"), ("model-x", "Model X", "否"),
            ("Claude Opus 5", "", "沒有審查者"), ("Claude Opus 5", "產品負責人", "無法判斷"), ("", "Gemini", "無法判斷"),
            ("Claude 與 Gemini", "GPT", "無法判斷"), ("Claude 與 Gemini", "Gemini", "否"),
        ):
            row = run_audit([delivery(1, "a.md", builder=builder, reviewer=reviewer)])["model_split"][0]
            self.assertEqual(row["other_vendor"], verdict, (builder, reviewer))

    def test_the_vendor_table_is_written_once(self):
        written = [p.name for p in (ROOT / "pm-gate/bin").glob("*.py") if "sonnet" in p.read_text(encoding="utf-8").lower()]
        self.assertEqual(written, ["pm_gate.py"])

    def test_traced_design_items_are_added_up(self):
        week = run_audit([delivery(1, "a.md", traced_items=11, design_items=12), delivery(1, "b.md", traced_items=3, design_items=3), delivery(1, "c.md")])["weekly_numbers"]
        self.assertEqual((week["totals"]["traced_items"], week["totals"]["design_items"], week["unfilled"]["design_items"]), (14, 15, 1))

    def test_small_fixes_are_counted_once_per_pr_and_are_not_deliveries(self):
        small = lambda days, pr, passed=True: rec(days, event="small_fix", project="demo", delivery=pr, passed=passed)
        rep = run_audit([small(2, "refs/pull/1/merge"), small(1, "refs/pull/1/merge"), small(1, "refs/pull/2/merge"), small(20, "refs/pull/3/merge"),
                         small(3, "refs/pull/4/merge"), delivery(1, "refs/pull/4/merge"), delivery(3, "refs/pull/5/merge"), small(1, "refs/pull/5/merge"),
                         small(1, "refs/pull/6/merge", passed=False)])
        self.assertEqual((rep["weekly_numbers"]["small_fixes"], rep["weekly_numbers"]["deliveries"]), (3, 1), "the newest record says what the PR is")
        self.assertEqual(sum(m["count"] for m in rep["model_split"]), 1)
        self.assertIn("小修 3 件", wa.render_md(rep))


class TestCatchesPerPullRequest(unittest.TestCase):
    ID = "GATE-C-NO-BLIND-REVIEW"

    def row(self, *records):
        rep = run_audit(records)
        return rep, next(c for c in rep["checks"] if c["check_id"] == self.ID)

    def test_waiting_for_a_review_is_not_a_catch(self):
        rep, check = self.row(*(rec(2, check_id=self.ID, result="waiting", change=f"refs/pull/{n}/merge") for n in range(3)))
        self.assertEqual((check["catches"], check["real_catches"], check["waiting"], rep["failure_distribution"]["report"]), (0, 0, 3, 0))
        rep, _ = self.row(rec(30, check_id=self.ID, result="pass"), rec(2, check_id=self.ID, result="waiting"))
        self.assertIn("另有 1 次是正常等待審查", rep["pruning_candidates"][0]["reason"])

    def test_one_pr_counts_once_per_check(self):
        same = [rec(d, check_id=self.ID, result="catch", project="p", change="refs/pull/1/merge") for d in (3, 2, 1)]
        rep, check = self.row(*same, rec(1, check_id=self.ID, result="catch", project="p", change="refs/pull/2/merge"),
                              rec(1, check_id="GATE-A-NO-METRIC", result="catch", project="p", change="refs/pull/1/merge"))
        self.assertEqual((check["catches"], rep["failure_distribution"]["report"], rep["failure_distribution"]["P1"]), (2, 2, 1))
        _, check = self.row(*({**same[0], "repo": r} for r in ("a/x", "a/y")))
        self.assertEqual(check["catches"], 2, "the same number in two repos")

    def test_records_without_a_pr_are_listed_apart_and_never_counted(self):
        old = [rec(d, check_id=self.ID, result="catch", items={"建置者": "catch", "審查結論": "pass"}) for d in (3, 2, 1)]
        rep, check = self.row(*old, rec(1, check_id=self.ID, result="catch", change="refs/pull/1/merge", items={"建置者": "catch", "審查結論": "pass"}),
                              rec(1, check_id="HANDOFF-STALE", result="catch"), rec(1, check_id="HANDOFF-STALE", result="catch"),
                              rec(1, check_id=self.ID, result="false_positive"))
        self.assertEqual((check["catches"], check["false_positives"], rep["failure_distribution"]["report"], rep["failure_distribution"]["other"]), (1, 0, 1, 0))
        self.assertEqual({i["item"]: i["catches"] for i in check["items"]}, {"建置者": 1, "審查結論": 0})
        text = wa.render_md(rep)
        self.assertIn("無法歸到合併請求的舊紀錄 3 筆，不計入攔截", text)
        self.assertIn("交接白板的攔截 2 筆", text)
        self.assertIn("沒有寫 PR 編號的誤判 1 筆，不計入誤判", text)
        self.assertNotIn("無法歸到合併請求", wa.render_md(run_audit([rec(1, check_id=self.ID, result="catch", change="refs/pull/1/merge")])))

    def test_a_check_with_uncounted_catches_is_not_proposed_for_removal(self):
        for cid in (self.ID, "HANDOFF-STALE"):
            rep = run_audit([rec(30, check_id=cid, result="pass"), rec(2, check_id=cid, result="catch")])
            self.assertEqual(rep["pruning_candidates"], [], f"{cid} did catch something")
        rows = [rec(3, check_id=self.ID, result=r, change=f"refs/pull/{n}/merge") for n in (1, 2) for r in ("catch", "false_positive")]
        self.assertEqual(len(run_audit(rows)["pruning_candidates"]), 1)
        old = [rec(3, check_id=self.ID, result="catch") for _ in range(2)]
        self.assertEqual(run_audit(rows + old)["pruning_candidates"], [], "the uncounted ones may be real")

    def test_one_false_block_noted_twice_counts_once(self):
        _, check = self.row(*(rec(d, check_id=self.ID, result=r, change="refs/pull/1/merge") for d in (3, 2) for r in ("catch", "false_positive")))
        self.assertEqual((check["catches"], check["false_positives"]), (1, 1))

    def test_two_specs_in_one_pr_are_two_interruptions_and_one_catch(self):
        one = dict(check_id="GATE-A-NO-METRIC", result="catch", project="p", change="refs/pull/1/merge", escalated=True, risk_tier="value")
        rep = run_audit([rec(3, spec="docs/specs/a.md", **one), rec(3, spec="docs/specs/b.md", **one), rec(1, spec="docs/specs/b.md", **one)])
        self.assertEqual((rep["attention_bill"]["total"], rep["checks"][0]["catches"], rep["failure_distribution"]["P1"]), (2, 1, 1))
        rep = run_audit([rec(d, **one) for d in (3, 2, 1)])
        self.assertEqual(rep["attention_bill"]["total"], 1, "without a spec, a repeated catch is the same interruption")


class TestItemsOfASharedId(unittest.TestCase):
    ID = "GATE-A-P1-NO-BOUNDARY"

    def rec(self, days, pr=1, **items):
        result = next((r for r in ("catch", "false_positive") if r in items.values()), "pass")
        return rec(days, check_id=self.ID, result=result, project="p", change=f"refs/pull/{pr}/merge", items=items)

    def test_each_item_gets_its_own_advice(self):
        rep = run_audit([self.rec(30, 1, 不做範圍="pass", 止損線="pass", 反例="pass"), self.rec(5, 2, 不做範圍="catch", 止損線="pass", 反例="catch"),
                         self.rec(4, 2, 不做範圍="catch", 止損線="pass", 反例="pass"), self.rec(3, 3, 不做範圍="pass", 止損線="pass", 反例="false_positive"),
                         self.rec(2, 4, 不做範圍="catch", 止損線="pass", 反例="pass", 新的="pass")])
        check = rep["checks"][0]
        self.assertEqual((rep["check_total"], check["catches"]), (1, 2), "items are not extra checks")
        self.assertEqual({i["item"]: (i["catches"], i["net_value"]) for i in check["items"]}, {"不做範圍": (2, 2), "止損線": (0, 0), "反例": (1, -1), "新的": (0, 0)})
        self.assertEqual([(p["check_id"], p["item"]) for p in rep["pruning_candidates"]], [(self.ID, "反例"), (self.ID, "止損線")], "a new item is too young to judge")
        text = wa.render_md(rep)
        self.assertIn(f"| {self.ID}（止損線） | 整個 28 天區間真攔截 0 次 | 建議檢討移除或合併 |", text)
        self.assertIn("| 其中：不做範圍 | 2 |", text)

    def test_one_pr_that_is_caught_for_two_reasons_counts_for_both(self):
        rep = run_audit([self.rec(5, 1, 不做範圍="catch", 止損線="pass"), self.rec(4, 1, 不做範圍="catch", 止損線="catch")])
        self.assertEqual((rep["checks"][0]["catches"], [i["catches"] for i in rep["checks"][0]["items"]]), (1, [1, 1]))

    def test_items_add_up_to_the_total_or_the_page_says_why(self):
        unnamed = rec(6, check_id=self.ID, result="catch", project="p", change="refs/pull/9/merge")
        rep = run_audit([self.rec(5, 1, 不做範圍="catch", 止損線="pass"), self.rec(4, 2, 不做範圍="pass", 止損線="catch"), unnamed])
        text = wa.render_md(rep)
        self.assertIn(f"| {self.ID} | 3 |", text)
        self.assertIn("| 其中：沒有記下是哪一種 | 1 |", text)
        self.assertNotIn("子項加總比總數多", text)
        text = wa.render_md(run_audit([self.rec(5, 1, 不做範圍="catch", 止損線="catch"), self.rec(4, 2, 不做範圍="catch", 止損線="pass")]))
        self.assertNotIn("沒有記下是哪一種", text)
        self.assertIn(f"子項加總比總數多：{self.ID} 多 1 次。同一個 PR 被幾種檢查攔下時，每一種各算一次。", text)

    def test_an_id_that_never_caught_anything_is_proposed_once(self):
        rep = run_audit([self.rec(d, 1, 不做範圍="pass", 止損線="pass") for d in (30, 2)] + [rec(2, check_id="GATE-A-NO-METRIC", result="catch", items="壞掉的值")])
        self.assertEqual([(p["check_id"], p.get("item")) for p in rep["pruning_candidates"]], [(self.ID, None)])


class TestProposals(unittest.TestCase):
    def test_test_data_gives_exactly_one_removal_proposal(self):
        rows = [rec(d, check_id="GATE-B-SCRATCH-TRACKED", result="pass") for d in (29, 21, 14, 7, 1)]
        rows += [rec(d, check_id="GATE-A-NO-METRIC", result=r) for d, r in ((29, "pass"), (3, "catch"))]
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "log.jsonl"
            path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
            text = run_cli("weekly_audit.py", "--input", path, "--now", NOW.isoformat()).stdout
        self.assertEqual([l for l in text.splitlines() if "建議檢討移除或合併" in l],
                         ["| GATE-B-SCRATCH-TRACKED | 整個 28 天區間真攔截 0 次 | 建議檢討移除或合併 |"])

    def test_test_data_with_more_false_blocks_than_real_ones_gives_a_proposal(self):
        row = lambda n, result, cid="GATE-C-NO-DIAGRAM": rec(5, repo="acme-org/shop", check_id=cid, result=result, change=f"refs/pull/{n}/merge")
        rows = [row(n, "catch") for n in (1, 1, 2, 3)] + [row(n, "false_positive") for n in (1, 2)]
        rows += [row(n, "catch", "GATE-A-NO-METRIC") for n in (1, 2)] + [row(1, "false_positive", "GATE-A-NO-METRIC")]  # as many false as real: stays
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "log.jsonl"
            path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
            text = run_cli("weekly_audit.py", "--input", path, "--now", NOW.isoformat()).stdout
        self.assertEqual([l for l in text.splitlines() if "建議檢討移除或合併" in l],
                         ["| GATE-C-NO-DIAGRAM | 誤判 2 次多於真攔截 1 次 | 建議檢討移除或合併 |"])

    def test_the_command_in_the_readme_records_a_false_block(self):
        command = next(l for l in (ROOT / "README.md").read_text(encoding="utf-8").splitlines() if l.startswith("echo '") and "false_positive" in l)
        with tempfile.TemporaryDirectory() as td:
            subprocess.run(["sh", "-c", command], cwd=td, check=True)
            rep = json.loads(run_cli("weekly_audit.py", "--input", Path(td) / "manual.jsonl", "--now", NOW.isoformat(), "--json").stdout)
        self.assertEqual([(c["check_id"], c["false_positives"]) for c in rep["checks"]], [("GATE-C-NO-DIAGRAM", 1)])


class TestApprovalsInThePrText(unittest.TestCase):
    """An approval in the PR text may be the one that a change to the gate settings always needs."""

    def bill(self, tier="feasibility", spec="refs/pull/7/merge", **extra):
        rep = run_audit([rec(d, event="spec", spec=spec, risk_tier=tier, escalated=True, change="refs/pull/7/merge", **extra) for d in (2, 1)])
        return rep["attention_bill"], wa.render_md(rep)

    def test_a_required_approval_is_not_an_over_escalation(self):
        bill, text = self.bill(settings_changed=True)
        self.assertEqual((bill["total"], bill["low_risk_over_escalations"], bill["unknown"]), (0, {}, 0))
        self.assertNotIn("低風險過度升級", text)
        self.assertIn("改到把關設定時規則要求的核准不算在內", text)

    def test_an_approval_nobody_required_still_is(self):
        self.assertEqual(self.bill(settings_changed=False)[0]["low_risk_over_escalations"], {"feasibility": 1})
        self.assertEqual(self.bill(spec="docs/specs/a.md")[0]["low_risk_over_escalations"], {"feasibility": 1}, "a spec file holds its own approval")

    def test_a_high_risk_spec_needs_its_own_approval(self):
        self.assertEqual(self.bill("value", settings_changed=True)[0]["total"], 1)

    def test_unknown_is_said_and_not_counted(self):
        bill, text = self.bill()
        self.assertEqual((bill["total"], bill["unknown"]), (0, 1))
        self.assertIn("另有 1 份", text)


class TestCli(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.path = Path(self._td.name) / "log.jsonl"
        lines = [json.dumps(r, ensure_ascii=False) for r in SAMPLE] + ["not json", json.dumps({"result": "catch"}), ""]
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_markdown_report_is_traditional_chinese_without_emoji(self):
        p = run_cli("weekly_audit.py", "--input", self.path, "--now", "2026-12-26T00:00:00Z")
        self.assertEqual(p.returncode, 0, p.stderr)
        for heading in ("三個 P 的失敗分布", "每項檢查的投資報酬", "決策者注意力帳單", "模型分工", "四項個人目標", "自動修剪候選",
                        "建議檢討移除或合併", "低風險過度升級", "略過 2 行"):
            self.assertIn(heading, p.stdout)
        self.assertIsNone(re.search("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF]", p.stdout))

    def test_json_output_via_both_flags(self):
        a = run_cli("weekly_audit.py", "--input", self.path, "--now", "2026-12-26T00:00:00Z", "--json")
        b = run_cli("weekly_audit.py", "--input", self.path, "--now", "2026-12-26T00:00:00Z", "--format", "json", "--window-days", "28")
        self.assertEqual(json.loads(a.stdout), json.loads(b.stdout))
        self.assertEqual(json.loads(a.stdout)["window"]["skipped_lines"], 2)

    def test_missing_input_exits_2(self):
        self.assertEqual(run_cli("weekly_audit.py", "--input", self.path.with_name("nope.jsonl")).returncode, 2)

    def test_empty_log_still_renders(self):
        self.path.write_text("", encoding="utf-8")
        p = run_cli("weekly_audit.py", "--input", self.path)
        self.assertEqual(p.returncode, 0)
        self.assertIn("沒有修剪候選", p.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
