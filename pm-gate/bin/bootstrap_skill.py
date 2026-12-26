#!/usr/bin/env python3
"""Cross-platform skill bootstrapper for blank cloud environments.

Resolution order:
1. Local/cached playbook via PM_PLAYBOOK_DIR or ~/.pm-playbook/<ref>
   (accepts both layouts: <dir>/skills/pm-core/SKILL.md and <dir>/pm-gate/skills/pm-core/SKILL.md)
2. Unauthenticated public fetch of the PUBLIC core repo champagne5722/pm-core (no token, no deploy key)
3. Deterministic offline floor (never silently pretends the skill loaded).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

PUBLIC_CORE = "champagne5722/pm-core"
SKILL_REL = "pm-gate/skills/pm-core/SKILL.md"

OFFLINE_FLOOR = (
    "OFFLINE-FLOOR (pm-core unreachable): "
    "1) Before work: measurable success metric, guardrail metric, out-of-scope or stop-loss, risk tier, internal basis links; "
    "2) Never commit .scratch/ or real local user paths; "
    "3) Deliverables name a builder and a different blind reviewer, with an evidence and gap table; "
    "4) Full Gate 1/2/3 runs in CI from the pinned public pm-core checkout."
)


def local_skill(base: Path) -> Path | None:
    for rel in ("skills/pm-core/SKILL.md", SKILL_REL):
        p = base / rel
        if p.is_file() and len(p.read_text(encoding="utf-8", errors="ignore").strip()) >= 80:
            return p
    return None


def fetch_public(ref: str) -> str | None:
    url = f"https://raw.githubusercontent.com/{PUBLIC_CORE}/{ref}/{SKILL_REL}"
    try:
        with urllib.request.urlopen(url, timeout=15) as resp:  # nosec: public read-only GET
            if resp.status == 200:
                text = resp.read().decode("utf-8", errors="ignore")
                return text if len(text.strip()) >= 80 else None
    except (urllib.error.URLError, OSError, ValueError):
        return None
    return None


def emit(data: dict) -> int:
    print(json.dumps(data, ensure_ascii=False))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--ref", default="main")
    args = ap.parse_args()

    env_dir = os.environ.get("PM_PLAYBOOK_DIR")
    candidates = [Path(env_dir)] if env_dir else []
    candidates.append(Path.home() / ".pm-playbook" / args.ref)
    for c in candidates:
        hit = local_skill(c)
        if hit:
            return emit({"mode": "pinned-core", "ref": args.ref, "source": str(hit),
                         "loaded_skill": "pm-core", "floor_active": False})

    if fetch_public(args.ref) is not None:
        return emit({"mode": "public-core", "ref": args.ref,
                     "source": f"https://raw.githubusercontent.com/{PUBLIC_CORE}/{args.ref}/{SKILL_REL}",
                     "loaded_skill": "pm-core", "floor_active": False})

    return emit({"mode": "offline-floor", "ref": args.ref,
                 "reason": "No local cache and public pm-core unreachable; activated inline offline floor.",
                 "floor_active": True, "floor_rules": OFFLINE_FLOOR})


if __name__ == "__main__":
    sys.exit(main())
