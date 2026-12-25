#!/usr/bin/env python3
"""pm-gate v3.1 — Zero-dependency cross-platform Gate A / B / C + Skill Pack Resolver.

Fixes real failure modes uncovered during adversarial stress-testing on real project repos:
1. Cross-org private repo CI check (blocks cross-owner private reusable-workflow `uses:`, requires pinned checkout).
2. Active-file local-path filter (catches real /Users/<real-user>/ in configs/scripts; ignores CSV doc examples like /Users/me/).
3. Tracked `.scratch/` guard (catches tracked scratch pollution in repo).
4. Gate A anti-stub + anti-fluff + Triangle Invalidation (blocks <40-byte stubs, metric-free fluff, and stale SSOT hashes).
5. Gate C strict PM-report isolation (jargon & SVG checks run ONLY on declared pm_report_globs, never on engineering specs).
6. Skill pack isolation & collision resolver (validates known packs, isolates project extensions, flags overrides cleanly).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

DEFAULT_PACKS_DIR = Path(__file__).resolve().parent.parent / "packs"

ACTIVE_EXTS = {".json", ".yaml", ".yml", ".sh", ".py", ".mjs", ".js", ".ts", ".tsx", ".md"}
IGNORED_PATH_PARTS = {".git", "node_modules", ".next", "dist", "build", "data", ".scratch", "_pm_playbook"}
SYNTHETIC_LOCAL_PATH_RE = re.compile(
    r"(/Users/(?:me|user|username|alice|bob|example|someone|x|tester)/|/home/(?:user|username|example|tester|someone)/|C:\\{1,2}Users\\{1,2}(?:data|user|username|me|a|someone)\\{1,2})",
    re.I,
)
REAL_LOCAL_PATH_RE = re.compile(r"(/Users/[A-Za-z0-9._-]+(?:/|\b)|/home/[A-Za-z0-9._-]+(?:/|\b)|/workspace(?:/|\b)|C:\\[A-Za-z0-9._\\-]+)")
MD_LINK_RE = re.compile(r"\[[^\]]*\]\(([^)#\s]+)(?:#[^)]*)?\)")
METRIC_RE = re.compile(r"(\d+(?:\.\d+)?\s*(?:%|秒|ms|分鐘|小時|天|元|倍|筆/秒|次/日|USD|TWD|\$)|(?:<=|>=|<|>)\s*\d+)", re.I)
WEASEL_RE = re.compile(r"(優化體驗|提升效率|更好用|大幅改善|全面升級|看情況|再討論|盡量)")
PM_JARGON_RE = re.compile(r"\b(webhook|HMAC|OAuth|CLI|JSON|cron|CI/CD|chmod|smoke\s*test)\b", re.I)


def parse_simple_yaml(text: str) -> dict[str, Any]:
    """Strict, safe subset YAML parser (stdlib only). Raises ValueError on malformed syntax."""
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
            val = _parse_scalar(content[2:].strip())
            if not isinstance(parent, list):
                raise ValueError(f"Line {lineno}: list item outside list context")
            parent.append(val)
            continue

        if ":" not in content:
            raise ValueError(f"Line {lineno}: expected 'key: value', got {content!r}")
        key, rest = content.split(":", 1)
        key = key.strip()
        rest = rest.strip()
        if not key:
            raise ValueError(f"Line {lineno}: empty key")
        if not isinstance(parent, dict):
            raise ValueError(f"Line {lineno}: mapping key inside list")

        if rest == "":
            # Peek next non-empty line to see if list or dict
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
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        return val[1:-1]
    if val.lower() == "true":
        return True
    if val.lower() == "false":
        return False
    if val.isdigit():
        return int(val)
    return val


def resolve_skills(repo: Path, cfg: dict, packs_dir: Path | None = None) -> dict:
    pdir = packs_dir or DEFAULT_PACKS_DIR
    skills_cfg = cfg.get("skills", {})
    packs = skills_cfg.get("packs", []) if isinstance(skills_cfg, dict) else []
    extra = skills_cfg.get("extra", "") if isinstance(skills_cfg, dict) else ""

    errors: list[str] = []
    pack_skills: dict[str, str] = {}
    external_packs: list[str] = []
    for pk in packs:
        pk_dir = pdir / pk
        pk_skills_dir = pk_dir / "skills"
        pk_manifest = pk_dir / "pack.yaml"
        if not pk_skills_dir.is_dir() and not pk_manifest.is_file():
            errors.append(f"SKILL-PACK-MISSING: pack {pk!r} not found under {pdir}")
            continue
        if pk_manifest.is_file():
            external_packs.append(pk)
        if pk_skills_dir.is_dir():
            for item in sorted(pk_skills_dir.iterdir()):
                sk_file = item / "SKILL.md"
                if item.is_dir() and sk_file.is_file():
                    content = sk_file.read_text(encoding="utf-8", errors="ignore").strip()
                    if len(content) < 80:
                        errors.append(f"SKILL-STUB-FORBIDDEN: {pk}/{item.name}/SKILL.md is only {len(content)} chars (min 80)")
                    else:
                        pack_skills[item.name] = pk

    local_skills: list[str] = []
    overrides: list[dict] = []
    if extra:
        extra_dir = repo / extra
        if extra_dir.is_dir():
            for item in sorted(extra_dir.iterdir()):
                if item.is_dir() and not item.name.startswith("."):
                    local_skills.append(item.name)
                    if item.name in pack_skills:
                        overrides.append({"skill": item.name, "overrides_pack": pack_skills[item.name]})

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "packs": packs,
        "external_packs": external_packs,
        "pack_skill_count": len(pack_skills),
        "local_skill_count": len(local_skills),
        "extra": local_skills,
        "overrides": overrides,
    }


def check_ci_workflow_safety(workflow_text: str, *, caller_owner: str = "", playbook_owner: str = "", playbook_private: bool = True) -> list[str]:
    findings: list[str] = []
    if re.search(r"uses:\s*champagne5722/pm-agent-playbook/\.github/workflows/", workflow_text):
        findings.append("CI-CROSS-ORG-PRIVATE-REUSABLE: cross-org private reusable workflow returns 404; use actions/checkout with PLAYBOOK_DEPLOY_KEY")
    refs = re.findall(r"ref:\s*([A-Za-z0-9_./-]+)", workflow_text)
    if not refs:
        findings.append("CI-MISSING-PINNED-REF: playbook checkout must pin an immutable 40-char commit SHA")
    for r in refs:
        if not re.fullmatch(r"[0-9a-f]{40}", r):
            findings.append(f"CI-MUTABLE-REF-FORBIDDEN: ref {r!r} is mutable (tag/branch); pin a 40-char commit SHA to prevent silent breakage")
    return findings


def check_gate_a(spec_path: Path, repo: Path, lock_path: Path | None = None, refresh_lock: bool = False) -> list[str]:
    """Gate A: Direction + testable success metric + real SSOT basis + Triangle Invalidation."""
    findings: list[str] = []
    if not spec_path.is_file():
        return [f"GATE-A-MISSING-SPEC: {spec_path}"]
    text = spec_path.read_text(encoding="utf-8", errors="ignore").strip()
    if len(text.encode("utf-8")) < 40:
        findings.append(f"GATE-A-STUB: {spec_path.name} is only {len(text.encode('utf-8'))} bytes (< 40B anti-stub floor)")
        return findings

    if not METRIC_RE.search(text):
        findings.append(f"GATE-A-NO-METRIC: {spec_path.name} has no measurable success metric")
    if WEASEL_RE.search(text) and not METRIC_RE.search(text):
        findings.append(f"GATE-A-WEASEL-FLUFF: {spec_path.name} uses vague fluff without numbers")

    # Verify referenced local markdown links & compute P3 hash
    p3_hasher = hashlib.sha256()
    refs = MD_LINK_RE.findall(text)
    for target in refs:
        if target.startswith(("http://", "https://", "mailto:", "#")):
            continue
        cand_rel = (spec_path.parent / target).resolve()
        cand_root = (repo / target.lstrip("/")).resolve()
        found = cand_rel if cand_rel.exists() else (cand_root if cand_root.exists() else None)
        if not found:
            findings.append(f"GATE-A-MISSING-BASIS: {spec_path.name} references nonexistent {target}")
        elif found.is_file():
            p3_hasher.update(found.read_bytes())

    p12_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    p3_hash = p3_hasher.hexdigest()[:16]

    if lock_path and lock_path.is_file() and not refresh_lock:
        prev = json.loads(lock_path.read_text(encoding="utf-8"))
        if prev.get("p3_hash") != p3_hash:
            findings.append(
                f"GATE-A-TRIANGLE-INVALIDATED: underlying SSOT changed ({prev.get('p3_hash')} -> {p3_hash}); P1 & P2 must be re-verified"
            )
    elif lock_path:
        lock_path.write_text(json.dumps({"p12_hash": p12_hash, "p3_hash": p3_hash}, indent=2), encoding="utf-8")

    return findings


def check_gate_b(repo: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    """Gate B: Tracked .scratch/ guard + active-file local-path guard + internal broken link scan."""
    gates = cfg.get("gates", {})
    scratch_files: list[str] = []
    if gates.get("forbid_scratch", True):
        proc = subprocess.run(
            ["git", "-C", str(repo), "ls-files", ".scratch"],
            capture_output=True, text=True, check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            scratch_files = [l for l in proc.stdout.splitlines() if l.strip()]

    local_path_hits: list[str] = []
    if gates.get("forbid_local_paths", True):
        for root, dirs, files in os.walk(repo):
            dirs[:] = [d for d in dirs if d not in IGNORED_PATH_PARTS]
            for fn in files:
                p = Path(root) / fn
                if p.suffix.lower() not in ACTIVE_EXTS:
                    continue
                rel = p.relative_to(repo).as_posix()
                try:
                    content = p.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                for idx, line in enumerate(content.splitlines(), 1):
                    line_no_urls = re.sub(r"https?://\S+", "", line)
                    if REAL_LOCAL_PATH_RE.search(line_no_urls) and not SYNTHETIC_LOCAL_PATH_RE.search(line_no_urls):
                        # In markdown prose, flag any non-synthetic personal home path (zero hardcoded usernames)
                        if p.suffix.lower() == ".md" and not re.search(r"(?:/(?:Users|home)/[A-Za-z0-9._-]+(?:/|\b)|/workspace(?:/|\b))", line):
                            continue
                        local_path_hits.append(f"{rel}:{idx}")
                        break

    broken_links: list[str] = []
    if gates.get("check_broken_links", True):
        for root, dirs, files in os.walk(repo):
            dirs[:] = [d for d in dirs if d not in IGNORED_PATH_PARTS]
            for fn in files:
                if not fn.endswith(".md"):
                    continue
                p = Path(root) / fn
                try:
                    content = p.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                # Strip fenced code blocks
                cleaned = re.sub(r"```[\s\S]*?```", "", content)
                targets = list(MD_LINK_RE.findall(cleaned))
                targets += re.findall(r"`([A-Za-z0-9._-]+/[A-Za-z0-9._/-]+\.md)`", cleaned)
                for target in targets:
                    if target in ("URL", "url", "path", "PATH"):
                        continue
                    if target.startswith(("http://", "https://", "mailto:", "#", "sand-", "grokbot:")):
                        continue
                    if any(ch in target for ch in ("<", ">", "{", "}", "*", "$")):
                        continue
                    if not (p.parent / target).exists() and not (repo / target.lstrip("/")).exists():
                        broken_links.append(f"{p.relative_to(repo).as_posix()} -> {target}")

    agents_md_lines = 0
    agents_md_findings: list[str] = []
    max_agents_lines = int(gates.get("max_agents_md_lines", 50))
    agents_md_path = repo / "AGENTS.md"
    if gates.get("check_agents_md_length", True) and agents_md_path.is_file():
        agents_md_lines = len(agents_md_path.read_text(encoding="utf-8", errors="ignore").splitlines())
        if agents_md_lines > max_agents_lines:
            agents_md_findings.append(
                f"GATE-B-AGENTS-MD-TOO-LONG: AGENTS.md has {agents_md_lines} lines (max {max_agents_lines})"
            )

    return {
        "scratch_count": len(scratch_files),
        "scratch_sample": scratch_files[:5],
        "local_path_count": len(local_path_hits),
        "local_path_hits": local_path_hits[:10],
        "broken_link_count": len(broken_links),
        "broken_link_sample": broken_links[:10],
        "agents_md_lines": agents_md_lines,
        "agents_md_findings": agents_md_findings,
    }


def check_gate_c(report_path: Path, is_pm_report: bool) -> list[str]:
    """Gate C: Runs ONLY on PM-facing HTML reports; NEVER on engineering specs."""
    if not is_pm_report:
        return []
    if not report_path.is_file():
        return [f"GATE-C-MISSING-REPORT: {report_path}"]
    text = report_path.read_text(encoding="utf-8", errors="ignore")
    findings: list[str] = []
    if "<svg" not in text:
        findings.append(f"GATE-C-NO-DIAGRAM: {report_path.name} has no inline SVG diagram")
    # Strip style/script/svg tags before checking visible PM prose for forbidden jargon
    visible = re.sub(r"<(script|style|svg)[\s\S]*?</\1>", "", text, flags=re.I)
    visible = re.sub(r"<[^>]+>", " ", visible)
    jargon = sorted(set(m.group(0) for m in PM_JARGON_RE.finditer(visible)))
    if jargon:
        findings.append(f"GATE-C-PM-JARGON: {report_path.name} contains tech jargon {jargon}")
    return findings




ALLOWED_TOP_KEYS = {"project", "ssot_dirs", "skills", "gates"}


def check_config_simplicity(yaml_text: str) -> list[str]:
    """Hard guard against config bloat (prevents project.yaml from mutating back into 6 adapter files)."""
    findings: list[str] = []
    non_empty = [l for l in yaml_text.splitlines() if l.strip() and not l.strip().startswith("#")]
    if len(non_empty) > 25:
        findings.append(f"CFG-BLOAT-LINES: project.yaml has {len(non_empty)} lines (max 25)")
    cfg = parse_simple_yaml(yaml_text)
    if "adapters" in cfg or "slots" in cfg:
        findings.append("CFG-LEGACY-ADAPTER-FORBIDDEN: do not add adapters/slots mapping; use flat skills.packs list only")
    extra_keys = set(cfg.keys()) - ALLOWED_TOP_KEYS
    if extra_keys:
        findings.append(f"CFG-UNKNOWN-KEYS: unexpected top-level keys {sorted(extra_keys)}")
    return findings


def main() -> int:
    ap = argparse.ArgumentParser(description="pm-gate v3.3 unified cross-project gate")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--gate", choices=["all", "a", "b", "c", "ci", "config"], default="all")
    ap.add_argument("--spec", default="", help="Optional spec file path for Gate A")
    ap.add_argument("--lock", default="", help="Optional SSOT lockfile path for Gate A")
    ap.add_argument("--refresh-lock", action="store_true", help="Refresh Gate A SSOT lockfile")
    ap.add_argument("--fail-on-broken-links", action="store_true", help="Fail exit code when broken links > 0")
    ap.add_argument("--ci", action="store_true")
    args = ap.parse_args()

    repo = Path(args.repo).resolve()
    cfg_text = Path(args.config).read_text(encoding="utf-8")
    cfg = parse_simple_yaml(cfg_text)

    out: dict[str, Any] = {"project": cfg.get("project"), "gate": args.gate}
    ok = True

    if args.gate in ("all", "config"):
        cfg_findings = check_config_simplicity(cfg_text)
        skills = resolve_skills(repo, cfg)
        out["config_findings"] = cfg_findings
        out["skills"] = skills
        if cfg_findings or not skills["ok"]:
            ok = False

    if args.gate in ("all", "a") and args.spec:
        lock_p = Path(args.lock) if args.lock else None
        gate_a = check_gate_a(Path(args.spec), repo, lock_path=lock_p, refresh_lock=args.refresh_lock)
        out["gate_a"] = gate_a
        if gate_a:
            ok = False

    if args.gate in ("all", "b"):
        gate_b = check_gate_b(repo, cfg)
        out["gate_b"] = gate_b
        if gate_b["scratch_count"] > 0 or gate_b["local_path_count"] > 0 or gate_b["agents_md_findings"]:
            ok = False
        if args.fail_on_broken_links and gate_b["broken_link_count"] > 0:
            ok = False

    if args.gate in ("all", "c"):
        globs = cfg.get("gates", {}).get("pm_report_globs", []) if isinstance(cfg.get("gates"), dict) else []
        gate_c_findings: list[str] = []
        for g in globs:
            for html_file in sorted(repo.glob(g)):
                if html_file.is_file():
                    gate_c_findings.extend(check_gate_c(html_file, is_pm_report=True))
        out["gate_c"] = gate_c_findings
        if gate_c_findings:
            ok = False

    if args.gate in ("all", "ci"):
        ci_findings: list[str] = []
        wf_dir = repo / ".github" / "workflows"
        if wf_dir.is_dir():
            for wf in sorted(wf_dir.glob("*.y*ml")):
                txt = wf.read_text(encoding="utf-8", errors="ignore")
                if "pm-agent-playbook" in txt:
                    ci_findings.extend(check_ci_workflow_safety(txt))
        out["ci_findings"] = ci_findings
        if ci_findings:
            ok = False

    out["ok"] = ok
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
