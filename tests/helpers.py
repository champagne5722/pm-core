"""Shared synthetic fixtures. Public tests ship no private data and no real local paths."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "pm-gate" / "bin"
sys.path.insert(0, str(BIN))

# Built by concatenation so this repo's own Gate 2 scan never sees a literal home path.
REAL_HOME = "/Us" + "ers/realperson/Side/repo-wt"
LINUX_HOME = "/ho" + "me/box/.agent-personal"
WORKSPACE = "/work" + "space/my-secret-dir"


# Every way to say "not filled in yet" that any required field must refuse.
STUBS = ("待補", "待補，之後再寫", "**待補**（下週）", "待補資料", "待補：客服提供", "TBD", "TBD by Friday", "TODO", "TODO: 找客服確認", "todo，下週補", "尚未", "尚未決定", "尚未決定要看哪個數字",
         "尚未整理，之後再補", "還沒想到", "之後補上", "稍後補", "晚點補", "之後會補", "之後會再補", "容後補", "容後再補", "容後再議", "改天補上資料", "之後補充說明", "日後提供", "之後決定", "之後補，先送審", "之後再補", "之後再寫，先送審", "之後再說明細節", "待定", "待確認，下週回覆", "pending")


def init_repo(base) -> Path:
    repo = Path(base)
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    return repo


def run_cli(script: str, *args, cwd=None):
    proc = subprocess.run([sys.executable, str(BIN / script), *map(str, args)], cwd=cwd, capture_output=True, text=True, check=False)
    return proc


def run_gate(*args, cwd=None):
    proc = run_cli("pm_gate.py", *args, cwd=cwd)
    try:
        return proc.returncode, json.loads(proc.stdout)
    except ValueError:
        raise AssertionError(f"pm_gate.py did not print JSON: {proc.stdout!r} {proc.stderr!r}")


EXTERNAL_ONLY = """
## 外部對標
- 同業甲：回訪客戶免填地址，完成率 90%（來源：https://example.com/a-2026）
- 同業乙：結帳頁只留一個按鈕（來源：2026 產業調查報告第 12 頁）
- 換賽道替代方案：不改結帳頁，改成每月自動出貨的訂閱制
"""
PREMORTEM_SECTION = """
## 事前驗屍
- 一線反對者：客服覺得多一種折扣就多一種客訴
- 極端例外：同一位客戶在兩台裝置同時結帳
- 現況衝突：現有會員折扣已經占用同一個欄位
- 商業護欄：折扣超過毛利時沒有人會發現
"""
TOP_THREE_SECTION = """
## 前三大未知

| 未知 | 案例 | 不處理會怎樣 | 選項與建議 |
| --- | --- | --- | --- |
| 折扣疊加 | 王小姐同時用兩張折價券 | 每單少收 200 元 | A 禁止疊加，B 設上限；建議 A |
| 重複結帳 | 陳先生按了兩次付款 | 每週約 5 筆退款 | A 鎖按鈕，B 事後退款；建議 A |
| 缺貨 | 林小姐付款後才知道缺貨 | 客訴率上升 | A 先扣庫存，B 事後通知；建議 A |
"""
# Everything an escalation tier must add on top of an ordinary spec.
EXTERNAL_SECTION = EXTERNAL_ONLY + PREMORTEM_SECTION + TOP_THREE_SECTION
# What a new flow adds on top of that.
NEW_FLOW_SECTION = """
## 新動線
- 可點擊雛形：https://example.com/prototype/checkout

### 實際案例推演

| 案例 | 怎麼走 | 結果 |
| --- | --- | --- |
| 王小姐回購同一款咖啡豆 | 訂單頁點再買一次，確認地址，付款 | 三步完成，沒有迷路 |
"""
IMPACT = """### 系統現況衝擊表

| 模組 | 影響 | 與現況衝突 |
| --- | --- | --- |
| 結帳頁 | 要改 | 折扣欄位已被會員折扣占用 |
| 付款 | 沿用 | 無 |
"""

HEAD_SHA, OLD_SHA = "a" * 40, "b" * 40
NO_PROBLEMS = "漏了：無\n多了：無\n不符：無\n"
VERDICT = "獨立盲審者：model-beta-2\n審查結論：通過\n" + NO_PROBLEMS


def review(body=VERDICT, commit=HEAD_SHA, permission="write", state="COMMENTED", at="2026-12-20T10:00:00Z") -> dict:
    """One formal PR review, in the form the PR workflow writes it."""
    return {"body": body, "commit_id": commit, "permission": permission, "state": state, "submitted_at": at}


def reviews_json(*reviews) -> str:
    return json.dumps({"head_sha": HEAD_SHA, "reviews": reviews}, ensure_ascii=False)


NUMBERS = "- 看不懂次數：1\n- 親自抓漏次數：0\n- 介入回合數：2 回合\n- 沒講清楚的卡點數：0\n- 設計條目對回目標句的比例：12/12\n"
CHAIN = "- 商業回推鏈：營收來自回訪客戶，回訪客戶卡在結帳步驟，所以先減步驟\n"
CLOSING = "\n## 結案紀錄\n\n" + NUMBERS + CHAIN


def spec_text(tier="feasibility", approval="", external="", basis="[術語表](GLOSSARY.md)",
              success="結帳完成率 >= 92%，量測區間 28 天", guardrail="客訴率 < 1%", boundary="不處理退款流程", stop="連續 2 週未達 85% 就停手",
              verify="上線滿 28 天後，看結帳完成率與客訴率", impact=IMPACT,
              unknowns="回訪客戶是否會同時使用兩張折價券"):
    """A spec that passes Gate 1 for a low-risk tier; arguments knock out one requirement at a time."""
    lines = [
        "# 規格：結帳流程調整",
        "",
        "## P1 成功的定義",
        f"- 成功指標：{success}" if success else "",
        f"- 反指標：{guardrail}" if guardrail else "",
        f"- 不做範圍：{boundary}" if boundary else "",
        f"- 止損線：{stop}" if stop else "",
        f"- 驗收時點：{verify}" if verify else "",
        "",
        "## P2 正確的方向",
        "- 目標重述：讓回訪客戶在三個步驟內完成結帳，不改動付款方式。",
        f"- 風險分級：{tier}" if tier else "",
        f"- 決策者核准：{approval}" if approval else "",
        "",
        "## P3 背景知識",
        f"- 內部依據：{basis}" if basis else "- 內部依據：口頭討論",
        "",
        impact,
        f"## 未知風險\n- {unknowns}" if unknowns else "",
        external,
    ]
    return "\n".join(lines) + "\n"


def make_spec(repo: Path, **kw) -> Path:
    (repo / "GLOSSARY.md").write_text("# 術語表\n- 結帳 = 從購物車到付款完成\n", encoding="utf-8")
    spec = repo / "spec.md"
    spec.write_text(spec_text(**kw), encoding="utf-8")
    return spec


def lock(repo: Path, *specs) -> None:
    """Write the lock file next to each spec, as --refresh-lock does."""
    import pm_gate
    for spec in specs:
        spec = repo / spec
        pm_gate.check_gate_a(spec, repo, spec.with_name(spec.name + ".p3lock.json"), refresh_lock=True)


def ids(findings) -> set:
    return {f.split(":", 1)[0] for f in findings}
