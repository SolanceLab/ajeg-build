# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1] / "plugin"
sys.path.insert(0, str(ROOT))

from ajeg.config import load_handoff_setting
from ajeg.debug import run_debug
from ajeg.design import run_design, static_mock_check
from ajeg.learn import decide_lesson, find_repeats, list_lessons, propose_lesson, record_walk
from ajeg.runner import ModelResult, ProcResult
from ajeg.ship import parse_script_law_lines, run_ship
from ajeg.verify import run_verify


def _init_git(repo: Path) -> None:
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="t@e.st", GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="t@e.st")
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, env=env)
    (repo / "app.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (repo / "test_app.py").write_text(
        "import unittest\nfrom app import f\n"
        "class T(unittest.TestCase):\n    def test_f(self): self.assertEqual(f(), 2)\n"
        "if __name__ == '__main__': unittest.main()\n",
        encoding="utf-8",
    )
    (repo / "DEVLOG.md").write_text("# DEVLOG\n<!-- work-map: newest first -->\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True, env=env)


class SevenStepsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name).resolve()
        self.repo = self.dir / "repo"
        self.repo.mkdir()
        _init_git(self.repo)
        self.cfg_dir = self.dir / "cfg"
        self.cfg_dir.mkdir(mode=0o700)
        self.state_dir = self.dir / "state"
        self._old_env = {k: os.environ.get(k) for k in ("BUILD_KIT_CONFIG_DIR", "BUILD_KIT_SETTINGS", "AJEG_STATE_DIR")}
        os.environ["BUILD_KIT_CONFIG_DIR"] = str(self.cfg_dir)
        os.environ["BUILD_KIT_SETTINGS"] = str(self.cfg_dir / "settings.json")
        os.environ["AJEG_STATE_DIR"] = str(self.state_dir)
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_bundled_handoff_shape_resolution(self):
        (self.cfg_dir / "settings.json").write_text(json.dumps({"handoff": {"shape": "slide-deck", "notes": "short"}}))
        h = load_handoff_setting()
        self.assertEqual(h["state"], "SET")
        self.assertEqual(h["shape"], "slide-deck")
        self.assertTrue(Path(h["templatePath"]).is_file())

    def test_design_create_edit_and_back_to_prep(self):
        out = self.dir / "mock-ok"

        good_html = (
            '<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"></head>'
            '<body><nav><a href="#home">Home</a></nav><section id="home"><h1>Dashboard</h1></section></body></html>\n'
        )
        edited_html = good_html.replace("Dashboard", "Edited Dashboard")

        def ok_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            if label == "design:story":
                (out / "demo-story.md").write_text("# Story\n## Screens\n- `#home` Dashboard\n## Data Sources\n- card: stored\n## Data Gaps\n- none\n")
                (out / "demo-data.json").write_text('{"items": ["real"]}\n')
            elif label == "design:mock":
                (out / "mock.html").write_text(good_html)
            elif label.startswith("design:edit:"):
                (out / "mock.html").write_text(edited_html)
            return ModelResult("ok", "done", "", 0, 0.05)

        res = run_design(out_dir=str(out), ask="Dashboard", repo=str(self.repo), invoker=ok_invoker)
        self.assertEqual(res["status"], "MOCK_READY", res)
        self.assertTrue(res["file_url"].startswith("file://"))

        # Edit mode updates mock
        ed = run_design(out_dir=str(out), edit="Rename heading", repo=str(self.repo), invoker=ok_invoker)
        self.assertEqual(ed["status"], "MOCK_READY", ed)
        self.assertIn("Edited Dashboard", (out / "mock.html").read_text())

        # L6/L7 data gaps return BACK_TO_PREP
        out_gap = self.dir / "mock-gap"

        def gap_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            if label == "design:story":
                (out_gap / "demo-story.md").write_text("# Story\n## Screens\n- `#home` Billing\n## Data Sources\n- header: static\n## Data Gaps\n- billing_status has no backend table\n")
                (out_gap / "demo-data.json").write_text("{}\n")
            elif label == "design:mock":
                (out_gap / "mock.html").write_text(good_html)
            return ModelResult("ok", "done", "", 0, 0.05)

        res_gap = run_design(out_dir=str(out_gap), ask="Billing", repo=str(self.repo), invoker=gap_invoker)
        self.assertEqual(res_gap["status"], "BACK_TO_PREP")
        self.assertEqual(res_gap["data_gaps"], ["billing_status has no backend table"])

        # Static mock check catches external scripts
        (out / "mock.html").write_text('<script src="https://evil.example/x.js"></script>')
        ok_static, msg = static_mock_check(out)
        self.assertFalse(ok_static)
        self.assertIn("external script", msg)

    def test_verify_receipt_score_and_trust_gate(self):
        # Untrusted repo config must be refused
        (self.repo / ".build-kit.json").write_text(json.dumps({"verify": {"fullCmd": "true", "log": "scores.md"}}))
        refused = run_verify(repo=str(self.repo), item="feat-1")
        self.assertEqual(refused["status"], "CONFIG_UNTRUSTED")

        # Explicit full_cmd with --skip-walk returns VERIFIED (not READY_TO_WALK) and writes /bin/sh -c receipt
        verified = run_verify(repo=str(self.repo), item="feat-1", full_cmd="echo PASS_ALL && true", score_log="scores.md", skip_walk=True)
        self.assertEqual(verified["status"], "VERIFIED")
        self.assertTrue(verified["receipt_written"])
        devlog_txt = (self.repo / "DEVLOG.md").read_text()
        self.assertIn("receipt full", devlog_txt)
        self.assertIn("/bin/sh -c 'echo PASS_ALL && true'", devlog_txt)

        # Without --skip-walk, marks ready to walk and preserves 10-column build-kit-score-row schema
        passed = run_verify(repo=str(self.repo), item="feat-1", full_cmd="echo PASS_ALL", score_log="scores.md", skip_walk=False)
        self.assertEqual(passed["status"], "READY_TO_WALK")
        self.assertIn("ready to walk", (self.repo / "scores.md").read_text())

        # Failing test writes receipt + rework score without walk
        failed = run_verify(repo=str(self.repo), item="feat-1", full_cmd=f"{sys.executable} -m unittest test_app.py", score_log="scores.md", skip_walk=True)
        self.assertEqual(failed["status"], "VERIFY_FAILED")
        self.assertIn("verify failed", (self.repo / "scores.md").read_text())

    def test_debug_ready_stop_design_and_build_handoff(self):
        def ready_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            if label == "debug:understand":
                return ModelResult("ok", json.dumps({"reproduced": True, "caused_by_our_change": True, "root_cause": "returns 1 instead of 2", "evidence": "test_app.py", "product_purpose": "demo", "part_job": "f", "fixed_looks_like": "returns 2"}), "", 0, 0.05)
            if label == "debug:plan":
                return ModelResult("ok", json.dumps({"needs_new_machinery": False, "reopen_plan": False, "size": "medium", "approach": "return 2", "files": ["app.py"], "steps": ["edit app.py"], "touches": "app.py", "could_break": "none", "testPlan": "unittest"}), "", 0, 0.05)
            if label.startswith("debug:check:"):
                return ModelResult("ok", "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none", "", 0, 0.05)
            if label == "code:c1":
                (cwd / "app.py").write_text("def f():\n    return 2\n")
                return ModelResult("ok", "fixed", "", 0, 0.05)
            if label.startswith("review:c1:"):
                return ModelResult("ok", "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none", "", 0, 0.05)
            return ModelResult("error", "", "unexpected", 1, 0.05)

        r1 = run_debug(repo=str(self.repo), symptom="test_f fails", project="demo", topic="f", invoker=ready_invoker)
        self.assertEqual(r1["status"], "READY_TO_BUILD")
        self.assertEqual(r1["size"], "medium")

        # With do_build=True, chains directly into ajeg build -> FIXED_GREEN!
        r2 = run_debug(repo=str(self.repo), symptom="test_f fails", project="demo", topic="f", do_build=True, test_cmd=f"{sys.executable} -m unittest test_app.py", invoker=ready_invoker)
        self.assertEqual(r2["status"], "FIXED_GREEN")
        self.assertIn("return 2", (self.repo / "app.py").read_text())

        # STOP_DESIGN path
        def stop_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            if label == "debug:understand":
                return ModelResult("ok", json.dumps({"reproduced": True, "caused_by_our_change": False, "root_cause": "missing queue", "evidence": "e", "product_purpose": "p", "part_job": "j", "fixed_looks_like": "q"}), "", 0, 0.05)
            return ModelResult("ok", json.dumps({"needs_new_machinery": True, "reopen_plan": False, "size": "big", "approach": "queue", "files": [], "steps": [], "touches": "", "could_break": "", "testPlan": ""}), "", 0, 0.05)

        r3 = run_debug(repo=str(self.repo), symptom="drops jobs", project="demo", topic="jobs", invoker=stop_invoker)
        self.assertEqual(r3["status"], "STOP_DESIGN")

        # Auto-revision round on checker FIX + outside-callers prompt line
        seen_plan_prompts = []

        def revise_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            if label == "debug:understand":
                return ModelResult("ok", json.dumps({"reproduced": True, "caused_by_our_change": True, "root_cause": "bad path", "evidence": "e", "product_purpose": "p", "part_job": "j", "fixed_looks_like": "q"}), "", 0, 0.05)
            if label == "debug:plan":
                seen_plan_prompts.append(prompt)
                return ModelResult("ok", json.dumps({"needs_new_machinery": False, "reopen_plan": False, "size": "small", "approach": "move file", "files": ["app.py"], "steps": ["move"], "touches": "", "could_break": "", "testPlan": "unittest"}), "", 0, 0.05)
            if label.startswith("debug:check:codex"):
                return ModelResult("ok", "VERDICT: FIX\n## Blocking\n- include package.json in files\n## Noted\n- none\n", "", 0, 0.05)
            if label == "debug:plan:r2":
                seen_plan_prompts.append(prompt)
                return ModelResult("ok", json.dumps({"needs_new_machinery": False, "reopen_plan": False, "size": "small", "approach": "move file + package.json", "files": ["app.py", "package.json"], "steps": ["move"], "touches": "sibling skill", "could_break": "", "testPlan": "unittest"}), "", 0, 0.05)
            if label.startswith("debug:check:r2:"):
                return ModelResult("ok", "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none\n", "", 0, 0.05)
            return ModelResult("error", "", f"unexpected {label}", 1, 0.05)

        r4 = run_debug(repo=str(self.repo), symptom="missing module", project="demo", topic="move", invoker=revise_invoker)
        self.assertEqual(r4["status"], "READY_TO_BUILD")
        self.assertIn("callers outside this repo", seen_plan_prompts[0])
        self.assertIn("include package.json in files", seen_plan_prompts[1])

    def test_prep_referenced_dirs_privacy_and_design_routing_hint(self):
        from ajeg.prep import _referenced_dirs

        sibling = self.dir / "video-action-pack"
        sibling.mkdir()
        (sibling / "DEVLOG.md").write_text("# devlog\n")
        prev_run = self.state_dir / "runs" / "apanih" / "2026-11-30-design-1"
        prev_run.mkdir(parents=True)

        ask_txt = f"Check ~15 lines in {sibling / 'DEVLOG.md'} and {prev_run}"
        # Claude sees both referenced dirs (and ~15 does not crash)
        claude_dirs = _referenced_dirs(ask=ask_txt, context="", ws=self.repo, outside=False, share_ask=False)
        self.assertIn(sibling.resolve(), claude_dirs)
        self.assertIn(prev_run.resolve(), claude_dirs)
        # Outside model with share_ask=False NEVER sees private runs/ or ask paths
        outside_dirs = _referenced_dirs(ask=ask_txt, context=f"See {prev_run} and {sibling / 'DEVLOG.md'}", ws=self.repo, outside=True, share_ask=False)
        self.assertIn(sibling.resolve(), outside_dirs)
        self.assertNotIn(prev_run.resolve(), outside_dirs)

        # Design cap_hit returns STEP_CAP_HIT
        cap_out = self.dir / "design_cap"
        cap_res = run_design(
            out_dir=str(cap_out),
            ask="Simple page",
            invoker=lambda **kw: ModelResult("cap_hit", "", "turn cap hit (16 > 15 turns)", 128, 10.0),
        )
        self.assertEqual(cap_res["status"], "STEP_CAP_HIT")

    def test_ship_script_laws_missing_law_fails_and_gate(self):
        # Missing law fails closed
        res_laws = parse_script_law_lines("PASS law-a: ok\n", [{"key": "law-a"}, {"key": "law-b"}])
        self.assertTrue(res_laws[0]["pass"])
        self.assertFalse(res_laws[1]["pass"])

        # Create rules script + rules.json + fake publish_gate.py
        law_script = self.dir / "check_laws.sh"
        law_script.write_text("#!/bin/sh\necho 'PASS no-secrets: clean'\n")
        law_script.chmod(0o755)
        rules_file = self.dir / "rules.json"
        rules_file.write_text(json.dumps({
            "script": str(law_script),
            "scriptLaws": [{"key": "no-secrets", "needsRepo": True}],
            "rules": [{"key": "plain-docs", "prompt": "Check docs in {repo}", "needsRepo": True}],
        }))
        gate = self.dir / "fake_gate.py"
        gate.write_text("import sys\nprint('PASS all-checks')\nsys.exit(0)\n")

        def rule_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            self.assertEqual(mode, "read")
            self.assertEqual(
                prompt,
                f"RULE CHECKER for repo {self.repo}.\nRule 'plain-docs':\n"
                f"You cannot run commands; judge only from files you can read.\nCheck docs in {self.repo}"
                '\nReturn ONLY valid JSON: {"pass": true|false, "evidence": "...", "violation": "..."}',
            )
            return ModelResult("ok", '{"pass": true, "evidence": "docs clear", "violation": ""}', "", 0, 0.05)

        ok_ship = run_ship(repo=str(self.repo), rules_path=str(rules_file), gate_script=str(gate), invoker=rule_invoker)
        self.assertEqual(ok_ship["status"], "READY_TO_SHIP")
        self.assertTrue(ok_ship["gate_ran"])

        # Missing explicit gate blocks; zero checks refuses READY_TO_SHIP; Ship never dirties DEVLOG.md
        devlog_before = (self.repo / "DEVLOG.md").read_text()
        missing_gate = run_ship(repo=str(self.repo), rules_path=str(rules_file), gate_script=str(self.dir / "no-such-gate.py"), invoker=rule_invoker)
        self.assertEqual(missing_gate["status"], "SHIP_BLOCKED")
        no_checks = run_ship(repo=str(self.repo), skip_gate=True)
        self.assertEqual(no_checks["status"], "NO_CHECKS_RUN")
        self.assertEqual((self.repo / "DEVLOG.md").read_text(), devlog_before)

    def _run_ship_gather(self, gather, invoker):
        rules_file = self.dir / "rules.json"
        rules_file.write_text(json.dumps({
            "rules": [{"key": "inspect-diff", "gather": gather, "prompt": "Judge the evidence from {repo}."}],
        }))
        return run_ship(repo=str(self.repo), rules_path=str(rules_file), skip_gate=True, invoker=invoker)

    def test_ship_gathers_git_and_file_output_before_the_read_only_checker(self):
        (self.repo / "gather proof.txt").write_text("gather proof\n", encoding="utf-8")

        def rule_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            self.assertEqual(mode, "read")
            self.assertEqual(cwd, self.repo)
            self.assertIn(f"git -C {self.repo} show HEAD", prompt)
            self.assertIn("+def f():", prompt)
            self.assertIn("Exit code: 0", prompt)
            self.assertIn("Exit code: 1", prompt)
            self.assertIn("gather proof\n", prompt)
            self.assertIn("missing.txt: No such file", prompt)
            self.assertIn("Evidence gathered by Ajeg (read this; you cannot run commands)", prompt)
            self.assertLess(prompt.index("gather proof\n"), prompt.index(f"Judge the evidence from {self.repo}."))
            self.assertNotIn("{repo}", prompt)
            return ModelResult("ok", '{"pass": true}', "", 0, 0.05)

        result = self._run_ship_gather(
            [["git", "-C", "{repo}", "show", "HEAD"], ["cat", "gather proof.txt", "missing.txt"]],
            rule_invoker,
        )
        self.assertEqual(result["status"], "READY_TO_SHIP")

    def test_ship_caps_each_command_and_total_rule_evidence(self):
        (self.repo / "long.txt").write_text("é" * 21_000, encoding="utf-8")
        for count, limit in ((1, 20_000), (4, 60_000)):
            with self.subTest(count=count):
                invoker = Mock(return_value=ModelResult("ok", '{"pass": true}', "", 0, 0.05))
                result = self._run_ship_gather([["cat", "long.txt"]] * count, invoker)
                self.assertEqual(result["status"], "READY_TO_SHIP")
                prompt = invoker.call_args.kwargs["prompt"]
                evidence = prompt.split("you cannot run commands)\n", 1)[1].split("\n\nJudge the evidence", 1)[0]
                self.assertEqual(len(evidence), limit)
                self.assertTrue(evidence.endswith("[truncated]"))
                self.assertEqual(evidence.count("[truncated]"), 1 if count == 1 else 3)

    def test_ship_blocks_disallowed_gather_before_running_any_commands(self):
        for command in (
            ["rm", "app.py"], ["git", "push"], ["git", "commit"], ["git", "log", "-o", "x"],
            ["git", "diff", "--output=x"], ["find", ".", "-delete"], ["find", ".", "-fprint", "x"],
            ["git", "diff", "--ext-diff"], ["git", "grep", "--open-files-in-pager"],
        ):
            with self.subTest(command=command), patch("ajeg.ship.run_bounded_proc") as gather_proc:
                invoker = Mock()
                result = self._run_ship_gather([["cat", "app.py"], command], invoker)
                self.assertEqual(result["status"], "SHIP_BLOCKED")
                self.assertEqual(result["violations"][0]["violation"], "gather command not allowed: " + " ".join(command))
                gather_proc.assert_not_called()
                invoker.assert_not_called()

    def test_ship_rejects_gather_shell_strings_as_invalid_config(self):
        invoker = Mock()
        for gather in ("cat app.py", ["cat app.py"]):
            with self.subTest(gather=gather), self.assertRaisesRegex(ValueError, "gather command not allowed"):
                self._run_ship_gather(gather, invoker)
        invoker.assert_not_called()

    def test_ship_blocks_on_gather_timeout_and_keeps_partial_evidence(self):
        invoker = Mock()
        with patch("ajeg.ship.run_bounded_proc", return_value=ProcResult(124, "partial output", 30, timed_out=True)) as gather_proc:
            result = self._run_ship_gather([["cat", "app.py"]], invoker)
        gather_proc.assert_called_once_with(["cat", "app.py"], cwd=self.repo, timeout_s=30, idle_s=0)
        invoker.assert_not_called()
        self.assertEqual(result["status"], "SHIP_BLOCKED")
        self.assertEqual(result["violations"][0]["violation"], "gather command timed out after 30 seconds: cat app.py")
        self.assertEqual(
            result["violations"][0]["evidence"],
            "$ cat app.py\nExit code: 124\nTimed out after 30 seconds.\npartial output",
        )

    def test_ship_plugin_gate_discovery_memory_dirs_map_hint_and_full_fail_lines(self):
        from ajeg.ship import _extract_gate_failures, _find_publish_gate, _rule_extra_dirs

        # 1. Plugin cache + installed_plugins.json discovery + RULE_LIGHT_GATE propagation
        fake_home = self.dir / "fakehome"
        plug_gate = fake_home / ".claude" / "plugins" / "cache" / "solancelab" / "ajeg" / "0.9.0" / "skills" / "ship-rail" / "publish_gate.py"
        plug_gate.parent.mkdir(parents=True)
        # Gate prints 6 FAIL lines separated by >2000 bytes of PASS output so tail[-1500:] would truncate them
        plug_gate.write_text(
            "import sys\n"
            "for i in range(1, 7):\n"
            "    print(f'FAIL  check-{i}: problem number {i}')\n"
            "    print('PASS  pad-' + str(i) + ': ' + ('x' * 400))\n"
            "print('RESULT: FAIL (38/44)')\n"
            "sys.exit(1)\n",
            encoding="utf-8",
        )
        # Workspace with scripts/refresh-map.sh + matching Claude project memory folder
        (self.repo / "scripts").mkdir(exist_ok=True)
        (self.repo / "scripts" / "refresh-map.sh").write_text("#!/bin/sh\nexit 0\n")
        encoded = "-" + str(self.repo.resolve()).lstrip("/").replace("/", "-")
        mem_dir = fake_home / ".claude" / "projects" / encoded / "memory"
        mem_dir.mkdir(parents=True)

        # Rules script verifies RULE_LIGHT_GATE was populated and fails map-current
        law_script = self.dir / "check_laws_env.sh"
        law_script.write_text(
            "#!/bin/sh\n"
            "[ -f \"$RULE_LIGHT_GATE\" ] && echo 'PASS sole-author-commit' || echo 'FAIL sole-author-commit: gate missing'\n"
            "echo 'FAIL map-current: a commit is newer than MAP.md'\n",
            encoding="utf-8",
        )
        law_script.chmod(0o755)
        rules_file = self.dir / "rules_full.json"
        rules_file.write_text(json.dumps({
            "script": str(law_script),
            "scriptLaws": [
                {"key": "sole-author-commit", "needsRepo": True},
                {"key": "map-current", "needsRepo": True},
            ],
            "rules": [],
        }))

        old_home = os.environ.get("HOME")
        old_env_gate = os.environ.pop("AJEG_PUBLISH_GATE", None)
        old_rl_gate = os.environ.pop("RULE_LIGHT_GATE", None)
        os.environ["HOME"] = str(fake_home)
        try:
            self.assertEqual(_find_publish_gate(), str(plug_gate.resolve()))
            extra = _rule_extra_dirs(
                "memory-framing",
                "Check memory files (~15 KB max, ignore ~nonexistent_user/x) for positive framing",
                self.repo,
                self.repo,
            )
            self.assertIn(mem_dir.resolve(), extra)

            res = run_ship(repo=str(self.repo), rules_path=str(rules_file))
        finally:
            if old_home is None:
                os.environ.pop("HOME", None)
            else:
                os.environ["HOME"] = old_home
            if old_env_gate is not None:
                os.environ["AJEG_PUBLISH_GATE"] = old_env_gate
            if old_rl_gate is not None:
                os.environ["RULE_LIGHT_GATE"] = old_rl_gate

        self.assertEqual(res["status"], "SHIP_BLOCKED")
        laws_by_key = {x["key"]: x for x in res["laws"]}
        self.assertTrue(laws_by_key["sole-author-commit"]["pass"])
        self.assertFalse(laws_by_key["map-current"]["pass"])
        self.assertIn("scripts/refresh-map.sh", laws_by_key["map-current"]["violation"])
        # All 6 FAIL lines preserved without truncation!
        self.assertEqual(len(res["gate_failures"]), 6)
        self.assertEqual(res["gate_result"], "RESULT: FAIL (38/44)")
        self.assertIn("FAIL  check-1: problem number 1", res["gate_failures"])
        self.assertIn("FAIL  check-6: problem number 6", res["gate_failures"])

    def test_learn_propose_approve_repeats_and_walk(self):
        p1 = propose_lesson(self.repo, step="prep", lesson="Keep prompts in files", evidence="29 Nov run")
        self.assertEqual(p1["id"], "L1")
        p2 = propose_lesson(self.repo, step="prep", lesson="Verify handoff template early", evidence="30 Nov run")
        self.assertEqual(p2["id"], "L2")

        # Refuses approval without owner words
        with self.assertRaises(ValueError):
            decide_lesson(self.repo, lesson_id="L1", decision="approved", who="Riley", words="")

        decide_lesson(self.repo, lesson_id="L1", decision="approved", who="Riley", words="yes keep it")
        decide_lesson(self.repo, lesson_id="L2", decision="approved", who="Riley", words="yes both")

        listed = list_lessons(self.repo, status_filter="approved")
        self.assertEqual(listed["count"], 2)

        rep = find_repeats(self.repo)
        self.assertEqual(rep["repeats"], {"prep": 2})

        w = record_walk(self.repo, score_log="scores.md", item="feat-1", lesson_id="L1")
        self.assertEqual(w["status"], "WALKED")
        self.assertIn("walked", (self.repo / "scores.md").read_text())

    def test_cli_all_seven_subcommands_help_under_system_python(self):
        py = "/usr/bin/python3" if Path("/usr/bin/python3").exists() else sys.executable
        for sub in ("prep", "design", "build", "verify", "debug", "ship", "learn"):
            r = subprocess.run([py, str(ROOT / "bin" / "ajeg"), sub, "--help"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{sub}: {r.stderr}")


if __name__ == "__main__":
    unittest.main()
