---
name: pm-core
description: Cross-project PM core workflow skill. Zero hardcoded external skill names or vendor adapters.
---

# PM Core Workflow (v1)

## 1. Formula & 4 Goals
- Delivery success = clear definition of success + right direction + sufficient domain context.
- Every deliverable must include one line of "what a senior PM checks next" and cite derivation chains for business metrics.

## 2. Work Stages (Platform-Agnostic)
1. **Challenge assumptions**: Before building, confirm measurable success metric, real user, and what happens if not built.
2. **Write spec**: Link directly to project SSOT docs declared in `project.yaml`; never copy stale definitions.
3. **Break down & verify**: Produce verifiable acceptance criteria and run real checks before handoff.
4. **Deliver**: PM-facing outputs are HTML reports with inline diagrams and zero engineering jargon.
5. **Retro & shift left**: On the second occurrence of any error, encode it into automated gates, never prose.

## 3. Optional Extensions
- Load any optional pack listed in `project.yaml -> skills.packs` dynamically from `<playbook>/packs/<name>/`.
- Load project-local skills from `project.yaml -> skills.extra`.
- If the core playbook repo is unreachable in a blank cloud environment, enforce the 4-rule inline floor in `AGENTS.md` and rely on CI Gate A/B/C as the hard stop.
