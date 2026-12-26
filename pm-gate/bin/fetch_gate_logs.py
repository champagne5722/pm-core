#!/usr/bin/env python3
"""Download the gate logs that CI kept as artifacts, for weekly_audit.py (Python 3 stdlib only, plus the gh CLI).

Finds every artifact named pm-gate-events-* or pm-handoff-events-* created in the period, and merges their lines
into one JSONL file. Identical lines are kept once. Expired artifacts are skipped and counted.

Usage:
  fetch_gate_logs.py --repo OWNER/NAME [--days 35] --out FILE.jsonl

Exit 0: done, including when there are no records. Exit 2: bad arguments, gh missing or not logged in, the repo is
unreadable, or a download failed; --out is then left untouched, because a partial log would give wrong audit numbers.
Read-only. Uses the active gh account or GH_TOKEN; never switches accounts and never prints a token.
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

PREFIXES = ("pm-gate-events-", "pm-handoff-events-")
DEFAULT_DAYS = 35  # same as retention-days in the workflow templates
PAGE_SIZE = 100
TIMEOUT_SECONDS = 120
TOKEN = re.compile(r"\b(?:gh[a-z]_|github_pat_)\w+")


class FetchError(Exception):
    pass


class ArtifactExpired(Exception):
    pass


def gh_api(path: str) -> bytes:
    try:
        proc = subprocess.run(["gh", "api", path], capture_output=True, timeout=TIMEOUT_SECONDS, check=False)
    except FileNotFoundError:
        raise FetchError("找不到 gh。請先安裝 GitHub CLI。")
    except subprocess.TimeoutExpired:
        raise FetchError(f"gh 超過 {TIMEOUT_SECONDS} 秒沒有回應。")
    if proc.returncode == 0:
        return proc.stdout
    message = TOKEN.sub("[已遮蔽]", proc.stderr.decode("utf-8", "replace").strip())
    status = re.search(r"\(HTTP (\d{3})\)", message)
    code = status.group(1) if status else ""
    if code == "410":
        raise ArtifactExpired
    if proc.returncode == 4 or code == "401":
        raise FetchError(f"gh 未登入，或登入已失效。gh 的訊息：{message}")
    if code in ("403", "404"):
        raise FetchError(f"目前的 gh 帳號讀不到這個 repo 或附件。gh 的訊息：{message}")
    raise FetchError(f"gh 執行失敗。gh 的訊息：{message or '無'}")


def list_logs(repo: str, since: dt.datetime) -> list[dict]:
    """Log artifacts created since the given time, expired ones included."""
    found: dict[int, dict] = {}  # by id: a new artifact shifts the pages while we read them
    page = 1
    while True:
        try:
            rows = json.loads(gh_api(f"repos/{repo}/actions/artifacts?per_page={PAGE_SIZE}&page={page}"))["artifacts"]
            for a in rows:
                created = dt.datetime.fromisoformat(a["created_at"].replace("Z", "+00:00"))
                if a["name"].startswith(PREFIXES) and created >= since:
                    found[a["id"]] = a
        except (ValueError, KeyError, TypeError, AttributeError, ArtifactExpired):
            raise FetchError("GitHub 回傳的附件清單無法解析。")
        if len(rows) < PAGE_SIZE:
            return list(found.values())
        page += 1


def read_lines(repo: str, artifact: dict) -> list[str]:
    """Non-empty lines of the .jsonl files in one artifact. Read in memory; nothing is extracted to disk."""
    try:
        with zipfile.ZipFile(io.BytesIO(gh_api(f"repos/{repo}/actions/artifacts/{artifact['id']}/zip"))) as z:
            text = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".jsonl"))
    except FetchError as exc:
        raise FetchError(f"下載附件 {artifact['name']} 失敗。{exc}")
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
        raise FetchError(f"附件 {artifact['name']} 的壓縮檔損壞，無法讀取。")
    return [line for line in (raw.strip() for raw in text.split("\n")) if line]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Merge the gate logs kept by CI into one JSONL file")
    ap.add_argument("--repo", required=True, help="OWNER/NAME")
    ap.add_argument("--days", type=int, default=DEFAULT_DAYS, help="Look back this many days (default: 35)")
    ap.add_argument("--out", required=True, help="JSONL file to write; replaced when it exists")
    args = ap.parse_args(argv)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo):
        print("參數錯誤：--repo 必須是 OWNER/NAME", file=sys.stderr)
        return 2
    if not 1 <= args.days <= 3650:
        print("參數錯誤：--days 必須介於 1 與 3650", file=sys.stderr)
        return 2

    lines: list[str] = []
    fetched = expired = 0
    try:
        for artifact in list_logs(args.repo, dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=args.days)):
            if artifact.get("expired"):
                expired += 1
                continue
            try:
                lines += read_lines(args.repo, artifact)
                fetched += 1
            except ArtifactExpired:
                expired += 1
        unique = list(dict.fromkeys(lines))
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("".join(line + "\n" for line in unique), encoding="utf-8")
    except FetchError as exc:
        print(f"無法取得檢查紀錄：{exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"無法寫入 {args.out}：{exc.strerror}", file=sys.stderr)
        return 2

    if not unique:
        print(f"最近 {args.days} 天沒有紀錄。")
    print(f"寫入 {len(unique)} 筆紀錄到 {args.out}。讀取附件 {fetched} 個，略過過期附件 {expired} 個，"
          f"去除重複 {len(lines) - len(unique)} 行。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
