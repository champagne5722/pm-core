#!/usr/bin/env python3
"""Download the gate logs that CI kept as artifacts, for weekly_audit.py (Python 3 stdlib only, plus the gh CLI).

Finds every artifact named pm-gate-events-* or pm-handoff-events-* created in the period, and merges their lines
into one JSONL file. Expired artifacts are skipped and counted.

Usage:
  fetch_gate_logs.py --repo OWNER/NAME [--days 35] --out FILE.jsonl

Exit 0: done, including when there are no records. Exit 2: bad arguments, gh missing or not logged in, the repo is
unreadable, or a download failed; --out is then left untouched, because a partial log would give wrong audit numbers.
This command only reads. Uses the active gh account or GH_TOKEN; never switches accounts and never prints a token.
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
import zlib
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


def gh_api(path: str, send: dict | None = None) -> bytes:
    """GET, or POST when there is something to send. Raises FetchError."""
    command = ["gh", "api", path] + (["--method", "POST", "--input", "-"] if send is not None else [])
    try:
        proc = subprocess.run(command, input=json.dumps(send).encode() if send is not None else None, capture_output=True, timeout=TIMEOUT_SECONDS, check=False)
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
    if code in ("403", "404") and send is not None:
        raise FetchError(f"GitHub 拒絕這次寫入。gh 的訊息：{message}")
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
    except (zipfile.BadZipFile, zlib.error, RuntimeError, NotImplementedError):
        raise FetchError(f"附件 {artifact['name']} 的壓縮檔損壞，無法讀取。")
    return [line for line in (raw.strip() for raw in text.split("\n")) if line]


def fetch(repo: str, days: int = DEFAULT_DAYS) -> tuple[list[str], int, int]:
    """(log lines, artifacts read, artifacts expired) of one repo. Raises FetchError."""
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise FetchError("repo 名稱必須是 OWNER/NAME。")
    lines: list[str] = []
    fetched = expired = 0
    for artifact in list_logs(repo, dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)):
        if artifact.get("expired"):
            expired += 1
            continue
        try:
            lines += read_lines(repo, artifact)
            fetched += 1
        except ArtifactExpired:
            expired += 1
    return lines, fetched, expired


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Merge the gate logs kept by CI into one JSONL file")
    ap.add_argument("--repo", required=True, help="OWNER/NAME")
    ap.add_argument("--days", type=int, default=DEFAULT_DAYS, help="Look back this many days (default: 35)")
    ap.add_argument("--out", required=True, help="JSONL file to write; replaced when it exists")
    args = ap.parse_args(argv)
    if not 1 <= args.days <= 3650:
        print("參數錯誤：--days 必須介於 1 與 3650", file=sys.stderr)
        return 2

    try:
        lines, fetched, expired = fetch(args.repo, args.days)
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    except FetchError as exc:
        print(f"無法取得檢查紀錄：{exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"無法寫入 {args.out}：{exc.strerror}", file=sys.stderr)
        return 2

    if not lines:
        print(f"最近 {args.days} 天沒有紀錄。")
    print(f"寫入 {len(lines)} 筆紀錄到 {args.out}。讀取附件 {fetched} 個，略過過期附件 {expired} 個。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
