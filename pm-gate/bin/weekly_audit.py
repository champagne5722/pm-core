#!/usr/bin/env python3
"""Gate 4: weekly anti-rot health audit (Python 3 stdlib only).

Reads JSONL records written by `pm_gate.py --log-jsonl` plus hand-appended records, and reports which
checks earn their keep. One JSON object per line:

  ts           ISO 8601 time (required)
  result       catch | pass | false_positive | error
  check_id     id of the automated check (absent on errors nobody checks yet)
  category     P1 | P2 | P3-internal | P3-external | report | other (derived from check_id when absent)
  risk_tier    feasibility | usability-routine | usability-new-flow | value | viability-irreversible
  escalated    true when a decision-maker was interrupted
  error_class  short name of the mistake, used to spot repeats that still have no check

Usage:
  weekly_audit.py --input gate-log.jsonl [--window-days 28] [--format md|json] [--json] [--now ISO]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

CATEGORIES = ("P1", "P2", "P3-internal", "P3-external", "report", "other")
LOW_RISK_TIERS = ("feasibility", "usability-routine")
RISK_TIERS = LOW_RISK_TIERS + ("usability-new-flow", "value", "viability-irreversible")
UNTIERED = "未分級"
PRUNE_ADVICE = "建議檢討移除或合併"
HARDEN_ADVICE = "建議升級為硬閘門"
HARDEN_MIN_REPEATS = 2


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


def load_records(path: Path) -> tuple[list[dict], int]:
    """Returns (records with a valid ts, number of skipped lines)."""
    records: list[dict] = []
    skipped = 0
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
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


def audit(records: list[dict], now: dt.datetime, window_days: int = 28, skipped: int = 0) -> dict[str, Any]:
    start = now - dt.timedelta(days=window_days)
    window = [r for r in records if start <= r["_ts"] <= now]

    first_seen: dict[str, dt.datetime] = {}
    for r in records:
        cid = r.get("check_id")
        if cid and r["_ts"] <= now and (cid not in first_seen or r["_ts"] < first_seen[cid]):
            first_seen[cid] = r["_ts"]

    distribution = Counter({c: 0 for c in CATEGORIES})
    per_check: dict[str, Counter] = {}
    attention = Counter({t: 0 for t in RISK_TIERS + (UNTIERED,)})
    unchecked_errors: Counter = Counter()
    billed_specs: set = set()
    for r in window:
        result = str(r.get("result") or "").lower()
        cid = r.get("check_id")
        weight = r.get("count") if type(r.get("count")) is int and r["count"] > 0 else 1
        if result in ("catch", "error"):
            distribution[category_of(r)] += weight
        if cid and result in ("catch", "pass", "false_positive"):
            per_check.setdefault(cid, Counter())[result] += weight
        spec_key = (r.get("project"), r["spec"]) if r.get("spec") else None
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
        c = per_check[cid]
        catches, fps = c["catch"], c["false_positive"]
        real = max(catches - fps, 0)
        full_window = first_seen[cid] <= start
        row = {"check_id": cid, "catches": catches, "false_positives": fps, "real_catches": real,
               "net_value": real - fps, "passes": c["pass"], "observed_full_window": full_window}
        checks.append(row)
        if fps > real:
            pruning.append({"check_id": cid, "reason": f"誤判 {fps} 次多於真攔截 {real} 次", "advice": PRUNE_ADVICE})
        elif real == 0 and full_window:
            pruning.append({"check_id": cid, "reason": f"整個 {window_days} 天區間真攔截 0 次", "advice": PRUNE_ADVICE})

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
        "pruning_candidates": pruning,
        "hardening_candidates": hardening,
    }


def _table(header: list[str], rows: list[list[Any]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join(" --- " for _ in header) + "|"]
    return out + ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]


def render_md(rep: dict[str, Any]) -> str:
    w = rep["window"]
    bill = rep["attention_bill"]
    lines = [
        "# 每週防腐化健康稽核",
        "",
        f"統計區間：{w['start'][:10]} 至 {w['end'][:10]}（{w['days']} 天）。區間內 {w['records_in_window']} 筆紀錄，"
        f"略過 {w['skipped_lines']} 行無法解析的資料。目前有紀錄的檢查共 {rep['check_total']} 項。",
        "",
        "## 1. 三個 P 的失敗分布",
        "",
        *_table(["類別", "失敗次數"], [[c, rep["failure_distribution"][c]] for c in CATEGORIES]),
        "",
        "## 2. 每項檢查的投資報酬",
        "",
        "真攔截 = 攔截 - 誤判；淨值 = 真攔截 - 誤判。",
        "",
    ]
    if rep["checks"]:
        lines += _table(["檢查", "攔截", "誤判", "真攔截", "淨值", "通過"],
                        [[c["check_id"], c["catches"], c["false_positives"], c["real_catches"], c["net_value"], c["passes"]] for c in rep["checks"]])
    else:
        lines.append("區間內沒有檢查紀錄。")
    lines += ["", "## 3. 決策者注意力帳單", "", f"區間內共打斷決策者 {bill['total']} 次。", ""]
    lines += _table(["風險分級", "打斷次數", "備註"], [
        [t, n, "低風險過度升級，應改由機器驗證加獨立盲審放行" if t in bill["low_risk_over_escalations"] else ""]
        for t, n in bill["by_tier"].items()
    ])
    lines += ["", "## 4. 自動修剪候選", ""]
    if rep["pruning_candidates"]:
        lines += _table(["檢查", "原因", "建議"], [[p["check_id"], p["reason"], p["advice"]] for p in rep["pruning_candidates"]])
    else:
        lines.append("沒有修剪候選。")
    lines += ["", "## 5. 升級為硬閘門的候選", ""]
    if rep["hardening_candidates"]:
        lines += _table(["錯誤類別", "發生次數", "建議"], [[h["error_class"], h["count"], h["advice"]] for h in rep["hardening_candidates"]])
    else:
        lines.append("沒有重複發生且尚未自動檢查的錯誤。")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Gate 4: weekly anti-rot health audit")
    ap.add_argument("--input", required=True, help="JSONL file of gate and error records")
    ap.add_argument("--window-days", type=int, default=28)
    ap.add_argument("--format", choices=["md", "json"], default="md")
    ap.add_argument("--json", action="store_true", help="Same as --format json")
    ap.add_argument("--now", default="", help="Override the window end (ISO 8601); for reproducible runs")
    args = ap.parse_args(argv)

    path = Path(args.input)
    if not path.is_file():
        print(f"找不到輸入檔：{args.input}", file=sys.stderr)
        return 2
    now = parse_ts(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    if now is None or args.window_days < 1:
        print("參數錯誤：--now 必須是 ISO 8601 時間，--window-days 必須大於 0", file=sys.stderr)
        return 2
    records, skipped = load_records(path)
    rep = audit(records, now, args.window_days, skipped)
    if args.json or args.format == "json":
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(render_md(rep), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
