#!/usr/bin/env python3
"""Create a new project from starter-template/ with all gates switched on (Python 3 stdlib only).

    python3 pm-gate/bin/init_project.py --target ../my-app --project my-app --dry-run

Nothing is written when any file conflicts, unless --force is given. Files that are already identical are skipped.
Exit codes: 0 done (or a clean dry run), 1 conflicts, 2 invalid arguments.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

TEMPLATE_DIR = Path(__file__).resolve().parent.parent.parent / "starter-template"
PLACEHOLDER = "__PROJECT_NAME__"
SHA_RE = re.compile(r"[0-9a-f]{40}")
PINNED_REF_RE = re.compile(r"(?m)^(\s*ref:\s*)[0-9a-f]{40}\b")
# The name lands in YAML and Markdown, so it must stay a plain string in both.
PROJECT_RE = re.compile(r"(?!\d+$)(?!(?:true|false|null|yes|no|on|off)$)\w[\w.-]{0,99}", re.I)
IGNORED_NAMES = {".DS_Store"}

CREATE, SKIP, OVERWRITE, CONFLICT = "建立", "跳過（內容相同）", "覆寫", "衝突（檔案已存在）"
BLOCKED = "無法寫入（位置被資料夾或外部連結占用）"


def render(rel: str, text: str, project: str, ref: str) -> str:
    if ref and rel.startswith(".github/workflows/"):
        text = PINNED_REF_RE.sub(lambda m: m.group(1) + ref, text)
    return text.replace(PLACEHOLDER, project)


def _blocked(dest: Path, target: Path) -> bool:
    """True when writing would leave the target through a symlink, or a needed folder or file name is taken."""
    try:
        dest.resolve().relative_to(target)
    except ValueError:
        return True
    if dest.is_symlink() or (dest.exists() and not dest.is_file()):
        return True
    parent = dest.parent
    while parent != target and not parent.exists():
        parent = parent.parent
    return parent.exists() and not parent.is_dir()


def plan(target: Path, project: str, ref: str = "", force: bool = False) -> list[tuple[str, str, bytes]]:
    """(action, relative path, content) for every template file. Reads only."""
    items = []
    for src in sorted(p for p in TEMPLATE_DIR.rglob("*") if p.is_file() and p.name not in IGNORED_NAMES):
        rel = src.relative_to(TEMPLATE_DIR).as_posix()
        content = render(rel, src.read_text(encoding="utf-8"), project, ref).encode("utf-8")
        dest = target / rel
        if _blocked(dest, target):
            action = BLOCKED
        elif not dest.exists():
            action = CREATE
        elif dest.read_bytes() == content:
            action = SKIP
        else:
            action = OVERWRITE if force else CONFLICT
        items.append((action, rel, content))
    return items


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Create a new project from the pm-core starter template")
    ap.add_argument("--target", required=True, help="Target project folder; created when missing")
    ap.add_argument("--project", required=True, help="Project name that replaces " + PLACEHOLDER)
    ap.add_argument("--pm-core-ref", default="", help="40-char lowercase commit SHA of pm-core to pin in the workflows")
    ap.add_argument("--dry-run", action="store_true", help="List what would happen without writing")
    ap.add_argument("--force", action="store_true", help="Overwrite existing files")
    args = ap.parse_args(argv)

    if not PROJECT_RE.fullmatch(args.project):
        ap.error("--project 只能用文字、數字、底線、點與連字號，不可為純數字或 true、false 這類保留字")
    if args.pm_core_ref and not SHA_RE.fullmatch(args.pm_core_ref):
        ap.error("--pm-core-ref 必須是 40 碼小寫十六進位的提交雜湊")
    target = Path(args.target).resolve()
    if target.exists() and not target.is_dir():
        ap.error("--target 必須是資料夾")
    if not TEMPLATE_DIR.is_dir():
        ap.error("找不到 starter-template，請從完整的 pm-core 專案執行")

    items = plan(target, args.project, args.pm_core_ref, args.force)
    refused = [rel for action, rel, _ in items if action in (CONFLICT, BLOCKED)]
    for action, rel, _ in items:
        print(f"{action}：{rel}")
    if refused:
        print(f"結果：有 {len(refused)} 個檔案衝突，沒有寫入任何檔案。確認可以覆寫後加上 --force；無法寫入的位置要先手動處理。")
        return 1
    count = sum(action != SKIP for action, _, _ in items)
    if args.dry_run:
        print(f"結果：預覽模式，沒有寫入任何檔案。正式執行會寫入 {count} 個檔案。")
        return 0
    for action, rel, content in items:
        if action != SKIP:
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
    print(f"結果：已寫入 {count} 個檔案。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
