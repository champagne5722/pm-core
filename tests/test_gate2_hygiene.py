"""Gate 2: project hygiene and boundaries, plus strict project.yaml schema."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import LINUX_HOME, REAL_HOME, ROOT, WORKSPACE, ids, init_repo, run_gate

import pm_gate


class Gate2Case(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.repo = init_repo(self._td.name)

    def write(self, rel, text):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p


class TestScratchAndLocalPaths(Gate2Case):
    def test_clean_repo_has_no_findings(self):
        self.write("README.md", "# Clean repo\nUses relative paths only. See [doc](docs/a.md).\n")
        self.write("docs/a.md", "# doc\n")
        self.assertEqual(pm_gate.check_gate_b(self.repo, {})["findings"], [])

    def test_tracked_scratch_files_caught(self):
        for i in range(3):
            self.write(f".scratch/f{i}.txt", "x")
        subprocess.run(["git", "add", "-f", ".scratch"], cwd=self.repo, check=True)
        res = pm_gate.check_gate_b(self.repo, {})
        self.assertEqual(res["scratch_count"], 3)
        self.assertIn("GATE-B-SCRATCH-TRACKED", ids(res["findings"]))

    def test_untracked_scratch_files_are_fine(self):
        self.write(".scratch/notes.txt", "x")
        self.assertEqual(pm_gate.check_gate_b(self.repo, {})["findings"], [])

    def test_real_home_paths_caught_in_docs_scripts_and_configs(self):
        for rel, text in (
            ("docs/research/notes.md", f"worktree at {REAL_HOME} here\n"),
            ("run.sh", f"export CFG={LINUX_HOME}\n"),
            ("README.md", f"See {WORKSPACE} for files\n"),
        ):
            with tempfile.TemporaryDirectory() as td:
                repo = init_repo(td)
                (repo / rel).parent.mkdir(parents=True, exist_ok=True)
                (repo / rel).write_text(text, encoding="utf-8")
                res = pm_gate.check_gate_b(repo, {})
                self.assertEqual(res["local_path_count"], 1, rel)
                self.assertIn("GATE-B-LOCAL-PATH", ids(res["findings"]), rel)

    def test_synthetic_doc_examples_are_exempt(self):
        self.write("docs/research/csv.md", "example path /Users/me/data.csv and /Users/user/x and /home/user/app\n")
        self.write("docs/research/notes.md", f"worktree at {REAL_HOME} here\n")
        res = pm_gate.check_gate_b(self.repo, {})
        self.assertEqual(res["local_path_hits"], ["docs/research/notes.md:1"])

    def test_urls_and_embedded_core_checkout_are_not_flagged(self):
        self.write("docs/a.md", "See https://example.com/home/someone-real/page for details.\n")
        self.write("_pm_playbook/notes.md", f"vendored copy mentions {REAL_HOME}\n")
        self.assertEqual(pm_gate.check_gate_b(self.repo, {})["local_path_count"], 0)

    def test_checks_can_be_switched_off_in_config(self):
        self.write("notes.md", f"at {REAL_HOME}\n[x](missing.md)\n")
        cfg = {"gates": {"forbid_local_paths": False, "check_broken_links": False}}
        self.assertEqual(pm_gate.check_gate_b(self.repo, cfg)["findings"], [])


class TestLocalPathPrecision(Gate2Case):
    # Built by concatenation so this repo's own Gate 2 scan never sees a literal real path.
    WIN_REAL = "C:" + "\\Users\\realperson\\app"

    def hits(self, text, rel="src/a.ts", cfg=None):
        self.write(rel, text)
        return pm_gate.check_gate_b(self.repo, cfg or {})["local_path_hits"]

    def test_relative_paths_and_imports_are_not_flagged(self):
        for path in ("src/components/workspace/AppFrame.tsx", "@/components/workspace/Skeleton",
                     "src/lib/workspace-aside.ts", "src/app/home/page.tsx"):
            for rel in ("src/a.ts", "a.md"):
                self.assertEqual(self.hits(f"import x from '{path}'\n", rel), [], (path, rel))

    def test_synthetic_paths_without_trailing_slash_are_exempt(self):
        for path in ("/Users/someone", "/home/tester", "/home/x", "/home/web_user"):
            self.assertEqual(self.hits(f"const p = '{path}'\n"), [], path)

    def test_synthetic_prefix_of_a_real_name_is_not_exempt(self):
        for name in ("someone-real", "x.real", "user2"):
            self.assertEqual(self.hits("const p = '/Us" + f"ers/{name}'\n"), ["src/a.ts:1"], name)

    def test_synthetic_path_does_not_hide_real_path_on_same_line(self):
        for line in (f"cp /Users/someone {REAL_HOME}\n", f"cp {REAL_HOME} /Users/someone\n",
                     f"cp C:\\Users\\user\\app {REAL_HOME}\n"):
            self.assertEqual(self.hits(line), ["src/a.ts:1"], line)

    def test_file_url_is_caught(self):
        self.assertEqual(self.hits(f"open('file://{REAL_HOME}')\n"), ["src/a.ts:1"])

    def test_real_absolute_paths_are_caught(self):
        for path in (REAL_HOME, LINUX_HOME, WORKSPACE, self.WIN_REAL, "/Us" + "ers/realperson", "/work" + "space"):
            self.assertEqual(self.hits(f"const p = '{path}'\n"), ["src/a.ts:1"], path)

    def test_website_routes_are_not_local_paths(self):
        home, work = "/ho" + "me", "/work" + "space"
        for route in (f"{home}/dashboard", f"{work}/billing", f"{home}/settings/profile", f"{home}/Orders/123", f"{work}/:id/members", f"{work}/[id]", f"{work}/{{id}}/edit"):
            for rel, text in (("a.md", f"導向 {route}。\n"), ("a.md", f"`{route}`\n"), ("src/a.ts", f"router.push('{route}')\n")):
                self.assertEqual(self.hits(text, rel), [], (route, rel))
        for path in (f"{home}/dashboard/.ssh/id", f"{work}/billing/src/app", f"{home}/settings/notes.md", f"file://{home}/dashboard", f"cd {home}/dashboard", f"{home}/realperson", f"{home}/realperson/dashboard",
                     f"{home}/dashboard-real", f"{work}/my-dir", f"{home}/dashboard 與 {home}/realperson"):
            for rel in ("a.md", "src/a.ts"):
                self.assertEqual(self.hits(f"位置 {path}\n", rel), [f"{rel}:1"], (path, rel))
                self.hits("", rel)

    def test_windows_user_folders_are_caught_in_documents_too(self):
        users = ":" + "\\Users\\"
        for path in (self.WIN_REAL, "C" + users + "real_employee\\Desktop\\secret", "C" + users + "realperson", "c" + users.lower() + "realperson\\x", "D" + users + "王小明\\桌面", ("C" + users + "real\\x").replace("\\", "\\\\")):
            for rel in ("a.md", "src/a.ts"):
                self.assertEqual(self.hits(f"本機目錄在 {path}\n", rel), [f"{rel}:1"], (path, rel))
                self.hits("", rel)
        for path in ("C" + users + "user", "C" + users + "user\\app", "C" + users + "<你的帳號>\\app", "C" + users + "%USERNAME%\\app", "C" + users + "Public\\x", "C" + users + "你的帳號\\app", "C" + ":\\Program Files\\app", "C" + users[:-1] + " 資料夾"):
            self.assertEqual(self.hits(f"本機目錄在 {path}\n", "a.md"), [], path)

    def test_synthetic_windows_path_is_exempt(self):
        for path in (r"C:\Users\user\app", r"C:\\Users\\user\\app"):
            self.assertEqual(self.hits(f"const p = '{path}'\n"), [], path)

    def test_minified_bundles_are_skipped(self):
        self.write("public/vendor.min.mjs", f"var a='{REAL_HOME}'\n")
        self.write("assets/lib.min.js", f"var a='{LINUX_HOME}'\n")
        self.assertEqual(self.hits(f"var a='{REAL_HOME}'\n", "assets/lib.js"), ["assets/lib.js:1"])

    def test_ignore_globs_skip_only_the_local_path_scan_of_matching_files(self):
        cfg = pm_gate.parse_simple_yaml("gates:\n  local_path_ignore_globs:\n    - vendor/*\n")
        self.write("vendor/deep/notes.md", f"at {REAL_HOME}\n[x](missing.md)\n")
        self.write("src/a.ts", f"const p = '{REAL_HOME}'\n")
        res = pm_gate.check_gate_b(self.repo, cfg)
        self.assertEqual(res["local_path_hits"], ["src/a.ts:1"])
        self.assertEqual(res["broken_link_sample"], ["vendor/deep/notes.md -> missing.md"])

    def test_ignore_globs_schema(self):
        self.assertEqual(pm_gate.check_config_schema("gates:\n  local_path_ignore_globs: [vendor/*]\n"), [])
        self.write("src/a.ts", f"const p = '{REAL_HOME}'\n")
        for value in ("vendor/*", "true", "[1]"):
            text = f"gates:\n  local_path_ignore_globs: {value}\n"
            self.assertEqual(ids(pm_gate.check_config_schema(text)), {"CFG-BAD-TYPE"}, value)
            res = pm_gate.check_gate_b(self.repo, pm_gate.parse_simple_yaml(text))
            self.assertEqual(res["local_path_hits"], ["src/a.ts:1"], value)


class TestBrokenLinks(Gate2Case):
    def test_broken_internal_link_fails(self):
        self.write("README.md", "See [guide](docs/guide.md) and [ok](docs/a.md#section).\n")
        self.write("docs/a.md", "# a\n")
        res = pm_gate.check_gate_b(self.repo, {})
        self.assertEqual(res["broken_link_sample"], ["README.md -> docs/guide.md"])
        self.assertIn("GATE-B-BROKEN-LINK", ids(res["findings"]))

    def test_a_percent_encoded_or_queried_link_finds_its_file(self):
        self.write("docs/規格.md", "# a\n")
        self.write("docs/a b.md", "# a\n")
        self.write("docs/100%25.md", "# a\n")
        self.write("README.md", "[a](docs/%E8%A6%8F%E6%A0%BC.md) [b](docs/規格.md#x) [c](docs/a%20b.md) [d](docs/規格.md?plain=1) [e](docs/100%25.md) [f](/docs/%E8%A6%8F%E6%A0%BC.md)\n")
        self.assertEqual(pm_gate.check_gate_b(self.repo, {})["broken_link_sample"], [])
        self.write("README.md", "[a](docs/%E8%A6%8F.md) [b](docs/x.md?plain=1) [c](%00.md)\n")
        self.assertEqual(pm_gate.check_gate_b(self.repo, {})["broken_link_count"], 3)

    def test_a_link_with_a_title_is_checked(self):
        self.write("docs/a.md", "# a\n")
        titles = ('"說明"', "'說明'", "(說明)", '"說明 (舊版)"')
        self.write("README.md", "".join(f"[x](docs/a.md {t}) [y](docs/a.md#top {t}) [z](https://example.com {t}) ![i](docs/a.md  {t} )\n" for t in titles))
        self.assertEqual(pm_gate.check_gate_b(self.repo, {})["findings"], [])
        for title in titles:
            for anchor in ("", "#top"):
                self.write("README.md", f"[不存在](missing.md{anchor} {title})\n")
                self.assertEqual(pm_gate.check_gate_b(self.repo, {})["broken_link_sample"], ["README.md -> missing.md"], title + anchor)

    def test_external_anchor_code_and_placeholder_links_do_not_fail(self):
        self.write("README.md", "\n".join([
            "[site](https://example.com) [mail](mailto:a@example.com) [top](#top) [tpl](<path>)",
            "Inline example `[text](not-a-file.md)` is code.",
            "```",
            "[fenced](also-not-a-file.md)",
            "```",
            "Root-relative [doc](/docs/a.md) resolves from the repo root.",
        ]) + "\n")
        self.write("docs/a.md", "# a\n")
        self.assertEqual(pm_gate.check_gate_b(self.repo, {})["findings"], [])

    def test_backtick_path_mentions_are_reported_but_never_fail(self):
        self.write("README.md", "The other repo keeps `docs/elsewhere.md` up to date.\n")
        res = pm_gate.check_gate_b(self.repo, {})
        self.assertEqual(res["unresolved_mention_count"], 1)
        self.assertEqual(res["findings"], [])

    def test_installed_skills_are_skipped_but_project_docs_are_not(self):
        text = "[x](missing.md) and `docs/elsewhere.md`\n"
        for rel in (".claude/skills/pack/SKILL.md", ".agents/skills/pack/refs/a.md", ".codex/skills/pack/SKILL.md", ".some-new-tool/skills/pack/a.md"):
            self.write(rel, text)
        res = pm_gate.check_gate_b(self.repo, {})
        self.assertEqual((res["findings"], res["broken_link_count"], res["unresolved_mention_count"]), ([], 0, 0))
        for rel in ("README.md", "docs/a.md", ".claude/notes.md", "skills/pack/a.md", "docs/.tool/skills/pack/a.md", ".github/pull_request_template.md"):
            self.write(rel, text)
        res = pm_gate.check_gate_b(self.repo, {})
        self.assertEqual(set(res["broken_link_sample"]), {f"{rel} -> missing.md" for rel in ("README.md", "docs/a.md", ".claude/notes.md", "skills/pack/a.md", "docs/.tool/skills/pack/a.md", ".github/pull_request_template.md")})
        self.assertEqual(res["unresolved_mention_count"], 6)
        self.assertEqual(ids(res["findings"]), {"GATE-B-BROKEN-LINK"})

    def test_local_paths_and_scratch_inside_installed_skills_are_still_caught(self):
        rels = {".claude/skills/pack/SKILL.md", ".agents/skills/pack/SKILL.md"}
        for rel in rels:
            self.write(rel, f"at {REAL_HOME}\n[x](missing.md)\n")
        self.write(".scratch/f.txt", "x")
        subprocess.run(["git", "add", "-f", ".scratch"], cwd=self.repo, check=True)
        res = pm_gate.check_gate_b(self.repo, {})
        self.assertEqual(set(res["local_path_hits"]), {f"{rel}:1" for rel in rels})
        self.assertEqual(ids(res["findings"]), {"GATE-B-LOCAL-PATH", "GATE-B-SCRATCH-TRACKED"})

    def test_nested_worktrees_are_skipped_but_other_files_are_not(self):
        text = f"at {REAL_HOME}\n[x](missing.md)\n"
        for tool in (".claude", ".agents", ".codex", ".some-new-tool"):
            self.write(f"{tool}/worktrees/other-task/docs/a.md", text)
        self.assertEqual(pm_gate.check_gate_b(self.repo, {})["findings"], [])
        rels = {"docs/a.md", ".claude/notes.md", "docs/worktrees/b.md", "worktrees/c.md", "docs/.tool/worktrees/d.md"}
        for rel in rels:
            self.write(rel, text)
        res = pm_gate.check_gate_b(self.repo, {})
        self.assertEqual(set(res["local_path_hits"]), {f"{rel}:1" for rel in rels})
        self.assertEqual(set(res["broken_link_sample"]), {f"{rel} -> missing.md" for rel in rels})


class TestAgentsMdLimit(Gate2Case):
    def agents(self, n):
        self.write("AGENTS.md", "\n".join(f"line {i}" for i in range(n)) + "\n")

    def test_default_limit_is_150_lines(self):
        self.agents(150)
        res = pm_gate.check_gate_b(self.repo, {})
        self.assertEqual((res["agents_md_lines"], res["agents_md_findings"]), (150, []))
        self.agents(151)
        res = pm_gate.check_gate_b(self.repo, {})
        self.assertEqual(ids(res["findings"]), {"GATE-B-AGENTS-MD-TOO-LONG"})

    def test_limit_is_configurable_in_project_yaml(self):
        self.agents(45)
        cfg = pm_gate.parse_simple_yaml("gates:\n  agents_max_lines: 40\n")
        self.assertEqual(ids(pm_gate.check_gate_b(self.repo, cfg)["findings"]), {"GATE-B-AGENTS-MD-TOO-LONG"})
        cfg = pm_gate.parse_simple_yaml("gates:\n  agents_max_lines: 80\n")
        self.agents(75)
        self.assertEqual(pm_gate.check_gate_b(self.repo, cfg)["findings"], [])

    def test_the_pre_v4_key_is_gone(self):
        self.assertEqual(ids(pm_gate.check_config_schema("gates:\n  max_agents_md_lines: 50\n")), {"CFG-UNKNOWN-KEYS"})

    def test_pm_core_own_agents_md_within_limit(self):
        agents = ROOT / "AGENTS.md"
        if agents.is_file():
            self.assertLessEqual(len(agents.read_text(encoding="utf-8").splitlines()), 150)


class TestProjectYamlSchema(Gate2Case):
    GOOD = (
        "project: demo\nssot_dirs:\n  - docs\n"
        "gates:\n  agents_max_lines: 150\n  forbid_scratch: true\n  spec_globs:\n    - specs/*.md\n"
        "  delivery_globs: [deliveries/*.md]\n  pm_report_globs:\n    - reports/*.html\n"
    )

    def test_valid_config_passes(self):
        self.assertEqual(pm_gate.check_config_schema(self.GOOD), [])
        self.assertEqual(pm_gate.check_config_schema(""), [])

    def test_malformed_yaml_and_tabs_raise_in_parser(self):
        for bad in ("skills:\n\tpacks: [x]\n", "not-a-key-value-line\n", "a: 1\na: 2\n", "- orphan\n"):
            with self.assertRaises(ValueError, msg=bad):
                pm_gate.parse_simple_yaml(bad)

    def test_malformed_yaml_is_a_finding_not_a_crash(self):
        self.assertEqual(ids(pm_gate.check_config_schema("gates:\n\tforbid_scratch: true\n")), {"CFG-MALFORMED"})

    def test_unknown_keys_rejected_at_every_level(self):
        for bad in ("project: x\nowner: y\n", "gates:\n  forbid_scrach: true\n"):
            self.assertIn("CFG-UNKNOWN-KEYS", ids(pm_gate.check_config_schema(bad)), bad)

    def test_wrong_types_rejected(self):
        for bad in ("gates:\n  agents_max_lines: many\n", "gates:\n  forbid_scratch: 1\n", "gates:\n  pm_report_globs: reports\n", "project:\n  name: x\n"):
            self.assertIn("CFG-BAD-TYPE", ids(pm_gate.check_config_schema(bad)), bad)

    def test_long_valid_config_passes_but_is_still_strictly_checked(self):
        long_cfg = self.GOOD + "  local_path_ignore_globs:\n" + "".join(f"    - vendor{i}/*\n" for i in range(30))
        self.assertGreater(len(long_cfg.splitlines()), 25)
        self.assertEqual(pm_gate.check_config_schema(long_cfg), [])
        for extra, expected in (("not-a-key-value-line\n", "CFG-MALFORMED"), ("owner: y\n", "CFG-UNKNOWN-KEYS"), ("    - 1\n", "CFG-BAD-TYPE")):
            self.assertEqual(ids(pm_gate.check_config_schema(long_cfg + extra)), {expected}, extra)

    def test_removed_skills_section_is_named_with_the_fix(self):
        for old in ("skills:\n  packs: []\n  extra: .agents/skills\n", "skills:\n", "skills: x\n"):
            found = pm_gate.check_config_schema("project: x\n" + old)
            self.assertEqual(ids(found), {"CFG-REMOVED-SKILLS"}, old)
            self.assertIn("這個設定已移除，請刪除整段", found[0])
        self.write("project.yaml", "project: x\nskills:\n  packs: []\n")
        self.assertEqual(run_gate("--repo", self.repo, "--gate", "all")[0], 1)

    def test_adapters_and_slots_are_unknown_keys(self):
        for key in ("adapters", "slots"):
            self.assertEqual(ids(pm_gate.check_config_schema(f"project: x\n{key}:\n  a: b\n")), {"CFG-UNKNOWN-KEYS"}, key)

    def test_cli_gate_2_fails_on_bad_schema_and_on_malformed_yaml(self):
        self.write("project.yaml", "project: demo\ngates:\n  forbid_scrach: true\n")
        code, out = run_gate("--repo", self.repo, "--gate", "2")
        self.assertEqual(code, 1)
        self.assertIn("CFG-UNKNOWN-KEYS", ids(out["config_findings"]))
        self.write("project.yaml", "project: demo\ngates:\n\tforbid_scratch: true\n")
        code, out = run_gate("--repo", self.repo, "--gate", "2")
        self.assertEqual(code, 1)
        self.assertEqual(ids(out["config_findings"]), {"CFG-MALFORMED"})


class TestPmCoreSelfScan(unittest.TestCase):
    def test_pm_core_itself_passes_gate_2(self):
        code, out = run_gate("--repo", ROOT, "--gate", "2")
        self.assertEqual(out["gate_b"]["findings"], [])
        self.assertEqual((out["gate_b"]["scratch_count"], out["gate_b"]["local_path_count"], out["gate_b"]["broken_link_count"]), (0, 0, 0))
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
