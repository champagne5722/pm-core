#!/usr/bin/env python3
"""pm-gate v4: public, zero-secret, cross-project hard-gate engine (Python 3 stdlib only).

Gate 1 (alias a): Three Ps input completeness of a spec.
    P1 measurable success metric + guardrail metric + out-of-scope / stop-loss boundary.
    P2 restated goal + one of five product risk tiers; escalation tiers need decision-maker approval.
    P3 internal basis links exist + Triangle Invalidation hash; external benchmark for escalation tiers.
Gate 2 (alias b): project hygiene. Tracked .scratch/, real local user paths, broken markdown links
    (installed skills are skipped), AGENTS.md line limit (default 150), strict project.yaml schema.
Gate 3 (alias c): delivery artifacts. Independent cross-model blind review attestation, evidence and gap
    reconciliation; PM reports additionally need an inline diagram. Plain wording is judged by the blind reviewer.
Handoff (optional, --handoff): four-line whiteboard at the top of a ticket or handoff note, plus a staleness
    check against the newest comment date. Reads text only; never depends on tracker labels.

The gates judge outputs only. They know nothing about which skill, pack, or agent framework produced them.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import hashlib
import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

DEFAULT_PACKS_DIR = Path(__file__).resolve().parent.parent / "packs"

GATE_ALIASES = {"1": "a", "2": "b", "3": "c"}
LOW_RISK_TIERS = ("feasibility", "usability-routine")
ESCALATION_TIERS = ("usability-new-flow", "value", "viability-irreversible")
RISK_TIERS = LOW_RISK_TIERS + ESCALATION_TIERS

# check id -> (gate, 3P category). weekly_audit.py reads these ids from the JSONL log.
CHECKS: dict[str, tuple[str, str]] = {
    "GATE-A-MISSING-SPEC": ("1", "other"),
    "GATE-A-NO-METRIC": ("1", "P1"),
    "GATE-A-P1-NO-GUARDRAIL": ("1", "P1"),
    "GATE-A-P1-NO-BOUNDARY": ("1", "P1"),
    "GATE-A-P2-NO-RESTATED-GOAL": ("1", "P2"),
    "GATE-A-P2-NO-RISK-TIER": ("1", "P2"),
    "GATE-A-P2-NO-DECISION-APPROVAL": ("1", "P2"),
    "GATE-A-P3-NO-INTERNAL-BASIS": ("1", "P3-internal"),
    "GATE-A-MISSING-BASIS": ("1", "P3-internal"),
    "GATE-A-TRIANGLE-INVALIDATED": ("1", "P3-internal"),
    "GATE-A-P3-NO-EXTERNAL": ("1", "P3-external"),
    "GATE-A-P3-EXTERNAL-INCOMPLETE": ("1", "P3-external"),
    "GATE-B-SCRATCH-TRACKED": ("2", "other"),
    "GATE-B-LOCAL-PATH": ("2", "other"),
    "GATE-B-BROKEN-LINK": ("2", "other"),
    "GATE-B-AGENTS-MD-TOO-LONG": ("2", "other"),
    "GATE-B-CONFIG-SCHEMA": ("2", "other"),
    "GATE-C-MISSING-REPORT": ("3", "report"),
    "GATE-C-NO-BLIND-REVIEW": ("3", "report"),
    "GATE-C-SELF-REVIEW": ("3", "report"),
    "GATE-C-NO-EVIDENCE": ("3", "report"),
    "GATE-C-NO-GAP-STATEMENT": ("3", "report"),
    "GATE-C-UNBACKED-CLAIM": ("3", "report"),
    "GATE-C-NO-DIAGRAM": ("3", "report"),
    "HANDOFF-MISSING": ("handoff", "other"),
    "HANDOFF-BAD-STATUS": ("handoff", "other"),
    "HANDOFF-INCOMPLETE": ("handoff", "other"),
    "HANDOFF-STALE": ("handoff", "other"),
}

ACTIVE_EXTS = {".json", ".yaml", ".yml", ".sh", ".py", ".mjs", ".js", ".ts", ".tsx", ".md"}
IGNORED_PATH_PARTS = {".git", "node_modules", ".next", "dist", "build", "data", ".scratch", "_pm_playbook", "__pycache__"}
# Installed third-party skills must not be edited, so their links are not checked. Local paths there still are.
IGNORED_LINK_PREFIXES = (".claude/skills/", ".agents/skills/")
# Path patterns are assembled from pieces so this file passes its own local-path scan.
_WIN_DRIVE = "C" + ":" + r"\\"
# The lookbehind rejects relative paths and import aliases. It allows "/" before the match, so file:// URLs are still caught.
_PATH_START = r"(?<![A-Za-z0-9._@-])"
_PATH_END = r"(?:/|(?![A-Za-z0-9._-]))"
_CLOUD_ROOT = "/work" + "space" + _PATH_END
_SYNTHETIC_USER = r"(?:me|user|username|alice|bob|example|someone|x|tester|web_user)"
SYNTHETIC_LOCAL_PATH_RE = re.compile(
    r"(?:/(?:Users|home)/" + _SYNTHETIC_USER + _PATH_END + r"|"
    + _WIN_DRIVE + r"{1,2}Users\\{1,2}(?:data|user|username|me|a|someone|tester|example)\\{1,2})",
    re.I,
)
REAL_LOCAL_PATH_RE = re.compile(
    _PATH_START + r"(?:/Users/[A-Za-z0-9._-]+" + _PATH_END + r"|/home/[A-Za-z0-9._-]+" + _PATH_END
    + r"|" + _CLOUD_ROOT + r"|" + _WIN_DRIVE + r"[A-Za-z0-9._\\-]+)"
)
MD_HOME_PATH_RE = re.compile(_PATH_START + r"(?:/(?:Users|home)/[A-Za-z0-9._-]+" + _PATH_END + r"|" + _CLOUD_ROOT + r")")
MINIFIED_SUFFIXES = (".min.js", ".min.mjs")
MD_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)#\s]+)(?:#[^)]*)?\)")
URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
METRIC_RE = re.compile(r"(\d+(?:\.\d+)?\s*(?:%|秒|ms|分鐘|小時|天|元|倍|筆/秒|次/日|USD|TWD|\$)|(?:<=|>=|<|>)\s*\d+)", re.I)
PLACEHOLDER_RE = re.compile(r"^\W*(?:無|沒有|none|n/?a|tbd|todo|待定|待補|待確認|尚未決定|pending)?\W*$", re.I)
NOT_APPROVED_RE = re.compile(r"(尚未|未核准|待核准|待定|待確認|待補|pending|tbd|todo)", re.I)
DATE_RE = re.compile(r"\b20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}\b")

# Field labels. Matching is by label only, so any authoring tool or template can satisfy the gates.
L_SUCCESS = r"成功的?定義|成功指標|主要指標|success metric|primary metric|definition of success"
L_GUARDRAIL = r"反指標|護欄指標|護欄|guardrail|counter[- ]?metric"
L_BOUNDARY = r"不做範圍|不做的事|範圍外|停損|out[- ]of[- ]scope|non[- ]goals?|stop[- ]loss"
L_GOAL = r"目標重述|重述目標|restated goal|goal restatement|problem statement"
L_TIER = r"風險分級|風險等級|風險層級|risk[ _-]?tier"
L_APPROVAL = r"決策者核准|決策者核可|決策者簽核|decision[- ]maker approval|approved[- ]by"
L_OVERRIDE = r"變更核心範圍|變更核心結構|覆寫核心|core[- ]scope[- ]override|schema[- ]override"
L_EXTERNAL = r"外部基準|外部對標|外部背景|外部知識|external benchmark|external p3|outside[- ]in"
L_BUILDER = r"建置者|製作者|執行者|產出者|builder|built[- ]by|author[- ]model"
L_REVIEWER = r"盲審者|審查者|獨立審查|獨立盲審|reviewer|reviewed[- ]by|blind[- ]review"
L_EVIDENCE = r"證據|佐證|驗證結果|evidence|verification"
EXT_BENCHMARK_RE = re.compile(r"業界|產業|同業|市場|industry|benchmark", re.I)
EXT_ALTERNATIVE_RE = re.compile(r"替代|競品|比較|alternative|comparison|pre-?mortem|事前驗屍|未知", re.I)
EXT_SOURCE_RE = re.compile(r"https?://|來源|出處|source", re.I)
GAP_RE = re.compile(r"缺口|未驗證|尚未驗證|未完成|未涵蓋|\bgaps?\b|unverified|not verified", re.I)
CLAIM_RE = re.compile(r"全部完成|全部通過|全數通過|都沒問題|一切正常|沒有問題|all good|all done|all passed|\bLGTM\b|100\s*%\s*完成", re.I)
YES_RE = re.compile(r"^\W*(是|yes|true|y)\b", re.I)
HANDOFF_STATES = ("待評估", "等資訊", "AI 可自動執行", "待決策者拍板", "待你拍板", "不做")
HANDOFF_STATE_RE = re.compile(r"待評估|等資訊|AI\s*可自動執行|待決策者拍板|待你拍板|不做")
ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)")
HANDOFF_LINES = (  # (line number, label pattern, human name)
    (2, r"目標", "目標與三個 P"),
    (3, r"已定案", "已定案決定"),
    (4, r"下一步", "下一步"),
)


# ---------------------------------------------------------------- config

def parse_simple_yaml(text: str) -> dict[str, Any]:
    """Strict, safe subset YAML parser. Raises ValueError on tabs, malformed lines, or duplicate keys."""
    root: dict[str, Any] = {}
    stack: list[tuple[int, Any]] = [(-1, root)]
    lines = text.splitlines()
    for lineno, raw in enumerate(lines, 1):
        stripped = raw.split("#", 1)[0].rstrip()
        if not stripped.strip():
            continue
        leading = raw[: len(raw) - len(raw.lstrip(" \t"))]
        if "\t" in leading:
            raise ValueError(f"Line {lineno}: tabs not allowed in indentation")
        indent = len(leading)
        content = stripped.strip()

        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]

        if content.startswith("- "):
            if not isinstance(parent, list):
                raise ValueError(f"Line {lineno}: list item outside list context")
            parent.append(_parse_scalar(content[2:].strip()))
            continue

        if ":" not in content:
            raise ValueError(f"Line {lineno}: expected 'key: value', got {content!r}")
        key, rest = content.split(":", 1)
        key, rest = key.strip(), rest.strip()
        if not key:
            raise ValueError(f"Line {lineno}: empty key")
        if not isinstance(parent, dict):
            raise ValueError(f"Line {lineno}: mapping key inside list")
        if key in parent:
            raise ValueError(f"Line {lineno}: duplicate key {key!r}")

        if rest == "":
            next_is_list = False
            for nxt in lines[lineno:]:
                ns = nxt.split("#", 1)[0].strip()
                if ns:
                    next_is_list = ns.startswith("- ")
                    break
            child: Any = [] if next_is_list else {}
            parent[key] = child
            stack.append((indent, child))
        elif rest.startswith("[") and rest.endswith("]"):
            inner = rest[1:-1].strip()
            parent[key] = [] if not inner else [_parse_scalar(x.strip()) for x in inner.split(",")]
        else:
            parent[key] = _parse_scalar(rest)
    return root


def _parse_scalar(val: str) -> Any:
    if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
        return val[1:-1]
    if val.lower() in ("true", "false"):
        return val.lower() == "true"
    if val.isdigit():
        return int(val)
    return val


TOP_KEYS = {"project": str, "ssot_dirs": list, "skills": dict, "gates": dict}
SKILLS_KEYS = {"packs": list, "extra": str}
GATES_KEYS = {
    "forbid_scratch": bool,
    "forbid_local_paths": bool,
    "check_broken_links": bool,
    "check_agents_md_length": bool,
    "agents_max_lines": int,
    "max_agents_md_lines": int,  # pre-v4 name, still accepted
    "spec_globs": list,
    "delivery_globs": list,
    "pm_report_globs": list,
    "local_path_ignore_globs": list,
}


def _schema(section: str, data: dict, allowed: dict[str, type]) -> list[str]:
    findings: list[str] = []
    unknown = sorted(set(data) - set(allowed))
    if unknown:
        findings.append(f"CFG-UNKNOWN-KEYS: {section} 有未定義的鍵 {unknown}")
    for key, typ in allowed.items():
        if key in data and type(data[key]) is not typ:
            findings.append(f"CFG-BAD-TYPE: {section}{key} 應為 {typ.__name__}，實際是 {type(data[key]).__name__}")
    return findings


def check_config_schema(yaml_text: str) -> list[str]:
    """Strict project.yaml schema: malformed YAML, tabs, unknown keys, wrong types, and legacy adapters all fail."""
    try:
        cfg = parse_simple_yaml(yaml_text)
    except ValueError as exc:
        return [f"CFG-MALFORMED: project.yaml 無法解析（{exc}）"]
    findings: list[str] = []
    if "adapters" in cfg or "slots" in cfg:
        findings.append("CFG-LEGACY-ADAPTER-FORBIDDEN: 不可加入 adapters 或 slots 對照表，只用 skills.packs 清單")
    findings += _schema("", cfg, TOP_KEYS)
    if isinstance(cfg.get("skills"), dict):
        findings += _schema("skills.", cfg["skills"], SKILLS_KEYS)
    if isinstance(cfg.get("gates"), dict):
        findings += _schema("gates.", cfg["gates"], GATES_KEYS)
        ignore_globs = cfg["gates"].get("local_path_ignore_globs")
        if isinstance(ignore_globs, list) and not all(isinstance(g, str) for g in ignore_globs):
            findings.append("CFG-BAD-TYPE: gates.local_path_ignore_globs 的每一項都應為 str")
    return findings


def _gates(cfg: dict[str, Any]) -> dict[str, Any]:
    gates = cfg.get("gates")
    return gates if isinstance(gates, dict) else {}


def resolve_skills(repo: Path, cfg: dict, packs_dir: Path | None = None) -> dict:
    """Resolve optional skill packs by directory name only; the core knows no pack names."""
    pdir = packs_dir or DEFAULT_PACKS_DIR
    skills_cfg = cfg.get("skills") if isinstance(cfg.get("skills"), dict) else {}
    packs = skills_cfg.get("packs", [])
    extra = skills_cfg.get("extra", "")

    errors: list[str] = []
    pack_skills: dict[str, str] = {}
    external_packs: list[str] = []
    for pk in packs:
        pk_skills_dir = pdir / pk / "skills"
        pk_manifest = pdir / pk / "pack.yaml"
        if not pk_skills_dir.is_dir() and not pk_manifest.is_file():
            errors.append(f"SKILL-PACK-MISSING: pack {pk!r} not found under {pdir}")
            continue
        if pk_manifest.is_file():
            external_packs.append(pk)
        if pk_skills_dir.is_dir():
            for item in sorted(pk_skills_dir.iterdir()):
                sk_file = item / "SKILL.md"
                if item.is_dir() and sk_file.is_file():
                    size = len(sk_file.read_text(encoding="utf-8", errors="ignore").strip())
                    if size < 80:
                        errors.append(f"SKILL-STUB-FORBIDDEN: {pk}/{item.name}/SKILL.md is only {size} chars (min 80)")
                    else:
                        pack_skills[item.name] = pk

    local_skills: list[str] = []
    overrides: list[dict] = []
    if extra and (repo / extra).is_dir():
        for item in sorted((repo / extra).iterdir()):
            if item.is_dir() and not item.name.startswith("."):
                local_skills.append(item.name)
                if item.name in pack_skills:
                    overrides.append({"skill": item.name, "overrides_pack": pack_skills[item.name]})

    return {
        "ok": not errors,
        "errors": errors,
        "packs": packs,
        "external_packs": external_packs,
        "pack_skill_count": len(pack_skills),
        "local_skill_count": len(local_skills),
        "extra": local_skills,
        "overrides": overrides,
    }


def check_ci_workflow_safety(workflow_text: str, **_ignored: Any) -> list[str]:
    """Caller workflow must check out pm-core or the shared playbook by an immutable 40-char commit SHA."""
    findings: list[str] = []
    if re.search(r"uses:\s*champagne5722/pm-agent-playbook/\.github/workflows/", workflow_text):
        findings.append("CI-CROSS-ORG-PRIVATE-REUSABLE: 跨組織引用私有可重用流程會得到 404，請改為簽出公開的 pm-core")
    blocks = re.split(r"(?m)^(?=\s*-\s+)", workflow_text)
    core_blocks = [
        b for b in blocks
        if re.search(r"(?m)^\s*repository:\s*['\"]?champagne5722/(?:pm-core|pm-agent-playbook)(?:['\"]|\s|#|$)", b)
    ]
    if core_blocks:
        for b in core_blocks:
            refs = re.findall(r"(?m)^\s*ref:\s*([A-Za-z0-9_./-]+)", b)
            if not refs:
                findings.append("CI-MISSING-PINNED-REF: 簽出 pm-core 時必須釘選 40 碼提交雜湊")
            for r in refs:
                if not re.fullmatch(r"[0-9a-f]{40}", r):
                    findings.append(f"CI-MUTABLE-REF-FORBIDDEN: ref {r!r} 是可變動的標籤或分支，請改釘 40 碼提交雜湊")
        return findings
    refs = re.findall(r"(?m)^\s*ref:\s*([A-Za-z0-9_./-]+)", workflow_text)
    if not refs:
        findings.append("CI-MISSING-PINNED-REF: 簽出 pm-core 時必須釘選 40 碼提交雜湊")
    for r in refs:
        if not re.fullmatch(r"[0-9a-f]{40}", r):
            findings.append(f"CI-MUTABLE-REF-FORBIDDEN: ref {r!r} 是可變動的標籤或分支，請改釘 40 碼提交雜湊")
    return findings


# ---------------------------------------------------------------- shared text helpers

def field(text: str, label: str, mode: str = "any") -> str | None:
    """Content declared under a label: inline 'label: value' / table cell, or the body of a labelled heading."""
    lines = text.splitlines()
    if mode in ("any", "inline"):
        inline = re.compile(r"^[\s>|*\-+\d.#]*\**[^:：|\n]{0,16}?(?:" + label + r")[^:：|\n]{0,24}?\**\s*[:：|]\s*(.*)$", re.I)
        for i, line in enumerate(lines):
            m = inline.match(line)
            if not m:
                continue
            rest = m.group(1).strip().strip("*|").strip()
            if rest:
                return rest
            body = []
            for nxt in lines[i + 1:]:
                if not nxt.strip() or HEADING_RE.match(nxt.strip()):
                    break
                body.append(nxt)
            if body:
                return "\n".join(body).strip()
    if mode in ("any", "heading"):
        lab = re.compile(label, re.I)
        for i, line in enumerate(lines):
            h = HEADING_RE.match(line.strip())
            if not (h and lab.search(h.group(2))):
                continue
            body = []
            for nxt in lines[i + 1:]:
                h2 = HEADING_RE.match(nxt.strip())
                if h2 and len(h2.group(1)) <= len(h.group(1)):
                    break
                body.append(nxt)
            return "\n".join(body).strip()
    return None


def _blank(content: str | None) -> bool:
    return content is None or bool(PLACEHOLDER_RE.match(content))


def _resolve_link(base: Path, repo: Path, target: str) -> Path | None:
    for cand in ((base / target), (repo / target.lstrip("/"))):
        if cand.exists():
            return cand.resolve()
    return None


# ---------------------------------------------------------------- Gate 1

def analyze_spec(spec_path: Path, repo: Path, lock_path: Path | None = None, refresh_lock: bool = False) -> dict[str, Any]:
    """Gate 1 on one spec. Returns findings plus the declared risk tier and whether a decision-maker was involved."""
    res: dict[str, Any] = {"spec": spec_path.name, "findings": [], "risk_tier": None, "escalated": False, "p3_hash": None}
    findings: list[str] = res["findings"]
    name = spec_path.name
    if not spec_path.is_file():
        findings.append(f"GATE-A-MISSING-SPEC: 找不到規格檔 {spec_path}")
        return res
    text = spec_path.read_text(encoding="utf-8", errors="ignore").strip()

    # P1 成功的定義
    other_p1 = re.compile(L_GUARDRAIL + "|" + L_BOUNDARY, re.I)
    success = "\n".join(l for l in (field(text, L_SUCCESS) or "").splitlines() if not other_p1.search(l))
    has_metric = bool(success and METRIC_RE.search(success))
    if not has_metric:
        findings.append(f"GATE-A-NO-METRIC: {name} 的成功定義沒有可量測的主要指標（需要數字與單位或門檻）")
    if _blank(field(text, L_GUARDRAIL)):
        findings.append(f"GATE-A-P1-NO-GUARDRAIL: {name} 沒有寫反指標（護欄指標）")
    if _blank(field(text, L_BOUNDARY)):
        findings.append(f"GATE-A-P1-NO-BOUNDARY: {name} 沒有寫不做範圍或停損條件")

    # P2 正確的方向 + 五級產品風險分流
    goal = field(text, L_GOAL)
    if _blank(goal) or len(goal or "") < 8:
        findings.append(f"GATE-A-P2-NO-RESTATED-GOAL: {name} 沒有重述目標")
    tier_text = field(text, L_TIER)
    tiers = sorted(set(re.findall(r"(?<![a-z-])(" + "|".join(sorted(RISK_TIERS, key=len, reverse=True)) + r")(?![a-z-])", (tier_text or "").lower())))
    if len(tiers) != 1:
        why = "沒有宣告" if tier_text is None else ("宣告了多個" if tiers else "宣告的值不在清單內")
        findings.append(f"GATE-A-P2-NO-RISK-TIER: {name} 的風險分級{why}，必須是下列其中一個：{', '.join(RISK_TIERS)}")
        tier = None
    else:
        tier = tiers[0]
    res["risk_tier"] = tier
    approval = field(text, L_APPROVAL)
    approved = bool(approval) and not _blank(approval) and not NOT_APPROVED_RE.search(approval) and bool(DATE_RE.search(approval))
    res["escalated"] = approved
    override = field(text, L_OVERRIDE)
    core_override = bool(override and YES_RE.match(override))
    if not approved and (tier in ESCALATION_TIERS or core_override):
        reason = f"風險分級 {tier}" if tier in ESCALATION_TIERS else "變更核心範圍或資料結構"
        findings.append(f"GATE-A-P2-NO-DECISION-APPROVAL: {name} 屬於{reason}，開工前必須有決策者核准（寫明核准人與日期）")

    # P3 內部背景知識：依據連結存在 + 三角失效雜湊
    p3_hasher = hashlib.sha256()
    internal = [t for t in MD_LINK_RE.findall(text) if not URL_SCHEME_RE.match(t)]
    if not internal:
        findings.append(f"GATE-A-P3-NO-INTERNAL-BASIS: {name} 沒有連到任何專案內的依據文件")
    for target in internal:
        found = _resolve_link(spec_path.parent, repo, target)
        if not found:
            findings.append(f"GATE-A-MISSING-BASIS: {name} 引用的依據文件不存在：{target}")
        elif found.is_file():
            p3_hasher.update(found.read_bytes())
    p3_hash = p3_hasher.hexdigest()[:16]
    res["p3_hash"] = p3_hash

    if lock_path and lock_path.is_file() and not refresh_lock:
        try:
            prev = json.loads(lock_path.read_text(encoding="utf-8")).get("p3_hash")
        except (ValueError, AttributeError):
            prev = "unreadable"
        if prev != p3_hash:
            findings.append(f"GATE-A-TRIANGLE-INVALIDATED: {name} 的依據文件已變動（{prev} -> {p3_hash}），P1 與 P2 必須重新確認後再更新鎖定檔")
    elif lock_path:
        p12_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        lock_path.write_text(json.dumps({"p12_hash": p12_hash, "p3_hash": p3_hash}, indent=2) + "\n", encoding="utf-8")

    # P3 外部背景知識：需要升級的風險分級必須有外部基準
    if tier in ESCALATION_TIERS:
        ext = field(text, L_EXTERNAL)
        if _blank(ext) or len((ext or "").encode("utf-8")) < 40:
            findings.append(f"GATE-A-P3-NO-EXTERNAL: {name} 的風險分級是 {tier}，必須有外部基準段落（業界基準、替代方案比較或事前驗屍、資料來源）")
        else:
            missing = [label for label, rx in (("業界基準", EXT_BENCHMARK_RE), ("替代方案比較或事前驗屍", EXT_ALTERNATIVE_RE), ("資料來源", EXT_SOURCE_RE)) if not rx.search(ext)]
            if missing:
                findings.append(f"GATE-A-P3-EXTERNAL-INCOMPLETE: {name} 的外部基準段落缺少：{'、'.join(missing)}")
    return res


def check_gate_a(spec_path: Path, repo: Path, lock_path: Path | None = None, refresh_lock: bool = False) -> list[str]:
    return analyze_spec(spec_path, repo, lock_path, refresh_lock)["findings"]


# ---------------------------------------------------------------- Gate 2

def _walk(repo: Path):
    """Yield project files. Nested worktrees under .claude/worktrees are separate checkouts, so they are pruned."""
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in IGNORED_PATH_PARTS
                   and Path(root, d).relative_to(repo).as_posix() != ".claude/worktrees"]
        for fn in files:
            yield Path(root) / fn


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _has_real_local_path(line: str, is_md: bool) -> bool:
    """Judge each path on its own, so a synthetic example never hides a real path on the same line."""
    for m in REAL_LOCAL_PATH_RE.finditer(re.sub(r"https?://\S+", "", line)):
        tok = m.group(0)
        if SYNTHETIC_LOCAL_PATH_RE.match(tok) or (is_md and not MD_HOME_PATH_RE.fullmatch(tok)):
            continue
        return True
    return False


def check_gate_b(repo: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    """Gate 2: tracked .scratch/, real local user paths, broken markdown links, AGENTS.md line limit."""
    gates = _gates(cfg)
    findings: list[str] = []

    scratch_files: list[str] = []
    if gates.get("forbid_scratch", True):
        proc = subprocess.run(["git", "-C", str(repo), "ls-files", ".scratch"], capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            scratch_files = [l for l in proc.stdout.splitlines() if l.strip()]
    if scratch_files:
        findings.append(f"GATE-B-SCRATCH-TRACKED: 有 {len(scratch_files)} 個 .scratch/ 暫存檔被納入版本控制")

    local_path_hits: list[str] = []
    broken_links: list[str] = []
    unresolved_mentions: list[str] = []
    check_paths = gates.get("forbid_local_paths", True)
    check_links = gates.get("check_broken_links", True)
    ignore_globs = gates.get("local_path_ignore_globs", [])
    # Bad types are reported by check_config_schema; ignore them here instead of crashing or matching everything.
    ignore_globs = [g for g in ignore_globs if isinstance(g, str)] if isinstance(ignore_globs, list) else []
    for p in _walk(repo):
        suffix = p.suffix.lower()
        if suffix not in ACTIVE_EXTS:
            continue
        rel = p.relative_to(repo).as_posix()
        content = _read(p)
        skip_paths = p.name.endswith(MINIFIED_SUFFIXES) or any(fnmatch.fnmatch(rel, g) for g in ignore_globs)
        if check_paths and not skip_paths:
            for idx, line in enumerate(content.splitlines(), 1):
                if _has_real_local_path(line, suffix == ".md"):
                    local_path_hits.append(f"{rel}:{idx}")
                    break
        if check_links and suffix == ".md" and not rel.startswith(IGNORED_LINK_PREFIXES):
            no_fences = re.sub(r"```[\s\S]*?```", "", content)
            for target in MD_LINK_RE.findall(re.sub(r"`[^`\n]*`", "", no_fences)):
                if URL_SCHEME_RE.match(target) or any(ch in target for ch in "<>{}*$") or target.lower() in ("url", "path"):
                    continue
                if not _resolve_link(p.parent, repo, target):
                    broken_links.append(f"{rel} -> {target}")
            for target in re.findall(r"`([A-Za-z0-9._-]+/[A-Za-z0-9._/-]+\.md)`", no_fences):
                if not _resolve_link(p.parent, repo, target):
                    unresolved_mentions.append(f"{rel} -> {target}")
    if local_path_hits:
        findings.append(f"GATE-B-LOCAL-PATH: 有 {len(local_path_hits)} 個檔案寫死真實的本機使用者路徑，例如 {local_path_hits[0]}")
    if broken_links:
        findings.append(f"GATE-B-BROKEN-LINK: 有 {len(broken_links)} 個文件內部連結失效，例如 {broken_links[0]}")

    agents_md_lines = 0
    agents_md_findings: list[str] = []
    max_lines = int(gates.get("agents_max_lines", gates.get("max_agents_md_lines", 150)))
    agents_md = repo / "AGENTS.md"
    if gates.get("check_agents_md_length", True) and agents_md.is_file():
        agents_md_lines = len(_read(agents_md).splitlines())
        if agents_md_lines > max_lines:
            agents_md_findings.append(f"GATE-B-AGENTS-MD-TOO-LONG: AGENTS.md 有 {agents_md_lines} 行（上限 {max_lines}）")
    findings += agents_md_findings

    return {
        "findings": findings,
        "scratch_count": len(scratch_files),
        "scratch_sample": scratch_files[:5],
        "local_path_count": len(local_path_hits),
        "local_path_hits": local_path_hits[:10],
        "broken_link_count": len(broken_links),
        "broken_link_sample": broken_links[:10],
        "unresolved_mention_count": len(unresolved_mentions),
        "unresolved_mention_sample": unresolved_mentions[:10],
        "agents_md_lines": agents_md_lines,
        "agents_md_max_lines": max_lines,
        "agents_md_findings": agents_md_findings,
    }


# ---------------------------------------------------------------- Gate 3

def _visible_text(path: Path, raw: str) -> str:
    """Reader-visible text. HTML is flattened to markdown-like lines so the same label rules apply."""
    if path.suffix.lower() not in (".html", ".htm"):
        return raw
    t = re.sub(r"<(script|style|svg)\b[\s\S]*?</\1>", "", raw, flags=re.I)
    t = re.sub(r"<h([1-6])\b[^>]*>", lambda m: "\n" + "#" * int(m.group(1)) + " ", t, flags=re.I)
    t = re.sub(r"</t[dh]>", " | ", t, flags=re.I)
    t = re.sub(r"</(?:p|div|li|tr|h[1-6]|section|table|ul|ol)>|<br\s*/?>", "\n", t, flags=re.I)
    return html.unescape(re.sub(r"<[^>]+>", " ", t))


def _identity(raw: str, visible: str, label: str, meta_names: tuple[str, ...]) -> str:
    """Normalised builder / reviewer identifier: visible label first, then <meta name=...>."""
    value = field(visible, label, mode="inline") or ""
    if not value:
        for name in meta_names:
            m = re.search(r"<meta\s+name=[\"']" + name + r"[\"']\s+content=[\"']([^\"']*)[\"']", raw, re.I)
            if m:
                value = m.group(1)
                break
    value = re.sub(r"[（(][^）)]*[）)]", "", value.splitlines()[0] if value else "")
    return "" if PLACEHOLDER_RE.match(value) else re.sub(r"[\W_]+", "", value.lower())


def _evidence_items(visible: str) -> int:
    """Number of evidence rows or list items under an evidence heading, evidence table, or evidence label."""
    block = field(visible, L_EVIDENCE, mode="heading")
    if block is None:
        lines = visible.splitlines()
        lab = re.compile(L_EVIDENCE, re.I)
        for i, line in enumerate(lines):
            if "|" in line and lab.search(line):
                rows = [line]
                for nxt in lines[i + 1:]:
                    if "|" not in nxt:
                        break
                    rows.append(nxt)
                block = "\n".join(rows)
                break
    if block is None:
        block = field(visible, L_EVIDENCE, mode="inline")
    if block is None:
        return -1
    rows = [l for l in block.splitlines() if l.strip() and not re.fullmatch(r"[\s|:\-]+", l)]
    table_rows = [l for l in rows if "|" in l]
    if table_rows:
        return max(len(table_rows) - 1, 0)  # header row is not evidence
    return len([l for l in rows if len(l.strip()) >= 8])


def check_gate_c(report_path: Path, is_pm_report: bool, is_delivery: bool | None = None) -> list[str]:
    """Gate 3. Delivery artifacts need blind review + evidence; HTML PM reports also need a diagram.

    Files that are neither a declared delivery artifact nor a PM report are never flagged.
    """
    if is_delivery is None:
        is_delivery = is_pm_report
    if not (is_pm_report or is_delivery):
        return []
    name = report_path.name
    if not report_path.is_file():
        return [f"GATE-C-MISSING-REPORT: 找不到交付文件 {report_path}"]
    raw = _read(report_path)
    visible = _visible_text(report_path, raw)
    findings: list[str] = []

    builder = _identity(raw, visible, L_BUILDER, ("builder", "built-by"))
    reviewer = _identity(raw, visible, L_REVIEWER, ("reviewer", "reviewed-by", "blind-reviewer"))
    if not builder or not reviewer:
        findings.append(f"GATE-C-NO-BLIND-REVIEW: {name} 沒有同時寫明建置者與獨立盲審者（各自的模型或人員識別）")
    elif builder == reviewer:
        findings.append(f"GATE-C-SELF-REVIEW: {name} 的盲審者與建置者相同，自己審自己不算獨立盲審")

    items = _evidence_items(visible)
    if items < 1:
        findings.append(f"GATE-C-NO-EVIDENCE: {name} 沒有證據對照段落或表格（每項完成聲明要對到一筆證據）")
        if CLAIM_RE.search(visible):
            findings.append(f"GATE-C-UNBACKED-CLAIM: {name} 宣稱完成或全部通過，但沒有附證據")
    if not GAP_RE.search(visible):
        findings.append(f"GATE-C-NO-GAP-STATEMENT: {name} 沒有說明缺口（沒有缺口也要明寫「缺口：無」）")

    if is_pm_report and report_path.suffix.lower() in (".html", ".htm") and "<svg" not in raw:
        findings.append(f"GATE-C-NO-DIAGRAM: {name} 沒有內嵌 SVG 圖")
    return findings


# ---------------------------------------------------------------- handoff whiteboard

def _iso_date(text: str) -> dt.date | None:
    m = ISO_DATE_RE.search(text or "")
    try:
        return dt.date.fromisoformat(m.group(1)) if m else None
    except ValueError:
        return None


def check_handoff(path: Path, latest_comment_date: str = "") -> list[str]:
    """Four-line handoff whiteboard at the top of a ticket or handoff note. Reads text only, never labels.

    Line 1 狀態: one of five plain states + ISO date. Line 2 目標與三個 P. Line 3 已定案決定. Line 4 下一步.
    A comment newer than the whiteboard date makes the whiteboard stale.
    """
    name = path.name
    if not path.is_file():
        return [f"HANDOFF-MISSING: 找不到交接白板 {path}"]
    board = [re.sub(r"^[\s>*\-+]*(?:\d+[.)、]\s*)?", "", l).replace("**", "").strip()
             for l in _read(path).splitlines() if l.strip() and not l.lstrip().startswith("#")][:4]
    board += [""] * (4 - len(board))
    findings: list[str] = []

    status = board[0]
    states = set(re.sub(r"\s+", "", s) for s in HANDOFF_STATE_RE.findall(status))
    board_date = _iso_date(status)
    if not status.startswith("狀態") or len(states) != 1 or board_date is None:
        findings.append(
            f"HANDOFF-BAD-STATUS: {name} 第 1 行必須是「狀態：<狀態> YYYY-MM-DD」，狀態只能是下列其中一個：{'、'.join(HANDOFF_STATES)}"
        )
    missing = []
    for lineno, label, human in HANDOFF_LINES:
        line = board[lineno - 1]
        content = re.split(r"[:：]", line, 1)[1].strip() if re.search(r"[:：]", line) else ""
        ok = bool(re.match(label, line)) and (content.rstrip("。. ") == "無" or not PLACEHOLDER_RE.match(content))
        if ok and lineno == 2:
            ok = all(p in line for p in ("P1", "P2", "P3"))
        if not ok:
            missing.append(f"第 {lineno} 行 {human}")
    if missing:
        findings.append(f"HANDOFF-INCOMPLETE: {name} 開頭四行白板缺少或未填：{'、'.join(missing)}（第 2 行要分別寫出 P1、P2、P3）")

    if latest_comment_date:
        latest = _iso_date(latest_comment_date)
        if latest is None or latest_comment_date.strip() != latest.isoformat():
            findings.append(f"HANDOFF-STALE: 無法判斷白板是否過期，--latest-comment-date 必須是 YYYY-MM-DD，收到 {latest_comment_date!r}")
        elif board_date is None or latest > board_date:
            findings.append(
                f"HANDOFF-STALE: {name} 的白板日期是 {board_date or '未填'}，最新留言是 {latest}。"
                "白板已過期：先依最新留言更新四行白板，並向決策者確認後才能繼續"
            )
    return findings


# ---------------------------------------------------------------- CLI

def _glob_files(repo: Path, globs: Any) -> list[Path]:
    seen: dict[Path, None] = {}
    for g in globs if isinstance(globs, list) else []:
        for p in sorted(repo.glob(str(g))):
            if p.is_file():
                seen[p] = None
    return list(seen)


def _log_events(log_path: str, project: Any, gate: str, findings: list[str], extra: list[dict] | None = None) -> None:
    """Append one record per check of the executed gate (catch or pass), plus optional spec records."""
    if not log_path:
        return
    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    caught: dict[str, str] = {}
    for f in findings:
        cid = f.split(":", 1)[0]
        caught.setdefault("GATE-B-CONFIG-SCHEMA" if cid.startswith("CFG-") else cid, f)
    records = [
        {"ts": ts, "project": project, "gate": gate, "check_id": cid, "category": cat,
         "result": "catch" if cid in caught else "pass", **({"detail": caught[cid]} if cid in caught else {})}
        for cid, (g, cat) in CHECKS.items() if g == gate
    ]
    records += [{"ts": ts, "project": project, "gate": gate, **e} for e in (extra or [])]
    path = Path(log_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="pm-gate v4: cross-project hard-gate engine")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--config", default="", help="project.yaml path (default: <repo>/project.yaml when present)")
    ap.add_argument("--gate", choices=["all", "a", "b", "c", "1", "2", "3", "ci", "config", "handoff"], default="all")
    ap.add_argument("--spec", action="append", default=[], help="Spec file for Gate 1 (repeatable); adds to gates.spec_globs")
    ap.add_argument("--lock", default="", help="Triangle Invalidation lockfile for a single --spec")
    ap.add_argument("--refresh-lock", action="store_true", help="Re-attest P1 and P2, then rewrite the lockfile")
    ap.add_argument("--handoff", default="", help="Handoff note or exported ticket text; checks its top 4-line whiteboard")
    ap.add_argument("--latest-comment-date", default="", help="YYYY-MM-DD of the newest comment; a newer comment makes the whiteboard stale")
    ap.add_argument("--log-jsonl", default="", help="Append structured check events for weekly_audit.py")
    ap.add_argument("--fail-on-broken-links", action="store_true", help="Accepted for pre-v4 callers; broken links always fail in v4")
    ap.add_argument("--ci", action="store_true", help="Accepted for pre-v4 callers; no effect")
    args = ap.parse_args(argv)

    gate = GATE_ALIASES.get(args.gate, args.gate)
    repo = Path(args.repo).resolve()
    cfg_path = Path(args.config) if args.config else repo / "project.yaml"
    cfg_text = cfg_path.read_text(encoding="utf-8") if cfg_path.is_file() else ""
    if args.config and not cfg_path.is_file():
        print(json.dumps({"gate": gate, "ok": False, "config_findings": [f"CFG-MISSING: 找不到設定檔 {args.config}"]}, ensure_ascii=False, indent=2))
        return 1
    cfg_findings = check_config_schema(cfg_text)
    if any(f.startswith("CFG-MALFORMED") for f in cfg_findings):
        print(json.dumps({"gate": gate, "ok": False, "config_findings": cfg_findings}, ensure_ascii=False, indent=2))
        return 1
    cfg = parse_simple_yaml(cfg_text)
    gates = _gates(cfg)
    project = cfg.get("project")

    out: dict[str, Any] = {"project": project, "gate": gate}
    ok = True

    if gate in ("all", "b", "config"):
        out["config_findings"] = cfg_findings
        ok = ok and not cfg_findings
    if gate in ("all", "config"):
        out["skills"] = resolve_skills(repo, cfg)
        ok = ok and out["skills"]["ok"]

    if gate in ("all", "a"):
        specs = [(Path(s), Path(args.lock) if args.lock and len(args.spec) == 1 else None) for s in args.spec]
        for p in _glob_files(repo, gates.get("spec_globs")):
            sibling = p.with_name(p.name + ".p3lock.json")
            specs.append((p, sibling if (sibling.is_file() or args.refresh_lock) else None))
        results = [analyze_spec(p, repo, lock_path=lk, refresh_lock=args.refresh_lock) for p, lk in specs]
        out["gate_a"] = [f for r in results for f in r["findings"]]
        out["gate_a_specs"] = [{"spec": r["spec"], "risk_tier": r["risk_tier"], "findings": len(r["findings"])} for r in results]
        ok = ok and not out["gate_a"]
        if results:
            _log_events(args.log_jsonl, project, "1", out["gate_a"], [
                {"event": "spec", "spec": r["spec"], "risk_tier": r["risk_tier"], "escalated": r["escalated"]} for r in results
            ])

    if gate in ("all", "b"):
        gate_b = check_gate_b(repo, cfg)
        out["gate_b"] = gate_b
        ok = ok and not gate_b["findings"]
        _log_events(args.log_jsonl, project, "2", gate_b["findings"] + cfg_findings)

    if gate in ("all", "c"):
        pm_reports = _glob_files(repo, gates.get("pm_report_globs"))
        deliveries = [p for p in _glob_files(repo, gates.get("delivery_globs")) if p not in pm_reports]
        gate_c: list[str] = []
        for p in pm_reports:
            gate_c += check_gate_c(p, is_pm_report=True)
        for p in deliveries:
            gate_c += check_gate_c(p, is_pm_report=False, is_delivery=True)
        out["gate_c"] = gate_c
        ok = ok and not gate_c
        if pm_reports or deliveries:
            _log_events(args.log_jsonl, project, "3", gate_c)

    if gate in ("all", "ci"):
        ci_findings: list[str] = []
        wf_dir = repo / ".github" / "workflows"
        for wf in sorted(wf_dir.glob("*.y*ml")) if wf_dir.is_dir() else []:
            txt = _read(wf)
            if "pm-agent-playbook" in txt or "pm-core" in txt:
                ci_findings += check_ci_workflow_safety(txt)
        out["ci_findings"] = ci_findings
        ok = ok and not ci_findings

    if args.handoff or gate == "handoff":
        handoff = check_handoff(Path(args.handoff), args.latest_comment_date) if args.handoff else ["HANDOFF-MISSING: --gate handoff 需要搭配 --handoff <檔案>"]
        out["handoff"] = handoff
        ok = ok and not handoff
        _log_events(args.log_jsonl, project, "handoff", handoff)

    out["ok"] = ok
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
