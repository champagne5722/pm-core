#!/usr/bin/env python3
"""Weekly anti-rot health audit (Python 3 stdlib only).

Reads JSONL records written by `pm_gate.py --log-jsonl` plus hand-appended records, and reports which
checks earn their keep. One JSON object per line:

  ts           ISO 8601 time (required)
  result       catch | waiting | pass | false_positive | error; waiting = a new PR or a new push that nobody has reviewed yet, not a catch
  change       the PR the record belongs to; a check that catches the same PR again is one catch
  check_id     id of the automated check (absent on errors nobody checks yet)
  items        which of the checks that share one id it was about, as {"止損線": "catch", "不做範圍": "pass"}; same values as result
  category     P1 | P2 | P3-internal | P3-external | report | other (derived from check_id when absent)
  risk_tier    feasibility | usability-routine | usability-new-flow | value | viability-irreversible
  escalated    true when a decision-maker was interrupted
  error_class  short name of the mistake, used to spot repeats that still have no check

Delivery records ("event": "delivery") also carry passed, builder, reviewer and the closing numbers. Only a change whose newest record passed is counted. A PR that passed as a small fix,
without a spec or a review, leaves an "event": "small_fix" record with the same key.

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

from fetch_gate_logs import DEFAULT_DAYS, FetchError, fetch
from pm_gate import vendors_of

CATEGORIES = ("P1", "P2", "P3-internal", "P3-external", "report", "other")
LOW_RISK_TIERS = ("feasibility", "usability-routine")
RISK_TIERS = LOW_RISK_TIERS + ("usability-new-flow", "value", "viability-irreversible")
UNTIERED = "未分級"
PRUNE_ADVICE = "建議檢討移除或合併"
HARDEN_ADVICE = "建議升級為硬閘門"
HARDEN_MIN_REPEATS = 2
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


def _items(rec: dict) -> dict[str, str]:
    return rec["items"] if isinstance(rec.get("items"), dict) else {}


def _roi(c: Counter, full_window: bool) -> dict[str, Any]:
    real = max(c["catch"] - c["false_positive"], 0)
    return {"catches": c["catch"], "false_positives": c["false_positive"], "real_catches": real, "net_value": real - c["false_positive"],
            "passes": c["pass"], "waiting": c["waiting"], "observed_full_window": full_window}


def _prune_reason(row: dict[str, Any], window_days: int) -> str:
    """Why a check, or one item of a shared id, no longer earns its keep. Empty when it does or is too new to judge."""
    if row["false_positives"] > row["real_catches"]:
        return f"誤判 {row['false_positives']} 次多於真攔截 {row['real_catches']} 次"
    if row["real_catches"] == 0 and row["observed_full_window"]:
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
    unchecked_errors: Counter = Counter()
    billed_specs: set = set()
    caught: set = set()
    for r in window:
        result = str(r.get("result") or "").lower()
        cid = r.get("check_id")
        weight = r.get("count") if type(r.get("count")) is int and r["count"] > 0 else 1
        repeated = False  # the same mistake, seen again on the next push
        for item, outcome in [*_items(r).items(), ("", result)]:
            key = (r.get("repo"), r.get("project"), r.get("change"), cid, item)
            repeated = outcome == "catch" and bool(r.get("change")) and key in caught
            if outcome == "catch":
                caught.add(key)
            if cid and outcome in ("catch", "waiting", "pass", "false_positive") and not repeated:
                per_check.setdefault(cid, {}).setdefault(item, Counter())[outcome] += weight
        if repeated:
            continue
        if result in ("catch", "error"):
            distribution[category_of(r)] += weight
        spec_key = (r.get("repo"), r.get("project"), r["spec"]) if r.get("spec") else None
        if r.get("escalated") is True and spec_key not in billed_specs:
            if spec_key:
                billed_specs.add(spec_key)  # repeated gate runs on one spec are one interruption
            tier = r.get("risk_tier")
            attention[tier if tier in RISK_TIERS else UNTIERED] += 1
        if result == "error" and not cid and r.get("error_class"):
            unchecked_errors[str(r["error_class"])] += weight

    checks: list[dict[str, Any]] = []
    pruning: list[dict[str, Any]] = []
    for cid in sorted(per_check):
        roi = {item: _roi(c, first_seen[cid, item] <= start) for item, c in per_check[cid].items()}
        whole = roi.pop("", None) or _roi(Counter(), False)
        items = [{"item": item, **row} for item, row in sorted(roi.items())]
        checks.append({"check_id": cid, **whole, "items": items})
        reason = _prune_reason(whole, window_days)
        if reason:
            pruning.append({"check_id": cid, "reason": reason, "advice": PRUNE_ADVICE})
        else:  # the id earns its keep; maybe not every check that shares it
            pruning += [{"check_id": cid, "item": row["item"], "reason": why, "advice": PRUNE_ADVICE} for row in items if (why := _prune_reason(row, window_days))]

    latest: dict[tuple, dict] = {}  # one PR is checked many times; only its newest record counts
    for r in window:
        if r.get("event") in ("delivery", "small_fix"):
            key = (r.get("repo"), r.get("project"), r.get("delivery"))
            if key not in latest or r["_ts"] >= latest[key]["_ts"]:
                latest[key] = r
    latest = {key: r for key, r in latest.items() if r.get("passed") is True}  # still blocked, or waiting for a review, is not delivered
    split = Counter((str(r.get("builder") or ""), str(r.get("reviewer") or "")) for r in latest.values() if r["event"] == "delivery")
    recent = [r for r in latest.values() if r["_ts"] >= now - dt.timedelta(days=7)]
    this_week = [r for r in recent if r["event"] == "delivery"]
    numbers = {k: [r[k] for r in this_week if type(r.get(k)) is int] for k in CLOSING_NUMBERS}

    hardening = [
        {"error_class": name, "count": n, "advice": HARDEN_ADVICE}
        for name, n in sorted(unchecked_errors.items(), key=lambda kv: (-kv[1], kv[0])) if n >= HARDEN_MIN_REPEATS
    ]
    low_over = {t: attention[t] for t in LOW_RISK_TIERS if attention[t]}
    return {
        "window": {"days": window_days, "start": start.isoformat(), "end": now.isoformat(),
                   "records_in_window": len(window), "records_total": len(records), "skipped_lines": skipped},
        "failure_distribution": dict(distribution),
        "checks": checks,
        "check_total": len(checks),
        "attention_bill": {"total": sum(attention.values()), "by_tier": dict(attention), "low_risk_over_escalations": low_over},
        "model_split": [{"builder": b, "reviewer": rv, "other_vendor": other_vendor(b, rv), "count": n} for (b, rv), n in sorted(split.items())],
        "weekly_numbers": {"deliveries": len(this_week), "small_fixes": len(recent) - len(this_week), "totals": {k: sum(v) for k, v in numbers.items()},
                           "unfilled": {k: len(this_week) - len(v) for k, v in numbers.items()}},
        "pruning_candidates": pruning,
        "hardening_candidates": hardening,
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
                        [[name, r["catches"], r["false_positives"], r["real_catches"], r["net_value"], r["passes"]]
                         for c in rep["checks"] for name, r in [(c["check_id"], c), *((f"其中：{_cell(i['item'])}", i) for i in c["items"] if c["catches"] or c["false_positives"])]])
    else:
        lines.append("區間內沒有檢查紀錄。")
    lines += ["", "## 3. 決策者注意力帳單", "", f"區間內共打斷決策者 {bill['total']} 次。", ""]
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
              f"另有小修 {week['small_fixes']} 件，沒有規格也沒有獨立審查。件數偏多時，抽查是不是真的只是微調。", ""]
    lines += _table(["數字", "本週加總", "未填件數"], [[name, week["totals"][k], week["unfilled"][k]] for k, name in CLOSING_NUMBERS.items()])
    lines += ["", "## 6. 自動修剪候選", ""]
    if rep["pruning_candidates"]:
        lines += _table(["檢查", "原因", "建議"], [[p["check_id"] + (f"（{_cell(p['item'])}）" if p.get("item") else ""), p["reason"], p["advice"]] for p in rep["pruning_candidates"]])
    else:
        lines.append("沒有修剪候選。")
    lines += ["", "## 7. 升級為硬閘門的候選", ""]
    if rep["hardening_candidates"]:
        lines += _table(["錯誤類別", "發生次數", "建議"], [[h["error_class"], h["count"], h["advice"]] for h in rep["hardening_candidates"]])
    else:
        lines.append("沒有重複發生且尚未自動檢查的錯誤。")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Weekly anti-rot health audit")
    ap.add_argument("--repos", nargs="+", default=[], metavar="OWNER/NAME", help="Fetch the CI logs of these repos first")
    ap.add_argument("--input", default="", help="JSONL file of gate and error records; with --repos, extra hand-written records")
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
            found, bad = load_records("\n".join(fetch(repo, max(DEFAULT_DAYS, args.window_days))[0]))
        except FetchError as exc:
            problem = " ".join(str(exc).split())
        records += [{**r, "repo": repo} for r in found]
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
