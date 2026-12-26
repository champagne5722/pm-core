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


EXTERNAL_SECTION = """
## 外部基準
- 業界基準：同業訂閱產品的月流失率中位數約 5%（來源：https://example.com/benchmark-2026）。
- 替代方案比較：維持現狀、只發提醒信、提供年繳折扣，三者的成本與預期留存差異已列表。
- 事前驗屍：假設上線半年後失敗，最可能原因是折扣吸引到本來就不會流失的客戶。
"""


def spec_text(tier="feasibility", approval="", external="", basis="[術語表](GLOSSARY.md)",
              success="結帳完成率 >= 92%，量測區間 28 天", guardrail="客訴率 < 1%", boundary="不處理退款流程；連續 2 週未達 85% 即停損"):
    """A spec that passes Gate 1 for a low-risk tier; arguments knock out one requirement at a time."""
    lines = [
        "# 規格：結帳流程調整",
        "",
        "## P1 成功的定義",
        f"- 成功指標：{success}" if success else "",
        f"- 反指標：{guardrail}" if guardrail else "",
        f"- 不做範圍：{boundary}" if boundary else "",
        "",
        "## P2 正確的方向",
        "- 目標重述：讓回訪客戶在三個步驟內完成結帳，不改動付款方式。",
        f"- 風險分級：{tier}" if tier else "",
        f"- 決策者核准：{approval}" if approval else "",
        "",
        "## P3 背景知識",
        f"- 內部依據：{basis}" if basis else "- 內部依據：口頭討論",
        external,
    ]
    return "\n".join(lines) + "\n"


def make_spec(repo: Path, **kw) -> Path:
    (repo / "GLOSSARY.md").write_text("# 術語表\n- 結帳 = 從購物車到付款完成\n", encoding="utf-8")
    spec = repo / "spec.md"
    spec.write_text(spec_text(**kw), encoding="utf-8")
    return spec


def ids(findings) -> set:
    return {f.split(":", 1)[0] for f in findings}
