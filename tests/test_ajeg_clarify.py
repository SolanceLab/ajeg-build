# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))
from ajeg import cli
from ajeg.clarify import run_clarify
from ajeg.transcript import reset_receipt_failures


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name).resolve()
        self.repo = self.dir / "repo"
        self.repo.mkdir()
        self._old = {k: os.environ.get(k) for k in ("BUILD_KIT_CONFIG_DIR", "BUILD_KIT_SETTINGS", "AJEG_STATE_DIR")}
        os.environ["BUILD_KIT_CONFIG_DIR"] = str(self.dir / "cfg")
        os.environ["BUILD_KIT_SETTINGS"] = str(self.dir / "cfg" / "settings.json")
        os.environ["AJEG_STATE_DIR"] = str(self.dir / "state")
        reset_receipt_failures()
        self.addCleanup(self._restore)

    def _restore(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def args(self, **kw):
        a = dict(goal="A page that lists open invoices", defaults=["Sort by due date, oldest first"], accept=["Open invoices show, paid ones do not"], repo=str(self.repo), run_dir=self.dir / "run")
        a.update(kw)
        return a


class ClarifyTests(Base):
    def test_writes_goal_defaults_and_criteria_with_receipt(self):
        r = run_clarify(**self.args())
        self.assertEqual(r["status"], "OK")
        text = (self.dir / "run" / "clarify.md").read_text(encoding="utf-8")
        self.assertIn("Goal: A page that lists open invoices (from: the user)", text)
        self.assertIn("- Sort by due date, oldest first", text)
        self.assertIn("- Open invoices show, paid ones do not", text)
        self.assertEqual(r["clarify_file"], str(self.dir / "run" / "clarify.md"))
        run_json = json.loads((self.dir / "run" / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(run_json["status"], "OK")
        self.assertTrue((self.dir / "run" / "events.jsonl").is_file())
        self.assertIn('"workflow": "clarify"', (self.dir / "state" / "costs.jsonl").read_text(encoding="utf-8"))

    def test_missing_pieces_cannot_run_and_write_no_file(self):
        for kw in ({"goal": "  "}, {"defaults": []}, {"accept": [" "]}):
            with self.subTest(kw=kw):
                reset_receipt_failures()
                rd = self.dir / ("run-" + next(iter(kw)))
                r = run_clarify(**self.args(run_dir=rd, **kw))
                self.assertEqual(r["status"], "CANNOT_RUN")
                self.assertFalse((rd / "clarify.md").exists())
                self.assertTrue((rd / "run.json").is_file())

    def test_cli_exit_codes(self):
        def go(argv):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(argv)
            return code, out.getvalue()
        base = ["clarify", "--repo", str(self.repo), "--goal", "A page", "--default", "Sort by date", "--accept", "It lists invoices"]
        code, out = go(base + ["--run-dir", str(self.dir / "ok")])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["status"], "OK")
        code, _ = go(["clarify", "--repo", str(self.repo), "--goal", "A page", "--run-dir", str(self.dir / "no-defaults")])
        self.assertEqual(code, 2)

    def test_unwritable_output_exits_2(self):
        blocker = self.dir / "blocker"
        blocker.write_text("x", encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["clarify", "--repo", str(self.repo), "--goal", "A page", "--default", "d", "--accept", "a", "--run-dir", str(blocker / "run")])
        self.assertEqual(code, 2)

    def test_failed_file_write_exits_2_not_ok(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("ajeg.transcript.RunTranscript.write_artifact", side_effect=cli.ReceiptError("disk full")):
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(["clarify", "--repo", str(self.repo), "--goal", "A page", "--default", "d", "--accept", "a", "--run-dir", str(self.dir / "run2")])
        self.assertEqual(code, 2)
        self.assertNotIn('"status": "OK"', out.getvalue())

    def test_failed_cost_line_exits_2(self):
        (self.dir / "state").mkdir()
        (self.dir / "state" / "costs.jsonl").mkdir()
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["clarify", "--repo", str(self.repo), "--goal", "A page", "--default", "d", "--accept", "a", "--run-dir", str(self.dir / "run3")])
        self.assertEqual(code, 2)


class ClarifyReceiptTests(Base):
    def test_failed_file_write_still_finishes_run_and_cost_line(self):
        from ajeg.transcript import RunTranscript
        real = RunTranscript.write_artifact

        def flaky(self_, filename, content):
            if filename == "clarify.md":
                raise cli.ReceiptError("disk full")
            return real(self_, filename, content)

        with mock.patch("ajeg.transcript.RunTranscript.write_artifact", flaky):
            r = run_clarify(**self.args(run_dir=self.dir / "wf"))
        self.assertEqual(r["status"], "CANNOT_RUN")
        run_json = json.loads((self.dir / "wf" / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(run_json["status"], "CANNOT_RUN")
        self.assertIn('"workflow": "clarify"', (self.dir / "state" / "costs.jsonl").read_text(encoding="utf-8"))

    def test_omitted_goal_leaves_a_receipt_and_exits_2(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["clarify", "--repo", str(self.repo), "--default", "d", "--accept", "a", "--run-dir", str(self.dir / "nogoal")])
        self.assertEqual(code, 2)
        run_json = json.loads((self.dir / "nogoal" / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(run_json["status"], "CANNOT_RUN")
        self.assertIn('"workflow": "clarify"', (self.dir / "state" / "costs.jsonl").read_text(encoding="utf-8"))


class PrepClarifyPrivacyAndReuseTests(Base):
    CLARIFY = "# Agreed details\n- Secret client Acme wants sort by due date at /Users/someone/acme"
    PUBLIC = "- Invoices are sorted by due date"

    def _invoker(self, prompts, stop_after_frame=True):
        from ajeg.runner import ModelResult

        def fn(*, label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            prompts.append((label, provider, prompt))
            if label.startswith("frame"):
                text = "=== FRAME ===\n# Frame\n## Done looks like\n- sorted\n=== FRAME-PUBLIC ===\n# Frame (public)\n## Done looks like\n- sorted\n"
                return ModelResult(status="ok", text=text, note="", exit_code=0, duration_s=0.1)
            if stop_after_frame:
                return ModelResult(status="error", text="", note="stop here", exit_code=1, duration_s=0.1)
            return ModelResult(status="ok", text="# Doc\n## Verdict\nPASS\n", note="", exit_code=0, duration_s=0.1)
        return fn

    def _run(self, name, **kw):
        from ajeg.prep import run_prep
        base = dict(repo=str(self.repo), ask="x", goal="g", slug="s", date_str="2026-12-01", out_dir=str(self.dir / "specs"), run_dir=self.dir / name)
        base.update(kw)
        return run_prep(**base)

    def test_private_mode_needs_an_approved_public_wording(self):
        prompts = []
        r = self._run("p0", clarify=self.CLARIFY, invoker=self._invoker(prompts))
        self.assertEqual(r["status"], "NEEDS_PUBLIC_CLARIFY")
        self.assertEqual(prompts, [])

    def test_private_details_reach_no_model_and_outside_files_hold_only_the_approved_wording(self):
        prompts = []
        r = self._run("p1", clarify=self.CLARIFY, clarify_public=self.PUBLIC, invoker=self._invoker(prompts))
        self.assertTrue(prompts)
        for label, provider, prompt in prompts:
            self.assertNotIn("Acme", prompt)
            self.assertNotIn("/Users/someone", prompt)
        frame = [p for label, _, p in prompts if label.startswith("frame")][0]
        self.assertIn("Invoices are sorted by due date", frame)
        pub = (Path(r["dir"]) / "frame-public.md").read_text(encoding="utf-8") if (Path(r["dir"]) / "frame-public.md").exists() else (Path(r["dir"]) / ".staging" / "frame-public.md").read_text(encoding="utf-8")
        self.assertIn("## Agreed details (generic)", pub)
        self.assertIn("Invoices are sorted by due date", pub)
        self.assertNotIn("Acme", pub)

    def test_a_model_echo_in_the_public_frame_cannot_add_the_private_text(self):
        # Whatever a model writes, the only clarify text added to the public frame is the approved wording.
        prompts = []
        self._run("p1b", clarify=self.CLARIFY, clarify_public=self.PUBLIC, invoker=self._invoker(prompts, stop_after_frame=False))
        for label, provider, prompt in prompts:
            self.assertNotIn("Acme", prompt, label)

    def test_share_ask_gives_the_agreed_details_to_the_frame(self):
        prompts = []
        self._run("p2", clarify=self.CLARIFY, share_ask=True, invoker=self._invoker(prompts))
        frame = [p for label, _, p in prompts if label.startswith("frame")][0]
        self.assertIn("Acme", frame)

    def _promote_old_run(self, share):
        prompts = []
        first = self._run("p3", clarify=self.CLARIFY, clarify_public=self.PUBLIC, share_ask=share, invoker=self._invoker(prompts, stop_after_frame=False))
        prep_dir = Path(first["dir"])
        # make sure a promoted earlier run exists, with a stale downstream file
        for name in ("frame.md", "frame-public.md", "research.md"):
            (prep_dir / name).write_text("# old SECRET-SHARED\n", encoding="utf-8")
        from ajeg.prep import _sha
        mode = "share" if share else "private"
        (prep_dir / "clarify.sha256").write_text(f"{mode}\n{_sha(mode + chr(10) + self.CLARIFY.strip() + chr(10) + '--public--' + chr(10) + self.PUBLIC.strip())}\n", encoding="utf-8")
        return prep_dir

    def test_resume_with_different_clarify_is_rejected(self):
        self._promote_old_run(share=False)
        r = self._run("p4", resume=True, clarify=self.CLARIFY + " changed", clarify_public=self.PUBLIC, invoker=self._invoker([]))
        self.assertEqual(r["status"], "ABORT_CLARIFY_MISMATCH")
        r2 = self._run("p5", from_step="research", clarify=self.CLARIFY, clarify_public=self.PUBLIC + " changed", invoker=self._invoker([]))
        self.assertEqual(r2["status"], "ABORT_CLARIFY_MISMATCH")
        r3 = self._run("p6", resume=True, clarify=self.CLARIFY, clarify_public=self.PUBLIC, invoker=self._invoker([]))
        self.assertNotEqual(r3["status"], "ABORT_CLARIFY_MISMATCH")

    def test_a_share_ask_folder_is_refused_without_share_ask(self):
        prep_dir = self._promote_old_run(share=True)
        for n, kw in enumerate(({"resume": True}, {"from_step": "plan"})):
            prompts = []
            r = self._run(f"p7-{n}", clarify=self.CLARIFY, clarify_public=self.PUBLIC, invoker=self._invoker(prompts), **kw)
            self.assertEqual((r["status"], prompts), ("ABORT_SHARED_HISTORY", []))
        self.assertTrue((prep_dir / "ASK.txt").exists())

    def test_later_from_step_after_switching_share_ask_on_is_rejected(self):
        self._promote_old_run(share=False)
        r = self._run("p8", from_step="plan", share_ask=True, clarify=self.CLARIFY, clarify_public=self.PUBLIC, invoker=self._invoker([]))
        self.assertEqual(r["status"], "ABORT_CLARIFY_MISMATCH")


class PrepReadsClarifyTests(Base):
    def test_prep_clarify_file_unreadable_exits_2(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["prep", "--repo", str(self.repo), "--ask", "x", "--goal", "g", "--clarify", str(self.dir / "missing.md")])
        self.assertEqual(code, 2)
        self.assertIn("--clarify", out.getvalue())

    def test_prep_gives_clarify_text_to_the_frame_step(self):
        from ajeg.prep import run_prep
        from ajeg.runner import ModelResult
        prompts = []

        def fn(*, label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            prompts.append((label, prompt))
            return ModelResult(status="error", text="", note="stop here", exit_code=1, duration_s=0.1)

        run_prep(repo=str(self.repo), ask="x", goal="g", out_dir=str(self.dir / "specs"), clarify="# Agreed details\n- Sort by due date", clarify_public="- Sorted", invoker=fn, run_dir=self.dir / "prun")
        frame = [p for label, p in prompts if label.startswith("frame")]
        self.assertTrue(frame)
        self.assertIn("Sorted", frame[0])
        self.assertNotIn("Sort by due date", frame[0])
        self.assertIn("<<<CLARIFY", frame[0])


if __name__ == "__main__":
    unittest.main()
