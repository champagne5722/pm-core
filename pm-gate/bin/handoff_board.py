#!/usr/bin/env python3
"""One Markdown table of every open work item, built from the four-line handoff whiteboards (stdlib only).

Usage:
  gh issue list --state open --limit 500 --json number,title,body,comments,url > issues.json
  handoff_board.py --issues-json issues.json --timezone Asia/Taipei [--output board.md]
  handoff_board.py --dir issues/ [--output board.md]

Whiteboards are read and judged by pm_gate.py, so this table and the handoff gate never disagree on the format.
Comment times are converted to --timezone, the timezone the whiteboards are written in. A folder of .md files
holds no comment times, so staleness is judged only with --issues-json.
Exit code: 0 when the table was written, whatever it shows; 2 on unusable input.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

import pm_gate

GATE_COMMENT = "<!-- pm-handoff-gate -->"
EXPORT_LIMIT = 100  # `gh issue list` returns only the first 100 comments of an issue
WAITING = ("待決策者拍板", "待你拍板")
AUTO = "AI 可自動執行"
NOT_FILLED = "未填"
PROBLEMS = {"HANDOFF-STALE": "過期", "HANDOFF-BAD-STATUS": "缺漏：第 1 行 狀態與日期"}


class Item(NamedTuple):
    ref: str
    title: str
    board: pm_gate.Whiteboard
    latest: str
    problems: list[str]

    @property
    def rank(self) -> int:
        if self.problems:
            return 0
        return 1 if self.board.state in WAITING else 3 if self.board.state == AUTO else 2


def cell(text: str, limit: int = 160) -> str:
    """Project text inside a table cell or link line: no HTML, mention, link, or column break."""
    text = " ".join(text.split())
    text = text if len(text) <= limit else text[:limit - 1] + "…"
    return pm_gate.safe_text(text).replace("\\[", "&#91;").replace("]", "&#93;").replace("|", "&#124;")


def is_bot(comment: dict[str, Any]) -> bool:
    author = comment.get("author") or {}
    login = str(author.get("login", ""))
    return bool(author.get("is_bot")) or login == "github-actions" or login.endswith("[bot]") or GATE_COMMENT in str(comment.get("body") or "")


def latest_comment(comments: list[dict[str, Any]], tz: ZoneInfo) -> str:
    """Newest human comment as 'YYYY-MM-DD HH:MM' in tz. An unreadable time is returned as is, so the check refuses it."""
    times = []
    for c in comments:
        if is_bot(c):
            continue
        raw = str(c.get("createdAt") or "?")
        try:
            at = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return raw
        times.append(at if at.tzinfo else at.replace(tzinfo=dt.timezone.utc))
    return max(times).astimezone(tz).strftime("%Y-%m-%d %H:%M") if times else ""


def make_item(ref: str, title: str, body: str, latest: str = "", truncated: bool = False) -> Item:
    board = pm_gate.parse_whiteboard(body)
    problems = [PROBLEMS[cid] for cid in (f.split(":", 1)[0] for f in pm_gate.check_whiteboard(board, title, latest)) if cid in PROBLEMS]
    if board.missing:
        problems.append("缺漏：" + "、".join(board.missing))
    if truncated and "過期" not in problems:
        problems.append(f"留言達 {EXPORT_LIMIT} 則，匯出可能不完整，請人工確認是否過期")
    return Item(ref, title, board, latest, problems)


def items_from_json(path: Path, tz: ZoneInfo) -> list[Item]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(i, dict) for i in data):
        raise ValueError("內容必須是議題陣列")
    items = []
    for i in data:
        number, url, comments = f"#{i.get('number', '?')}", str(i.get("url") or ""), i.get("comments") or []
        ref = f"[{cell(number)}]({url})" if re.fullmatch(r"https?://[^\s()<>|\[\]]+", url) else cell(number)
        items.append(make_item(ref, str(i.get("title") or ""), str(i.get("body") or ""), latest_comment(comments, tz), len(comments) == EXPORT_LIMIT))
    return items


def items_from_dir(folder: Path) -> list[Item]:
    if not folder.is_dir():
        raise ValueError("找不到資料夾")
    items = []
    for p in sorted(folder.glob("*.md")):
        text = p.read_text(encoding="utf-8", errors="ignore")
        heading = re.search(r"(?m)^#+[ \t]+(.+)$", text)
        items.append(make_item(cell(p.name), heading.group(1) if heading else "", text))
    return items


def render(items: list[Item]) -> str:
    items = sorted(items, key=lambda i: i.rank)
    lines = [
        "# 進行中工作總表", "",
        f"- 進行中：{len(items)}",
        f"- 白板需修復或更新（過期/缺漏）：{sum(bool(i.problems) for i in items)}",
        f"- 等決策者拍板：{sum(i.board.state in WAITING for i in items)}",
        f"- AI 可自動執行（只計白板正常的工作）：{sum(i.board.state == AUTO and not i.problems for i in items)}", "",
    ]
    if not items:
        return "\n".join(lines + ["目前沒有進行中的工作。"]) + "\n"
    lines += ["| 編號/標題 | 狀態與更新時間 | 最新留言時間 | 下一步 | 檢查 |", "| --- | --- | --- | --- | --- |"]
    for i in items:
        status = " ".join(str(v) for v in (i.board.state or "狀態未填", i.board.stamp) if v)
        row = (f"{i.ref} {cell(i.title)}".strip(), status, cell(i.latest) or "無", cell(i.board.contents.get(4, NOT_FILLED)), "；".join(i.problems) or "正常")
        lines.append(f"| {' | '.join(row)} |")
    goals = [f"- {i.ref} {cell(i.title, 60)}：{cell(i.board.contents[2], 300)}" for i in items if 2 in i.board.contents]
    if goals:
        lines += ["", "## 目標與三個 P", "", *goals]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Render one Markdown table of all open work items from their handoff whiteboards")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--issues-json", help="Output of: gh issue list --state open --json number,title,body,comments,url")
    src.add_argument("--dir", help="Folder of .md issue files (no comment times, so staleness is not judged)")
    ap.add_argument("--timezone", default="UTC", help="Timezone the whiteboards are written in, e.g. Asia/Taipei (default UTC)")
    ap.add_argument("--output", default="", help="Write the table to this file instead of standard output")
    args = ap.parse_args(argv)
    try:
        tz = ZoneInfo(args.timezone)
    except (KeyError, ValueError, OSError):  # ZoneInfoNotFoundError is a KeyError
        print(f"找不到時區 {args.timezone!r}，請用 Asia/Taipei 這類名稱", file=sys.stderr)
        return 2
    try:
        items = items_from_json(Path(args.issues_json), tz) if args.issues_json else items_from_dir(Path(args.dir))
    except (OSError, ValueError, AttributeError, TypeError) as exc:
        print(f"無法讀取 {args.issues_json or args.dir}：{exc}", file=sys.stderr)
        return 2
    text = render(items)
    if args.output:
        dest = Path(args.output)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
