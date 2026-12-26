#!/usr/bin/env python3
"""Connect a project to the gates from starter-template/, and check the connection (Python 3 stdlib only).

    init_project.py --target ../my-app --project my-app [--dry-run]    new project, all files
    init_project.py --target ../my-app --project my-app --existing     existing project, only the missing gate files
    init_project.py --target ../my-app --check                         self-check, reads only

New project: nothing is written when any file conflicts, unless --force is given. Identical files are skipped.
Existing project: never overwrites; ends with the list of changes the project still has to make itself.
Self-check: five results, each failure with the next step. Uses the active gh account and never switches accounts.
Exit codes: 0 done (or a clean dry run, or every result passed), 1 conflicts or a failed result, 2 invalid arguments.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

import pm_gate
from fetch_gate_logs import ArtifactExpired, FetchError, gh_api
from gh_account_guard import push_owner

CORE_DIR = Path(__file__).resolve().parent.parent.parent
TEMPLATE_DIR = CORE_DIR / "starter-template"
PR_WORKFLOW, HANDOFF_WORKFLOW = ".github/workflows/pm-gate.yml", ".github/workflows/pm-handoff-gate.yml"
PR_TEMPLATE, ISSUE_TEMPLATE = ".github/PULL_REQUEST_TEMPLATE.md", ".github/ISSUE_TEMPLATE/work-item.md"
EXISTING_FILES = ("project.yaml", PR_WORKFLOW, HANDOFF_WORKFLOW, ISSUE_TEMPLATE, PR_TEMPLATE, pm_gate.ERROR_LOG_DEFAULT)
# Without these the workflow still runs, but a gate silently has nothing to check.
WORKFLOW_NEEDS = {PR_WORKFLOW: ("--diff-files", "--pr-body", "--pr-comments"), HANDOFF_WORKFLOW: ("minute: '2-digit'", "--latest-comment-date")}
REQUIRED_CHECK = "pm-gate"  # the job name in the PR workflow
CHECK_PROGRAM = "pm-gate/bin/pm_gate.py"
PLACEHOLDER = "__PROJECT_NAME__"
SHA_RE = re.compile(r"[0-9a-f]{40}")
PINNED_REF_RE = re.compile(r"(?m)^(\s*ref:\s*)[0-9a-f]{40}\b")
# The name lands in YAML and Markdown, so it must stay a plain string in both.
PROJECT_RE = re.compile(r"(?!\d+$)(?!(?:true|false|null|yes|no|on|off)$)\w[\w.-]{0,99}", re.I)
IGNORED_NAMES = {".DS_Store"}

CREATE, SKIP, OVERWRITE, CONFLICT, KEEP = "建立", "跳過（內容相同）", "覆寫", "衝突（檔案已存在）", "保留既有檔案"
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


def _taken(rel: str, target: Path) -> bool:
    """True when the project already has this file. GitHub ignores case, and accepts a PR template in three places."""
    dest = target / rel
    folders = [dest.parent] + ([target, target / "docs"] if rel == PR_TEMPLATE else [])
    return any(p.name.lower() == dest.name.lower() for d in folders if d.is_dir() for p in d.iterdir())


def _gates(target: Path) -> dict:
    """The gates section of the project's project.yaml; empty when it is missing or cannot be read."""
    path = target / "project.yaml"
    try:
        return pm_gate._gates(pm_gate.parse_simple_yaml(path.read_text(encoding="utf-8", errors="ignore"))) if path.is_file() else {}
    except ValueError:
        return {}


def plan(target: Path, project: str, ref: str = "", force: bool = False, existing: bool = False) -> list[tuple[str, str, bytes]]:
    """(action, relative path, content) for every template file, or only the gate files. Reads only."""
    items = []
    for src in sorted(p for p in TEMPLATE_DIR.rglob("*") if p.is_file() and p.name not in IGNORED_NAMES):
        rel = src.relative_to(TEMPLATE_DIR).as_posix()
        if existing and (rel not in EXISTING_FILES or (rel == pm_gate.ERROR_LOG_DEFAULT and _gates(target).get("error_log"))):
            continue
        content = render(rel, src.read_text(encoding="utf-8"), project, ref).encode("utf-8")
        dest = target / rel
        if existing and _taken(rel, target):
            action = SKIP if dest.is_file() and dest.read_bytes() == content else KEEP
        elif _blocked(dest, target):
            action = BLOCKED
        elif not dest.exists():
            action = CREATE
        elif dest.read_bytes() == content:
            action = SKIP
        else:
            action = OVERWRITE if force else CONFLICT
        items.append((action, rel, content))
    return items


# ---------------------------------------------------------------- self-check: each returns (problem, next step), "" when it passed

def _git(folder: Path, *args: str) -> bytes | None:
    proc = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, check=False)
    return proc.stdout if proc.returncode == 0 else None


def _check_config(target: Path) -> tuple[str, str]:
    path = target / "project.yaml"
    if not path.is_file():
        return "找不到 project.yaml", "用 --existing 補上設定檔"
    problems = pm_gate.check_config_schema(path.read_text(encoding="utf-8", errors="ignore"))
    if not problems:
        gates = _gates(target)
        problems = [f"gates.{key} 不是 true，沒有強制每個 PR 都要有{what}" for key, what in
                    (("require_pr_spec", "規格"), ("require_pr_review", "獨立盲審")) if gates.get(key) is not True]
        if not gates.get("spec_globs"):
            problems.append("gates.spec_globs 沒有設定，找不到規格檔")
        log = gates.get("error_log") or pm_gate.ERROR_LOG_DEFAULT
        if not (target / log).is_file():
            problems.append(f"錯誤紀錄檔 {log} 不存在，關卡 4 沒有檢查對象")
    return "；".join(problems), "照上面的原因修改，寫法見 starter-template/project.yaml 與 starter-template/docs/error-log.md"


def _check_workflow(target: Path, rel: str) -> tuple[str, str]:
    path = target / rel
    if not path.is_file():
        return f"找不到 {rel}", "用 --existing 補上流程檔"
    text = path.read_text(encoding="utf-8", errors="ignore")
    blocks = [b for b in re.split(r"(?m)^(?=\s*-\s+)", text) if re.search(r"(?m)^\s*repository:\s*['\"]?champagne5722/pm-core\b", b)]
    if not blocks:
        return f"{rel} 沒有取用 pm-core 的檢查程式", "用 pm-gate/ci/ 的範本整份取代"
    head = (_git(CORE_DIR, "rev-parse", "HEAD") or b"").decode().strip()
    repin = f"先更新本機的 pm-core，再把 ref 改成檢查程式目前的版本 {head or '（這份 pm-core 沒有版本紀錄，請改用 git clone 取得）'}"
    problems = pm_gate.check_ci_workflow_safety(text)
    if problems:
        return "；".join(problems), repin
    active = re.sub(r"(?m)(?:^|\s)#.*$", "", text)
    missing = [need for need in WORKFLOW_NEEDS[rel] if need not in active]
    if missing:
        return f"{rel} 的內容是舊版，缺少 {'、'.join(missing)}，對應的檢查不會作用", "用 pm-gate/ci/ 的範本整份取代"
    # Same program = same version. Comparing commit hashes would fail after every change to a document.
    current = (CORE_DIR / CHECK_PROGRAM).read_bytes()
    for ref in re.findall(r"(?m)^\s*ref:\s*([0-9a-f]{40})\b", "\n".join(blocks)):
        pinned = _git(CORE_DIR, "show", f"{ref}:{CHECK_PROGRAM}")
        if pinned is None:
            return f"在本機的 pm-core 找不到 {rel} 釘選的版本 {ref}", repin
        if pinned != current:
            return f"{rel} 釘選的 {ref} 和檢查程式目前的版本不同", repin
    return "", ""


def _check_entry(target: Path) -> tuple[str, str]:
    path = target / "AGENTS.md"
    body = pm_gate.field(path.read_text(encoding="utf-8", errors="ignore"), r"每個變更要交(?:出)?什麼", mode="heading") if path.is_file() else None
    if pm_gate._filled((body or "").splitlines()):
        return "", ""
    return ("AGENTS.md 沒有寫「每個變更要交什麼」" if path.is_file() else "找不到 AGENTS.md",
            "在 AGENTS.md 加上標題「每個變更要交什麼」與內容，可參考 starter-template/AGENTS.md，連結改成專案內的實際位置")


def _check_required(target: Path) -> tuple[str, str]:
    url = (_git(target, "remote", "get-url", "origin") or b"").decode().strip()
    m = re.search(r"[/:]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", url)
    if not m or not push_owner(url):
        return "查不到：這個資料夾沒有連到 GitHub 的 origin", "建立 GitHub repo 並推送後再執行一次"
    repo = m.group(1)
    try:
        branch = json.loads(gh_api(f"repos/{repo}"))["default_branch"]
        data = json.loads(gh_api(f"repos/{repo}/branches/{quote(branch, safe='')}"))
        required = set(((data.get("protection") or {}).get("required_status_checks") or {}).get("contexts") or [])
        if REQUIRED_CHECK not in required:
            for rule in json.loads(gh_api(f"repos/{repo}/rules/branches/{quote(branch, safe='')}")):
                if rule["type"] == "required_status_checks":
                    required |= {c["context"] for c in rule["parameters"]["required_status_checks"]}
    except FetchError as exc:
        if "Upgrade to GitHub" in str(exc):
            return ("主線沒有設定必過檢查，而且目前的方案不支援：免費方案的私有 repo 不能設定",
                    "改用付費方案或把 repo 改成公開。都不做時，檢查只會顯示結果，擋不住合併")
        return f"查不到。{' '.join(str(exc).split())}", "確認目前的 gh 帳號能讀這個 repo，再執行一次"
    except (ValueError, KeyError, TypeError, AttributeError, ArtifactExpired):
        return "查不到：GitHub 回傳的內容無法解析", "稍後再執行一次"
    if REQUIRED_CHECK in required:
        return "", ""
    return (f"主線 {branch} 的必過檢查沒有 {REQUIRED_CHECK}", f"在 GitHub 的分支保護規則，把 {REQUIRED_CHECK} 設為 {branch} 的必要檢查")


def self_check(target: Path) -> list[tuple[str, str, str]]:
    """(item, problem, next step). An empty problem means the item passed. Reads only."""
    return [
        ("設定檔", *_check_config(target)),
        ("PR 檢查流程檔", *_check_workflow(target, PR_WORKFLOW)),
        ("交接白板流程檔", *_check_workflow(target, HANDOFF_WORKFLOW)),
        ("入口檔", *_check_entry(target)),
        ("主線必過檢查", *_check_required(target)),
    ]


def remaining_changes(target: Path, items: list[tuple[str, str, bytes]]) -> list[str]:
    """What --existing cannot do for the project: kept files, failed self-check items, and old files the gates may block."""
    todo = [f"{rel}：保留了專案原本的內容，對照 starter-template/{rel} 補上缺的欄位" for action, rel, _ in items
            if action == KEEP and rel not in (PR_WORKFLOW, HANDOFF_WORKFLOW)]
    if any(action == CREATE and rel == "project.yaml" for action, rel, _ in items):
        todo.append("project.yaml：把 spec_globs、delivery_globs、pm_report_globs 改成專案實際放規格、交付與報告的位置")
    todo += [f"{item}：{problem}。下一步：{step}" for item, problem, step in self_check(target) if problem]
    return todo + ["舊規格：之後的 PR 仍會連結的舊規格，先補齊關卡 1 的欄位。PR 連結到的規格會用新規則檢查",
                   "既有內容：執行 pm_gate.py --repo <專案> --gate all，修正被擋下的檔案"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Connect a project to the pm-core gates, or check the connection")
    ap.add_argument("--target", required=True, help="Target project folder; created when missing")
    ap.add_argument("--project", default="", help="Project name that replaces " + PLACEHOLDER + "; required except with --check")
    ap.add_argument("--pm-core-ref", default="", help="40-char lowercase commit SHA of pm-core to pin in the workflows")
    ap.add_argument("--dry-run", action="store_true", help="List what would happen without writing")
    ap.add_argument("--force", action="store_true", help="Overwrite existing files")
    ap.add_argument("--existing", action="store_true", help="Add only the missing gate files to an existing project; never overwrites")
    ap.add_argument("--check", action="store_true", help="Self-check: report whether the project is connected correctly; reads only")
    args = ap.parse_args(argv)

    if args.check:
        target = Path(args.target).resolve()
        if not target.is_dir():
            ap.error("--target 必須是既有的資料夾")
        results = self_check(target)
        for item, problem, step in results:
            print(f"不通過：{item}。{problem}。下一步：{step}。" if problem else f"通過：{item}")
        failed = sum(bool(problem) for _, problem, _ in results)
        print(f"結果：{len(results) - failed} 項通過，{failed} 項不通過。")
        return 1 if failed else 0
    if args.existing and args.force:
        ap.error("--existing 不覆寫任何檔案，不能和 --force 一起用")
    if not PROJECT_RE.fullmatch(args.project):
        ap.error("--project 只能用文字、數字、底線、點與連字號，不可為純數字或 true、false 這類保留字")
    if args.pm_core_ref and not SHA_RE.fullmatch(args.pm_core_ref):
        ap.error("--pm-core-ref 必須是 40 碼小寫十六進位的提交雜湊")
    target = Path(args.target).resolve()
    if target.exists() and not target.is_dir():
        ap.error("--target 必須是資料夾")
    if not TEMPLATE_DIR.is_dir():
        ap.error("找不到 starter-template，請從完整的 pm-core 專案執行")

    items = plan(target, args.project, args.pm_core_ref, args.force, args.existing)
    refused = [rel for action, rel, _ in items if action in (CONFLICT, BLOCKED)]
    for action, rel, _ in items:
        print(f"{action}：{rel}")
    if refused:
        print(f"結果：有 {len(refused)} 個檔案衝突，沒有寫入任何檔案。確認可以覆寫後加上 --force；無法寫入的位置要先手動處理。")
        return 1
    count = sum(action in (CREATE, OVERWRITE) for action, _, _ in items)
    if args.dry_run:
        print(f"結果：預覽模式，沒有寫入任何檔案。正式執行會寫入 {count} 個檔案。")
        return 0
    for action, rel, content in items:
        if action in (CREATE, OVERWRITE):
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
    print(f"結果：已寫入 {count} 個檔案。")
    if args.existing:
        print("這個專案還要自己改的地方：")
        for change in remaining_changes(target, items):
            print(f"- {change}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
