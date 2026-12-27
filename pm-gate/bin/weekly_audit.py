#!/usr/bin/env python3
"""Weekly anti-rot health audit (Python 3 stdlib only).

Reads JSONL records written by `pm_gate.py --log-jsonl` plus hand-appended records, and reports which
checks earn their keep. One JSON object per line:

  ts           ISO 8601 time (required)
  result       catch | waiting | pass | false_positive; waiting = a new PR or a new push that nobody has reviewed yet, not a catch
  change       the PR the record belongs to; a check that catches the same PR again is one catch. A catch or a false
               positive without it cannot be told apart from a rerun, so it is listed apart and not counted
  check_id     id of the automated check
  items        which of the checks that share one id it was about, as {"止損線": "catch", "不做範圍": "pass"}; same values as result
  category     P1 | P2 | P3-internal | P3-external | report | other (derived from check_id when absent)
  risk_tier    feasibility | usability-routine | usability-new-flow | value | viability-irreversible
  escalated    true when a decision-maker was interrupted

Mistakes are not recorded here: they belong in the error log of the project, which gate 4 checks.

Delivery records ("event": "delivery") also carry passed, builder, reviewer and the closing numbers. A PR that is a small fix, without a spec, leaves an "event": "small_fix" record
instead. Only the newest check of each PR is counted, and only when it passed.

Usage:
  weekly_audit.py --repos OWNER/NAME [OWNER/NAME ...] [--input manual.jsonl]   fetch the CI logs, then one page for all
  weekly_audit.py --input gate-log.jsonl [--window-days 28] [--format md|json] [--json] [--now ISO]

--repos uses the active gh account or GH_TOKEN and never switches accounts. A repo it cannot read is listed as such and
does not stop the others. Exit 2: bad arguments, or none of the repos could be read.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from fetch_gate_logs import DEFAULT_DAYS, PAGE_SIZE, ArtifactExpired, FetchError, fetch, gh_api
from pm_gate import GATE_SETTINGS, vendors_of

CATEGORIES = ("P1", "P2", "P3-internal", "P3-external", "report", "other")
LOW_RISK_TIERS = ("feasibility", "usability-routine")
HIGH_RISK_TIERS = ("usability-new-flow", "value", "viability-irreversible")
RISK_TIERS = LOW_RISK_TIERS + HIGH_RISK_TIERS
UNTIERED = "未分級"
SPARE_DAYS = 7  # a check is only judged when it already ran before the window, so read a little further back
PRUNE_ADVICE = "建議檢討移除或合併"
CLOSING_NUMBERS = {"confusion_count": "看不懂次數", "user_caught_count": "親自抓漏次數",
                   "intervention_rounds": "介入回合數", "unclear_points": "沒講清楚的卡點數",
                   "traced_items": "對回目標句的設計條目數", "design_items": "設計條目總數"}


def parse_ts(value: Any) -> dt.datetime | None:
    try:
        ts = dt.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=dt.timezone.utc)


def category_of(rec: dict) -> str:
    if rec.get("category") in CATEGORIES:
        return rec["category"]
    cid = str(rec.get("check_id") or "").upper()
    if cid.startswith("GATE-C"):
        return "report"
    if not cid.startswith("GATE-A"):
        return "other"
    if "EXTERNAL" in cid:
        return "P3-external"
    if any(k in cid for k in ("P3", "BASIS", "TRIANGLE")):
        return "P3-internal"
    if "P2" in cid:
        return "P2"
    return "P1" if any(k in cid for k in ("P1", "METRIC", "WEASEL", "STUB")) else "other"


def other_vendor(builder: str, reviewer: str) -> str:
    """Was the review done by another AI vendor? Judged by the written names only; an unknown name is never guessed."""
    if not reviewer:
        return "沒有審查者"
    if builder and re.sub(r"[\W_]+", "", builder.lower()) == re.sub(r"[\W_]+", "", reviewer.lower()):
        return "否"
    a, b = vendors_of(builder), vendors_of(reviewer)
    if a & b:
        return "否"
    return "是" if len(a) == len(b) == 1 else "無法判斷"


def load_records(text: str) -> tuple[list[dict], int]:
    """Returns (records with a valid ts, number of skipped lines)."""
    records: list[dict] = []
    skipped = 0
    for line in text.split("\n"):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            rec = None
        ts = parse_ts(rec.get("ts")) if isinstance(rec, dict) else None
        if ts is None:
            skipped += 1
            continue
        rec["_ts"] = ts
        records.append(rec)
    return records, skipped


def _approval_in_pr_text(rec: dict) -> str:
    """Number of the PR when its text is a spec with an approval that its own risk tier does not need. Empty otherwise."""
    pr = re.match(r"refs/pull/(\d+)/", str(rec.get("spec") or ""))
    return pr.group(1) if pr and rec.get("escalated") is True and rec.get("risk_tier") not in HIGH_RISK_TIERS else ""


def settings_changed(repo: str, number: str) -> bool | None:
    """Did this PR change the gate settings, which always needs an approval in the PR text? None when GitHub does not say."""
    page = 1
    while True:
        try:
            rows = json.loads(gh_api(f"repos/{repo}/pulls/{number}/files?per_page={PAGE_SIZE}&page={page}"))
            if any(f.get(key) in GATE_SETTINGS for f in rows for key in ("filename", "previous_filename")):
                return True
        except (FetchError, ArtifactExpired, ValueError, AttributeError, TypeError):
            return None
        if len(rows) < PAGE_SIZE:
            return False
        page += 1


def _items(rec: dict) -> dict[str, str]:
    return rec["items"] if isinstance(rec.get("items"), dict) else {}


def _roi(c: Counter, full_window: bool) -> dict[str, Any]:
    real = max(c["catch"] - c["false_positive"], 0)
    return {"catches": c["catch"], "false_positives": c["false_positive"], "real_catches": real, "net_value": real - c["false_positive"],
            "passes": c["pass"], "waiting": c["waiting"], "uncounted_catches": c["catch without a PR"], "observed_full_window": full_window}


def _prune_reason(row: dict[str, Any], window_days: int) -> str:
    """Why a check, or one item of a shared id, no longer earns its keep. Empty when it does or is too new to judge.

    Catches without a PR are not counted, but they may be real, so they speak for the check.
    """
    if row["false_positives"] > row["real_catches"] + row["uncounted_catches"]:
        return f"誤判 {row['false_positives']} 次多於真攔截 {row['real_catches']} 次"
    if row["real_catches"] + row["uncounted_catches"] == 0 and row["observed_full_window"]:
        return f"整個 {window_days} 天區間真攔截 0 次" + (f"，另有 {row['waiting']} 次是正常等待審查" if row["waiting"] else "")
    return ""


def audit(records: list[dict], now: dt.datetime, window_days: int = 28, skipped: int = 0) -> dict[str, Any]:
    start = now - dt.timedelta(days=window_days)
    window = [r for r in records if start <= r["_ts"] <= now]

    first_seen: dict[tuple, dt.datetime] = {}  # by (check id, item); the item is empty for the id as a whole
    for r in records:
        cid = r.get("check_id")
        for key in [(cid, item) for item in ("", *_items(r))] if cid and r["_ts"] <= now else []:
            first_seen[key] = min(r["_ts"], first_seen.get(key, r["_ts"]))

    distribution = Counter({c: 0 for c in CATEGORIES})
    per_check: dict[str, dict[str, Counter]] = {}  # check id -> item -> results; the item is empty for the id as a whole
    attention = Counter({t: 0 for t in RISK_TIERS + (UNTIERED,)})
    billed_specs: set = set()
    unknown_specs: set = set()
    counted: set = set()  # (check id, item, outcome, PR)
    without_pr: Counter = Counter()
    for r in window:
        result = str(r.get("result") or "").lower()
        cid = r.get("check_id")
        pr = (r.get("repo"), r.get("project"), r["change"]) if r.get("change") else None
        repeated = False  # the same mistake, seen again on the next push
        for item, outcome in [*_items(r).items(), ("", result)]:
            once_per_pr = outcome in ("catch", "false_positive")
            key = (cid, item, outcome, pr)
            repeated = once_per_pr and bool(pr) and key in counted
            if once_per_pr and pr:
                counted.add(key)
            if cid and outcome in ("catch", "waiting", "pass", "false_positive") and not repeated:
                per_check.setdefault(cid, {}).setdefault(item, Counter())[outcome if pr or not once_per_pr else f"{outcome} without a PR"] += 1
        if result == "catch" and pr and not repeated:
            distribution[category_of(r)] += 1
        elif result == "catch" and not pr:
            without_pr["whiteboard_catches" if str(cid).startswith("HANDOFF-") else "catches"] += 1
        elif result == "false_positive" and not pr:
            without_pr["false_positives"] += 1
        spec_key = (r.get("repo"), r.get("project"), r["spec"]) if r.get("spec") else None
        if _approval_in_pr_text(r) and r.get("settings_changed") is not False:
            if r.get("settings_changed") is None:
                unknown_specs.add(spec_key)
        elif r.get("escalated") is True and (spec_key not in billed_specs if spec_key else not repeated):
            if spec_key:
                billed_specs.add(spec_key)  # repeated gate runs on one spec are one interruption; two specs in one PR are two
            tier = r.get("risk_tier")
            attention[tier if tier in RISK_TIERS else UNTIERED] += 1

    checks: list[dict[str, Any]] = []
    pruning: list[dict[str, Any]] = []
    for cid in sorted(per_check):
        roi = {item: _roi(c, first_seen[cid, item] <= start) for item, c in per_check[cid].items()}
        whole = roi.pop("", None) or _roi(Counter(), False)
        items = [{"item": item, **row} for item, row in sorted(roi.items())]
        unnamed = Counter()  # a PR of which no record says which item it was about
        for outcome in ("catch", "false_positive") if items else ():
            prs, named = ({k[3] for k in counted if k[0] == cid and k[2] == outcome and bool(k[1]) is of_item} for of_item in (False, True))
            unnamed[outcome] = len(prs - named)
        checks.append({"check_id": cid, **whole, "items": items, "unnamed": _roi(unnamed, False)})
        reason = _prune_reason(whole, window_days)
        if reason:
            pruning.append({"check_id": cid, "reason": reason, "advice": PRUNE_ADVICE})
        else:  # the id earns its keep; maybe not every check that shares it
            pruning += [{"check_id": cid, "item": row["item"], "reason": why, "advice": PRUNE_ADVICE} for row in items if (why := _prune_reason(row, window_days))]

    newest: dict[tuple, dt.datetime] = {}  # one PR is checked many times; only its newest check counts, which may have written several files
    latest: dict[tuple, dict] = {}
    for r in sorted((r for r in window if r.get("event") in ("delivery", "small_fix")), key=lambda r: r["_ts"], reverse=True):
        pr = (r.get("repo"), r.get("project"), r.get("change") or r.get("delivery"))
        if r["_ts"] == newest.setdefault(pr, r["_ts"]):
            latest[(pr, r.get("delivery"))] = r
    latest = {key: r for key, r in latest.items() if r.get("passed") is True}  # still blocked, or waiting for a review, is not delivered
    split = Counter((str(r.get("builder") or ""), str(r.get("reviewer") or "")) for r in latest.values() if r["event"] == "delivery")
    recent = [r for r in latest.values() if r["_ts"] >= now - dt.timedelta(days=7)]
    this_week = [r for r in recent if r["event"] == "delivery"]
    numbers = {k: [r[k] for r in this_week if type(r.get(k)) is int] for k in CLOSING_NUMBERS}

    low_over = {t: attention[t] for t in LOW_RISK_TIERS if attention[t]}
    return {
        "window": {"days": window_days, "start": start.isoformat(), "end": now.isoformat(),
                   "records_in_window": len(window), "records_total": len(records), "skipped_lines": skipped},
        "failure_distribution": dict(distribution),
        "checks": checks,
        "check_total": len(checks),
        "without_pr": {k: without_pr[k] for k in ("catches", "whiteboard_catches", "false_positives")},
        "attention_bill": {"total": sum(attention.values()), "unknown": len(unknown_specs), "by_tier": dict(attention), "low_risk_over_escalations": low_over},
        "model_split": [{"builder": b, "reviewer": rv, "other_vendor": other_vendor(b, rv), "count": n} for (b, rv), n in sorted(split.items())],
        "weekly_numbers": {"deliveries": len(this_week), "small_fixes": len(recent) - len(this_week), "totals": {k: sum(v) for k, v in numbers.items()},
                           "unfilled": {k: len(this_week) - len(v) for k, v in numbers.items()}},
        "pruning_candidates": pruning,
    }


def _table(header: list[str], rows: list[list[Any]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join(" --- " for _ in header) + "|"]
    return out + ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]


def _repo_lines(repos: list[dict[str, Any]]) -> list[str]:
    if not repos:
        return []
    return ["讀取的專案：", "", *(f"- {r['repo']}：" + (f"讀不到。{r['problem']}" if r["problem"] else f"{r['records']} 筆紀錄") for r in repos), ""]


def _cell(text: str) -> str:
    return re.sub(r"[|<>`\[\]@]", " ", text).strip()[:80] or "未填"


def _count_notes(rep: dict[str, Any]) -> list[str]:
    """What the table of checks leaves out, and why its items may not add up to the total."""
    old = rep["without_pr"]
    more = [(c["check_id"], n) for c in rep["checks"]
            if c["items"] and (n := sum(i["catches"] for i in c["items"]) + c["unnamed"]["catches"] - c["catches"]) > 0]
    return [line for show, line in (
        (old["catches"], f"無法歸到合併請求的舊紀錄 {old['catches']} 筆，不計入攔截。這些紀錄沒有 PR 編號，來自舊版檢查程式或本機執行。"),
        (old["whiteboard_catches"], f"交接白板的攔截 {old['whiteboard_catches']} 筆，也不計入攔截。白板檢查的是議題，紀錄沒有議題編號，分不出是不是同一次。"),
        (old["false_positives"], f"沒有寫 PR 編號的誤判 {old['false_positives']} 筆，不計入誤判。補上 `change` 才會計入。"),
        (more, f"子項加總比總數多：{'、'.join(f'{cid} 多 {n} 次' for cid, n in more)}。同一個 PR 被幾種檢查攔下時，每一種各算一次。"),
    ) if show for line in ("", line)]


def _check_rows(c: dict[str, Any]) -> list[list[Any]]:
    named = [(c["check_id"], c), *((f"其中：{_cell(i['item'])}", i) for i in c["items"] if c["catches"] or c["false_positives"])]
    if c["unnamed"]["catches"] or c["unnamed"]["false_positives"]:
        named.append(("其中：沒有記下是哪一種", {**c["unnamed"], "passes": "無紀錄"}))
    return [[name, r["catches"], r["false_positives"], r["real_catches"], r["net_value"], r["passes"]] for name, r in named]


def render_md(rep: dict[str, Any]) -> str:
    w = rep["window"]
    bill = rep["attention_bill"]
    lines = [
        "# 每週防腐化健康稽核",
        "",
        f"統計區間：{w['start'][:10]} 至 {w['end'][:10]}（{w['days']} 天）。區間內 {w['records_in_window']} 筆紀錄，"
        f"略過 {w['skipped_lines']} 行無法解析的資料。目前有紀錄的檢查共 {rep['check_total']} 項。",
        "",
        *_repo_lines(rep.get("repos", [])),
        "## 1. 三個 P 的失敗分布",
        "",
        *_table(["類別", "失敗次數"], [[c, rep["failure_distribution"][c]] for c in CATEGORIES]),
        "",
        "## 2. 每項檢查的投資報酬",
        "",
        "真攔截 = 攔截 - 誤判；淨值 = 真攔截 - 誤判。同一個 PR 的同一項檢查只算一次攔截。還沒有人審查的 PR 是正常等待，不算攔截。「其中」是合用同一個編號的各種檢查。",
        "",
    ]
    if rep["checks"]:
        lines += _table(["檢查", "攔截", "誤判", "真攔截", "淨值", "通過"],
                        [row for c in rep["checks"] for row in _check_rows(c)])
        lines += _count_notes(rep)
    else:
        lines.append("區間內沒有檢查紀錄。")
    lines += ["", "## 3. 決策者注意力帳單", "", f"區間內共打斷決策者 {bill['total']} 次。改到把關設定時規則要求的核准不算在內。", ""]
    if bill["unknown"]:
        lines += [f"另有 {bill['unknown']} 份寫在 PR 說明的低風險或未分級規格附有核准，但查不到那個 PR 有沒有改到把關設定，沒有算進來。用 --repos 執行才會查。", ""]
    lines += _table(["風險分級", "打斷次數", "備註"], [
        [t, n, "低風險過度升級，應改由機器驗證加獨立盲審放行" if t in bill["low_risk_over_escalations"] else ""]
        for t, n in bill["by_tier"].items()
    ])
    lines += ["", "## 4. 模型分工", ""]
    if rep["model_split"]:
        lines += _table(["建置者", "審查者", "由另一家審查", "交付件數"],
                        [[_cell(m["builder"]), _cell(m["reviewer"]), m["other_vendor"], m["count"]] for m in rep["model_split"]])
    else:
        lines.append("區間內沒有交付紀錄。")
    week = rep["weekly_numbers"]
    lines += ["", "## 5. 四項個人目標與設計對回目標的本週加總", "",
              f"最近 7 天共 {week['deliveries']} 件交付，只算檢查通過的。未填的件數不算 0，另外列出。", "",
              f"另有小修 {week['small_fixes']} 件，沒有規格；只改說明文字的也沒有獨立審查。件數偏多時，抽查是不是真的只是微調。", ""]
    lines += _table(["數字", "本週加總", "未填件數"], [[name, week["totals"][k], week["unfilled"][k]] for k, name in CLOSING_NUMBERS.items()])
    lines += ["", "## 6. 自動修剪候選", ""]
    if rep["pruning_candidates"]:
        lines += _table(["檢查", "原因", "建議"], [[p["check_id"] + (f"（{_cell(p['item'])}）" if p.get("item") else ""), p["reason"], p["advice"]] for p in rep["pruning_candidates"]])
    else:
        lines.append("沒有修剪候選。")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Weekly anti-rot health audit")
    ap.add_argument("--repos", nargs="+", default=[], metavar="OWNER/NAME", help="Fetch the CI logs of these repos first")
    ap.add_argument("--input", default="", help="JSONL file of gate records; with --repos, extra hand-written records")
    ap.add_argument("--window-days", type=int, default=28)
    ap.add_argument("--format", choices=["md", "json"], default="md")
    ap.add_argument("--json", action="store_true", help="Same as --format json")
    ap.add_argument("--now", default="", help="Override the window end (ISO 8601); for reproducible runs")
    args = ap.parse_args(argv)

    if not (args.input or args.repos):
        print("參數錯誤：--input 與 --repos 至少要有一個", file=sys.stderr)
        return 2
    if args.input and not Path(args.input).is_file():
        print(f"找不到輸入檔：{args.input}", file=sys.stderr)
        return 2
    now = parse_ts(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    if now is None or args.window_days < 1:
        print("參數錯誤：--now 必須是 ISO 8601 時間，--window-days 必須大於 0", file=sys.stderr)
        return 2
    records, skipped = load_records(Path(args.input).read_text(encoding="utf-8", errors="ignore")) if args.input else ([], 0)
    repos: list[dict[str, Any]] = []
    for repo in dict.fromkeys(args.repos):
        found, bad, problem = [], 0, ""
        try:
            found, bad = load_records("\n".join(fetch(repo, max(DEFAULT_DAYS, args.window_days + SPARE_DAYS))[0]))
        except FetchError as exc:
            problem = " ".join(str(exc).split())
        asked = {n: settings_changed(repo, n) for n in {_approval_in_pr_text(r) for r in found} if n}
        records += [{**r, "repo": repo, "settings_changed": asked.get(_approval_in_pr_text(r))} for r in found]
        skipped += bad
        repos.append({"repo": repo, "records": len(found), "problem": problem})
    rep = audit(records, now, args.window_days, skipped)
    if repos:
        rep["repos"] = repos
    if args.json or args.format == "json":
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(render_md(rep), end="")
    return 2 if repos and all(r["problem"] for r in repos) else 0


if __name__ == "__main__":
    sys.exit(main())
