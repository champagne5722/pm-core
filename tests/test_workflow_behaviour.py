"""The workflow templates, run step by step against a fake GitHub: what lets a PR merge, and what blocks it."""
import base64
import io
import json
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from helpers import CLOSING, ROOT, VERDICT, init_repo, lock, spec_text
from workflow_runner import Job, starts

import weekly_audit

CI = ROOT / "starter-template/.github/workflows"
GATE, RERUN, HANDOFF = CI / "pm-gate.yml", CI / "pm-gate-review.yml", CI / "pm-handoff-gate.yml"
BODY = ("- 規格：docs/specs/checkout.md\n- 建置者：model-alpha-1\n\n## 證據對照\n\n| 完成聲明 | 證據 |\n| --- | --- |\n| 步驟減為 3 步 | 測試紀錄第 12 筆 |\n\n"
        "- 缺口：無\n" + CLOSING)
BOT = "github-actions[bot]"


class WorkflowCase(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(shutil.which("node"), "這組測試要用 node 執行流程範本裡的程式")
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = Path(td.name).resolve()
        self.origin = init_repo(self.base / "origin")
        self.git("config", "uploadpack.allowAnySHA1InWant", "true")
        for src in (ROOT / "starter-template").rglob("*"):
            if src.is_file():
                self.write(src.relative_to(ROOT / "starter-template").as_posix(), src.read_text(encoding="utf-8").replace("__PROJECT_NAME__", "shop"))
        self.write("docs/glossary.md", "# 術語表\n")
        self.main = self.commit()

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
                              cwd=self.origin, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, rel, text):
        path = self.origin / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "x")
        return self.git("rev-parse", "HEAD")


class PullRequestCase(WorkflowCase):
    """A PR with a complete spec and description. Events start the workflows that listen to them, as GitHub does."""

    def setUp(self):
        super().setUp()
        self.write("docs/specs/checkout.md", spec_text(basis="[術語表](../glossary.md)"))
        lock(self.origin, "docs/specs/checkout.md")
        self.state = {"pull": {"body": BODY, "head": {"sha": self.commit()}}, "reviews": [], "permissions": {"owner": "write"}, "comments": [], "runs": [], "artifacts": {}}
        self.kept = []
        self.draft = False
        self.jobs = []
        self.checks = []  # (workflow, name of the check, commit, result)

    @property
    def sha(self):
        return self.state["pull"]["head"]["sha"]

    def job(self, workflow, event, base="main", sender="owner"):
        pull = {"number": 7, "draft": self.draft, "base": {"sha": self.main, "ref": base}, "head": {"sha": self.sha}}
        payload = {"pull_request": pull, "repository": {"default_branch": "main"}, "sender": {"login": sender}}
        self.jobs.append(Job(workflow, self.base / "runner", self.origin, self.state, event, payload, actor=sender))
        return self.jobs[-1]

    def check(self, run_id):
        """One attempt of the PR check. GitHub drops the artifacts of the attempt before it."""
        job = self.job(GATE, "pull_request")
        result = job.run()
        self.checks.append((GATE, job.name, self.sha, result))
        self.state["artifacts"][str(run_id)] = []
        for name, text in job.artifacts.items():
            packed = io.BytesIO()
            with zipfile.ZipFile(packed, "w") as z:
                z.writestr("pm-gate-events.jsonl", text)
            self.state["artifacts"][str(run_id)].append({"id": 100 + len(self.jobs), "name": name, "expired": False, "zip": base64.b64encode(packed.getvalue()).decode()})
        return result

    def records(self):
        """What the weekly audit can still download, as (check id, result) pairs and as an audit."""
        texts = list(self.kept)
        for found in self.state["artifacts"].values():
            texts += [zipfile.ZipFile(io.BytesIO(base64.b64decode(a["zip"]))).read("pm-gate-events.jsonl").decode() for a in found]
        records, _ = weekly_audit.load_records("\n".join(texts))
        rows = weekly_audit.audit(records, max(r["_ts"] for r in records))["checks"]
        return next(c for c in rows if c["check_id"] == "GATE-C-NO-BLIND-REVIEW")

    def pull_request_event(self, action="synchronize", base="main"):
        """The result of the PR check, or None when no check was started."""
        self.assertFalse(starts(RERUN, "pull_request", action, base))
        if not starts(GATE, "pull_request", action, base):
            return None
        result = self.check(len(self.state["runs"]) + 1)
        self.state["runs"].append({"id": len(self.state["runs"]) + 1, "event": "pull_request", "head_sha": self.sha, "status": "completed",
                                   "conclusion": result, "path": ".github/workflows/pm-gate.yml"})
        return result

    def review_event(self, verdict="通過", state="COMMENTED", login="owner"):
        """Submits a review and lets GitHub do what the workflow asked for. Returns the result of the rerun workflow."""
        self.state["reviews"].append({"body": VERDICT.replace("通過", verdict), "state": state, "commit_id": self.sha, "user": {"login": login},
                                      "submitted_at": f"2026-12-20T10:{len(self.state['reviews']):02}:00Z"})
        return self.after_review(sender=login)

    def after_review(self, action="submitted", sender="owner", base="main"):
        self.assertFalse(starts(GATE, "pull_request_review", action, base), "a second event would report a second check with the same name")
        self.assertTrue(starts(RERUN, "pull_request_review", action, base))
        job = self.job(RERUN, "pull_request_review", base, sender)
        result = job.run()
        self.checks.append((RERUN, job.name, self.sha, result))
        self.kept += job.artifacts.values()
        for run_id in self.state.pop("reruns", []):
            conclusion = self.check(run_id)
            next(r for r in self.state["runs"] if r["id"] == run_id)["conclusion"] = conclusion
        return result

    def mergeable(self):
        """GitHub's documented rule: of each workflow that reports the required check for this commit, the newest result counts. Skipped is passed."""
        newest = {workflow: result for workflow, name, sha, result in self.checks if name == "pm-gate" and sha == self.sha}
        return bool(newest) and all(result in ("success", "skipped") for result in newest.values())


class TestReviewUnlocksTheMerge(PullRequestCase):
    def test_a_passing_review_is_the_only_thing_needed_after_the_first_failure(self):
        self.assertEqual(self.pull_request_event(), "failure", "nobody has reviewed yet")
        self.assertIn("合併前檢查：未通過", (self.jobs[-1].tmp / "step-summary").read_text(encoding="utf-8"), "a fork PR has no comment, only this")
        self.assertFalse(self.mergeable())
        self.assertEqual(self.review_event(), "success")
        self.assertTrue(self.mergeable(), self.jobs[-1].log)
        comments = [c for c in self.state["comments"] if c["user"]["login"] == BOT]
        self.assertEqual(len(comments), 1, "one result comment, updated in place")
        self.assertIn("合併前檢查：通過", comments[0]["body"])

    def test_a_later_refusal_or_a_dismissal_locks_it_again(self):
        self.pull_request_event()
        self.review_event()
        self.review_event("不通過", state="CHANGES_REQUESTED")
        self.assertFalse(self.mergeable())
        self.state["reviews"][-1]["state"] = "DISMISSED"
        self.after_review("dismissed")
        self.assertFalse(self.mergeable(), "withdrawing the refusal does not bring the older pass back")
        self.review_event()
        self.assertTrue(self.mergeable())

    def test_a_rerun_does_not_lose_the_records_of_the_attempt_before(self):
        self.pull_request_event()
        self.review_event("不通過")
        self.review_event()
        row = self.records()
        self.assertEqual((row["waiting"], row["catches"], row["passes"]), (1, 1, 1))

    def test_a_review_by_an_outsider_changes_nothing(self):
        self.pull_request_event()
        self.state["permissions"]["reader"] = "read"
        for login in ("stranger", "reader"):
            self.assertEqual(self.review_event(login=login), "success")
            self.assertEqual(self.checks[-1][0], RERUN, "it uses up none of the 50 reruns")
        self.assertFalse(self.mergeable())
        self.review_event()
        self.assertTrue(self.mergeable())

    def test_an_outsider_cannot_cancel_the_rerun_that_a_review_waits_for(self):
        first, again, outsider = (self.job(RERUN, "pull_request_review", sender=who) for who in ("owner", "owner", "stranger"))
        self.assertTrue(first.cancels)
        self.assertEqual(first.group, again.group, "a newer review by the same account replaces the wait of the older one")
        self.assertNotEqual(first.group, outsider.group)
        check = self.job(GATE, "pull_request")
        self.assertTrue(check.cancels)
        self.assertNotIn(check.group, (first.group, outsider.group))

    def test_a_pass_is_only_given_for_the_main_branch(self):
        self.assertIsNone(self.pull_request_event("opened", base="feature-x"), "a pass on this commit would also open the main branch")
        self.assertEqual(self.after_review(base="feature-x"), "skipped", "there is no check to rerun")
        self.assertFalse(self.mergeable())
        self.assertEqual(self.pull_request_event("edited"), "failure", "pointing the PR at the main branch starts the check")

    def test_every_change_of_the_pr_starts_the_check(self):
        for action in ("opened", "edited", "synchronize", "reopened", "ready_for_review"):
            self.assertTrue(starts(GATE, "pull_request", action, "main"), action)
        for action in ("submitted", "edited", "dismissed"):
            self.assertTrue(starts(RERUN, "pull_request_review", action, "main"), action)

    def test_a_review_sent_while_the_check_runs_waits_for_it(self):
        self.pull_request_event()
        done = self.state["runs"][0]
        self.state["moments"] = [[], [{**done, "status": "queued"}], [{**done, "status": "in_progress"}], [done]]
        self.assertEqual(self.review_event(), "success")
        self.assertTrue(self.mergeable())

    def test_a_rerun_lost_to_another_reviewer_waits_and_tries_again(self):
        self.pull_request_event()
        done = self.state["runs"][0]
        for status in ("queued", "in_progress"):
            self.state["overtaken"] = [[{**done, "status": status}], [{**done, "status": "in_progress"}], [done]]
            self.assertEqual(self.review_event(), "success", self.jobs[-1].log)
            self.assertTrue(self.mergeable())
        row = self.records()
        self.assertEqual((row["waiting"], row["passes"]), (1, 2), "the records of one attempt are kept once")

    def test_a_refused_rerun_does_not_copy_the_records(self):
        self.pull_request_event()
        self.state["rerun_error"] = "Resource not accessible by integration"
        self.assertEqual(self.review_event(), "failure")
        self.assertEqual(self.records()["waiting"], 1, "the first artifact is still there")

    def test_only_the_newest_run_of_this_commit_is_rerun(self):
        self.pull_request_event()
        self.pull_request_event()
        self.state["runs"].append({**self.state["runs"][0], "id": 9, "head_sha": "c" * 40})
        self.state["reruns"] = []
        self.job(RERUN, "pull_request_review").run()
        self.assertEqual(self.state["reruns"], [2])

    def test_a_new_commit_during_the_wait_is_left_to_its_own_check(self):
        self.pull_request_event()
        self.state["moments"] = [[{**self.state["runs"][0], "status": "in_progress"}]]
        self.state["heads"] = [self.sha, "d" * 40]
        self.assertEqual(self.job(RERUN, "pull_request_review").run(), "success")
        self.assertNotIn("reruns", self.state, "an old rerun would cancel the check of the new commit")

    def test_a_refused_rerun_fails_and_says_what_to_do(self):
        self.pull_request_event()
        self.state["rerun_error"] = "Resource not accessible by integration"
        self.assertEqual(self.review_event(), "failure")
        self.assertIn("編輯一次 PR 說明", self.jobs[-1].log)
        self.state["runs"] = []
        self.assertEqual(self.job(RERUN, "pull_request_review").run(), "failure", "no run ever appeared")


class TestPrCheckBehaviour(PullRequestCase):
    def test_a_draft_is_checked_like_any_other_pr(self):
        self.draft = True
        self.assertEqual(self.pull_request_event(), "failure")
        self.assertFalse(self.mergeable())

    def test_the_result_comes_from_the_gate(self):
        self.pull_request_event()
        self.review_event()
        self.write("notes.md", "[x](missing.md)\n")
        self.state["pull"]["head"]["sha"] = self.commit()
        self.pull_request_event()
        self.review_event()
        self.assertFalse(self.mergeable())
        self.assertIn("GATE-B-BROKEN-LINK", self.state["comments"][-1]["body"])

    def test_the_description_is_never_run_as_a_command(self):
        self.state["pull"]["body"] = BODY + "\n$(touch hacked) `touch hacked`\n"
        self.pull_request_event()
        self.assertFalse(list((self.base / "runner").rglob("hacked")))

    def test_events_are_kept_also_when_the_check_fails(self):
        self.pull_request_event()
        (name, text), = self.jobs[-1].artifacts.items()
        self.assertEqual(name, "pm-gate-events-1-1")
        row = next(r for r in map(json.loads, text.splitlines()) if r.get("check_id") == "GATE-C-NO-BLIND-REVIEW")
        self.assertEqual((row["result"], row["change"]), ("waiting", "refs/pull/7/merge"))

    def test_a_repeated_mistake_is_compared_with_the_main_branch(self):
        log = (self.origin / "docs/error-log.md").read_text(encoding="utf-8")
        row = "| 2026-12-20 | 單位寫錯 | 複製試算表 | 沒有標單位 | {} |\n"
        self.git("checkout", "-q", self.main)
        self.write("docs/error-log.md", log + row.format("只記錄"))
        self.write("tests/test_old.py", "")
        self.main = self.commit()
        other = row.replace("單位寫錯", "連結失效").format("只記錄")
        for check, ok in (("tests/test_old.py", False), ("tests/test_new.py", True), ("", True)):
            self.git("checkout", "-q", self.main)
            if not check:  # an old repeat is on the main branch already; this PR only records another first time
                self.write("docs/error-log.md", log + row.format("只記錄") + row.format("tests/test_old.py"))
                self.main = self.commit()
            self.write("docs/specs/checkout.md", spec_text(basis="[術語表](../glossary.md)"))
            lock(self.origin, "docs/specs/checkout.md")
            self.write("docs/error-log.md", log + row.format("只記錄") + row.format(check or "tests/test_old.py") + ("" if check else other))
            if check == "tests/test_new.py":
                self.write(check, "")
            self.state["pull"]["head"]["sha"] = self.commit()
            self.pull_request_event()
            self.review_event()
            self.assertEqual(self.mergeable(), ok, check + self.jobs[-1].log)


class TestHandoffBehaviour(WorkflowCase):
    BOARD = "狀態：待評估 2026-12-20 18:30\n目標與三個 P：P1 完成率 >= 92%；P2 三步內結帳；P3 docs/a.md\n已定案決定：無\n下一步：補規格\n"

    def run_job(self, event="issues", comments=(), actor="someone", body=BOARD, created_at="2026-12-20T01:00:00Z", **issue):
        self.state = {"issue": {"body": body, "created_at": created_at}, "comments": [{"id": i, "user": {"login": who}, "body": text[0] if text else "x", "created_at": at} for i, (who, at, *text) in enumerate(comments, 1)]}
        return Job(HANDOFF, self.base / "runner", self.origin, self.state, event, {"issue": {"number": 3, **issue}}, actor).run()

    def test_utc_comments_are_compared_with_the_local_board_to_the_minute(self):
        self.assertEqual(self.run_job(), "success")
        self.assertEqual(self.run_job(comments=[("owner", "2026-12-20T10:30:00Z")]), "success", "18:30 in Taipei")
        self.assertEqual(self.run_job(comments=[("owner", "2026-12-20T10:31:00Z")]), "failure")
        self.assertIn("2026-12-20 18:31", self.state["comments"][-1]["body"])
        self.assertEqual(self.run_job(comments=[("owner", "2026-12-20T10:31:00Z"), ("owner", "2026-12-19T01:00:00Z")]), "failure", "the newest one counts")
        self.assertEqual(self.run_job(comments=[("owner", "2026-12-19T16:05:00Z")], body=self.BOARD.replace("2026-12-20 18:30", "2026-12-20 00:04")), "failure")
        self.assertIn("狀態：待評估 2026-12-20 00:05\n", self.state["comments"][-1]["body"], "midnight is 00, never 24")

    def test_only_its_own_result_comment_is_not_news(self):
        result, late = "<!-- pm-handoff-gate -->\n## 交接白板檢查：未通過\n", "2026-12-21T10:31:00Z"
        self.assertEqual(self.run_job(comments=[(BOT, late, result)]), "success")
        for who, text in (("owner", result), ("owner", f"結論改了\n\n{result}"), ("agent[bot]", result), (BOT, "每日彙整：需求改了"), (BOT, f"> {result}")):
            self.assertEqual(self.run_job(comments=[(who, late, text)]), "failure", (who, text))

    def test_issues_opened_before_the_start_date_get_no_comment(self):
        config = (self.origin / "project.yaml").read_text(encoding="utf-8")
        self.write("project.yaml", config + "\n  handoff_since: 2026-12-20\n")
        self.commit()
        # 15:59 UTC on the 19th is still the 19th in Taipei; one minute later is the start date.
        self.assertEqual(self.run_job("issue_comment", body="沒有白板", created_at="2026-12-19T15:59:00Z"), "success")
        self.assertEqual(self.state["comments"], [])
        self.assertEqual(self.run_job("issue_comment", body="沒有白板", created_at="2026-12-19T16:00:00Z"), "failure")
        self.assertEqual(len(self.state["comments"]), 1)
        self.write("project.yaml", config)
        self.commit()
        self.assertEqual(self.run_job("issue_comment", body="沒有白板", created_at="2020-01-01T00:00:00Z"), "failure", "no start date: every issue counts")

    def test_pr_comments_and_its_own_events_do_not_start_it(self):
        self.assertEqual(self.run_job("issue_comment", pull_request={"url": "x"}), "skipped")
        self.assertEqual(self.run_job("issue_comment", actor=BOT), "skipped")
        self.assertEqual(self.run_job("issue_comment", body="沒有白板"), "failure")


if __name__ == "__main__":
    unittest.main(verbosity=2)
