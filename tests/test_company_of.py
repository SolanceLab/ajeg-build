# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "plugin"
sys.path.insert(0, str(ROOT))

from ajeg.build import run_build
from ajeg.config import company_of
from ajeg.debug import run_debug
from ajeg.prep import run_prep
from ajeg.review import normalize_company, run_review
from ajeg.runner import ModelResult
from ajeg.transcript import reset_receipt_failures


def _init_git_repo(repo: Path) -> None:
    env = dict(
        os.environ,
        GIT_CONFIG_GLOBAL="/dev/null",
        GIT_AUTHOR_NAME="Test",
        GIT_AUTHOR_EMAIL="t@e.st",
        GIT_COMMITTER_NAME="Test",
        GIT_COMMITTER_EMAIL="t@e.st",
    )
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


class _IsolatedEnvTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name).resolve()
        self.repo = self.dir / "repo"
        self.repo.mkdir()
        self.cfg_dir = self.dir / "cfg"
        self.cfg_dir.mkdir(mode=0o700)
        self.state_dir = self.dir / "state"
        self._old_env = {k: os.environ.get(k) for k in ("BUILD_KIT_CONFIG_DIR", "BUILD_KIT_SETTINGS", "AJEG_STATE_DIR")}
        os.environ["BUILD_KIT_CONFIG_DIR"] = str(self.cfg_dir)
        os.environ["BUILD_KIT_SETTINGS"] = str(self.cfg_dir / "settings.json")
        os.environ["AJEG_STATE_DIR"] = str(self.state_dir)
        reset_receipt_failures()
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class CompanyOfUnitTests(unittest.TestCase):
    def test_company_of_providers_and_agy_models(self):
        self.assertEqual(company_of("claude:sonnet"), "anthropic")
        self.assertEqual(company_of("codex:default"), "openai")
        self.assertEqual(company_of("grok:default"), "xai")
        self.assertEqual(company_of("agy:default"), "google")
        self.assertEqual(company_of("agy:"), "google")
        self.assertEqual(company_of("agy"), "google")
        self.assertEqual(company_of("agy:gemini-4-neon-high"), "google")
        self.assertEqual(company_of("agy:other-model"), "google")
        self.assertEqual(company_of("agy:claude-sonnet-5-5-high"), "anthropic")
        self.assertEqual(company_of("agy:claude-opus-5-5-high"), "anthropic")
        self.assertEqual(company_of("agy:gpt-5"), "openai")
        self.assertEqual(company_of("agy:gpt-4o"), "openai")
        self.assertEqual(company_of("agy:o3"), "openai")
        self.assertEqual(company_of("agy:o4-mini"), "openai")
        self.assertEqual(company_of("agy:grok-3"), "xai")

    def test_company_of_unknown_provider_raises_key_error(self):
        with self.assertRaises(KeyError):
            company_of("unknown:model")
        with self.assertRaises(KeyError):
            company_of("nobody")

    def test_normalize_company_accepts_model_entries(self):
        self.assertEqual(normalize_company("anthropic"), "anthropic")
        self.assertEqual(normalize_company("claude"), "anthropic")
        self.assertEqual(normalize_company("agy:claude-sonnet-5-5-high"), "anthropic")
        self.assertEqual(normalize_company("agy:gemini-4-neon-high"), "google")
        self.assertEqual(normalize_company("agy:gpt-5"), "openai")
        self.assertEqual(normalize_company("agy:o3-mini"), "openai")
        self.assertEqual(normalize_company("agy:grok-3"), "xai")
        self.assertIsNone(normalize_company("unknown:model"))


class BuildCompanyTests(_IsolatedEnvTestCase):
    def setUp(self):
        super().setUp()
        _init_git_repo(self.repo)

    def test_agy_claude_coder_keeps_agy_gemini_checker(self):
        calls = []

        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            calls.append((label, f"{provider}:{model}"))
            if label.startswith("code:"):
                (cwd / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
                return ModelResult("ok", "Done.\nCODER_COMPLETE\n", "", 0, 0.05)
            if label.startswith("review:"):
                return ModelResult("ok", "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none\n", "", 0, 0.05)
            return ModelResult("error", "", f"unexpected {label}", 1, 0.05)

        res = run_build(
            repo=str(self.repo),
            task="Fix add()",
            pinned_plan="fix calc.py",
            test_cmd=f"{sys.executable} -m unittest test_calc.py",
            coder="agy:claude-sonnet-5-5-high",
            checker=["agy:gemini-4-neon-high"],
            invoker=fake_invoker,
        )
        self.assertEqual(res["status"], "GREEN")
        self.assertEqual(res["reviewer"], "agy:gemini-4-neon-high")
        self.assertIn(("review:c1:agy:gemini-4-neon-high", "agy:gemini-4-neon-high"), calls)

    def test_claude_coder_drops_agy_claude_checker_and_keeps_codex(self):
        calls = []

        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            calls.append((label, f"{provider}:{model}"))
            if label.startswith("code:"):
                (cwd / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
                return ModelResult("ok", "fixed", "", 0, 0.05)
            if label.startswith("review:"):
                return ModelResult("ok", "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none\n", "", 0, 0.05)
            return ModelResult("error", "", f"unexpected {label}", 1, 0.05)

        res = run_build(
            repo=str(self.repo),
            task="Fix add()",
            pinned_plan="fix calc.py",
            test_cmd=f"{sys.executable} -m unittest test_calc.py",
            coder="claude:sonnet",
            checker=["agy:claude-opus-5-5-high", "codex:default"],
            invoker=fake_invoker,
        )
        self.assertEqual(res["status"], "GREEN")
        self.assertEqual(res["reviewer"], "codex:default")
        self.assertNotIn("agy:claude-opus-5-5-high", [entry for _, entry in calls])

    def test_claude_coder_with_only_agy_claude_checker_refuses(self):
        calls = []

        def fake_invoker(**kw):
            calls.append(kw)
            return ModelResult("ok", "", "", 0, 0.05)

        res = run_build(
            repo=str(self.repo),
            task="Fix add()",
            pinned_plan="fix calc.py",
            test_cmd="true",
            coder="claude:sonnet",
            checker=["agy:claude-opus-5-5-high"],
            invoker=fake_invoker,
        )
        self.assertEqual(res["status"], "NO_DIFFERENT_COMPANY_REVIEWER")
        self.assertEqual(calls, [])

    def test_build_plan_phase_rejects_same_company_agy_claude_checker(self):
        calls = []

        def fake_invoker(**kw):
            calls.append(kw)
            return ModelResult("ok", "", "", 0, 0.05)

        res = run_build(
            repo=str(self.repo),
            task="Fix add()",
            test_cmd="true",
            coder="codex:default",
            checker=["agy:claude-opus-5-5-high"],
            model_overrides={"planner": ["agy:claude-sonnet-5-5-high"]},
            invoker=fake_invoker,
        )
        self.assertEqual(res["status"], "NO_DIFFERENT_COMPANY_REVIEWER")
        self.assertEqual(res.get("phase"), "plan")
        self.assertEqual(calls, [])


class ReviewCompanyTests(_IsolatedEnvTestCase):
    def setUp(self):
        super().setUp()
        self.doc = self.dir / "essay.md"
        self.doc.write_text("# Essay\nA claim.\n", encoding="utf-8")

    def test_anthropic_author_skips_agy_claude_and_reviews_with_gemini_only(self):
        calls = []

        def fake_invoker(*, label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            calls.append(f"{provider}:{model}")
            return ModelResult("ok", "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none\n", "", 0, 0.05)

        res = run_review(
            file=str(self.doc),
            brief="Check claims",
            repo=str(self.repo),
            author_company="anthropic",
            reviewer=["agy:claude-opus-5-5-high", "agy:gemini-4-neon-high"],
            run_dir=self.dir / "run-1",
            invoker=fake_invoker,
        )
        self.assertEqual(res["status"], "OK")
        self.assertEqual(calls, ["agy:gemini-4-neon-high"])
        self.assertEqual(res["reviewer"], "agy:gemini-4-neon-high")
        self.assertEqual(res["reviewer_company"], "google")

    def test_author_company_entry_and_checked_by_use_company_of(self):
        calls = []

        def fake_invoker(*, label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            calls.append(f"{provider}:{model}")
            return ModelResult("ok", "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none\n", "", 0, 0.05)

        res_anth = run_review(
            file=str(self.doc),
            brief="Check claims",
            repo=str(self.repo),
            author_company="agy:claude-sonnet-5-5-high",
            reviewer=["agy:claude-opus-5-5-high", "agy:gemini-4-neon-high"],
            run_dir=self.dir / "run-2",
            invoker=fake_invoker,
        )
        self.assertEqual(res_anth["status"], "OK")
        self.assertEqual(res_anth["author_company"], "anthropic")
        self.assertEqual(res_anth["reviewer"], "agy:gemini-4-neon-high")
        self.assertEqual(res_anth["reviewer_company"], "google")
        self.assertEqual(calls, ["agy:gemini-4-neon-high"])

        calls.clear()
        res_google = run_review(
            file=str(self.doc),
            brief="Check claims",
            repo=str(self.repo),
            author_company="agy:gemini-4-neon-high",
            reviewer=["agy:claude-opus-5-5-high"],
            run_dir=self.dir / "run-3",
            invoker=fake_invoker,
        )
        self.assertEqual(res_google["status"], "OK")
        self.assertEqual(res_google["author_company"], "google")
        self.assertEqual(res_google["reviewer"], "agy:claude-opus-5-5-high")
        self.assertEqual(res_google["reviewer_company"], "anthropic")
        self.assertEqual(calls, ["agy:claude-opus-5-5-high"])


class PrepCompanyTests(_IsolatedEnvTestCase):
    def _prep_invoker(self, seen):
        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            seen.append((label, f"{provider}:{model}"))
            if label.startswith("frame:"):
                return ModelResult("ok", "=== FRAME ===\n# Frame\n=== FRAME-PUBLIC ===\n# Frame pub", "", 0, 0.05)
            if label.startswith("review:"):
                return ModelResult("ok", "# Review\n## Verdict\nPASS\n## Blocking\n- none", "", 0, 0.05)
            if label.startswith("judge:"):
                return ModelResult("ok", "# Judge\n\n## Verdict\nNO GAPS\n\n## Gaps\nnone", "", 0, 0.05)
            return ModelResult("ok", f"# {label}\nok", "", 0, 0.05)

        return fake_invoker

    def test_plan_by_agy_claude_is_not_reviewed_by_claude_or_agy_claude(self):
        seen = []
        res = run_prep(
            repo=str(self.repo),
            ask="Build feature",
            goal="Ship feature",
            date_str="2026-12-09",
            slug="agy-claude-plan-ok",
            model_overrides={
                "plan": ["agy:claude-sonnet-5-5-high"],
                "review": ["claude:sonnet", "agy:claude-opus-5-5-high", "agy:gemini-4-neon-high"],
            },
            invoker=self._prep_invoker(seen),
        )
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["review"], "agy:gemini-4-neon-high")
        review_entries = [entry for label, entry in seen if label.startswith("review:")]
        self.assertEqual(review_entries, ["agy:gemini-4-neon-high"])

    def test_plan_by_agy_claude_with_only_anthropic_reviewers_is_unreviewed(self):
        seen = []
        res = run_prep(
            repo=str(self.repo),
            ask="Build feature",
            goal="Ship feature",
            date_str="2026-12-09",
            slug="agy-claude-plan-unreviewed",
            model_overrides={
                "plan": ["agy:claude-sonnet-5-5-high"],
                "review": ["claude:sonnet", "agy:claude-opus-5-5-high"],
            },
            invoker=self._prep_invoker(seen),
        )
        self.assertEqual(res["status"], "UNREVIEWED")
        self.assertEqual(res["review"], "UNREVIEWED")
        review_entries = [entry for label, entry in seen if label.startswith("review:")]
        self.assertEqual(review_entries, [])

    def test_plan_by_codex_allows_agy_claude_sole_reviewer(self):
        seen = []
        res = run_prep(
            repo=str(self.repo),
            ask="Build feature",
            goal="Ship feature",
            date_str="2026-12-09",
            slug="codex-plan-agy-claude-review",
            model_overrides={
                "plan": ["codex:default"],
                "review": ["agy:claude-opus-5-5-high"],
            },
            invoker=self._prep_invoker(seen),
        )
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["review"], "agy:claude-opus-5-5-high")
        review_entries = [entry for label, entry in seen if label.startswith("review:")]
        self.assertEqual(review_entries, ["agy:claude-opus-5-5-high"])


class DebugCompanyTests(_IsolatedEnvTestCase):
    def setUp(self):
        super().setUp()
        _init_git_repo(self.repo)

    def _debug_invoker(self, calls):
        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            calls.append((label, f"{provider}:{model}"))
            if label == "debug:understand":
                return ModelResult(
                    "ok",
                    json.dumps({
                        "reproduced": True,
                        "caused_by_our_change": True,
                        "root_cause": "uses minus instead of plus",
                        "evidence": "test_calc.py",
                        "product_purpose": "demo",
                        "part_job": "add",
                        "fixed_looks_like": "returns sum",
                    }),
                    "",
                    0,
                    0.05,
                )
            if label == "debug:plan":
                return ModelResult(
                    "ok",
                    json.dumps({
                        "needs_new_machinery": False,
                        "reopen_plan": False,
                        "size": "small",
                        "approach": "change - to +",
                        "files": ["calc.py"],
                        "steps": ["edit calc.py"],
                        "touches": "calc.py",
                        "could_break": "none",
                        "testPlan": "unittest",
                    }),
                    "",
                    0,
                    0.05,
                )
            if label.startswith("debug:check:"):
                return ModelResult("ok", "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none\n", "", 0, 0.05)
            return ModelResult("error", "", f"unexpected {label}", 1, 0.05)

        return fake_invoker

    def test_agy_claude_debugger_keeps_agy_gemini_checker(self):
        calls = []
        res = run_debug(
            repo=str(self.repo),
            symptom="add(2, 3) returns -1",
            project="calc",
            topic="add-bug",
            checker=["agy:gemini-4-neon-high"],
            model_overrides={"debug": ["agy:claude-sonnet-5-5-high"]},
            invoker=self._debug_invoker(calls),
        )
        self.assertEqual(res["status"], "READY_TO_BUILD")
        self.assertEqual(res["reviewer"], "agy:gemini-4-neon-high")
        self.assertIn(("debug:check:agy:gemini-4-neon-high", "agy:gemini-4-neon-high"), calls)

    def test_claude_debugger_drops_agy_claude_checker_and_keeps_codex(self):
        calls = []
        res = run_debug(
            repo=str(self.repo),
            symptom="add(2, 3) returns -1",
            project="calc",
            topic="add-bug",
            checker=["agy:claude-opus-5-5-high", "codex:default"],
            model_overrides={"debug": ["claude:sonnet"]},
            invoker=self._debug_invoker(calls),
        )
        self.assertEqual(res["status"], "READY_TO_BUILD")
        self.assertEqual(res["reviewer"], "codex:default")
        self.assertNotIn("agy:claude-opus-5-5-high", [entry for _, entry in calls])

    def test_claude_debugger_with_only_agy_claude_checker_refuses(self):
        calls = []
        res = run_debug(
            repo=str(self.repo),
            symptom="add(2, 3) returns -1",
            project="calc",
            topic="add-bug",
            checker=["agy:claude-opus-5-5-high"],
            model_overrides={"debug": ["claude:sonnet"]},
            invoker=self._debug_invoker(calls),
        )
        self.assertEqual(res["status"], "NO_DIFFERENT_COMPANY_REVIEWER")
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
