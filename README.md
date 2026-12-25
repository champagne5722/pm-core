> 已收斂併入 `champagne5722/pm-agent-playbook` 單一正本，本庫封存不再雙邊維護。

# pm-core

Public, zero-secret core for the cross-project PM gate. Caller repos check it out by an immutable 40-character commit SHA. No token, no deploy key, no secret.

## Layout

```
pm-gate/bin/pm_gate.py            Gate A / B / C + config + CI checks (stdlib only)
pm-gate/bin/bootstrap_skill.py    Loads pm-core skill: local cache, then public fetch, then offline floor
pm-gate/bin/gh_account_guard.py   Refuses gh writes when the active account does not match the repo owner
pm-gate/skills/pm-core/SKILL.md   Core PM workflow skill
pm-gate/packs/                    Optional skill packs
pm-gate/ci/caller-workflow-template.yml
bin/gh_safe.sh                    Wrapper around the account guard
tests/                            python3 -m unittest discover -s tests
```

## Use from a caller repo

Copy `pm-gate/ci/caller-workflow-template.yml` to `.github/workflows/pm-gate.yml` and add a `project.yaml` (max 25 lines, no `adapters`/`slots`).
The workflow checks out this repo at a pinned SHA into `_pm_playbook` and runs:

```
python3 _pm_playbook/pm-gate/bin/pm_gate.py --repo . --config project.yaml --gate all
```

## Account guard

```
python3 pm-gate/bin/gh_account_guard.py check <owner/repo>
```

Exit 0 when the active gh account matches the owner rule, exit 3 otherwise (before any write).
