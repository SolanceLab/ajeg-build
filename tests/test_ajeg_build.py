# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1] / "plugin"
sys.path.insert(0, str(ROOT))

import ajeg.build as build_mod
import ajeg.cli as cli_mod
from ajeg.build import parse_review_verdict, run_build
from ajeg.git_ops import head_sha, snapshot_tree
from ajeg.runner import ModelResult


def _init_repo(repo: Path) -> None:
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="t@e.st", GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="t@e.st")
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, env=env)
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (repo / "test_calc.py").write_text(
        "import unittest\nfrom calc import add\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_add(self):\n"
        "        self.assertEqual(add(2, 3), 5)\n\n"
        "if __name__ == '__main__':\n"
        "    unittest.main()\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True, env=env)


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name).resolve()
        self.repo = self.dir / "repo"
        self.repo.mkdir()
        _init_repo(self.repo)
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

    def test_verdict_parser(self):
        v, blk, ntd = parse_review_verdict("VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- minor style\n")
        self.assertEqual(v, "APPROVE")
        self.assertEqual(blk, [])
        self.assertEqual(ntd, ["minor style"])

        # APPROVE with non-empty blocking degrades to FIX
        v2, blk2, _ = parse_review_verdict("VERDICT: APPROVE\n## Blocking\n- real bug\n")
        self.assertEqual(v2, "FIX")
        self.assertEqual(blk2, ["real bug"])

        # Missing VERDICT line -> None (did not run)
        self.assertIsNone(parse_review_verdict("Looks pretty good overall")[0])
        # Conflicting VERDICT lines -> None
        self.assertIsNone(parse_review_verdict("VERDICT: APPROVE\nVERDICT: FIX\n## Blocking\n- none\n")[0])
        # Missing ## Blocking heading -> None (fail closed)
        self.assertIsNone(parse_review_verdict("VERDICT: APPROVE\nAll good!\n")[0])
        # Conditional approval -> None (fail closed)
        self.assertIsNone(parse_review_verdict("VERDICT: APPROVE ONLY AFTER FIXES\n## Blocking\n- none\n")[0])
        # Duplicate ## Blocking headings -> None (fail closed)
        self.assertIsNone(parse_review_verdict("VERDICT: APPROVE\n## Blocking\n- none\n## Blocking\n- real defect\n")[0])

    def test_build_fix_round_quick_then_full_green_with_verbatim_transcript(self):
        calls = []

        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            calls.append((label, provider))
            if label == "code:c1":
                (cwd / "calc.py").write_text("def add(a, b):\n    return a + b  # TODO\n")
                return ModelResult("ok", "fixed add", "", 0, 0.1, tokens=500)
            if label.startswith("review:c1:"):
                return ModelResult("ok", "VERDICT: FIX\n## Blocking\n- remove stray TODO comment\n## Noted\n- could add docstring\n", "", 0, 0.1)
            if label == "code:c2":
                (cwd / "calc.py").write_text("def add(a, b):\n    return a + b\n")
                return ModelResult("ok", "removed TODO", "", 0, 0.1, tokens=300)
            if label.startswith("review:c2:"):
                self.assertIn("THE FIXES SINCE LAST REVIEW", prompt)
                return ModelResult("ok", "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- clean\n", "", 0, 0.1)
            return ModelResult("error", "", "unexpected", 1, 0.1)

        res = run_build(
            repo=str(self.repo),
            task="Fix add() to add instead of subtract",
            pinned_plan='{"approach":"fix operator","files":["calc.py"],"steps":["change - to +"],"testPlan":"unittest"}',
            test_cmd=f"{sys.executable} -m unittest test_calc.py -v",
            quick_test_cmd=f"{sys.executable} -m unittest test_calc.py",
            invoker=fake_invoker,
        )
        self.assertEqual(res["status"], "GREEN")
        self.assertEqual(res["cycle"], 2)
        self.assertEqual(res["reviewer"], "codex:default")
        self.assertIn("could add docstring", res["notes"])
        self.assertEqual(res["totals"]["claude_tokens"], 800)

        # Full verbatim artifacts saved
        rd = Path(res["run_dir"])
        self.assertTrue((rd / "review-c1.diff").exists())
        self.assertTrue((rd / "fixes-c2.diff").exists())
        self.assertTrue((rd / "REPORT.md").exists())
        self.assertTrue((rd / "events.jsonl").exists())

    def test_halt_test_edit_when_disallowed(self):
        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            (cwd / "test_calc.py").write_text("# weakened\n")
            return ModelResult("ok", "edited test", "", 0, 0.05)

        res = run_build(
            repo=str(self.repo),
            task="Fix add()",
            pinned_plan="fix calc.py",
            test_cmd=f"{sys.executable} -m unittest test_calc.py",
            allow_test_edits=False,
            invoker=fake_invoker,
        )
        self.assertEqual(res["status"], "HALT_TEST_EDIT")
        self.assertEqual(res["test_edited_files"], ["test_calc.py"])

    def test_unavailable_reviewer_never_returns_green(self):
        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            if label.startswith("code:"):
                (cwd / "calc.py").write_text("def add(a, b):\n    return a + b\n")
                return ModelResult("ok", "done", "", 0, 0.05)
            return ModelResult("ok", "I forgot to include a verdict line", "", 0, 0.05)

        res = run_build(
            repo=str(self.repo),
            task="Fix add()",
            pinned_plan="fix calc.py",
            test_cmd=f"{sys.executable} -m unittest test_calc.py",
            invoker=fake_invoker,
        )
        self.assertEqual(res["status"], "UNAVAILABLE_REVIEWER")

    def test_refuses_same_company_only_reviewer(self):
        res = run_build(
            repo=str(self.repo),
            task="Fix add()",
            pinned_plan="fix calc.py",
            test_cmd="true",
            coder="claude:sonnet",
            checker=["claude:opus"],
        )
        self.assertEqual(res["status"], "NO_DIFFERENT_COMPANY_REVIEWER")

    def test_agy_coder_requires_coder_complete_sentinel(self):
        def incomplete_agy(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            self.assertIn("CODER_COMPLETE", prompt)
            (cwd / "calc.py").write_text("def add(a, b):\n    return a + b\n")
            return ModelResult("ok", "Started background task...", "", 0, 0.05)

        res = run_build(
            repo=str(self.repo),
            task="Fix add()",
            pinned_plan="fix calc.py",
            test_cmd=f"{sys.executable} -m unittest test_calc.py",
            coder="agy:default",
            checker=["codex:default"],
            invoker=incomplete_agy,
        )
        self.assertEqual(res["status"], "CODER_INCOMPLETE")
        (self.repo / "calc.py").write_text("def add(a, b):\n    return a - b\n")

        def complete_agy(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            if label.startswith("code:"):
                (cwd / "calc.py").write_text("def add(a, b):\n    return a + b\n")
                return ModelResult("ok", "Done.\nCODER_COMPLETE\n", "", 0, 0.05)
            return ModelResult("ok", "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none\n", "", 0, 0.05)

        ok = run_build(
            repo=str(self.repo),
            task="Fix add()",
            pinned_plan="fix calc.py",
            test_cmd=f"{sys.executable} -m unittest test_calc.py",
            coder="agy:default",
            checker=["codex:default"],
            invoker=complete_agy,
        )
        self.assertEqual(ok["status"], "GREEN")

    def test_cli_build_reads_task_at_file(self):
        task_file = self.dir / "build-task.md"
        task_file.write_text("Build the real feature from file.\n", encoding="utf-8")
        captured = {}

        def fake_run_build(**kwargs):
            captured.update(kwargs)
            return {"status": "GREEN"}

        with mock.patch.object(cli_mod, "run_build", side_effect=fake_run_build):
            rc = cli_mod.main([
                "build",
                "--repo", str(self.repo),
                "--task", f"@{task_file}",
                "--test-cmd", "true",
                "--max-step-turns", "20",
                "--max-step-seconds", "420",
            ])
        self.assertEqual(rc, 0)
        self.assertEqual(captured["task"], "Build the real feature from file.\n")
        self.assertEqual(captured["max_step_turns"], 20)
        self.assertEqual(captured["max_step_seconds"], 420.0)

    def test_large_diff_splits_into_chunks_and_never_drops_fix(self):
        review_labels = []

        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            if label == "code:c1":
                (cwd / "calc.py").write_text("def add(a, b):\n    # " + ("x" * 350) + "\n    return a + b\n")
                (cwd / "extra.py").write_text("def helper():\n    # BUG_HERE " + ("y" * 350) + "\n    return 1\n")
                return ModelResult("ok", "wrote files", "", 0, 0.1, tokens=200)
            if label.startswith("review:c1:"):
                review_labels.append(label)
                if "BUG_HERE" in prompt:
                    return ModelResult("ok", "VERDICT: FIX\n## Blocking\n- fix BUG_HERE in extra.py\n## Noted\n- none\n", "", 0, 0.1)
                return ModelResult("ok", "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- calc looks good\n", "", 0, 0.1)
            if label == "code:c2":
                self.assertIn("fix BUG_HERE in extra.py", prompt)
                (cwd / "extra.py").write_text("def helper():\n    # fixed " + ("y" * 350) + "\n    return 1\n")
                return ModelResult("ok", "fixed extra.py", "", 0, 0.1, tokens=150)
            if label.startswith("review:c2:"):
                review_labels.append(label)
                # L10: round 2+ reviews ONLY fixes_diff (extra.py), not untouched calc.py from round 1
                self.assertIn("THE FIXES SINCE LAST REVIEW", prompt)
                self.assertIn("extra.py", prompt)
                self.assertNotIn("diff --git a/calc.py", prompt)
                return ModelResult("ok", "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none\n", "", 0, 0.1)
            return ModelResult("error", "", f"unexpected {label}", 1, 0.1)

        with mock.patch.object(build_mod, "DIFF_CAP", 600):
            res = run_build(
                repo=str(self.repo),
                task="Add helper and fix add",
                pinned_plan="fix calc.py and add extra.py",
                test_cmd=f"{sys.executable} -m unittest test_calc.py",
                invoker=fake_invoker,
            )
        self.assertEqual(res["status"], "GREEN")
        self.assertEqual(res["cycle"], 2)
        self.assertTrue(any(":p1of2:" in lb for lb in review_labels), review_labels)
        self.assertTrue(any(":p2of2:" in lb for lb in review_labels), review_labels)

    def test_build_resume_recovers_base_tree_plan_and_review_findings(self):
        orig_tree = snapshot_tree(self.repo)
        orig_head = head_sha(self.repo)
        # Simulate prior build edits left in working tree + stopped run folder like ABORT_DIFF_TRUNCATED
        (self.repo / "calc.py").write_text("def add(a, b):\n    return a + b  # leftover\n")
        prev_dir = self.dir / "prev-run"
        prev_dir.mkdir()
        (prev_dir / "pinned-plan.md").write_text("Pinned plan from prior run\n", encoding="utf-8")
        (prev_dir / "06-review-c2-codex-default-reply.md").write_text(
            "VERDICT: FIX\n## Blocking\n- remove leftover comment in calc.py\n## Noted\n- none\n",
            encoding="utf-8",
        )
        (prev_dir / "run.json").write_text(
            json.dumps({
                "workflow": "build",
                "status": "ABORT_DIFF_TRUNCATED",
                "meta": {"base_tree": orig_tree, "base_head": orig_head},
                "summary": {"cycle": 2},
            }),
            encoding="utf-8",
        )

        seen_prompts = {}

        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            seen_prompts[label] = (provider, prompt)
            if label == "code:c1":
                (cwd / "calc.py").write_text("def add(a, b):\n    return a + b\n")
                return ModelResult("ok", "cleaned up", "", 0, 0.1)
            if label.startswith("review:c1:"):
                return ModelResult("ok", "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none\n", "", 0, 0.1)
            return ModelResult("error", "", f"unexpected {label}", 1, 0.1)

        res = run_build(
            repo=str(self.repo),
            task="Resume fixing calc.py",
            test_cmd=f"{sys.executable} -m unittest test_calc.py",
            coder="codex:default",
            checker=["agy:default"],
            resume_from=str(prev_dir),
            invoker=fake_invoker,
        )
        self.assertEqual(res["status"], "GREEN")
        self.assertEqual(res["reviewer"], "agy:default")
        self.assertEqual(res["changed_files"], ["calc.py"])
        self.assertEqual(seen_prompts["code:c1"][0], "codex")
        self.assertIn("remove leftover comment in calc.py", seen_prompts["code:c1"][1])
        self.assertIn("Pinned plan from prior run", seen_prompts["code:c1"][1])
        self.assertIn("Build task (scope for this run):\nResume fixing calc.py", seen_prompts["review:c1:agy:default"][1])
        self.assertIn("CURRENT Build Task and Approved Plan", seen_prompts["review:c1:agy:default"][1])

    def test_step_cap_hit_returns_plain_status_with_resume_hint(self):
        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            return ModelResult("cap_hit", "", "turn cap hit (26 > 25 turns, 900,000 tokens)", 128, 12.0, tokens=900_000)

        res = run_build(
            repo=str(self.repo),
            task="Big task",
            pinned_plan="do big task",
            test_cmd="true",
            invoker=fake_invoker,
        )
        self.assertEqual(res["status"], "STEP_CAP_HIT")
        self.assertEqual(res["step"], "code:c1")
        self.assertIn("--resume", res["note"])
        self.assertIn("STEP_CAP_HIT", Path(res["report"]).read_text(encoding="utf-8"))

    def test_reviewer_timeout_fails_over_and_plan_check_excludes_sandbox_nitpicks(self):
        seen_plan_check = []

        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            if label == "plan:draft-r1":
                return ModelResult("ok", '{"approach":"fix add","files":["calc.py"],"steps":["change - to +"],"testPlan":"unittest"}', "", 0, 0.05)
            if label.startswith("plan:check-r1:"):
                seen_plan_check.append(prompt)
                return ModelResult("ok", "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none\n", "", 0, 0.05)
            if label == "code:c1":
                (cwd / "calc.py").write_text("def add(a, b):\n    return a + b\n")
                return ModelResult("ok", "done", "", 0, 0.05)
            if label == "review:c1:codex:default":
                return ModelResult("cap_hit", "", "time cap hit after 480s", 124, 480.0)
            if label == "review:c1:agy:default":
                return ModelResult("ok", "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none\n", "", 0, 0.05)
            return ModelResult("error", "", f"unexpected {label}", 1, 0.05)

        res = run_build(
            repo=str(self.repo),
            task="Fix add()",
            test_cmd=f"{sys.executable} -m unittest test_calc.py",
            invoker=fake_invoker,
        )
        self.assertEqual(res["status"], "GREEN")
        self.assertEqual(res["reviewer"], "agy:default")
        self.assertTrue(seen_plan_check)
        self.assertIn("plan-level flaws", seen_plan_check[0])
        self.assertIn("sandbox limits", seen_plan_check[0])


if __name__ == "__main__":
    unittest.main()
