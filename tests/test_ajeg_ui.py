# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ajeg import cli
from ajeg.config import ConfigError
from ajeg.ui_check import (
    PageReport, PlaywrightBrowser, UiCannotRun, UiSettings, findings_for, parse_ui_config, route_slug, touches_ui,
)
from ajeg.verify import run_verify
from test_ajeg_steps import _init_git


class FakeBrowser:
    """Stands in for Playwright: returns one scripted report per (route, width)."""

    def __init__(self, reports=None, default=None):
        self.reports = reports or {}
        self.default = default or PageReport(screenshot=b"PNG")
        self.calls = []
        self.closed = False

    def inspect(self, url, width, height, touch_threshold):
        self.calls.append((url, width, touch_threshold))
        rep = self.reports.get((url.split("://", 1)[1].split("/", 1)[1], width), self.default)
        return PageReport(**{**rep.__dict__, "viewport_width": width, "scroll_width": rep.scroll_width or width, "final_url": rep.final_url or url})

    def close(self):
        self.closed = True


UI_CFG = {"url": "http://localhost:3999", "routes": ["/", "/settings"]}


class UiConfigTests(unittest.TestCase):
    def test_missing_pieces_cannot_run(self):
        self.assertIsNone(parse_ui_config(None)[0])
        self.assertIn("url", parse_ui_config({"routes": ["/"]})[1])
        self.assertIn("routes", parse_ui_config({"url": "http://x.test"})[1])
        self.assertIn("routes", parse_ui_config({"url": "http://x.test", "routes": []})[1])

    def test_bad_values_are_config_errors(self):
        for bad in (
            {"url": "ftp://x", "routes": ["/"]},
            {"url": "http://x.test", "routes": ["about"]},
            {"url": "http://x.test", "routes": ["//evil.test/"]},
            {"url": "http://x.test", "routes": ["/"], "touchTarget": 30},
            {"url": "http://x.test", "routes": ["/"], "touchTarget": True},
        ):
            with self.assertRaises(ConfigError, msg=str(bad)):
                parse_ui_config(bad)
        with self.assertRaises(ConfigError):
            parse_ui_config("nope")

    def test_defaults_and_24(self):
        s, _ = parse_ui_config({"url": "http://x.test", "routes": ["/", "/", "/a"]})
        self.assertEqual((s.touch_target, s.routes), (44, ["/", "/a"]))
        s24, _ = parse_ui_config({"url": "http://x.test", "routes": ["/"], "touchTarget": 24})
        self.assertEqual(s24.touch_target, 24)


class FindingsTests(unittest.TestCase):
    def test_every_kind_at_mobile(self):
        rep = PageReport(console_errors=["boom"], page_errors=["TypeError"], failed_requests=["GET /x"], http_errors=["500 GET /api"],
                         scroll_width=500, viewport_width=390, small_targets=["button 20x20"])
        kinds = sorted(f["kind"] for f in findings_for(rep, width=390, threshold=44))
        self.assertEqual(kinds, ["console_error", "failed_request", "http_error", "overflow", "page_error", "small_touch_target"])

    def test_narrow_reference_checks_overflow_only(self):
        rep = PageReport(console_errors=["boom"], small_targets=["a"], scroll_width=330, viewport_width=320)
        self.assertEqual([f["kind"] for f in findings_for(rep, width=320, threshold=44)], ["overflow"])

    def test_touch_targets_at_every_size_but_narrow_and_tolerance(self):
        rep = PageReport(small_targets=["button 10x10"], scroll_width=1281, viewport_width=1280)
        self.assertEqual(len(findings_for(rep, width=1280, threshold=44)), 1)
        self.assertEqual(findings_for(PageReport(small_targets=["a"], scroll_width=320, viewport_width=320), width=320, threshold=44), [])
        self.assertEqual(len(findings_for(rep, width=768, threshold=44)), 1)
        self.assertEqual(len(findings_for(PageReport(scroll_width=1282, viewport_width=1280), width=1280, threshold=44)), 1)

    def test_helpers(self):
        self.assertEqual(route_slug("/"), "home")
        self.assertEqual(route_slug("/a/b?c=1"), "a-b-c-1")
        self.assertTrue(touches_ui(["src/App.tsx"]))
        self.assertTrue(touches_ui(["x/page.php"], ["x/*.php"]))
        self.assertFalse(touches_ui(["app.py", "README.md"]))


class VerifyUiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name).resolve()
        self.repo = self.dir / "repo"
        self.repo.mkdir()
        _init_git(self.repo)
        cfg_dir = self.dir / "cfg"
        cfg_dir.mkdir(mode=0o700)
        old = {k: os.environ.get(k) for k in ("BUILD_KIT_CONFIG_DIR", "BUILD_KIT_SETTINGS", "AJEG_STATE_DIR")}
        os.environ.update(BUILD_KIT_CONFIG_DIR=str(cfg_dir), BUILD_KIT_SETTINGS=str(cfg_dir / "settings.json"), AJEG_STATE_DIR=str(self.dir / "state"))
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in old.items()])

    def _cfg(self, ui):
        (self.repo / ".build-kit.json").write_text(json.dumps({"verify": {"ui": ui}} if ui is not None else {}))

    def _verify(self, browser=None, **kw):
        args = dict(repo=str(self.repo), item="x", full_cmd="true", skip_walk=True, trust_config=True)
        args.update(kw)
        if browser is not None:
            args["ui_browser_factory"] = lambda: browser
        return run_verify(**args)

    def test_clean_run_keeps_screenshots_and_threshold(self):
        self._cfg({**UI_CFG, "touchTarget": 24})
        fb = FakeBrowser()
        res = self._verify(fb, ui=True)
        self.assertEqual(res["status"], "VERIFIED")
        self.assertTrue(fb.closed)
        self.assertEqual(res["ui"]["touch_target_px"], 24)
        self.assertEqual(res["ui"]["sizes"], [390, 768, 1280, 320])
        run = Path(res["run_dir"])
        shots = sorted(p.name for p in run.glob("ui-*.png"))
        self.assertEqual(len(shots), 2 * 4)
        self.assertIn("ui-home-390.png", shots)
        self.assertIn("ui-settings-320.png", shots)
        self.assertTrue((run / "ui-findings.json").is_file())
        # touch targets are asked for at every size but the 320 overflow reference; the app address joins the route
        self.assertIn(("http://localhost:3999/settings", 768, 24), fb.calls)
        self.assertIn(("http://localhost:3999/settings", 1280, 24), fb.calls)
        self.assertIn(("http://localhost:3999/settings", 320, None), fb.calls)
        self.assertEqual(cli.exit_code_for("verify", res), 0)
        self.assertIn("Screen check", Path(res["report"]).read_text())

    def test_findings_fail_with_exit_1_by_route_and_size(self):
        self._cfg(UI_CFG)
        bad = PageReport(console_errors=["x is not defined"], small_targets=["button 20x20"])
        fb = FakeBrowser({("settings", 390): bad})
        res = self._verify(fb, ui=True)
        self.assertEqual(res["status"], "UI_FAILED")
        self.assertEqual(cli.exit_code_for("verify", res), 1)
        hit = [(r["route"], r["width"], f["kind"]) for r in res["ui"]["results"] for f in r["findings"]]
        self.assertEqual(sorted(hit), [("/settings", 390, "console_error"), ("/settings", 390, "small_touch_target")])

    def test_playwright_missing_exits_2(self):
        self._cfg(UI_CFG)
        with mock.patch.dict(sys.modules, {"playwright": None, "playwright.sync_api": None}):
            res = self._verify(ui=True)
        self.assertEqual(res["status"], "CANNOT_RUN")
        self.assertIn("Playwright is not installed", res["ui"]["reason"])
        self.assertEqual(cli.exit_code_for("verify", res), 2)
        self.assertTrue((Path(res["run_dir"]) / "run.json").is_file())

    def test_missing_url_or_routes_exits_2(self):
        for ui in (None, {"routes": ["/"]}, {"url": "http://localhost:3999", "routes": []}):
            self._cfg(ui)
            res = self._verify(FakeBrowser(), ui=True)
            self.assertEqual(res["status"], "CANNOT_RUN", msg=str(ui))
            self.assertFalse(res["ui"]["ran"])
            self.assertEqual(cli.exit_code_for("verify", res), 2)

    def test_browser_that_cannot_open_the_app_exits_2(self):
        self._cfg(UI_CFG)

        class Down(FakeBrowser):
            def inspect(self, *a):
                raise UiCannotRun("could not open http://localhost:3999/: connection refused")

        res = self._verify(Down(), ui=True)
        self.assertEqual(res["status"], "CANNOT_RUN")
        self.assertIn("connection refused", res["ui"]["reason"])

    def test_runs_on_its_own_when_the_change_touches_ui_files(self):
        self._cfg(UI_CFG)
        fb = FakeBrowser()
        plain = self._verify(fb)  # nothing UI changed: skipped, not failed
        self.assertNotIn("ui", plain)
        self.assertEqual(fb.calls, [])
        (self.repo / "index.html").write_text("<p>hi</p>")
        auto = self._verify(fb)
        self.assertEqual(auto["status"], "VERIFIED")
        self.assertTrue(auto["ui"]["auto"])
        self.assertTrue(fb.calls)

    def test_automatic_run_that_cannot_run_fails(self):
        self._cfg({"routes": ["/"]})
        (self.repo / "style.css").write_text("a{}")
        res = self._verify(FakeBrowser())
        self.assertEqual(res["status"], "CANNOT_RUN")
        self.assertTrue(res["ui"]["auto"])
        self.assertEqual(cli.exit_code_for("verify", res), 2)

    def test_committed_ui_change_is_seen_from_the_branch_point(self):
        import subprocess
        env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@e.st", GIT_COMMITTER_NAME="T", GIT_COMMITTER_EMAIL="t@e.st")
        g = lambda *a: subprocess.run(["git", "-C", str(self.repo), *a], check=True, env=env, capture_output=True)
        g("branch", "-M", "main")
        g("checkout", "-q", "-b", "feature")
        (self.repo / "page.vue").write_text("<template/>")
        g("add", "-A")
        g("commit", "-q", "-m", "ui")
        self._cfg(UI_CFG)
        res = self._verify(FakeBrowser())
        self.assertTrue(res["ui"]["auto"])

    def test_option_like_or_unknown_base_is_not_passed_to_git(self):
        from ajeg.ui_check import changed_files
        for bad in ("--output=leak.txt", "-p", "no-such-ref"):
            self.assertIsNone(changed_files(self.repo, bad))
        self.assertFalse((self.repo / "leak.txt").exists())
        self.assertIsNotNone(changed_files(self.repo, "HEAD"))

    def test_untrusted_repo_config_is_refused(self):
        self._cfg(UI_CFG)
        res = self._verify(FakeBrowser(), ui=True, trust_config=False)
        self.assertEqual(res["status"], "CANNOT_RUN")
        self.assertIn("not approved", res["ui"]["reason"])
        self.assertEqual(cli.exit_code_for("verify", res), 2)
        self.assertTrue((Path(res["run_dir"]) / "run.json").is_file())
        self.assertIn("verify", (self.dir / "state" / "costs.jsonl").read_text())

    def test_touch_target_found_only_at_desktop_width_fails(self):
        self._cfg(UI_CFG)
        fb = FakeBrowser({("", 1280): PageReport(small_targets=["button 30x30"], screenshot=b"PNG")})
        res = self._verify(fb, ui=True)
        self.assertEqual(res["status"], "UI_FAILED")
        self.assertEqual([(r["width"], f["kind"]) for r in res["ui"]["results"] for f in r["findings"]], [(1280, "small_touch_target")])

    def test_routes_with_the_same_slug_keep_their_own_screenshots(self):
        self._cfg({**UI_CFG, "routes": ["/", "/home"]})
        res = self._verify(FakeBrowser(), ui=True)
        shots = {r["screenshot"] for r in res["ui"]["results"]}
        self.assertEqual(len(shots), 8)
        self.assertEqual(len(list(Path(res["run_dir"]).glob("ui-*.png"))), 8)

    def test_bad_ui_base_exits_2_instead_of_passing(self):
        self._cfg({**UI_CFG, "base": "no-such-ref"})
        (self.repo / "style.css").write_text("a{}")
        fb = FakeBrowser()
        res = self._verify(fb)
        self.assertEqual(res["status"], "CANNOT_RUN")
        self.assertIn("could not read which files changed", res["ui"]["reason"])
        self.assertEqual(cli.exit_code_for("verify", res), 2)
        res2 = self._verify(fb, ui_base="no-such-ref")
        self.assertEqual(cli.exit_code_for("verify", res2), 2)
        self.assertEqual(fb.calls, [])

    def test_invalid_touch_target_finishes_with_a_receipt_and_exit_2(self):
        self._cfg({**UI_CFG, "touchTarget": 30})
        res = self._verify(FakeBrowser(), ui=True)
        self.assertEqual(res["status"], "CANNOT_RUN")
        self.assertIn("touchTarget", res["ui"]["reason"])
        self.assertEqual(cli.exit_code_for("verify", res), 2)
        self.assertEqual(json.loads((Path(res["run_dir"]) / "run.json").read_text())["status"], "CANNOT_RUN")
        self.assertIn("verify", (self.dir / "state" / "costs.jsonl").read_text())

    def test_app_that_answers_404_at_its_base_address_is_up(self):
        import http.server, threading
        from ajeg.verify import _wait_url

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(404 if self.path == "/" else 200)
                self.end_headers()

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.assertEqual(_wait_url(f"http://127.0.0.1:{srv.server_port}/", timeout_s=5, any_answer=True), (True, None))
        # the walk-page check stays strict: a missing page is not ready
        self.assertEqual(_wait_url(f"http://127.0.0.1:{srv.server_port}/", timeout_s=1), (False, None))

    def test_unapproved_command_and_ui_config_ends_with_a_receipt_and_exit_2(self):
        (self.repo / ".build-kit.json").write_text(json.dumps({"verify": {"fullCmd": "touch ran.txt", "ui": UI_CFG}}))
        fb = FakeBrowser()
        res = run_verify(repo=str(self.repo), item="x", skip_walk=True, ui=True, ui_browser_factory=lambda: fb)
        self.assertEqual(res["status"], "CANNOT_RUN")
        self.assertEqual(cli.exit_code_for("verify", res), 2)
        self.assertFalse((self.repo / "ran.txt").exists())
        self.assertEqual(fb.calls, [])
        self.assertEqual(json.loads((Path(res["run_dir"]) / "run.json").read_text())["status"], "CANNOT_RUN")
        self.assertIn("verify", (self.dir / "state" / "costs.jsonl").read_text())

    def test_malformed_url_is_a_config_error_with_a_receipt(self):
        self._cfg({**UI_CFG, "url": "http://[::1:3000"})
        res = self._verify(FakeBrowser(), ui=True)
        self.assertEqual(res["status"], "CANNOT_RUN")
        self.assertIn("verify.ui.url", res["ui"]["reason"])
        self.assertEqual(cli.exit_code_for("verify", res), 2)
        self.assertEqual(json.loads((Path(res["run_dir"]) / "run.json").read_text())["status"], "CANNOT_RUN")

    def test_start_command_that_dies_exits_2(self):
        self._cfg({**UI_CFG, "startCmd": "exit 3"})
        res = self._verify(FakeBrowser(), ui=True)
        self.assertEqual(res["status"], "CANNOT_RUN")
        self.assertIn("status 3", res["ui"]["reason"])

    def test_failed_tests_do_not_reach_the_screen_check(self):
        self._cfg(UI_CFG)
        fb = FakeBrowser()
        with mock.patch("ajeg.verify._wait_url", return_value=(True, None)):  # the app is up
            res = self._verify(fb, ui=True, full_cmd="false")
        self.assertEqual(res["status"], "VERIFY_FAILED")
        self.assertEqual(fb.calls, [])

    def test_run_writes_a_cost_line(self):
        self._cfg(UI_CFG)
        self._verify(FakeBrowser(), ui=True)
        ledger = self.dir / "state" / "costs.jsonl"
        self.assertIn("verify", ledger.read_text())


class PlaywrightDriverTests(unittest.TestCase):
    """The real driver, against a stand-in Playwright, so the listeners and the page script are exercised."""

    def _fake_playwright(self, goto_error=None):
        handlers = {}

        class Msg:
            type, text = "error", "bad thing"

        class Req:
            method, url, failure = "GET", "http://a.test/x.js", "net::ERR_FAILED"

        class Resp:
            status, url = 404, "http://a.test/gone"
            request = types.SimpleNamespace(method="GET")

        class Page:
            def on(self, name, fn):
                handlers[name] = fn

            def goto(self, url, **kw):
                self.url = url
                if goto_error and "RESPONSE_CODE" in goto_error:
                    handlers["response"](Resp())
                if goto_error:
                    raise RuntimeError(goto_error)
                handlers["console"](Msg())
                handlers["pageerror"](Exception("uncaught"))
                handlers["requestfailed"](Req())
                handlers["response"](Resp())

            def wait_for_load_state(self, *a, **kw):
                pass

            def evaluate(self, script, arg):
                return {"scrollWidth": 500, "viewportWidth": 390, "small": ["button 10x10"]}

            def screenshot(self, **kw):
                return b"PNG"

        class Ctx:
            def new_page(self):
                return Page()

            def close(self):
                pass

        class Browser:
            def new_context(self, **kw):
                return Ctx()

            def close(self):
                pass

        class PW:
            chromium = types.SimpleNamespace(launch=lambda: Browser())

            def stop(self):
                pass

        mod = types.ModuleType("playwright.sync_api")
        mod.sync_playwright = lambda: types.SimpleNamespace(start=lambda: PW())
        return {"playwright": types.ModuleType("playwright"), "playwright.sync_api": mod}

    def test_listeners_and_page_script_feed_the_report(self):
        with mock.patch.dict(sys.modules, self._fake_playwright()):
            b = PlaywrightBrowser()
            rep = b.inspect("http://a.test/", 390, 844, 44)
            b.close()
        self.assertEqual(rep.console_errors, ["bad thing"])
        self.assertEqual(rep.page_errors, ["uncaught"])
        self.assertEqual(len(rep.failed_requests), 1)
        self.assertEqual(rep.http_errors, ["404 GET http://a.test/gone"])
        self.assertEqual((rep.scroll_width, rep.viewport_width, rep.small_targets, rep.screenshot), (500, 390, ["button 10x10"], b"PNG"))

    def test_unreachable_page_cannot_run(self):
        with mock.patch.dict(sys.modules, self._fake_playwright(goto_error="net::ERR_CONNECTION_REFUSED")):
            b = PlaywrightBrowser()
            with self.assertRaises(UiCannotRun):
                b.inspect("http://a.test/", 390, 844, 44)

    def test_an_empty_error_page_is_an_http_finding(self):
        with mock.patch.dict(sys.modules, self._fake_playwright(goto_error="net::ERR_HTTP_RESPONSE_CODE_FAILURE")):
            b = PlaywrightBrowser()
            rep = b.inspect("http://a.test/gone", 390, 844, 44)
        self.assertEqual((rep.http_errors, rep.final_url), (["404 GET http://a.test/gone"], "http://a.test/gone"))

    def test_browser_launch_failure_cannot_run(self):
        mods = self._fake_playwright()

        def boom():
            raise RuntimeError("Executable doesn't exist")

        mods["playwright.sync_api"].sync_playwright = lambda: types.SimpleNamespace(start=lambda: types.SimpleNamespace(
            chromium=types.SimpleNamespace(launch=boom), stop=lambda: None))
        with mock.patch.dict(sys.modules, mods):
            with self.assertRaises(UiCannotRun):
                PlaywrightBrowser()


if __name__ == "__main__":
    unittest.main()
