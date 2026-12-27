#!/usr/bin/env python3
"""Connect a project to the gates from starter-template/, and check the connection (Python 3 stdlib only).

    init_project.py --target ../my-app --project my-app [--dry-run]    new project, all files
    init_project.py --target ../my-app --project my-app --existing     existing project, only the missing gate files
    init_project.py --target ../my-app --check                         self-check, reads only

--require-check, with either of the first two, also makes pm-gate a required check of the main branch on GitHub. Refused while
that branch has commits but no pm-gate workflow yet: every open PR would wait for a check that never starts.
New project: nothing is written when any file conflicts, unless --force is given. Identical files are skipped. Ends with the self-check.
Either way nothing is written when the pinned pm-core version runs another check program than this copy.
Existing project: never overwrites; adds the missing section to AGENTS.md, and ends with the list of changes the project
still has to make itself.
Self-check: six results, each failure with the next step. Uses the active gh account and never switches accounts.
Exit codes: 0 done (or a clean dry run, or every result passed), 1 conflicts, a failed result or a check that could not be required, 2 invalid arguments.
"""
from __future__ import annotations

import argparse
import datetime as dt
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
PR_WORKFLOW, REVIEW_WORKFLOW, HANDOFF_WORKFLOW = pm_gate.PR_WORKFLOW, pm_gate.REVIEW_WORKFLOW, pm_gate.HANDOFF_WORKFLOW
PR_TEMPLATE, ISSUE_TEMPLATE = ".github/PULL_REQUEST_TEMPLATE.md", ".github/ISSUE_TEMPLATE/work-item.md"
ENTRY, ENTRY_SECTION = "AGENTS.md", r"每個變更要交(?:出)?什麼"
EXISTING_FILES = (ENTRY, "project.yaml", PR_WORKFLOW, REVIEW_WORKFLOW, HANDOFF_WORKFLOW, ISSUE_TEMPLATE, PR_TEMPLATE, pm_gate.ERROR_LOG_DEFAULT)
# Without these the workflow still runs, but a gate silently has nothing to check.
WORKFLOW_NEEDS = {PR_WORKFLOW: ("branches:", "--diff-files", "--base", "--pr-body", "--pr-reviews"), REVIEW_WORKFLOW: ("pull_request_review:", "actions: write", "reRunWorkflow"),
                  HANDOFF_WORKFLOW: ("minute: '2-digit'", "--latest-comment-date", "--issue-created")}
# An older PR workflow reported a second check from the review event, and let drafts pass as skipped.
WORKFLOW_OUTDATED = {PR_WORKFLOW: ("pull_request_review:", "pull_request.draft")}
RULES = "docs/workflow.md"  # the only copy of the rules; the entry file links to it and lists where this project keeps its files
REQUIRED_CHECK = "pm-gate"  # the job name in the PR workflow
GITHUB_ACTIONS_APP = 15368  # the app that reports it; a status that someone sends by hand does not count
CHECK_PROGRAM = "pm-gate/bin/pm_gate.py"
PLACEHOLDER = "__PROJECT_NAME__"
SHA_RE = re.compile(r"[0-9a-f]{40}")
PINNED_REF_RE = re.compile(r"(?m)^(\s*ref:\s*)[0-9a-f]{40}\b")
# The name lands in YAML and Markdown, so it must stay a plain string in both.
PROJECT_RE = re.compile(r"(?!\d+$)(?!(?:true|false|null|yes|no|on|off)$)\w[\w.-]{0,99}", re.I)
IGNORED_NAMES = {".DS_Store"}

CREATE, SKIP, OVERWRITE, CONFLICT, KEEP, EXTEND = "建立", "跳過（內容相同）", "覆寫", "衝突（檔案已存在）", "保留既有檔案", "在檔尾補上段落"
BLOCKED = "無法寫入（位置被資料夾或外部連結占用）"


def _main_branch(target: Path) -> str:
    """The main branch as the local clone knows it. The self-check compares it with GitHub."""
    return (_git(target, "symbolic-ref", "--short", "refs/remotes/origin/HEAD") or b"").decode().strip().partition("/")[2] or "main"


def render(rel: str, text: str, project: str, ref: str, branch: str = "main") -> str:
    if ref and rel.startswith(".github/workflows/"):
        text = PINNED_REF_RE.sub(lambda m: m.group(1) + ref, text)
    if rel == PR_WORKFLOW:
        text = text.replace("branches: [main]", f"branches: [{branch}]", 1)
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


def _entry(target: Path, template: str) -> tuple[str, bytes]:
    """(action, content) of AGENTS.md in an existing project: the whole file, or only the section that says where each result goes."""
    dest = target / ENTRY
    if not _taken(ENTRY, target):
        return (BLOCKED if _blocked(dest, target) else CREATE), template.encode("utf-8")
    if not dest.is_file() or dest.is_symlink():
        return KEEP, b""
    old = dest.read_bytes()
    if pm_gate.field(old.decode("utf-8", "ignore"), ENTRY_SECTION, mode="heading") is not None:
        return KEEP, old
    section = re.search(r"(?ms)^## 每個變更要交什麼\n.*?(?=^## |\Z)", template).group(0)
    return EXTEND, old.rstrip(b"\n") + b"\n\n" + section.rstrip("\n").encode("utf-8") + b"\n"


def plan(target: Path, project: str, ref: str = "", force: bool = False, existing: bool = False) -> list[tuple[str, str, bytes]]:
    """(action, relative path, content) for every template file, or only the gate files. Reads only."""
    items = []
    for src in sorted(p for p in TEMPLATE_DIR.rglob("*") if p.is_file() and p.name not in IGNORED_NAMES):
        rel = src.relative_to(TEMPLATE_DIR).as_posix()
        if existing and (rel not in EXISTING_FILES or (rel == pm_gate.ERROR_LOG_DEFAULT and _gates(target).get("error_log"))):
            continue
        content = render(rel, src.read_text(encoding="utf-8"), project, ref, _main_branch(target)).encode("utf-8")
        dest = target / rel
        since = _gates(target).get("handoff_since")
        if existing and rel == "project.yaml" and (since or not _taken(rel, target)):  # issues that are already there stay as they are
            content = content.rstrip(b"\n") + f"\n  handoff_since: {since or dt.date.today().isoformat()}\n".encode("utf-8")
        if existing and rel == ENTRY:
            action, content = _entry(target, content.decode("utf-8"))
        elif existing and _taken(rel, target):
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


def _pin_problem(refs: list[str]) -> str:
    """Same program = same version. Comparing commit hashes would fail after every change to a document."""
    current = (CORE_DIR / CHECK_PROGRAM).read_bytes()
    for ref in refs:
        pinned = _git(CORE_DIR, "show", f"{ref}:{CHECK_PROGRAM}")
        if pinned is None:
            return f"在本機的 pm-core 找不到釘選的版本 {ref}"
        if pinned != current:
            return f"釘選的 {ref} 和本機檢查程式目前的版本不同"
    return ""


def _pin_advice() -> str:
    """How to pin the version of this copy. Names a commit only when GitHub has it, because the workflows fetch it from there."""
    head = (_git(CORE_DIR, "rev-parse", "HEAD") or b"").decode().strip()
    if head and _git(CORE_DIR, "branch", "-r", "--contains", head) and not _pin_problem([head]):
        return f"加上 --pm-core-ref {head}（本機目前的版本，已經推送到 GitHub）"
    return "先更新本機的 pm-core；本機的檢查程式有自己的修改時，先提交並推送到 GitHub。再加上 --pm-core-ref <已推送的 40 碼提交雜湊>"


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
    active = re.sub(r"(?m)(?:^|\s)#.*$", "", text)
    missing = [need for need in WORKFLOW_NEEDS[rel] if need not in active]
    outdated = [old for old in WORKFLOW_OUTDATED.get(rel, ()) if old in active]
    replace = "用 starter-template/.github/workflows/ 的同名檔案整份取代"
    problems = pm_gate.workflow_problems(text)
    if rel == REVIEW_WORKFLOW:  # it uses nothing from pm-core, so there is no version to compare
        if problems:
            return "；".join(problems), replace
        return (f"{rel} 的內容不完整，缺少 {'、'.join(missing)}，審查通過後不會自動重跑檢查", replace) if missing else ("", "")
    blocks = [b for b in re.split(r"(?m)^(?=\s*-\s+)", text) if re.search(r"(?m)^\s*repository:\s*['\"]?champagne5722/pm-core\b", b)]
    if not blocks:
        return f"{rel} 沒有取用 pm-core 的檢查程式", replace
    head = (_git(CORE_DIR, "rev-parse", "HEAD") or b"").decode().strip()
    repin = f"先更新本機的 pm-core，再把 ref 改成檢查程式目前的版本 {head or '（這份 pm-core 沒有版本紀錄，請改用 git clone 取得）'}，這個版本要已經推送到 GitHub"
    if problems:
        return "；".join(problems), repin
    if missing:
        return f"{rel} 的內容是舊版，缺少 {'、'.join(missing)}，對應的檢查不會作用", replace
    if outdated:
        return f"{rel} 的內容是舊版，含有 {'、'.join(outdated)}：審查通過後合併仍會被鎖住，或草稿會被當成通過", replace
    problem = _pin_problem(pm_gate.workflow_refs("\n".join(blocks)))
    return (f"{rel}：{problem}", repin) if problem else ("", "")


def _check_entry(target: Path) -> tuple[str, str]:
    path = target / ENTRY
    body = pm_gate.field(path.read_text(encoding="utf-8", errors="ignore"), ENTRY_SECTION, mode="heading") if path.is_file() else None
    if not pm_gate._filled((body or "").splitlines()):
        return ("AGENTS.md 沒有寫「每個變更要交什麼」" if path.is_file() else "找不到 AGENTS.md",
                "在 AGENTS.md 加上標題「每個變更要交什麼」與內容，照 starter-template/AGENTS.md，再把位置改成專案實際的位置")
    if RULES not in body:
        return (f"AGENTS.md 的「每個變更要交什麼」沒有連到規則正本 pm-core 的 {RULES}",
                "把這一段換成 starter-template/AGENTS.md 的同一段，只列各類產出的位置，不重抄規則")
    return "", ""


def _repo(target: Path) -> str:
    """OWNER/NAME of the GitHub remote, or empty."""
    url = (_git(target, "remote", "get-url", "origin") or b"").decode().strip()
    m = re.search(r"[/:]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", url)
    return m.group(1) if m and push_owner(url) else ""


NO_REMOTE = "這個資料夾沒有連到 GitHub 的 origin", "建立 GitHub repo 並設定 origin 後再執行一次"
LOOKUP_ERRORS = (FetchError, ArtifactExpired, ValueError, KeyError, TypeError, AttributeError)


def _lookup_problem(exc: Exception) -> tuple[str, str]:
    if "Upgrade to GitHub" in str(exc):
        return ("目前的方案不支援必過檢查：免費方案的私有 repo 不能設定",
                "改用付費方案或把 repo 改成公開。都不做時，檢查只會顯示結果，擋不住合併")
    if isinstance(exc, FetchError):
        return f"查不到。{' '.join(str(exc).split())}", "確認目前的 gh 帳號能讀這個 repo，再執行一次"
    return "查不到：GitHub 回傳的內容無法解析", "稍後再執行一次"


def _required_checks(repo: str) -> tuple[str, bool, set[str], set[str]]:
    """(main branch, whether it has a commit, checks required of everyone, checks that administrators may skip), from branch protection and rulesets."""
    branch = json.loads(gh_api(f"repos/{repo}"))["default_branch"]
    try:
        data = json.loads(gh_api(f"repos/{repo}/branches/{quote(branch, safe='')}"))
    except FetchError as exc:
        if "HTTP 404" not in str(exc):
            raise
        data = {}  # no commit yet; a ruleset can already apply
    protection = (data.get("protection") or {}).get("required_status_checks") or {}
    level, contexts = protection.get("enforcement_level"), set(protection.get("contexts") or [])
    everyone, spared = (contexts if level == name else set() for name in ("everyone", "non_admins"))  # "off" requires nothing
    if REQUIRED_CHECK not in everyone:
        for rule in json.loads(gh_api(f"repos/{repo}/rules/branches/{quote(branch, safe='')}?per_page=100")):
            if rule["type"] == "required_status_checks":
                everyone |= {c["context"] for c in rule["parameters"]["required_status_checks"]}
    return branch, bool(data), everyone, spared


def _on_github(repo: str, branch: str, rel: str) -> bool:
    try:
        gh_api(f"repos/{repo}/contents/{rel}?ref={quote(branch, safe='')}")
    except FetchError as exc:
        if "HTTP 404" in str(exc):
            return False
        raise
    return True


def _check_required(target: Path) -> tuple[str, str]:
    repo = _repo(target)
    if not repo:
        return NO_REMOTE
    try:
        branch, _, everyone, spared = _required_checks(repo)
    except LOOKUP_ERRORS as exc:
        return _lookup_problem(exc)
    if REQUIRED_CHECK in everyone:
        path = target / PR_WORKFLOW
        listed = re.search(r"(?m)^\s*branches:(.*(?:\n\s+- .*)*)", path.read_text(encoding="utf-8", errors="ignore") if path.is_file() else "")
        if listed and branch not in re.findall(r"[^\s\[\],'\"]+", re.sub(r"(?m)\s#.*$", "", listed.group(1))):
            return f"{PR_WORKFLOW} 的 branches 沒有列出主線 {branch}，合併到主線的 PR 會一直等不到檢查", f"把 branches 改成 [{branch}]"
        return "", ""
    return (f"主線 {branch} 的必過檢查有 {REQUIRED_CHECK}，但管理者可以略過" if REQUIRED_CHECK in spared else f"主線 {branch} 的必過檢查沒有 {REQUIRED_CHECK}",
            f"先確認接上的檔案已經合併進主線，而且 {REQUIRED_CHECK} 成功執行過。再執行接上專案的指令並加上 --require-check，或在 GitHub 把 {REQUIRED_CHECK} 設為 {branch} 的必要檢查，對管理者也生效")


def require_check(target: Path) -> tuple[str, str, str]:
    """(what was done, problem, next step). Adds a ruleset of its own, so checks that are already required stay as they are.

    Rulesets and branch protection apply side by side. The list of people who may bypass this one is empty, administrators included.
    """
    repo = _repo(target)
    if not repo:
        return "", *NO_REMOTE
    try:
        branch, started, everyone, _ = _required_checks(repo)
        if REQUIRED_CHECK in everyone:
            return f"主線 {branch} 已經要求 {REQUIRED_CHECK} 通過，沒有更動 GitHub 的設定。", "", ""
        if started and not _on_github(repo, branch, PR_WORKFLOW):
            return ("", f"GitHub 的主線 {branch} 還沒有 {PR_WORKFLOW}，現在設定會讓其他進行中的 PR 全部卡住",
                    f"先用 PR 把接上的檔案合併進主線，確認 {REQUIRED_CHECK} 成功執行過，再執行同一個指令")
    except LOOKUP_ERRORS as exc:
        return "", *_lookup_problem(exc)
    try:
        gh_api(f"repos/{repo}/rulesets", {
            "name": f"{REQUIRED_CHECK} required", "target": "branch", "enforcement": "active", "bypass_actors": [],
            "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
            "rules": [{"type": "required_status_checks", "parameters": {
                "required_status_checks": [{"context": REQUIRED_CHECK, "integration_id": GITHUB_ACTIONS_APP}], "strict_required_status_checks_policy": False,
                "do_not_enforce_on_create": True}}]})  # so the first push to an empty repo can create the branch
    except LOOKUP_ERRORS as exc:
        if "HTTP 404" in str(exc) or "HTTP 403" in str(exc) and "Upgrade to GitHub" not in str(exc):
            return "", f"目前的 gh 帳號沒有這個 repo 的管理者權限。{' '.join(str(exc).split())}", "請 repo 的管理者執行同一個指令"
        return "", *_lookup_problem(exc)
    return f"已在 GitHub 新增規則集，主線 {branch} 必須通過 {REQUIRED_CHECK} 才能合併，管理者也一樣。原有的必過檢查沒有更動。", "", ""


def self_check(target: Path, github: bool = True) -> list[tuple[str, str, str]]:
    """(item, problem, next step). An empty problem means the item passed. Reads only. The last item asks GitHub."""
    results = [
        ("設定檔", *_check_config(target)),
        ("PR 檢查流程檔", *_check_workflow(target, PR_WORKFLOW)),
        ("審查後重跑流程檔", *_check_workflow(target, REVIEW_WORKFLOW)),
        ("交接白板流程檔", *_check_workflow(target, HANDOFF_WORKFLOW)),
        ("入口檔", *_check_entry(target)),
    ]
    return results + ([("主線必過檢查", *_check_required(target))] if github else [])


def print_self_check(target: Path, github: bool = True) -> int:
    """Prints every result. Returns the number that failed."""
    results = self_check(target, github)
    for item, problem, step in results:
        print(f"不通過：{item}。{problem}。下一步：{step}。" if problem else f"通過：{item}")
    failed = sum(bool(problem) for _, problem, _ in results)
    print(f"結果：{len(results) - failed} 項通過，{failed} 項不通過。")
    return failed


def remaining_changes(target: Path, items: list[tuple[str, str, bytes]]) -> list[str]:
    """What --existing cannot do for the project: kept files, failed self-check items, and old files the gates may block."""
    todo = [f"{rel}：保留了專案原本的內容，對照 starter-template/{rel} 補上缺的欄位" for action, rel, _ in items
            if action == KEEP and rel not in (ENTRY, PR_WORKFLOW, REVIEW_WORKFLOW, HANDOFF_WORKFLOW)]
    if any(action == CREATE and rel == "project.yaml" for action, rel, _ in items):
        todo.append("project.yaml：把 spec_globs、delivery_globs、pm_report_globs 改成專案實際放規格、交付與報告的位置")
    if _taken("project.yaml", target) and not _gates(target).get("handoff_since"):
        todo.append("project.yaml：在 gates 加上 handoff_since: YYYY-MM-DD（今天的日期），否則舊議題有新留言時也會被檢查交接白板")
    if any(action in (CREATE, EXTEND) and rel == ENTRY for action, rel, _ in items):
        todo.append("AGENTS.md：把「每個變更要交什麼」表格裡的位置改成專案實際的位置")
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
    ap.add_argument("--require-check", action="store_true", help=f"Also make {REQUIRED_CHECK} a required check of the main branch on GitHub; adds to what is already required")
    ap.add_argument("--check", action="store_true", help="Self-check: report whether the project is connected correctly; reads only")
    args = ap.parse_args(argv)

    if args.check:
        if args.require_check:
            ap.error("--check 只讀取，不能和 --require-check 一起用")
        target = Path(args.target).resolve()
        if not target.is_dir():
            ap.error("--target 必須是既有的資料夾")
        return 1 if print_self_check(target) else 0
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
    pins = [ref for action, rel, content in items if action in (CREATE, OVERWRITE) and rel.startswith(".github/workflows/")
            for ref in pm_gate.workflow_refs(content.decode("utf-8"))]
    problem = _pin_problem(pins)
    if problem:
        print(f"結果：沒有寫入任何檔案。流程檔的版本不對：{problem}，照樣接上會讓自我檢查不通過。下一步：{_pin_advice()}。")
        return 1
    count = sum(action in (CREATE, OVERWRITE, EXTEND) for action, _, _ in items)
    if args.dry_run:
        print(f"結果：預覽模式，沒有寫入任何檔案。正式執行會寫入 {count} 個檔案。"
              + (f"也會在 GitHub 把 {REQUIRED_CHECK} 加進主線的必過檢查；主線有提交卻還沒有流程檔時不會設定。" if args.require_check else ""))
        return 0
    for action, rel, content in items:
        if action in (CREATE, OVERWRITE, EXTEND):
            dest = target / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
    print(f"結果：已寫入 {count} 個檔案。")
    if args.require_check:
        done, problem, step = require_check(target)
        print(f"沒有把 {REQUIRED_CHECK} 設為主線的必過檢查。{problem}。下一步：{step}。" if problem else done)
    if args.existing:
        print("這個專案還要自己改的地方：")
        for change in remaining_changes(target, items):
            print(f"- {change}")
        return 1 if problem else 0
    failed = print_self_check(target, github=args.require_check)
    if not args.require_check:
        print(f"還沒做：把 {REQUIRED_CHECK} 設為主線的必過檢查。檔案推送到主線後，執行接上既有專案的指令並加上 --require-check。")
    return 1 if problem or failed else 0


if __name__ == "__main__":
    sys.exit(main())
