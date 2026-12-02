# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""Release fixes for 1.1.0: safe artifact writes, strict review replies, screen-check honesty, private prep, exit codes."""
import http.server
import importlib.util
import io
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ajeg import cli, ui_check
from ajeg.clarify import run_clarify
from ajeg.config import ConfigError
from ajeg.prep import run_prep
from ajeg.review import parse_review_reply, run_review
from ajeg.runner import ModelResult, ModelRunner, ProcResult, run_bounded_proc
from ajeg.transcript import ReceiptError, RunTranscript, receipt_failures, reset_receipt_failures
from ajeg.ui_check import PageReport, UiSettings, changed_files, parse_ui_config, route_url, run_ui_check, touches_ui, unexpected_redirect
from ajeg.verify import run_verify
from test_ajeg_steps import _init_git
from test_ajeg_ui import UI_CFG, FakeBrowser

GIT_ENV = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@e.st",
               GIT_COMMITTER_NAME="T", GIT_COMMITTER_EMAIL="t@e.st")
CLEAN = "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name).resolve()
        self.repo = self.dir / "repo"
        self.repo.mkdir()
        (self.dir / "cfg").mkdir(mode=0o700)
        patch = mock.patch.dict(os.environ, {
            "BUILD_KIT_CONFIG_DIR": str(self.dir / "cfg"),
            "BUILD_KIT_SETTINGS": str(self.dir / "cfg" / "settings.json"),
            "AJEG_STATE_DIR": str(self.dir / "state"),
        })
        patch.start()
        self.addCleanup(patch.stop)
        reset_receipt_failures()
        self.addCleanup(reset_receipt_failures)
        self.victim = self.dir / "notes.md"
        self.victim.write_text("KEEP\n", encoding="utf-8")

    def cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue()

    def linked(self, name, run="run"):
        run_dir = self.dir / run
        run_dir.mkdir(exist_ok=True)
        (run_dir / name).symlink_to(self.victim)
        return run_dir

    def clarify_argv(self, run_dir):
        return ["clarify", "--goal", "g", "--default", "d", "--accept", "a", "--repo", str(self.repo), "--run-dir", str(run_dir)]

    def assert_victim_untouched(self):
        self.assertEqual(self.victim.read_text(encoding="utf-8"), "KEEP\n")


class ArtifactWriteTests(Base):
    def test_symlinked_run_dir_is_refused_before_it_is_followed(self):
        real = self.dir / "real"
        real.mkdir()
        link = self.dir / "link"
        link.symlink_to(real)
        with self.assertRaises(ReceiptError):
            RunTranscript("clarify", "p", run_dir=link)
        code, out = self.cli(self.clarify_argv(link))
        self.assertEqual(code, 2)
        self.assertIn("symlink", out)
        self.assertEqual(list(real.iterdir()), [])

    def test_symlinked_artifacts_are_never_followed(self):
        for i, name in enumerate(("clarify.md", "events.jsonl", "run.json", "REPORT.md")):
            code, _ = self.cli(self.clarify_argv(self.linked(name, run=f"r{i}")))
            self.assertEqual(code, 2, msg=name)
            self.assert_victim_untouched()

    def test_symlinked_screenshot_and_findings_are_never_followed(self):
        settings = UiSettings(url="http://localhost:3999", routes=["/"])
        with self.assertRaises(ReceiptError):
            run_ui_check(settings, self.linked("ui-home-390.png"), lambda: FakeBrowser())
        self.assert_victim_untouched()
        _init_git(self.repo)
        (self.repo / ".build-kit.json").write_text(json.dumps({"verify": {"ui": {**UI_CFG, "startCmd": "sleep 5"}}}))
        for name, run in (("ui-findings.json", "a"), ("ui-server.log", "b")):
            with mock.patch("ajeg.verify.app_already_listening", return_value=False), \
                    mock.patch("ajeg.verify._wait_url", return_value=(True, None)), self.assertRaises(ReceiptError):
                run_verify(repo=str(self.repo), item="x", full_cmd="true", skip_walk=True, trust_config=True, ui=True,
                           ui_browser_factory=lambda: FakeBrowser(), run_dir=self.linked(name, run=run))
            self.assert_victim_untouched()

    def review(self, **kw):
        args = dict(file=str(self.victim), brief="b", repo=str(self.repo), author_company="anthropic",
                    invoker=lambda **k: ModelResult("ok", CLEAN, "", 0, 0.1))
        args.update(kw)
        return run_review(**args)

    def test_review_report_symlinked_to_the_input_leaves_it_alone(self):
        with self.assertRaises(ReceiptError):
            self.review(run_dir=self.linked("REPORT.md"))
        self.assert_victim_untouched()

    def test_review_input_that_is_a_link_inside_the_run_dir_collides(self):
        link = self.linked("REPORT.md")  # resolves outside the run folder, but is written to inside it
        res = self.review(file=str(link / "REPORT.md"), run_dir=link)
        self.assertEqual(res["status"], "CANNOT_RUN")
        self.assertNotEqual(Path(res["run_dir"]), link)
        self.assert_victim_untouched()


    def test_dotdot_after_a_symlink_still_collides(self):
        run_dir = self.dir / "run"
        (run_dir / "sub").mkdir(parents=True)
        report = run_dir / "REPORT.md"
        report.write_text("KEEP\n", encoding="utf-8")
        other = self.dir / "other"
        other.mkdir()
        (other / "hop").symlink_to(run_dir / "sub")
        sneaky = f"{other}/hop/../REPORT.md"  # as text it is other/REPORT.md; on disk it is run/REPORT.md
        for kw in ({"file": sneaky}, {"brief_source": sneaky}):
            res = self.review(run_dir=run_dir, **kw)
            self.assertEqual(res["status"], "CANNOT_RUN", msg=str(kw))
            self.assertNotEqual(Path(res["run_dir"]), run_dir)
            self.assertEqual(report.read_text(encoding="utf-8"), "KEEP\n")


class ReviewReplyTests(Base):
    BAD = (
        "VERDICT: APPROVE\n## Blocking\n",
        "VERDICT: APPROVE\n## Blocking\n- none\n",
        "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n",
        "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- a\n## Notes\n- b\n",
        "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none\n## Concerns\n- a\n",
        "VERDICT: APPROVE\n## Blocking\n- none\n- but this breaks\n## Noted\n- none\n",
        "VERDICT: APPROVE\n## Blocking\nthe whole thing is wrong\n## Noted\n- none\n",
        "VERDICT: APPROVE\n## Blocking\n- none\n## Blocking\n- none\n## Noted\n- none\n",
        " ## Blocking\n- [HIGH] broken\nVERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none\n",
        "VERDICT: APPROVE\n   ## Blocking ##\n- [HIGH] broken\n## Blocking\n- none\n## Noted\n- none\n",
        "VERDICT: APPROVE\n### Blocking\n- [HIGH] broken\n## Blocking\n- none\n## Noted\n- none\n",
        "VERDICT: APPROVE\nBlocking\n--------\n- [HIGH] broken\n## Blocking\n- none\n## Noted\n- none\n",
        "VERDICT: FIX\n## Blocking\n- [HIGH]\n## Noted\n- none\n",
        "VERDICT: FIX\n## Blocking\n- **[HIGH]:**\n## Noted\n- none\n",
        "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- LOW -\n",
        "VERDICT: FIX\n## Blocking\n- none\n## Noted\n- none\n",
    )

    def test_malformed_replies_are_rejected(self):
        for reply in self.BAD:
            self.assertIsNone(parse_review_reply(reply), msg=reply)

    def test_valid_replies(self):
        self.assertEqual(parse_review_reply(CLEAN), ("APPROVE", [], []))
        got = parse_review_reply("VERDICT: APPROVE\n## Blocking\n1. one\n   more detail\n[LOW] two\n## Noted\nNone.\n")
        self.assertEqual(got, ("FIX", ["one more detail", "[LOW] two"], []))
        self.assertEqual(parse_review_reply("VERDICT: APPROVE\n ## Blocking\n- none\n  ## Noted ##\n- none\n"), ("APPROVE", [], []))
        self.assertEqual(parse_review_reply("VERDICT: FIX\n## Blocking\n- none\n## Noted\n- a\n"), ("FIX", [], ["a"]))

    def run_with(self, replies):
        doc = self.dir / "essay.md"
        doc.write_text("text\n")
        calls = []

        def fn(*, provider, label, **kw):
            calls.append(label)
            return ModelResult("ok", replies[min(len(calls), len(replies)) - 1], "", 0, 0.1)

        return run_review(file=str(doc), brief="b", repo=str(self.repo), author_company="anthropic", invoker=fn), calls

    def test_retried_once_then_could_not_run(self):
        res, calls = self.run_with([self.BAD[0]])
        self.assertEqual(calls, ["review:codex:default", "review-retry:codex:default"])
        self.assertEqual(cli.exit_code_for("review", res), 2)

    def test_a_good_retry_counts(self):
        res, calls = self.run_with([self.BAD[0], CLEAN])
        self.assertEqual((res["status"], len(calls)), ("OK", 2))

    def test_missing_brief_leaves_a_receipt(self):
        run_dir = self.dir / "run"
        code, _ = self.cli(["review", str(self.victim), "--author-company", "openai", "--repo", str(self.repo), "--run-dir", str(run_dir)])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads((run_dir / "run.json").read_text())["status"], "CANNOT_RUN")
        self.assertIn("review", (self.dir / "state" / "costs.jsonl").read_text())


class RouteTests(unittest.TestCase):
    def test_a_route_never_changes_scheme_or_host(self):
        base = "http://localhost:3000/ignored"
        for route in ("/about:blank", "/data:text/html,<h1>ok</h1>", "/file:/etc/passwd", "/javascript:alert(1)", "/docs:today", "/\\evil.test"):
            full = route_url(base, route)
            self.assertTrue(full.startswith("http://localhost:3000/"), msg=full)
        self.assertEqual(route_url(base, "/a?b=1#c"), "http://localhost:3000/a?b=1#c")
        with self.assertRaises(ui_check.UiCannotRun):
            route_url(base, "//evil.test/x")

    def test_unexpected_redirect(self):
        asked = "http://localhost:3000/settings"
        for same in (asked, asked + "/", "http://LocalHost:3000/settings"):
            self.assertFalse(unexpected_redirect(same, asked, []), msg=same)
        for other in ("http://localhost:3000/login", "https://localhost:3000/settings", "http://other.test/settings",
                      asked + "?x=1", "about:blank"):
            self.assertTrue(unexpected_redirect(other, asked, []), msg=other)
        login = "http://localhost:3000/login?next=%2Fsettings"
        self.assertFalse(unexpected_redirect(login, asked, ["/login"]))
        self.assertTrue(unexpected_redirect(login, asked, ["/login?next=/other"]))
        self.assertTrue(unexpected_redirect("http://other.test/login", asked, ["/login"]))

    def test_escaped_reserved_characters_are_not_the_plain_ones(self):
        base = "http://localhost:3000"
        for asked, final in (("/docs/a%2Fb", "/docs/a/b"), ("/docs/a/b", "/docs/a%2Fb"), ("/s?q=a%26b=1", "/s?q=a&b=1"),
                             ("/s#a%23b", "/s#a#b")):
            self.assertTrue(unexpected_redirect(base + final, base + asked, []), msg=asked)
            self.assertTrue(unexpected_redirect(base + final, base + "/start", [asked]), msg=asked)
        for asked, final in (("/docs/a%2fb", "/docs/a%2Fb"), ("/café menu", "/caf%C3%A9%20menu"), ("/%7Eme", "/~me"),
                             ("/s?q=it's", "/s?q=it%27s")):
            self.assertFalse(unexpected_redirect(base + final, base + asked, []), msg=asked)

    def test_redirect_expectation_config(self):
        s, _ = parse_ui_config({"url": "http://x.test", "routes": ["/", {"path": "/old", "redirectTo": "/new"}]})
        self.assertEqual((s.routes, s.redirects), (["/", "/old"], {"/old": ["/new"]}))
        for bad in ({"path": "/a", "redirectTo": "http://x.test/b"}, {"path": "a"}, {"path": "/a", "other": 1}):
            with self.assertRaises(ConfigError, msg=str(bad)):
                parse_ui_config({"url": "http://x.test", "routes": [bad]})
        with self.assertRaises(ConfigError):
            parse_ui_config({"url": "http://x.test", "routes": ["/"], "base": 3})

    def test_redirect_is_a_finding_unless_expected(self):
        browser = FakeBrowser(default=PageReport(final_url="http://localhost:3000/login", screenshot=b"PNG"))
        with tempfile.TemporaryDirectory() as tmp:
            out = run_ui_check(UiSettings(url="http://localhost:3000", routes=["/settings"]), Path(tmp), lambda: browser)
            self.assertEqual([f["kind"] for r in out["results"] for f in r["findings"]], ["redirect"] * 4)
            allowed = UiSettings(url="http://localhost:3000", routes=["/settings"], redirects={"/settings": ["/login"]})
            self.assertEqual(run_ui_check(allowed, Path(tmp), lambda: browser)["findings_total"], 0)


class VerifyTests(Base):
    def setUp(self):
        super().setUp()
        _init_git(self.repo)

    def cfg(self, verify):
        (self.repo / ".build-kit.json").write_text(json.dumps({"verify": verify}))

    def verify(self, **kw):
        args = dict(repo=str(self.repo), item="x", full_cmd="true", skip_walk=True, trust_config=True,
                    ui_browser_factory=lambda: FakeBrowser())
        args.update(kw)
        return run_verify(**args)

    def git(self, *a):
        subprocess.run(["git", "-C", str(self.repo), *a], check=True, env=GIT_ENV, capture_output=True)

    def test_without_a_verify_ui_block_ui_changes_run_nothing_extra(self):
        (self.repo / "style.css").write_text("a{}")
        res = self.verify(ui_base="no-such-ref")
        self.assertEqual(res["status"], "VERIFIED")
        self.assertNotIn("ui", res)

    def test_ui_flag_without_config_says_why(self):
        res = self.verify(ui=True)
        self.assertEqual(cli.exit_code_for("verify", res), 2)
        self.assertIn("verify.ui is not set", res["ui"]["reason"])

    def test_ui_flag_without_a_test_command_ends_with_a_receipt(self):
        code, out = self.cli(["verify", "--repo", str(self.repo), "--item", "x", "--ui", "--run-dir", str(self.dir / "run")])
        self.assertEqual(code, 2)
        self.assertIn("no test command", out)
        self.assertEqual(json.loads((self.dir / "run" / "run.json").read_text())["status"], "CANNOT_RUN")
        self.assertIn("verify", (self.dir / "state" / "costs.jsonl").read_text())

    def test_non_ascii_ui_file_names_are_seen(self):
        (self.repo / "café.css").write_text("a{}")
        self.assertIn("café.css", changed_files(self.repo))
        self.git("add", "-A")
        self.assertIn("café.css", changed_files(self.repo))
        self.cfg({"ui": UI_CFG})
        self.assertTrue(self.verify()["ui"]["auto"])

    def test_unborn_branch_diffs_against_the_empty_tree(self):
        shutil.rmtree(self.repo / ".git")
        self.git("init", "-q")
        self.git("add", "app.py")
        (self.repo / "new.txt").write_text("x")
        files = changed_files(self.repo)
        self.assertIn("app.py", files)
        self.assertIn("new.txt", files)
        self.cfg({"ui": UI_CFG})
        self.assertEqual(self.verify()["status"], "VERIFIED")

    def test_null_base_is_unset_and_a_non_string_is_an_error(self):
        self.cfg({"ui": {**UI_CFG, "base": None}})
        self.assertEqual(self.verify()["status"], "VERIFIED")
        self.cfg({"ui": {**UI_CFG, "base": 5}})
        res = self.verify()
        self.assertEqual(cli.exit_code_for("verify", res), 2)
        self.assertIn("base must be a string", res["ui"]["reason"])

    def test_unapproved_base_cannot_switch_the_check_off(self):
        (self.repo / "style.css").write_text("a{}")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "ui")
        self.cfg({"ui": {**UI_CFG, "base": "HEAD"}})
        with mock.patch("ajeg.verify.changed_files") as seen:
            res = self.verify(trust_config=False)
        seen.assert_not_called()
        self.assertEqual(cli.exit_code_for("verify", res), 2)
        self.assertIn("not approved", res["ui"]["reason"])

    def test_app_already_answering_before_start_cmd_is_refused(self):
        srv = socket.socket()
        self.addCleanup(srv.close)
        srv.bind(("127.0.0.1", 0))
        srv.listen()
        url = f"http://127.0.0.1:{srv.getsockname()[1]}"
        self.cfg({"ui": {"url": url, "routes": ["/"], "startCmd": "touch started.txt; sleep 5"}})
        browser = FakeBrowser()
        res = self.verify(ui=True, ui_browser_factory=lambda: browser)
        self.assertEqual(cli.exit_code_for("verify", res), 2)
        self.assertIn("already answers", res["ui"]["reason"])
        self.assertFalse((self.repo / "started.txt").exists())
        self.assertEqual(browser.calls, [])

    def test_devlog_that_is_a_folder_or_link_exits_2(self):
        devlog = self.repo / "DEVLOG.md"
        for kind in ("folder", "link"):
            devlog.unlink() if devlog.is_file() or devlog.is_symlink() else devlog.rmdir()
            devlog.mkdir() if kind == "folder" else devlog.symlink_to(self.victim)
            code, out = self.cli(["verify", "--repo", str(self.repo), "--item", "x", "--full-cmd", "true", "--skip-walk"])
            self.assertEqual(code, 2, msg=kind)
            self.assertIn("RECEIPT_ERROR", out)
            self.assert_victim_untouched()

    def test_devlog_override_through_a_link_is_refused(self):
        (self.repo / "linked.md").symlink_to(self.victim)
        inside = self.repo / "real.md"
        inside.write_text("KEEP\n", encoding="utf-8")
        (self.repo / "inner.md").symlink_to(inside)
        base = ["verify", "--repo", str(self.repo), "--item", "x", "--full-cmd", "true", "--skip-walk"]
        code, out = self.cli([*base, "--devlog", str(self.repo / "linked.md")])
        self.assertEqual((code, "RECEIPT_ERROR" in out), (2, True))
        self.cfg({"devlog": "inner.md"})  # stays inside the repo, so no approval is needed to reach the writer
        code, out = self.cli(base)
        self.assertEqual((code, "RECEIPT_ERROR" in out), (2, True))
        self.cfg({"devlog": "linked.md"})
        res = self.verify()
        self.assertEqual(res["status"], "RECEIPT_ERROR")
        self.assert_victim_untouched()
        self.assertEqual(inside.read_text(encoding="utf-8"), "KEEP\n")

    def test_devlog_folder_swapped_for_a_link_during_tests_is_not_written(self):
        logs, outside = self.repo / "logs", self.dir / "outside"
        logs.mkdir()
        outside.mkdir()
        (logs / "DEVLOG.md").write_text("# log\n", encoding="utf-8")
        (outside / "DEVLOG.md").write_text("KEEP\n", encoding="utf-8")
        self.cfg({"devlog": "logs/DEVLOG.md"})
        swap = f"mv logs logs.old && ln -s {shlex.quote(str(outside))} logs"
        res = self.verify(full_cmd=swap, trust_config=False)
        self.assertEqual(res["status"], "RECEIPT_ERROR")
        self.assertEqual((outside / "DEVLOG.md").read_text(encoding="utf-8"), "KEEP\n")

    def test_unapproved_devlog_in_an_outside_folder_is_refused_even_if_it_links_back(self):
        outside = self.dir / "outside"
        outside.mkdir()
        (self.repo / "real.md").write_text("# log\n", encoding="utf-8")
        (outside / "DEVLOG.md").symlink_to(self.repo / "real.md")
        (self.repo / "logs").symlink_to(outside)
        self.cfg({"devlog": "logs/DEVLOG.md"})
        self.assertEqual(self.verify(trust_config=False)["status"], "CONFIG_UNTRUSTED")

    def test_ui_flag_without_config_and_failing_tests_exits_2_and_keeps_the_failure(self):
        (self.repo / "DEVLOG.md").write_text("# log\n", encoding="utf-8")
        res = self.verify(ui=True, full_cmd="exit 3")
        self.assertEqual((res["status"], res["exit_code"], cli.exit_code_for("verify", res)), ("CANNOT_RUN", 3, 2))
        self.assertIn("verify.ui is not set", res["ui"]["reason"])
        self.assertIn("exit 3", (self.repo / "DEVLOG.md").read_text(encoding="utf-8"))
        self.assertEqual(self.verify(full_cmd="exit 3")["status"], "VERIFY_FAILED")

    def test_unreadable_devlog_text_exits_2(self):
        (self.repo / "DEVLOG.md").write_bytes(b"\xff\xfe")
        code, _ = self.cli(["verify", "--repo", str(self.repo), "--item", "x", "--full-cmd", "true", "--skip-walk"])
        self.assertEqual(code, 2)


class ReceiptTests(Base):
    def test_devlog_cost_line_failure_is_recorded(self):
        devlog = self.dir / "DEVLOG.md"
        devlog.mkdir()
        t = RunTranscript("prep", "p", run_dir=self.dir / "run")
        self.assertFalse(t.append_devlog_cost(devlog))
        self.assertEqual(len(receipt_failures()), 1)
        self.assertFalse(t.append_devlog_cost(self.dir / "absent.md"))
        self.assertEqual(len(receipt_failures()), 1)

    def test_folder_where_a_log_file_should_be_is_a_receipt_error(self):
        log = self.dir / "x.log"
        log.mkdir()
        with self.assertRaises(ReceiptError):
            run_bounded_proc(["true"], cwd=self.dir, log_path=log)
        run_dir = self.dir / "run"
        (run_dir / "01-a-raw.log").mkdir(parents=True)
        runner = ModelRunner(RunTranscript("build", "p", run_dir=run_dir), invoker=lambda **k: ModelResult("ok", "t", "", 0, 0.1))
        with self.assertRaises(ReceiptError):
            runner.invoke(label="a", entry="codex:default", prompt="p", cwd=self.dir)

    def test_verify_test_log_folder_exits_2(self):
        run_dir = self.dir / "run"
        (run_dir / "01-verify-full.log").mkdir(parents=True)
        code, out = self.cli(["verify", "--repo", str(self.repo), "--item", "x", "--full-cmd", "true", "--skip-walk", "--run-dir", str(run_dir)])
        self.assertEqual(code, 2)
        self.assertIn("RECEIPT_ERROR", out)


class PrivatePrepTests(Base):
    PRIVATE_ASK = "my own private words here"

    def prep(self, invoker, **kw):
        args = dict(repo=str(self.repo), ask=self.PRIVATE_ASK, goal="g", slug="s", date_str="2026-12-01",
                    out_dir=str(self.dir / "specs"), invoker=invoker)
        args.update(kw)
        return run_prep(**args)

    def test_private_frame_that_cannot_be_written_is_a_receipt_error(self):
        def reply(label, **k):
            if label.startswith("frame:"):
                return ModelResult("ok", "=== FRAME ===\nprivate\n=== FRAME-PUBLIC ===\npublic", "", 0, 0.05)
            return ModelResult("ok", "# text", "", 0, 0.05)  # enough for a first run to save its files

        for name, kw in (("fresh", {}), ("resume", {"resume": True})):
            if kw:
                prep_dir = Path(self.prep(reply, slug=name)["dir"])
                self.assertTrue((prep_dir / "frame.md").is_file())
            run_dir = self.dir / f"run-{name}"
            (run_dir / "frame.md").mkdir(parents=True)
            with self.assertRaises(ReceiptError, msg=name):
                self.prep(reply, slug=name, run_dir=run_dir, **kw)


class ReplyBindingTests(Base):
    def codex(self, run_dir, writes=None, age_s=0):
        paths = []

        def fake(cmd, **kw):
            out = Path(cmd[cmd.index("-o") + 1])
            paths.append(out)
            if writes is not None:
                out.write_text(writes, encoding="utf-8")
                if age_s:
                    then = out.stat().st_mtime - age_s
                    os.utime(out, (then, then))
            return ProcResult(exit_code=0, output="", duration_s=0.01)

        with mock.patch("ajeg.runner.run_bounded_proc", side_effect=fake):
            res = run_review(file=str(self.victim), brief="b", repo=str(self.repo), author_company="anthropic",
                             reviewer=["codex:default"], run_dir=run_dir)
        return res, paths

    def test_a_reused_run_dir_never_lends_its_old_reply(self):
        run_dir = self.dir / "run"
        first, old = self.codex(run_dir, writes=CLEAN)
        self.assertEqual(first["status"], "OK")
        (run_dir / "01-review-codex-default-codex-last.md").write_text(CLEAN, encoding="utf-8")  # the 1.0.0 name
        second, new = self.codex(run_dir)  # exits 0 and writes nothing
        self.assertEqual((second["status"], cli.exit_code_for("review", second)), ("UNAVAILABLE_REVIEWER", 2))
        self.assertNotEqual(old[0], new[0])

    def test_a_reply_older_than_the_call_is_not_read(self):
        res, _ = self.codex(self.dir / "run", writes=CLEAN, age_s=60)
        self.assertEqual(cli.exit_code_for("review", res), 2)


    def test_console_output_never_stands_in_for_the_reply_file(self):
        def fake(cmd, **kw):
            return ProcResult(exit_code=0, output=CLEAN, duration_s=0.01)

        with mock.patch("ajeg.runner.run_bounded_proc", side_effect=fake):
            res = run_review(file=str(self.victim), brief="b", repo=str(self.repo), author_company="anthropic",
                             reviewer=["codex:default"], run_dir=self.dir / "run")
        self.assertEqual((res["status"], cli.exit_code_for("review", res)), ("UNAVAILABLE_REVIEWER", 2))


class StrictReplyTests(Base):
    def test_repeated_none_or_indented_section_is_malformed(self):
        for reply in (
            CLEAN + "- none\n",
            CLEAN.replace("## Blocking\n- none\n", "## Blocking\n- [HIGH] wrong\n    ## Blocking\n- none\n"),
            CLEAN.replace("## Blocking\n- none\n", "## Blocking\n- [HIGH] wrong\n    ## Blocking\n"),
        ):
            self.assertIsNone(parse_review_reply(reply), msg=reply)

    def test_indented_extra_sections_are_malformed(self):
        noted = "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- [LOW] small point\n"
        for tail in (
            "\n    ## Summary\n    All good.\n",
            "\n    Noted\n    -----\n",
            "\n    Summary\n    =====\n",
            "  # Summary\n",
        ):
            self.assertIsNone(parse_review_reply(noted + tail), msg=tail)
        self.assertEqual(parse_review_reply(noted + "    more about it\n")[2], ["[LOW] small point more about it"])

    def test_text_outside_the_two_sections_is_malformed(self):
        for reply in (
            "- [HIGH] The pricing claim is unsupported\n" + CLEAN,
            "Here is my review.\n" + CLEAN,
            CLEAN.replace("VERDICT: APPROVE\n", "VERDICT: APPROVE\n- [HIGH] unsupported\n"),
            CLEAN.replace("VERDICT: APPROVE\n", "") + "VERDICT: APPROVE\n",
            CLEAN + "VERDICT: FIX\n",
            CLEAN + "One more thing: the price is wrong.\n",
        ):
            self.assertIsNone(parse_review_reply(reply), msg=reply)
        self.assertEqual(parse_review_reply("\n\n" + CLEAN), ("APPROVE", [], []))


class LinkedParentTests(Base):
    def test_a_symlinked_parent_of_the_run_dir_is_refused(self):
        real = self.dir / "real"
        real.mkdir()
        (self.dir / "logs").symlink_to(real)
        for run_dir in (self.dir / "logs" / "run", self.dir / "logs" / "a" / "run", self.dir / "logs" / ".." / "run"):
            code, out = self.cli(self.clarify_argv(run_dir))
            self.assertEqual(code, 2, msg=str(run_dir))
            self.assertIn("symlink", out)
        self.assertEqual(list(real.iterdir()), [])


    def test_a_symlinked_state_or_runs_folder_is_refused(self):
        real = self.dir / "real"
        real.mkdir()
        (self.dir / "state-link").symlink_to(real)
        (self.dir / "state").mkdir()
        (self.dir / "state" / "runs").symlink_to(real)
        for state in (self.dir / "state-link", self.dir / "state"):
            with mock.patch.dict(os.environ, {"AJEG_STATE_DIR": str(state)}), self.assertRaises(ReceiptError):
                RunTranscript("clarify", "p")
        self.assertEqual(list(real.iterdir()), [])


class SharedHistoryTests(Base):
    PRIVATE_ASK = "my own private words here"

    def setUp(self):
        super().setUp()
        self.ws_specs = self.repo / "specs"

    def prep(self, invoker, **kw):
        args = dict(repo=str(self.repo), ask=self.PRIVATE_ASK, goal="g", slug="s", date_str="2026-12-01", invoker=invoker)
        args.update(kw)
        return run_prep(**args)

    def shared_reply(self, label, **k):
        if label.startswith("frame:"):
            return ModelResult("ok", f"=== FRAME ===\n{self.PRIVATE_ASK}\n=== FRAME-PUBLIC ===\n{self.PRIVATE_ASK}", "", 0, 0.05)
        return ModelResult("ok", f"# {label}\n{self.PRIVATE_ASK}", "", 0, 0.05)

    def readable_secrets(self):
        return [str(p.relative_to(self.repo)) for p in self.repo.rglob("*") if p.is_file() and self.PRIVATE_ASK in p.read_text(errors="replace")]

    def ok_reply(self, label, **k):
        if label.startswith("frame:"):
            return ModelResult("ok", "=== FRAME ===\nprivate\n=== FRAME-PUBLIC ===\npublic", "", 0, 0.05)
        return ModelResult("ok", "# text", "", 0, 0.05)

    def snapshot(self, folder):
        return {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}

    def assert_refused(self, folder, **kw):
        before, calls = self.snapshot(folder), []
        res = self.prep(lambda **k: calls.append(1), **kw)
        self.assertEqual((res["status"], cli.exit_code_for("prep", res), calls), ("ABORT_SHARED_HISTORY", 2, []))
        self.assertIn("delete the folder by hand", res["note"])
        self.assertEqual(self.snapshot(folder), before, "a refused run changes nothing")
        return res

    def test_shared_then_private_same_slug_is_refused(self):
        folder = Path(self.prep(self.shared_reply, share_ask=True)["dir"])
        # The shared slug comes from --slug "s" in both modes, so this is the same folder.
        for kw in ({}, {"resume": True}, {"from_step": "frame"}, {"from_step": "review"}):
            self.assertIn("new --slug", self.assert_refused(folder, **kw)["note"])

    def test_shared_then_private_new_slug_works(self):
        shared = Path(self.prep(self.shared_reply, share_ask=True)["dir"])
        before, calls = self.snapshot(shared), []

        def private(label, **k):
            calls.append(label)
            return self.ok_reply(label)

        res = self.prep(private, slug="fresh")
        self.assertNotEqual(res["status"], "ABORT_SHARED_HISTORY")
        self.assertTrue(calls)
        self.assertEqual(self.snapshot(shared), before)
        self.assertFalse((Path(res["dir"]) / "ASK.txt").exists())

    def test_private_then_private_reuses_the_folder(self):
        first = self.prep(self.ok_reply)
        self.assertTrue((Path(first["dir"]) / "frame.md").is_file())
        calls = []

        def again(label, **k):
            calls.append(label)
            return self.ok_reply(label)

        res = self.prep(again, resume=True)
        self.assertEqual(res["dir"], first["dir"])
        self.assertIn({"step": "frame", "entry": "reused"}, res["ran"])
        self.assertFalse([c for c in calls if c.startswith("frame:")])

    def test_a_shared_run_in_a_private_folder_marks_it_for_good(self):
        folder = Path(self.prep(self.ok_reply)["dir"])
        self.prep(lambda **k: ModelResult("error", "", "down", 1, 0.05), share_ask=True)
        self.assertTrue((folder / "ASK.txt").is_file())
        self.assert_refused(folder)

    def test_records_alone_mark_the_folder(self):
        folder = Path(self.prep(self.shared_reply, share_ask=True)["dir"])
        (folder / "ASK.txt").unlink()
        self.assert_refused(folder)  # the saved mode and report remain
        (folder / "clarify.sha256").unlink()
        self.assert_refused(folder)  # the report alone

    def test_a_shared_transcript_nested_in_a_private_folder_marks_it(self):
        folder = Path(self.prep(self.ok_reply)["dir"])
        # Left by an earlier version: a shared run that failed at Frame, its --run-dir inside the private folder.
        RunTranscript("prep", "p", run_dir=folder / "logs" / "run", meta={"share_ask": True}).finish("FAILED")
        self.assertFalse((folder / "ASK.txt").exists())
        self.assert_refused(folder)  # with a fresh transcript folder
        self.assert_refused(folder, run_dir=self.dir / "fresh-run")

    def test_a_shared_transcript_folder_is_not_reused_by_prep_or_verify(self):
        run = self.dir / "shared-run"
        self.prep(self.shared_reply, share_ask=True, run_dir=run)
        later = RunTranscript("verify", "p", run_dir=run)  # a later record does not clear the history
        later.finish("VERIFIED")
        before, calls = self.snapshot(run), []
        res = self.prep(lambda **k: calls.append(1), slug="fresh", run_dir=run)
        self.assertEqual((res["status"], cli.exit_code_for("prep", res), calls), ("ABORT_SHARED_HISTORY", 2, []))
        self.assertIn("--run-dir", res["note"])
        self.assertFalse((self.repo / "specs" / "2026-12-01-fresh").exists() or list((self.repo / "specs").glob("*fresh*")))
        marker = self.dir / "ran"
        code, out = self.cli(["verify", "--repo", str(self.repo), "--item", "x", "--full-cmd", f"touch {shlex.quote(str(marker))}",
                              "--skip-walk", "--run-dir", str(run)])
        self.assertEqual((code, json.loads(out)["status"]), (2, "ABORT_SHARED_HISTORY"))
        self.assertFalse(marker.exists())
        self.assertEqual(self.snapshot(run), before)

    def test_default_run_folder_where_reviewers_read_is_refused_before_any_model(self):
        calls = []
        with mock.patch.dict(os.environ, {"AJEG_STATE_DIR": str(self.repo / "state")}):
            res = self.prep(lambda **k: calls.append(1))
        self.assertEqual((res["status"], calls), ("ABORT_RUN_DIR_READABLE", []))
        self.assertIn("AJEG_STATE_DIR", res["note"])
        self.assertEqual(self.readable_secrets(), [])

    def test_private_run_dir_where_reviewers_read_is_refused_before_any_model(self):
        calls = []
        res = self.prep(lambda **k: calls.append(1), run_dir=self.repo / "logs" / "run")
        self.assertEqual((res["status"], calls), ("ABORT_RUN_DIR_READABLE", []))
        self.assertEqual(cli.exit_code_for("prep", res), 1)


class ScreenCheckHonestyTests(Base):
    def verify(self, ui=None, **kw):
        (self.repo / ".build-kit.json").write_text(json.dumps({"verify": {"ui": ui or UI_CFG}}))
        args = dict(repo=str(self.repo), item="x", full_cmd="true", skip_walk=True, trust_config=True,
                    ui_browser_factory=lambda: FakeBrowser())
        args.update(kw)
        return run_verify(**args)

    def assert_cannot_run(self, res, reason):
        self.assertEqual((res["status"], cli.exit_code_for("verify", res)), ("CANNOT_RUN", 2))
        self.assertIn(reason, res["ui"]["reason"])

    def test_no_git_repository_cannot_tell_so_exits_2(self):
        (self.repo / "index.html").write_text("<p>hi</p>")
        self.assert_cannot_run(self.verify(), "could not read which files changed")

    def test_git_that_times_out_or_is_missing_exits_2(self):
        _init_git(self.repo)
        for exc in (subprocess.TimeoutExpired("git", 60), FileNotFoundError("git")):
            with mock.patch("ajeg.verify.changed_files", side_effect=exc):
                self.assert_cannot_run(self.verify(), "could not read which files changed")

    def test_failing_tests_do_not_hide_a_missing_prerequisite(self):
        _init_git(self.repo)
        (self.repo / "DEVLOG.md").write_text("# log\n", encoding="utf-8")
        cases = (
            ({"routes": ["/"]}, {"ui": True}, "verify.ui.url is missing"),
            (UI_CFG, {"ui": True, "trust_config": False}, "not approved"),
            ({"url": "nope", "routes": ["/"]}, {"ui": True}, "http(s)"),
        )
        for ui, kw, reason in cases:
            (self.repo / ".build-kit.json").write_text(json.dumps({"verify": {"ui": ui}}))
            args = dict(repo=str(self.repo), item="x", full_cmd="exit 3", skip_walk=True, trust_config=True)
            args.update(kw)
            res = run_verify(**args)
            self.assert_cannot_run(res, reason)
            self.assertEqual((res["exit_code"], res["receipt_written"]), (3, True))
        self.assertIn("exit 3", (self.repo / "DEVLOG.md").read_text(encoding="utf-8"))


class ClarifyLocationTests(Base):
    def run_cli(self, where, *extra):
        details = where / "details.md"
        details.write_text("# Agreed details\n- Sort by due date\n", encoding="utf-8")
        public = self.dir / "public.md"
        public.write_text("- Sorted\n", encoding="utf-8")
        calls = []

        def invoke(runner, **kw):
            calls.append(kw["label"])
            return ModelResult("error", "", "stop here", 1, 0.1)

        with mock.patch("ajeg.runner.ModelRunner.invoke", invoke):
            code, out = self.cli(["prep", "--repo", str(self.repo), "--ask", "x", "--goal", "g", "--out-dir", str(self.dir / "specs"),
                                  "--clarify", str(details), "--clarify-public", str(public), *extra])
        return code, json.loads(out), calls

    def test_private_clarify_inside_the_repo_exits_2_before_any_model(self):
        code, res, calls = self.run_cli(self.repo)
        self.assertEqual((code, res["status"], calls), (2, "ABORT_CLARIFY_READABLE", []))
        self.assertIn("--share-ask", res["note"])
        self.assertFalse((self.dir / "specs").exists())

    def test_private_clarify_inside_the_repo_without_public_wording_is_refused_for_its_location(self):
        details = self.repo / "details.md"
        details.write_text("- Sort by due date\n", encoding="utf-8")
        code, out = self.cli(["prep", "--repo", str(self.repo), "--ask", "x", "--goal", "g", "--out-dir", str(self.dir / "specs"),
                              "--clarify", str(details)])
        self.assertEqual((code, json.loads(out)["status"]), (2, "ABORT_CLARIFY_READABLE"), out)

    def test_private_clarify_outside_and_shared_clarify_inside_work(self):
        for where, extra in ((self.dir, ()), (self.repo, ("--share-ask",))):
            _code, res, calls = self.run_cli(where, *extra)
            self.assertEqual(res["status"], "ABORT_FRAME_FAILED")  # got as far as the models
            self.assertTrue(calls)


class UnexpandableUserTests(Base):
    def test_review_input_or_brief_with_an_unknown_user_exits_2_with_a_receipt(self):
        bad = "~ajeg-no-such-user/draft.md"
        for n, (file, brief) in enumerate(((bad, "b"), (str(self.victim), "@" + bad))):
            run_dir = self.dir / f"run{n}"
            code, out = self.cli(["review", file, "--brief", brief, "--author-company", "openai", "--repo", str(self.repo), "--run-dir", str(run_dir)])
            self.assertEqual((code, json.loads(out)["status"]), (2, "CANNOT_RUN"), out)
            self.assertEqual(json.loads((run_dir / "run.json").read_text())["status"], "CANNOT_RUN")
        self.assertIn("review", (self.dir / "state" / "costs.jsonl").read_text())


class ScreenCheckLastFixTests(Base):
    def setUp(self):
        super().setUp()
        _init_git(self.repo)

    def git(self, *a):
        subprocess.run(["git", "-C", str(self.repo), *a], check=True, capture_output=True)

    def test_a_ui_file_renamed_to_a_non_ui_name_still_counts(self):
        (self.repo / "index.html").write_text("<p>hello there</p>\n" * 5)
        self.git("add", "index.html")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "commit", "-qm", "page")
        self.git("mv", "index.html", "index.txt")
        files = changed_files(self.repo, "HEAD")
        self.assertIn("index.html", files)
        self.assertTrue(touches_ui(files))

    def test_an_error_status_at_the_base_address_is_up_and_route_errors_are_findings(self):
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200 if self.path == "/health" else 503)
                self.end_headers()

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        url = f"http://127.0.0.1:{srv.server_port}"

        class Browser(FakeBrowser):
            def inspect(self, page, width, height, touch_threshold):
                report = super().inspect(page, width, height, touch_threshold)
                if page.endswith("/down"):
                    report.http_errors = [f"503 GET {page}"]
                return report

        for route, status, code in (("/health", "VERIFIED", 0), ("/down", "UI_FAILED", 1)):
            (self.repo / ".build-kit.json").write_text(json.dumps({"verify": {"ui": {"url": url, "routes": [route], "startCmd": "sleep 30"}}}))
            with mock.patch("ajeg.verify.app_already_listening", return_value=False):
                res = run_verify(repo=str(self.repo), item="x", full_cmd="true", skip_walk=True, trust_config=True,
                                 ui=True, ui_browser_factory=lambda: Browser())
            self.assertEqual((res["status"], cli.exit_code_for("verify", res)), (status, code), res)

    def test_failing_tests_and_missing_playwright_exit_2_and_keep_the_failure(self):
        (self.repo / "DEVLOG.md").write_text("# log\n", encoding="utf-8")
        (self.repo / ".build-kit.json").write_text(json.dumps({"verify": {"ui": UI_CFG}}))
        with mock.patch.dict(sys.modules, {"playwright": None, "playwright.sync_api": None}):
            res = run_verify(repo=str(self.repo), item="x", full_cmd="exit 3", skip_walk=True, trust_config=True, ui=True)
        self.assertEqual((res["status"], res["exit_code"], res["receipt_written"], cli.exit_code_for("verify", res)), ("CANNOT_RUN", 3, True, 2))
        self.assertIn("Playwright is not installed", res["ui"]["reason"])

    def test_failing_tests_and_a_listener_before_startcmd_exit_2(self):
        (self.repo / "DEVLOG.md").write_text("# log\n", encoding="utf-8")
        cfg = dict(UI_CFG, startCmd="sleep 30")
        (self.repo / ".build-kit.json").write_text(json.dumps({"verify": {"ui": cfg}}))
        with mock.patch("ajeg.verify.app_already_listening", return_value=True):
            res = run_verify(repo=str(self.repo), item="x", full_cmd="exit 3", skip_walk=True, trust_config=True,
                             ui=True, ui_browser_factory=lambda: FakeBrowser())
        self.assertEqual((res["status"], res["exit_code"], res["receipt_written"], cli.exit_code_for("verify", res)), ("CANNOT_RUN", 3, True, 2))
        self.assertIn("already answers", res["ui"]["reason"])
        self.assertIn("exit 3", (self.repo / "DEVLOG.md").read_text(encoding="utf-8"))
        self.assertIn("Full tests FAILED", Path(res["report"]).read_text())


    def test_failing_tests_and_an_app_that_is_down_exit_2_without_opening_a_page(self):
        (self.repo / "DEVLOG.md").write_text("# log\n", encoding="utf-8")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{s.getsockname()[1]}"
        (self.repo / ".build-kit.json").write_text(json.dumps({"verify": {"ui": {"url": url, "routes": ["/"]}}}))
        browser = FakeBrowser()
        res = run_verify(repo=str(self.repo), item="x", full_cmd="exit 3", skip_walk=True, trust_config=True,
                         ui=True, ui_browser_factory=lambda: browser)
        self.assertEqual((res["status"], res["exit_code"], res["receipt_written"], cli.exit_code_for("verify", res)), ("CANNOT_RUN", 3, True, 2), res)
        self.assertIn("did not answer", res["ui"]["reason"])
        self.assertIn("exit 3", (self.repo / "DEVLOG.md").read_text(encoding="utf-8"))


# Runs the page script against a very small stand-in DOM, so the link rule is checked without a browser.
_DOM_JS = r"""
const run = eval(require('fs').readFileSync(0, 'utf8'));
class Node {
  constructor(tag, display, kids) {
    this.tagName = tag.toUpperCase(); this.display = display; this.kids = kids; this.parentElement = null; this.id = '';
    for (const k of kids) { if (typeof k !== 'string') k.parentElement = this; }
  }
  get textContent() { return this.kids.map(k => typeof k === 'string' ? k : k.textContent).join(''); }
  closest(sel) {
    const tags = sel.split(',').map(s => s.trim().toUpperCase());
    for (let n = this; n; n = n.parentElement) if (tags.includes(n.tagName)) return n;
    return null;
  }
  all() { return [this, ...this.kids.filter(k => typeof k !== 'string').flatMap(k => k.all())]; }
  texts() { return this.kids.flatMap((k, i) => typeof k === 'string' ? [this.own[i]] : k.texts()); }
  getClientRects() { return [rect(this.line)]; }
  getBoundingClientRect() { return {width: 10, height: 10}; }
  getAttribute() { return null; }
}
const rect = (line) => ({top: line * 20, bottom: line * 20 + 16, width: 10, height: 16});
// A very small layout: a <br> and the edges of a block each start a new line.
let line = 0;
const layout = (el) => {
  const block = el.display !== 'inline';
  if (block || el.tagName === 'BR') line++;
  el.line = line; el.own = [];
  el.kids.forEach((k, i) => {
    if (typeof k === 'string') el.own[i] = {nodeValue: k, parentElement: el, line};
    else { layout(k); if (i === 0) el.line = k.line; }
  });
  if (block) line++;
};
const a = (id) => { const n = new Node('a', 'inline', ['x']); n.id = id; return n; };
const body = new Node('body', 'block', [
  new Node('nav', 'block', ['Menu: ', a('in-nav')]),
  new Node('div', 'block', [a('alone'), ' | ', a('beside')]),
  new Node('ul', 'block', [new Node('li', 'list-item', [a('listed')])]),
  new Node('p', 'block', ['Read ', a('in-text'), ' first.']),
  new Node('p', 'block', ['See ', new Node('em', 'inline', [a('in-em')])]),
  new Node('div', 'block', [a('next-to-block'), new Node('p', 'block', ['Words elsewhere'])]),
  new Node('div', 'block', ['Account', new Node('br', 'inline', []), a('after-br')]),
]);
layout(body);
global.getComputedStyle = (el) => ({display: el.display, visibility: 'visible'});
global.window = {innerWidth: 390};
global.document = {
  documentElement: {scrollWidth: 390}, body: null,
  querySelectorAll: () => body.all().filter(n => n.tagName === 'A'),
  createRange: () => { let node; return {setStart: (n) => { node = n; }, setEnd: () => {}, getClientRects: () => [rect(node.line)]}; },
  createTreeWalker: (root) => { const list = root.texts(); let i = 0; return {nextNode: () => list[i++] || null}; },
};
console.log(JSON.stringify(run(44).small.map(s => s.split(' ')[0])));
"""


class TouchTargetLinkTests(unittest.TestCase):
    STANDALONE = ["a#in-nav", "a#alone", "a#beside", "a#listed", "a#next-to-block", "a#after-br"]

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_only_links_inside_running_text_are_exempt(self):
        r = subprocess.run(["node", "-e", _DOM_JS], input=ui_check._PAGE_SCRIPT, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertEqual(json.loads(r.stdout), self.STANDALONE)

    @unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is not installed")
    def test_standalone_nav_link_in_a_real_browser(self):
        html = ('<nav><a id="n" href="/h">?</a></nav><p>Read <a id="t" href="/d">?</a> first.</p>'
                '<div>Account<br><a id="b" href="/help">?</a></div>')
        try:
            browser = ui_check.PlaywrightBrowser()
        except ui_check.UiCannotRun as exc:
            self.skipTest(str(exc))
        try:
            rep = browser.inspect("data:text/html," + html, 390, 844, 44)
        finally:
            browser.close()
        self.assertEqual([s.split(" ")[0] for s in rep.small_targets], ["a#n", "a#b"])


if __name__ == "__main__":
    unittest.main()
