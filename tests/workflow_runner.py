"""Runs the steps of a workflow template on this computer, so a test fails when the behaviour breaks, not only when a word is missing.

Shell steps run in bash, github-script steps run in node against a fake GitHub, and checkouts come from a local repo.
Only what the templates use is supported; anything else raises, so an unnoticed new construct cannot pass by accident.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from helpers import ROOT

RUNNER = Path(__file__).with_name("workflow_runner.js")


def _indented(text: str, key: str) -> str | None:
    """The block scalar after 'key: |', without its indent."""
    m = re.search(r"(?m)^( *)(?:- )?" + key + r": \|\n((?:(?:\1  +.*)?\n)+)", text)
    if not m:
        return None
    lines = m.group(2).split("\n")
    indent = min(len(l) - len(l.lstrip()) for l in lines if l.strip())
    return "\n".join(l[indent:] for l in lines)


def _value(text: str, key: str) -> str | None:
    m = re.search(r"(?m)^ *(?:- )?" + key + r": (.*?)(?: +#.*)?$", text)
    return m.group(1).strip() if m else None


def _pairs(text: str, key: str) -> dict:
    m = re.search(r"(?m)^( *)" + key + r":(?: *#.*)?\n((?:\1  .*\n)+)", text)
    return dict(re.findall(r"(?m)^ +([\w-]+): (.*?)(?: +#.*)?$", m.group(2))) if m else {}


def starts(workflow: Path, event: str, action: str, base: str = "") -> bool:
    """Would GitHub start this workflow for the event? Knows the types and branches lists only."""
    block = re.search(r"(?m)^on:\n((?:  .*\n)+)", workflow.read_text(encoding="utf-8")).group(1)
    listens = re.search(rf"(?m)^  {event}:\n((?:    .*\n)*)", block)
    if not listens:
        return False
    filters = {k: re.split(r",\s*", v) for k, v in re.findall(r"(?m)^    ([\w-]+): \[(.*?)\](?: +#.*)?$", listens.group(1))}
    if set(filters) - {"types", "branches"} or len(filters) != len(listens.group(1).splitlines()):
        raise AssertionError(f"this runner does not know the trigger: {listens.group(0)}")
    return action in filters["types"] and ("branches" not in filters or base in filters["branches"])


class Job:
    """One run of the only job in a workflow."""

    def __init__(self, workflow: Path, base: Path, origin: Path, state: dict, event_name: str, payload: dict, actor="someone", run_id=1, attempt=1):
        self.text = workflow.read_text(encoding="utf-8")
        self.head, *self.steps = re.split(r"(?m)^(?=      - )", self.text)
        self.origin, self.state = origin, state
        self.tmp, self.work = base / "tmp", base / "work"
        for folder in (self.tmp, self.work):
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True)
        self.context = {"event_name": event_name, "payload": payload, "actor": actor, "run_id": run_id, "run_attempt": attempt}
        self.outputs: dict = {}
        self.artifacts: dict[str, str] = {}
        self.permissions = [p for k, v in _pairs(self.text, "permissions").items() for p in ([k, f"{k}: write"] if v == "write" else [k])]
        self.log = ""
        self.name = re.search(r"(?m)^jobs:\n  ([\w-]+):", self.text).group(1)
        concurrency = _pairs(self.text, "concurrency")
        self.group = self.expand(concurrency["group"])
        self.cancels = concurrency.get("cancel-in-progress") == "true"  # a run that is still going, in the same group

    def _node(self, **extra) -> dict:
        proc = subprocess.run(["node", str(RUNNER)], input=json.dumps({**self.context, **extra}), capture_output=True, text=True, check=False)
        if proc.returncode:
            raise AssertionError(proc.stderr)
        return json.loads(proc.stdout)

    def evaluate(self, code: str):
        return self._node(mode="expression", code=code, steps={k: {"outputs": v} for k, v in self.outputs.items()})["value"]

    def expand(self, text: str) -> str:
        return re.sub(r"\$\{\{(.*?)\}\}", lambda m: str(self.evaluate(m.group(1))), text)

    def condition(self, text: str | None) -> bool:
        return text is None or bool(self.evaluate(re.sub(r"^\$\{\{(.*)\}\}$", r"\1", text)))

    def run(self) -> str:
        """'success', 'failure', or 'skipped', which GitHub counts as a passed check."""
        if not self.condition(_value(self.head, "if")):
            return "skipped"
        failed = False
        for step in self.steps:
            condition = _value(step, "if")
            if (failed and "cancelled()" not in (condition or "")) or not self.condition(condition):
                continue
            ok = self._step(step)
            failed = failed or not (ok or _value(step, "continue-on-error") == "true")
        return "failure" if failed else "success"

    def _step(self, step: str) -> bool:
        uses, script, shell = _value(step, "uses") or "", _indented(step, "script"), _indented(step, "run") or _value(step, "run")
        env = {k: self.expand(v) for k, v in _pairs(step, "env").items()}
        name = _value(step, "id")
        if uses.startswith("actions/checkout@"):
            return self._checkout({k: self.expand(v) for k, v in _pairs(step, "with").items()})
        if uses.startswith("actions/upload-artifact@"):
            put = {k: self.expand(v) for k, v in _pairs(step, "with").items()}
            path = Path(put["path"].replace("/tmp/", f"{self.tmp}/"))
            if path.is_file():
                self.artifacts[put["name"]] = path.read_text(encoding="utf-8")
            return True
        if uses.startswith("actions/github-script@"):
            out = self._node(mode="script", code=script.replace("/tmp/", f"{self.tmp}/"), state=self.state, env=env, permissions=self.permissions)
            self.state.clear()
            self.state.update(out["state"])
            self.log += out["failed"]
            if name:
                self.outputs[name] = out["outputs"]
            return not out["failed"]
        if uses or not shell:
            raise AssertionError(f"this runner does not know the step: {step}")
        written, summary = self.tmp / "github-output", self.tmp / "step-summary"
        written.write_text("")
        proc = subprocess.run(["bash", "-e", "-c", shell.replace("/tmp/", f"{self.tmp}/")], cwd=self.work, capture_output=True, text=True, check=False,
                              env={**os.environ, **env, "GITHUB_OUTPUT": str(written), "GITHUB_STEP_SUMMARY": str(summary),
                                   "GITHUB_REF": f"refs/pull/{self.context['payload'].get('pull_request', {}).get('number', 0)}/merge"})
        self.log += proc.stdout + proc.stderr
        if name:
            self.outputs[name] = dict(l.split("=", 1) for l in written.read_text().splitlines())
        return proc.returncode == 0

    def _checkout(self, put: dict) -> bool:
        if put.get("repository"):  # the pinned pm-core: the version under test
            shutil.copytree(ROOT / "pm-gate", self.work / put["path"] / "pm-gate", ignore=shutil.ignore_patterns("__pycache__"))
            return True
        depth = [] if put.get("fetch-depth") == "0" else ["--depth", "1"]
        for args in (["init", "-q"], ["remote", "add", "origin", f"file://{self.origin}"],
                     ["fetch", "-q", *depth, "origin", put.get("ref", "HEAD")], ["checkout", "-q", "FETCH_HEAD"]):
            subprocess.run(["git", *args], cwd=self.work, check=True, capture_output=True)
        return True
