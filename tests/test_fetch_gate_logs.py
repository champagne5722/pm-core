"""fetch_gate_logs.py tests. A fake `gh` on PATH serves synthetic artifacts, so nothing touches the network or a real account."""
import datetime as dt
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from helpers import BIN, run_cli

SCRIPT = BIN / "fetch_gate_logs.py"
REPO = "acme-org/shop"
FAKE_TOKEN = "gh" + "p_" + "A1b2C3d4" * 5

FAKE_GH = r'''#!%s
# fake gh: only `gh api <artifact list>` and `gh api <artifact zip>` exist; every call is logged
import json, os, re, sys
from pathlib import Path
d = Path(os.environ["FAKE_GH_DIR"])
with (d / "calls").open("a") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\n")
def fail(rc, msg):
    sys.stderr.write(msg)
    sys.exit(rc)
if (d / "fail").exists():
    fail(*json.loads((d / "fail").read_text()))
url = sys.argv[2] if sys.argv[1:2] == ["api"] else ""
m = re.fullmatch(r"repos/acme-org/shop/actions/artifacts\?per_page=(\d+)&page=(\d+)", url)
if m:
    size, page = int(m[1]), int(m[2])
    rows = json.loads((d / "artifacts.json").read_text())
    print(json.dumps({"total_count": len(rows), "artifacts": rows[(page - 1) * size:page * size]}))
    sys.exit(0)
m = re.fullmatch(r"repos/acme-org/shop/actions/artifacts/(\d+)/zip", url)
if m and (d / (m[1] + ".fail")).exists():
    fail(*json.loads((d / (m[1] + ".fail")).read_text()))
if m:
    sys.stdout.buffer.write((d / (m[1] + ".zip")).read_bytes())
    sys.exit(0)
m = re.fullmatch(r"repos/acme-org/shop/pulls/(\d+)/files\?per_page=(\d+)&page=(\d+)", url)
if m and (d / ("pr" + m[1] + ".json")).exists():
    size, page = int(m[2]), int(m[3])
    print(json.dumps(json.loads((d / ("pr" + m[1] + ".json")).read_text())[(page - 1) * size:page * size]))
    sys.exit(0)
fail(1, "gh: unexpected call")
''' % sys.executable


def event(check_id, result="pass", **extra):
    ts = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)
    return json.dumps({"ts": ts.strftime("%Y-%m-%dT00:00:00Z"), "check_id": check_id, "result": result, **extra}, ensure_ascii=False)


class TestFetchGateLogs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        (self.d / "gh").write_text(FAKE_GH, encoding="utf-8")
        (self.d / "gh").chmod(0o755)
        self.out = self.d / "out" / "gate.jsonl"
        self.rows = []
        self.env = dict(os.environ, PATH=f"{self.d}{os.pathsep}{os.environ['PATH']}", FAKE_GH_DIR=str(self.d), GH_TOKEN=FAKE_TOKEN)

    def artifact(self, name, lines=(), days_ago=1, expired=False, member="events.jsonl"):
        num = len(self.rows) + 1
        created = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days_ago)
        self.rows.append({"id": num, "name": name, "expired": expired, "created_at": created.strftime("%Y-%m-%dT%H:%M:%SZ")})
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(member, "".join(line + "\n" for line in lines))
        (self.d / f"{num}.zip").write_bytes(buf.getvalue())
        return num

    def fetch(self, *args, repo=REPO):
        (self.d / "artifacts.json").write_text(json.dumps(self.rows), encoding="utf-8")
        return subprocess.run([sys.executable, str(SCRIPT), "--repo", repo, "--out", str(self.out), *args],
                              env=self.env, capture_output=True, text=True, check=False)

    def calls(self):
        p = self.d / "calls"
        return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []

    def downloads(self):
        return [c[1].split("/")[-2] for c in self.calls() if c[1].endswith("/zip")]

    def lines(self):
        return [line for line in self.out.read_text(encoding="utf-8").split("\n") if line]

    def assert_refused(self, proc, *needles):
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        for needle in needles:
            self.assertIn(needle, proc.stderr)

    def test_merges_both_kinds_of_logs_and_ignores_other_artifacts(self):
        a, b, c = event("A"), event("B", "catch", detail="中文說明\u2028第二段"), event("C")
        self.artifact("pm-gate-events-10-1", [a, b])
        self.artifact("pm-handoff-events-11-1", [c])
        self.artifact("vitest-report-1", [event("X")])
        self.artifact("old-pm-gate-events-1", [event("Y")])
        p = self.fetch()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.lines(), [a, b, c])
        self.assertIn("3 筆", p.stdout)
        self.assertEqual(self.downloads(), ["1", "2"])

    def test_same_second_records_of_different_issues_are_all_counted(self):
        a, b = event("HANDOFF-STALE", "catch"), event("B")
        self.artifact("pm-handoff-events-10-1", [a, b, ""])
        self.artifact("pm-handoff-events-11-1", [a])
        p = self.fetch()
        self.assertEqual((p.returncode, self.lines()), (0, [a, b, a]))
        self.assertIn("3 筆", p.stdout)

    def test_reads_every_page_of_the_artifact_list(self):
        for i in range(230):
            self.artifact(f"vitest-report-{i}")
        a = event("A")
        self.artifact("pm-gate-events-10-1", [a])
        self.assertEqual(self.fetch().returncode, 0)
        self.assertEqual(self.lines(), [a])

    def test_days_limits_the_period_and_defaults_to_35(self):
        near, mid, old = event("NEAR"), event("MID"), event("OLD")
        self.artifact("pm-gate-events-1-1", [near], days_ago=3)
        self.artifact("pm-gate-events-2-1", [mid], days_ago=34)
        self.artifact("pm-gate-events-3-1", [old], days_ago=36)
        self.assertEqual(self.fetch().returncode, 0)
        self.assertEqual(self.lines(), [near, mid])
        self.assertEqual(self.fetch("--days", "7").returncode, 0)
        self.assertEqual(self.lines(), [near])

    def test_expired_artifacts_are_skipped_and_counted(self):
        a = event("A")
        self.artifact("pm-gate-events-1-1", [a])
        self.artifact("pm-gate-events-2-1", [event("B")], expired=True)
        gone = self.artifact("pm-gate-events-3-1", [event("C")])  # expires between listing and download
        (self.d / f"{gone}.fail").write_text(json.dumps([1, "gh: Artifact has expired (HTTP 410)"]))
        p = self.fetch()
        self.assertEqual((p.returncode, self.lines()), (0, [a]), p.stderr)
        self.assertIn("略過過期附件 2 個", p.stdout)
        self.assertNotIn("2", self.downloads())

    def test_zero_records_is_a_valid_result_the_audit_can_read(self):
        self.artifact("vitest-report-1")
        p = self.fetch()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("0 筆", p.stdout)
        self.assertIn("沒有紀錄", p.stdout)
        self.assertEqual(run_cli("weekly_audit.py", "--input", self.out).returncode, 0)

    def test_output_feeds_weekly_audit(self):
        self.artifact("pm-gate-events-1-1", [event("GATE-A-NO-METRIC", "catch", change="refs/pull/1/merge"), event("GATE-B-LOCAL-PATH")])
        self.assertEqual(self.fetch().returncode, 0)
        rep = json.loads(run_cli("weekly_audit.py", "--input", self.out, "--json").stdout)
        self.assertEqual((rep["window"]["records_in_window"], rep["window"]["skipped_lines"], rep["check_total"]), (2, 0, 2))
        self.assertEqual(sum(c["catches"] for c in rep["checks"]), 1)

    def audit(self, *args):
        (self.d / "artifacts.json").write_text(json.dumps(self.rows), encoding="utf-8")
        return subprocess.run([sys.executable, str(BIN / "weekly_audit.py"), *args], env=self.env, capture_output=True, text=True, check=False)

    def test_one_command_reads_many_repos_and_reports_the_unreadable_ones(self):
        # The fake gh only knows acme-org/shop, so every other repo is unreadable.
        self.artifact("pm-gate-events-1-1", [event("GATE-A-NO-METRIC", "catch", change="refs/pull/1/merge")])
        p = self.audit("--repos", "acme-org/private", REPO, "not-a-repo", "--format", "md")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.count("# 每週防腐化健康稽核"), 1, "one page for all repos")
        self.assertIn("- acme-org/private：讀不到。", p.stdout)
        self.assertIn("- acme-org/shop：1 筆紀錄", p.stdout)
        self.assertIn("- not-a-repo：讀不到。", p.stdout)
        self.assertIn("| GATE-A-NO-METRIC | 1 |", p.stdout)
        self.assertEqual({c[0] for c in self.calls()}, {"api"}, "never switches accounts")

    def test_one_command_adds_hand_written_records(self):
        self.artifact("pm-gate-events-1-1", [event("GATE-A-NO-METRIC", "catch", change="refs/pull/1/merge")])
        manual = self.d / "manual.jsonl"
        manual.write_text(event("GATE-A-NO-METRIC", "false_positive", change="refs/pull/1/merge") + "\n", encoding="utf-8")
        rep = json.loads(self.audit("--repos", REPO, "--input", str(manual), "--json").stdout)
        self.assertEqual([(c["catches"], c["false_positives"]) for c in rep["checks"]], [(1, 1)])
        self.assertEqual(rep["repos"], [{"repo": REPO, "records": 1, "problem": ""}])

    def test_low_risk_approvals_in_the_pr_text_are_compared_with_the_changed_files(self):
        other = [{"filename": f"src/{i}.py"} for i in range(100)]
        for number, files in ((1, other + [{"filename": "project.yaml"}]), (2, other), (3, [{"filename": "old.yaml", "previous_filename": "project.yaml"}])):
            (self.d / f"pr{number}.json").write_text(json.dumps(files))
        spec = lambda n, tier="feasibility": event(None, None, event="spec", spec=f"refs/pull/{n}/merge", change=f"refs/pull/{n}/merge", risk_tier=tier, escalated=True)
        self.artifact("pm-gate-events-1-1", [spec(1), spec(1), spec(2), spec(3), spec(4), spec(5, "value")])  # PR 4 cannot be read
        p = self.audit("--repos", REPO, "--json")
        self.assertEqual(p.returncode, 0, p.stderr)
        bill = json.loads(p.stdout)["attention_bill"]
        self.assertEqual((bill["total"], bill["low_risk_over_escalations"], bill["unknown"]), (2, {"feasibility": 1}, 1))
        asked = [c[1] for c in self.calls() if "/pulls/" in c[1]]
        self.assertEqual(len(asked), len(set(asked)), "each PR is read once")
        self.assertFalse([u for u in asked if "/pulls/5/" in u], "a high-risk spec needs an approval anyway")

    def test_records_from_before_the_window_are_read_too(self):
        now = dt.datetime.now(dt.timezone.utc)
        def old(days):
            return (now - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        rec = lambda days: json.dumps({"ts": old(days), "check_id": "GATE-A-NO-METRIC", "result": "pass"})
        for days, proposed in ((44, True), (50, False)):  # the 40-day window needs a record from before it
            self.rows = []
            self.artifact("pm-gate-events-1-1", [rec(days)], days_ago=days)
            self.artifact("pm-gate-events-2-1", [rec(1)])
            rep = json.loads(self.audit("--repos", REPO, "--window-days", "40", "--json").stdout)
            self.assertEqual([p["check_id"] for p in rep["pruning_candidates"]], ["GATE-A-NO-METRIC"] if proposed else [], days)

    def test_one_command_fails_when_nothing_is_readable(self):
        p = self.audit("--repos", "acme-org/private")
        self.assertEqual(p.returncode, 2)
        self.assertIn("- acme-org/private：讀不到。", p.stdout)
        self.assertEqual(self.audit().returncode, 2, "an input or a repo is required")

    def test_missing_gh_is_explained(self):
        self.env["PATH"] = str(self.d / "empty")
        self.assert_refused(self.fetch(), "找不到 gh")

    def test_login_and_access_problems_are_explained(self):
        for rc, msg, needle in ((4, "To get started with GitHub CLI, please run:  gh auth login", "未登入"),
                                (1, "gh: Bad credentials (HTTP 401)", "未登入"),
                                (1, "gh: Not Found (HTTP 404)", "讀不到"),
                                (1, "gh: Resource not accessible (HTTP 403)", "讀不到"),
                                (1, "error connecting to api.github.com", "error connecting")):
            with self.subTest(msg):
                (self.d / "fail").write_text(json.dumps([rc, msg]))
                self.assert_refused(self.fetch(), needle)
                self.assertFalse(self.out.exists())

    def test_a_failed_or_damaged_download_never_leaves_a_partial_file(self):
        self.artifact("pm-gate-events-1-1", [event("A")])
        bad = self.artifact("pm-gate-events-2-1", [event("B")])
        self.out.parent.mkdir()
        self.out.write_text("previous\n", encoding="utf-8")
        (self.d / f"{bad}.fail").write_text(json.dumps([1, "gh: Server Error (HTTP 502)"]))
        self.assert_refused(self.fetch(), "pm-gate-events-2-1")
        (self.d / f"{bad}.fail").unlink()
        (self.d / f"{bad}.zip").write_bytes(b"not a zip")
        self.assert_refused(self.fetch(), "pm-gate-events-2-1")
        self.assertEqual(self.out.read_text(encoding="utf-8"), "previous\n")

    def test_damaged_compressed_data_is_refused(self):
        num = self.artifact("pm-gate-events-1-1", [event("A")])
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("events.jsonl", event("A") * 50)
        data = bytearray(buf.getvalue())
        data[30 + len("events.jsonl")] = 0xFF  # first byte of the deflate stream: an invalid block type
        (self.d / f"{num}.zip").write_bytes(bytes(data))
        self.assert_refused(self.fetch(), "pm-gate-events-1-1", "損壞")
        self.assertFalse(self.out.exists())

    def test_tokens_are_never_printed_and_the_account_is_never_switched(self):
        self.artifact("pm-gate-events-1-1", [event("A")])
        ok = self.fetch()
        (self.d / "fail").write_text(json.dumps([1, f"boom {FAKE_TOKEN} boom"]))
        bad = self.fetch()
        self.assertEqual((ok.returncode, bad.returncode), (0, 2))
        self.assertNotIn(FAKE_TOKEN, ok.stdout + ok.stderr + bad.stdout + bad.stderr)
        self.assertEqual({c[0] for c in self.calls()}, {"api"})

    def test_bad_arguments_are_refused_before_calling_gh(self):
        self.assert_refused(self.fetch(repo="not-a-repo"), "OWNER/NAME")
        self.assert_refused(self.fetch("--days", "0"), "--days")
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
