# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "plugin"
sys.path.insert(0, str(ROOT))

from ajeg.prep import count_gaps, has_no_gaps, run_prep
from ajeg.runner import ModelResult


class PrepReviewVerdictTests(unittest.TestCase):
    def test_verdict_may_carry_an_explanation(self):
        from ajeg.prep import _has_valid_prep_review
        ok = "# Review\n\n## Verdict\n\n**FIX**\n\nThe plan names Road 2 first.\n\n## Blocking\n\n1. x\n\n## Suggestions\n"
        self.assertTrue(_has_valid_prep_review(ok))
        self.assertFalse(_has_valid_prep_review(ok.replace("**FIX**", "MAYBE")))
        self.assertFalse(_has_valid_prep_review("# Review\n\n## Verdict\n\n## Blocking\n\n1. x\n"))


class PrepTests(unittest.TestCase):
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
        self.addCleanup(self._restore_env)

    def _restore_env(self):
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_needs_goal_runs_zero_models(self):
        called = []
        res = run_prep(repo=str(self.repo), ask="Build X", goal="", invoker=lambda **kw: called.append(kw))
        self.assertEqual(res["status"], "NEEDS_GOAL")
        self.assertEqual(called, [])

    def test_full_prep_with_gaps_swap_handoff_and_privacy(self):
        tpl = self.dir / "tpl.md"
        tpl.write_text("# Handoff Template\n")
        (self.cfg_dir / "settings.json").write_text(json.dumps({
            "owner": "Riley",
            "handoff": {"shape": "sketch-and-plan", "templatePath": str(tpl), "notes": "keep short"},
        }))
        (self.repo / "LESSONS.md").write_text("- L1 · 2026-11-28 · approved · step: prep · lesson: Check data sources\n")
        seen = []

        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            seen.append((label, provider, prompt))
            if label.startswith("frame:"):
                return ModelResult("ok", "=== FRAME ===\n# Frame\nSecret ask text\n=== FRAME-PUBLIC ===\n# Frame (public)\nGeneric problem", "", 0, 0.1, tokens=100)
            if label.startswith("research:"):
                return ModelResult("ok", "# Research\n- Finding 1 https://example.com\n## Gaps\n- none", "", 0, 0.1)
            if label.startswith("mapping:"):
                return ModelResult("ok", "# Mapping\n## Where we stand\n- clean", "", 0, 0.1)
            if label.startswith("plan:"):
                return ModelResult("ok", "# Plan\n## Recommendation\n- build clean", "", 0, 0.1, tokens=200)
            if label.startswith("review:"):
                return ModelResult("ok", "# Review\n## Verdict\nFIX\n## Blocking\n1. Add default", "", 0, 0.1)
            if label.startswith("judge:apply"):
                return ModelResult("ok", "# Plan\n## Recommendation\n- build clean with default\n\n## Review outcome\n- applied: Add default", "", 0, 0.1, tokens=150)
            if label.startswith("judge:"):
                return ModelResult("ok", "# Judge\n\n## Verdict\nGAPS\n\n## Gaps\n1. Plan: Recommendation: add default.\n\n## Refuted\n- none", "", 0, 0.1, tokens=120)
            if label.startswith("handoff:"):
                return ModelResult("ok", "Wrong first line by model\n\nBody line\n[SKETCH BOX]\n", "", 0, 0.1, tokens=80)
            return ModelResult("error", "", "unexpected", 1, 0.1)

        res = run_prep(
            repo=str(self.repo),
            ask="SECRET_OWNER_ASK",
            goal="Ship clean tool",
            goal_source="Riley",
            sketch="[SKETCH BOX]",
            date_str="2026-11-30",
            share_ask=False,
            invoker=fake_invoker,
        )
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["review"], "codex:default")
        self.assertEqual(res["judge"], "claude:opus")

        # Privacy: frame & handoff stayed on Claude; outside research/mapping/review saw frame-public.md, never SECRET_OWNER_ASK.
        for label, provider, prompt in seen:
            if label.startswith(("frame:", "handoff:")):
                self.assertEqual(provider, "claude", label)
            if provider != "claude":
                self.assertIn("frame-public.md", prompt, label)
                self.assertNotIn("SECRET_OWNER_ASK", prompt, label)

        # Judge gaps were applied and swapped into plan.md
        plan_text = Path(res["plan"]).read_text()
        self.assertIn("## Review outcome", plan_text)
        self.assertIn("build clean with default", plan_text)

        # Handoff line 1 was reset deterministically and sketch verified
        h_lines = Path(res["handoff"]).read_text().splitlines()
        self.assertEqual(h_lines[0], "Goal: Ship clean tool (from: Riley)")
        self.assertIn("[SKETCH BOX]", "\n".join(h_lines))

        # Verbatim transcript folder + REPORT.md exist
        run_dir = Path(res["run_dir"])
        self.assertTrue((run_dir / "events.jsonl").exists())
        self.assertTrue((run_dir / "run.json").exists())
        self.assertTrue((run_dir / "REPORT.md").exists())
        self.assertEqual(res["totals"]["claude_tokens"], 650)

    def test_unreviewed_stamps_plan_and_logged_out_skips_provider(self):
        called_codex = []

        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            if provider == "codex":
                called_codex.append(label)
                return ModelResult("logged_out", "", "auth error: not logged in", 1, 0.05)
            if provider == "agy":
                return ModelResult("error", "", "down", 1, 0.05)
            if label.startswith("frame:"):
                return ModelResult("ok", "=== FRAME ===\n# Frame\n=== FRAME-PUBLIC ===\n# Frame pub", "", 0, 0.05)
            return ModelResult("ok", f"# {label}\ncontent", "", 0, 0.05)

        res = run_prep(repo=str(self.repo), ask="Test", goal="Test goal", date_str="2026-11-30", invoker=fake_invoker)
        self.assertEqual(res["status"], "UNREVIEWED")
        self.assertEqual(res["review"], "UNREVIEWED")
        self.assertEqual(res["logged_out"], ["codex"])
        self.assertEqual(len(called_codex), 1)  # codex skipped after first logged_out
        self.assertTrue(Path(res["plan"]).read_text().startswith("> UNREVIEWED:"))

    def test_judge_helpers(self):
        self.assertTrue(has_no_gaps("# Judge\n\n## Verdict\nNO GAPS\n\n## Gaps\nnone\n"))
        self.assertEqual(count_gaps("# Judge\n\n## Verdict\nGAPS\n\n## Gaps\n1. a\n2. b\n## Refuted\n"), 2)

    def test_missing_frame_public_marker_never_leaks_private_ask(self):
        def bad_frame(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            return ModelResult("ok", "# Frame without public marker\nTOP_SECRET_ASK", "", 0, 0.05)

        res = run_prep(repo=str(self.repo), ask="TOP_SECRET_ASK", goal="Goal", date_str="2026-11-30", share_ask=False, invoker=bad_frame)
        self.assertEqual(res["status"], "ABORT_FRAME_FAILED")
        # Neither ASK.txt nor frame-public.md should contain TOP_SECRET_ASK in the workspace dir
        prep_dir = Path(res["dir"])
        self.assertFalse((prep_dir / "ASK.txt").exists())
        self.assertFalse((prep_dir / "frame-public.md").exists())

    def test_failed_rerun_preserves_existing_completed_plan(self):
        def ok_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            if label.startswith("frame:"):
                return ModelResult("ok", "=== FRAME ===\n# Frame\n=== FRAME-PUBLIC ===\n# Frame pub", "", 0, 0.05)
            if label.startswith("review:"):
                return ModelResult("ok", "# Review\n## Verdict\nPASS\n## Blocking\n- none", "", 0, 0.05)
            if label.startswith("judge:"):
                return ModelResult("ok", "# Judge\n\n## Verdict\nNO GAPS\n\n## Gaps\nnone", "", 0, 0.05)
            return ModelResult("ok", f"# {label}\nORIGINAL_PLAN", "", 0, 0.05)

        first = run_prep(repo=str(self.repo), ask="Same ask", goal="Goal", date_str="2026-11-30", invoker=ok_invoker)
        self.assertEqual(first["status"], "OK")
        plan_path = Path(first["plan"])
        self.assertIn("ORIGINAL_PLAN", plan_path.read_text())

        # Now rerun same ask, but all models fail at frame: original plan.md must remain intact!
        second = run_prep(
            repo=str(self.repo),
            ask="Same ask",
            goal="Goal",
            date_str="2026-11-30",
            invoker=lambda **kw: ModelResult("error", "", "outage", 1, 0.05),
        )
        self.assertEqual(second["status"], "ABORT_FRAME_FAILED")
        self.assertTrue(plan_path.exists())
        self.assertIn("ORIGINAL_PLAN", plan_path.read_text())

    def test_prep_review_without_valid_verdict_is_rejected(self):
        from ajeg.prep import _has_valid_prep_review
        self.assertTrue(_has_valid_prep_review("# Review\n\n## Verdict\n\n**FIX**\n\nSummary paragraph here.\n\n## Blocking\n1. Real issue\n"))
        self.assertFalse(_has_valid_prep_review("# Review\n\n## Verdict\n\nPASS only after edits\n\n## Blocking\n- none\n"))

        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            if label.startswith("frame:"):
                return ModelResult("ok", "=== FRAME ===\n# Frame\n=== FRAME-PUBLIC ===\n# Frame pub", "", 0, 0.05)
            if label.startswith("review:"):
                return ModelResult("ok", "I could not complete this review.", "", 0, 0.05)
            return ModelResult("ok", f"# {label}\nok", "", 0, 0.05)

        res = run_prep(repo=str(self.repo), ask="Test", goal="Goal", date_str="2026-11-30", invoker=fake_invoker)
        self.assertEqual(res["review"], "UNREVIEWED")
        self.assertTrue(Path(res["plan"]).read_text().startswith("> UNREVIEWED:"))

    def test_resume_skips_completed_steps_and_continues_from_unreviewed(self):
        # First run: frame, research, mapping, plan succeed; review fails -> UNREVIEWED
        def first_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            if label.startswith("frame:"):
                return ModelResult("ok", "=== FRAME ===\n# Frame\n=== FRAME-PUBLIC ===\n# Frame pub", "", 0, 0.05)
            if label.startswith("review:"):
                return ModelResult("error", "", "down", 1, 0.05)
            return ModelResult("ok", f"# {label}\nSAVED_BODY", "", 0, 0.05)

        r1 = run_prep(repo=str(self.repo), ask="Resume me", goal="Goal", date_str="2026-11-30", invoker=first_invoker)
        self.assertEqual(r1["review"], "UNREVIEWED")

        # Second run with resume=True: must NOT call frame/research/mapping/plan again!
        called = []

        def resume_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            called.append(label)
            if label.startswith("review:"):
                return ModelResult("ok", "# Review\n## Verdict\nPASS\n## Blocking\n- none", "", 0, 0.05)
            if label.startswith("judge:"):
                return ModelResult("ok", "# Judge\n\n## Verdict\nNO GAPS\n\n## Gaps\nnone", "", 0, 0.05)
            return ModelResult("ok", "unexpected", "", 0, 0.05)

        r2 = run_prep(repo=str(self.repo), ask="Resume me", goal="Goal", date_str="2026-11-30", resume=True, invoker=resume_invoker)
        self.assertEqual(r2["status"], "OK")
        self.assertEqual(r2["review"], "codex:default")
        self.assertEqual(r2["judge"], "claude:opus")
        for lbl in called:
            self.assertFalse(lbl.startswith(("frame:", "research:", "mapping:", "plan:")), f"should have reused earlier step, but called {lbl}")
        self.assertFalse(Path(r2["plan"]).read_text().startswith("> UNREVIEWED:"))

    def test_referenced_dirs_blocks_ancestors_of_runs_and_config_for_outside_models(self):
        from ajeg.prep import _referenced_dirs

        # Create realistic ~/.local/state/ajeg/runs/r1 and ~/.config/build-kit under self.dir
        local_dir = self.state_dir.parent.parent if self.state_dir.parent != self.dir else self.state_dir.parent
        runs_sub = self.state_dir / "runs" / "r1"
        runs_sub.mkdir(parents=True, exist_ok=True)
        cfg_parent = self.cfg_dir.parent
        safe_dir = self.dir / "docs-ref"
        safe_dir.mkdir(exist_ok=True)

        ctx = f"See {local_dir} and {self.state_dir.parent} and {runs_sub} and {cfg_parent} and {safe_dir}."
        outside_dirs = _referenced_dirs(
            ask="",
            context=ctx,
            ws=self.repo,
            outside=True,
            share_ask=False,
        )
        self.assertEqual(outside_dirs, [safe_dir.resolve()])

    def test_goal_and_sketch_reach_frame_plan_and_judge_with_privacy_gate(self):
        seen_private = {}
        seen_shared = {}

        def make_invoker(bucket):
            def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
                step = label.split(":", 1)[0]
                bucket[step] = (provider, prompt)
                if step == "frame":
                    return ModelResult("ok", "=== FRAME ===\n# Frame\n=== FRAME-PUBLIC ===\n# Frame pub", "", 0, 0.05)
                if step == "review":
                    return ModelResult("ok", "# Review\n## Verdict\nPASS\n## Blocking\n- none", "", 0, 0.05)
                if step == "judge":
                    return ModelResult("ok", "# Judge\n\n## Verdict\nNO GAPS\n\n## Gaps\nnone", "", 0, 0.05)
                return ModelResult("ok", f"# {label}\nok", "", 0, 0.05)
            return fake_invoker

        goal_text = "One unified skill for both writers"
        sketch_text = "ONE SKILL -> ENGINE -> writer=a, writer=b\nLOCK: refuse old write tool"

        r_priv = run_prep(
            repo=str(self.repo),
            ask="short opening ask",
            goal=goal_text,
            goal_source="Riley",
            sketch=sketch_text,
            date_str="2026-12-04",
            slug="priv-sketch",
            share_ask=False,
            invoker=make_invoker(seen_private),
        )
        self.assertEqual(r_priv["status"], "OK")
        for step in ("frame", "plan", "judge"):
            _, prompt = seen_private[step]
            self.assertIn(goal_text, prompt, f"{step} must receive approved goal")
            self.assertIn(sketch_text, prompt, f"{step} must receive approved sketch")
        # Privacy gate: outside reviewer with share_ask=False must NOT get raw private goal/sketch in prompt.
        rev_provider, rev_prompt = seen_private["review"]
        self.assertNotEqual(rev_provider, "claude")
        self.assertNotIn(goal_text, rev_prompt)
        self.assertNotIn(sketch_text, rev_prompt)

        r_shared = run_prep(
            repo=str(self.repo),
            ask="short opening ask",
            goal=goal_text,
            goal_source="Riley",
            sketch=sketch_text,
            date_str="2026-12-04",
            slug="shared-sketch",
            share_ask=True,
            invoker=make_invoker(seen_shared),
        )
        self.assertEqual(r_shared["status"], "OK")
        for step in ("frame", "plan", "review", "judge"):
            _, prompt = seen_shared[step]
            self.assertIn(goal_text, prompt, f"{step} with share_ask=True must receive approved goal")
            self.assertIn(sketch_text, prompt, f"{step} with share_ask=True must receive approved sketch")

    def test_judge_apply_receives_goal_and_sketch_and_may_not_contradict_them(self):
        seen = {}

        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            seen[label] = (provider, prompt)
            step = label.split(":", 1)[0]
            if step == "frame" and label.startswith("frame"):
                return ModelResult("ok", "=== FRAME ===\n# Frame\n=== FRAME-PUBLIC ===\n# Frame pub", "", 0, 0.05)
            if label == "judge:apply":
                return ModelResult("ok", "# Plan\nrevised\n\n## Review outcome\n- gap 1: not applied: contradicts the approved goal or sketch", "", 0, 0.05)
            if step == "review":
                return ModelResult("ok", "# Review\n## Verdict\nPASS\n## Blocking\n- none", "", 0, 0.05)
            if step == "judge":
                return ModelResult("ok", "# Judge\n\n## Verdict\nGAPS\n\n## Gaps\n1. **Split the one room into four.**", "", 0, 0.05)
            return ModelResult("ok", f"# {label}\nok", "", 0, 0.05)

        goal_text = "One room switches first"
        sketch_text = "ROOM A (one room) -> then ROOM B\nLOCK: refuse old write tool"
        r = run_prep(
            repo=str(self.repo),
            ask="short opening ask",
            goal=goal_text,
            goal_source="Riley",
            sketch=sketch_text,
            date_str="2026-12-04",
            slug="judge-apply-sketch",
            share_ask=False,
            invoker=fake_invoker,
        )
        self.assertIn("judge:apply", seen, "judge gaps must trigger the apply step")
        provider, prompt = seen["judge:apply"]
        self.assertEqual(provider, "claude")
        self.assertIn(goal_text, prompt)
        self.assertIn(sketch_text, prompt)
        self.assertIn("Never apply a gap that contradicts the approved goal or sketch", prompt)
        self.assertIn("Apply EVERY gap listed under '## Gaps'", prompt)
        self.assertRegex(
            prompt,
            r"Apply EVERY gap listed under '## Gaps' in \S+ to the plan, except a gap that contradicts the approved goal or sketch below, changing nothing else\.",
        )
        self.assertIn(r["status"], ("OK", "UNREVIEWED"))
        final_plan = Path(r["plan"]).read_text(encoding="utf-8")
        self.assertIn("not applied: contradicts the approved goal or sketch", final_plan)
        self.assertIn("## Review outcome", final_plan)
        self.assertEqual(seen["frame"][0] if "frame" in seen else seen[next(k for k in seen if k.startswith("frame"))][0], "claude")

    def test_judge_apply_stays_on_claude_in_private_mode_when_coder_is_outside(self):
        seen = {}

        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            seen.setdefault(label, []).append((provider, prompt))
            step = label.split(":", 1)[0]
            if label.startswith("frame"):
                return ModelResult("ok", "=== FRAME ===\n# Frame\n=== FRAME-PUBLIC ===\n# Frame pub", "", 0, 0.05)
            if label == "judge:apply":
                return ModelResult("ok", "# Plan\nrevised\n\n## Review outcome\n- gap 1 applied", "", 0, 0.05)
            if step == "review":
                return ModelResult("ok", "# Review\n## Verdict\nPASS\n## Blocking\n- none", "", 0, 0.05)
            if step == "judge":
                return ModelResult("ok", "# Judge\n\n## Verdict\nGAPS\n\n## Gaps\n1. **A gap.**", "", 0, 0.05)
            return ModelResult("ok", f"# {label}\nok", "", 0, 0.05)

        sketch_text = "PRIVATE SKETCH LINE\nLOCK: refuse old write tool"
        run_prep(
            repo=str(self.repo),
            ask="short opening ask",
            goal="private goal words",
            goal_source="Riley",
            sketch=sketch_text,
            date_str="2026-12-04",
            slug="outside-coder-private",
            share_ask=False,
            model_overrides={"coder": ["codex:default"]},
            invoker=fake_invoker,
        )
        self.assertIn("judge:apply", seen)
        for provider, prompt in seen["judge:apply"]:
            self.assertEqual(provider, "claude", "private mode: judge apply must not go to an outside model")
            self.assertIn(sketch_text, prompt)
        self._assert_no_private_markers(seen, ["PRIVATE SKETCH LINE", "LOCK: refuse old write tool", "private goal words"])


    def _assert_no_private_markers(self, seen, markers):
        """No outside (non-Claude) invocation may carry any private line, checked one marker at a time."""
        for label, calls in seen.items():
            for provider, prompt in calls:
                if provider == "claude":
                    continue
                for marker in markers:
                    self.assertNotIn(marker, prompt, f"{label} ({provider}) received private text: {marker}")

    def _gap_invoker(self, seen, apply_text="# Plan\nrevised\n\n## Review outcome\n- gap 1 applied"):
        def fake_invoker(label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            seen.setdefault(label, []).append((provider, prompt))
            step = label.split(":", 1)[0]
            if label.startswith("frame"):
                return ModelResult("ok", "=== FRAME ===\n# Frame\n=== FRAME-PUBLIC ===\n# Frame pub", "", 0, 0.05)
            if label == "judge:apply":
                return ModelResult("ok", apply_text, "", 0, 0.05)
            if step == "review":
                return ModelResult("ok", "# Review\n## Verdict\nPASS\n## Blocking\n- none", "", 0, 0.05)
            if step == "judge":
                return ModelResult("ok", "# Judge\n\n## Verdict\nGAPS\n\n## Gaps\n1. **A gap.**", "", 0, 0.05)
            return ModelResult("ok", f"# {label}\nok", "", 0, 0.05)
        return fake_invoker

    def test_shared_mode_outside_coder_applies_with_goal_and_sketch(self):
        seen = {}
        sketch_text = "SHARED SKETCH LINE\nLOCK: one switch"
        run_prep(
            repo=str(self.repo), ask="short opening ask", goal="shared goal words", goal_source="Riley",
            sketch=sketch_text, date_str="2026-12-04", slug="shared-outside-coder", share_ask=True,
            model_overrides={"coder": ["codex:default"]}, invoker=self._gap_invoker(seen),
        )
        self.assertIn("judge:apply", seen)
        for provider, prompt in seen["judge:apply"]:
            self.assertEqual(provider, "codex", "shared mode keeps the configured coder")
            self.assertIn("shared goal words", prompt)
            self.assertIn(sketch_text, prompt)

    def test_private_mode_outside_plan_and_judge_never_see_private_lines(self):
        seen = {}
        run_prep(
            repo=str(self.repo), ask="short opening ask", goal="private goal words", goal_source="Riley",
            sketch="PRIVATE SKETCH LINE\nLOCK: refuse old write tool", date_str="2026-12-04",
            slug="private-outside-plan-judge", share_ask=False,
            model_overrides={"plan": ["agy:default"], "judge": ["codex:default"], "coder": ["codex:default"]},
            invoker=self._gap_invoker(seen),
        )
        outside = {label for label, calls in seen.items() for p, _ in calls if p != "claude"}
        self.assertTrue(any(l.startswith("plan") for l in outside), "plan must have run on the outside model")
        self.assertTrue(any(l.startswith("judge") and l != "judge:apply" for l in outside), "judge must have run on the outside model")
        plan_prompts = [p for l, calls in seen.items() if l.startswith("plan") for _, p in calls]
        self.assertTrue(any("including the approved goal and sketch" in p for p in plan_prompts))
        self._assert_no_private_markers(seen, ["PRIVATE SKETCH LINE", "LOCK: refuse old write tool", "private goal words"])


if __name__ == "__main__":
    unittest.main()
