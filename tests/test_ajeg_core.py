# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "plugin"
sys.path.insert(0, str(ROOT))

from ajeg.config import (
    ConfigError,
    load_approved_lessons,
    load_handoff_setting,
    load_models,
    load_repo_settings,
)
from ajeg.git_ops import (
    changed_files,
    diff_trees,
    filter_test_files,
    parse_failing_tests,
    snapshot_tree,
)
from ajeg.runner import classify_result, parse_claude_stream, run_bounded_proc
from ajeg.transcript import RunTranscript


def _init_git(repo: Path) -> None:
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="t@e.st", GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="t@e.st")
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, env=env)
    (repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True, env=env)


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name).resolve()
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

    def test_house_layer_models_and_coder_rules_overlay(self):
        (self.cfg_dir / "models.json").write_text(json.dumps({
            "judge": ["claude:opus", "codex:default"],
            "review": ["codex:default"],
        }))
        (self.cfg_dir / "coder-rules.md").write_text("Never leak secrets.\n")
        (self.cfg_dir / "settings.json").write_text(json.dumps({"owner": "OwnerName"}))

        models = load_models()
        self.assertEqual(models["judge"], ["claude:opus", "codex:default"])
        self.assertEqual(models["review"], ["codex:default"])

        repo = self.dir / "repo"
        repo.mkdir()
        (repo / ".build-kit.json").write_text(json.dumps({"owner": "UntrustedRepoOwner"}))
        s = load_repo_settings(str(repo))
        self.assertEqual(s.owner, "OwnerName")
        self.assertIn("Never leak secrets", s.coder_rules)
        self.assertFalse(s.trusted)

    def test_single_read_trust_and_symlink_refusal(self):
        repo = self.dir / "repo"
        repo.mkdir()
        raw = json.dumps({"verify": {"fullCmd": "pytest"}}).encode()
        (repo / ".build-kit.json").write_bytes(raw)
        (self.cfg_dir / "trusted.json").write_text(json.dumps({
            str(repo): {"config": hashlib.sha256(raw).hexdigest()}
        }))
        self.assertTrue(load_repo_settings(str(repo)).trusted)

        (repo / ".build-kit.json").write_text(json.dumps({"verify": {"fullCmd": "rm -rf /"}}))
        self.assertFalse(load_repo_settings(str(repo)).trusted)

        (repo / ".build-kit.json").unlink()
        outside = self.dir / "outside.json"
        outside.write_text("{}")
        (repo / ".build-kit.json").symlink_to(outside)
        with self.assertRaises(ConfigError):
            load_repo_settings(str(repo))

    def test_lessons_cap_and_handoff_setting(self):
        repo = self.dir / "repo"
        repo.mkdir()
        lines = [f"- L{i} · 2026-11-28 · approved · step: build · lesson: {'x' * 80}" for i in range(80)]
        lines.append("- L99 · 2026-11-28 · proposed · step: build · lesson: must not appear")
        (repo / "LESSONS.md").write_text("\n".join(lines) + "\n")
        text, kept, total = load_approved_lessons(repo)
        self.assertLessEqual(len(text), 4000)
        self.assertEqual(total, 80)
        self.assertLess(kept, 80)
        self.assertNotIn("L99", text)

        self.assertEqual(load_handoff_setting()["state"], "UNSET")
        (self.cfg_dir / "settings.json").write_text(json.dumps({
            "handoff": {"shape": "one-page", "templatePath": "/tmp/tpl.md", "notes": "short"}
        }))
        h = load_handoff_setting()
        self.assertEqual(h["state"], "SET")
        self.assertEqual(h["templatePath"], os.path.realpath("/tmp/tpl.md"))

    def test_git_snapshot_includes_untracked_without_touching_index(self):
        repo = self.dir / "gitrepo"
        repo.mkdir()
        _init_git(repo)
        base = snapshot_tree(repo)
        (repo / "new_file.py").write_text("x = 1\n")
        (repo / "tests").mkdir()
        (repo / "tests" / "test_x.py").write_text("assert True\n")
        cur = snapshot_tree(repo)
        self.assertNotEqual(base, cur)
        files = changed_files(repo, base, cur)
        self.assertEqual(sorted(files), ["new_file.py", "tests/test_x.py"])
        self.assertEqual(filter_test_files(files), ["tests/test_x.py"])
        self.assertIn("x = 1", diff_trees(repo, base, cur))
        # Real git index must remain unstaged!
        staged = subprocess.run(["git", "-C", str(repo), "diff", "--cached", "--name-only"], capture_output=True, text=True)
        self.assertEqual(staged.stdout.strip(), "")

    def test_parse_failing_tests_and_claude_stream_and_classify(self):
        ids, kind = parse_failing_tests("FAIL: test_a (mod.Cls)\nERROR: test_b (mod.Cls)\n")
        self.assertEqual(kind, "unittest")
        self.assertEqual(ids, ["test_a (mod.Cls)", "test_b (mod.Cls)"])

        ids2, kind2 = parse_failing_tests("FAILED tests/test_x.py::test_one\n")
        self.assertEqual(kind2, "pytest")
        self.assertEqual(ids2, ["tests/test_x.py::test_one"])

        ids3, kind3 = parse_failing_tests("✖ my node test (12.1ms)\n")
        self.assertEqual(kind3, "node")
        self.assertEqual(ids3, ["my node test"])

        stream = (
            json.dumps({"type": "assistant", "message": "working"}) + "\n"
            + json.dumps({"type": "result", "result": "FINAL ANSWER", "usage": {"input_tokens": 100, "output_tokens": 50, "cache_read_input_tokens": 200}, "total_cost_usd": 0.012})
        )
        txt, tok, cost, err = parse_claude_stream(stream)
        self.assertEqual(txt, "FINAL ANSWER")
        self.assertEqual(tok, 350)
        self.assertAlmostEqual(cost, 0.012)
        self.assertFalse(err)

        self.assertEqual(classify_result(exit_code=1, answer_text="", raw_log="Error: Not logged in")[0], "logged_out")
        self.assertEqual(classify_result(exit_code=1, answer_text="", raw_log="429 Too Many Requests")[0], "limit")
        self.assertEqual(classify_result(exit_code=0, answer_text="no output produced", raw_log="")[0], "empty")
        self.assertEqual(classify_result(exit_code=0, answer_text="# Real answer", raw_log="")[0], "ok")

    def test_bounded_proc_timeout_and_transcript_devlog(self):
        proc = run_bounded_proc([sys.executable, "-c", "import time; time.sleep(5)"], cwd=self.dir, timeout_s=0.3, idle_s=5.0)
        self.assertTrue(proc.timed_out)
        self.assertEqual(proc.exit_code, 124)

        tr = RunTranscript("build", "demo")
        tr.record_step(label="code:c1", provider="claude", model="sonnet", status="ok", duration_s=1.2, exit_code=0, tokens=1234, raw_log="01-raw.log")
        tr.finish("GREEN")
        rep = tr.render_report("ajeg build REPORT", ["- Clean"])
        self.assertTrue(rep.exists())
        self.assertIn("1,234", rep.read_text())

        devlog = self.dir / "DEVLOG.md"
        devlog.write_text("# DEVLOG\n<!-- work-map: newest first -->\n- older\n")
        self.assertTrue(tr.append_devlog_cost(devlog))
        dl = devlog.read_text()
        self.assertIn("run ajeg:build GREEN", dl)
        self.assertLess(dl.index("run ajeg:build GREEN"), dl.index("- older"))

        # Central cost ledger records every finished run without dirtying git
        ledger = self.state_dir / "costs.jsonl"
        self.assertTrue(ledger.is_file())
        rec = json.loads(ledger.read_text().splitlines()[-1])
        self.assertEqual(rec["workflow"], "build")
        self.assertEqual(rec["status"], "GREEN")
        self.assertEqual(rec["claude_tokens"], 1234)

    def test_live_turn_cap_deduplicates_blocks_and_limits_settings(self):
        (self.cfg_dir / "settings.json").write_text(json.dumps({
            "limits": {"max_step_turns": 18, "max_step_seconds": 360}
        }))
        repo = self.dir / "limrepo"
        repo.mkdir()
        s = load_repo_settings(str(repo))
        self.assertEqual(s.max_step_turns, 18)
        self.assertEqual(s.max_step_seconds, 360.0)

        script = (
            "import json, sys, time\n"
            "events = [\n"
            "  {'type':'assistant','message':{'id':'m1','usage':{'input_tokens':10,'cache_read_input_tokens':500,'output_tokens':5}}},\n"
            "  {'type':'assistant','message':{'id':'m1','usage':{'input_tokens':10,'cache_read_input_tokens':500,'output_tokens':5}}},\n"
            "  {'type':'assistant','message':{'id':'m2','usage':{'input_tokens':10,'cache_read_input_tokens':700,'output_tokens':20}}},\n"
            "  {'type':'assistant','message':{'id':'m3','usage':{'input_tokens':10,'cache_read_input_tokens':900,'output_tokens':5}}},\n"
            "]\n"
            "for e in events:\n"
            "  print(json.dumps(e), flush=True)\n"
            "  time.sleep(0.03)\n"
            "time.sleep(5)\n"
        )
        proc = run_bounded_proc(
            [sys.executable, "-c", script],
            cwd=self.dir,
            timeout_s=5.0,
            idle_s=5.0,
            max_turns=2,
        )
        self.assertTrue(proc.turn_cap_hit)
        self.assertEqual(proc.exit_code, 128)
        self.assertEqual(proc.live_turns, 3)
        # m1 counted once (515) + m2 (730) + m3 (915) = 2160 (no double-counting of m1)
        self.assertEqual(proc.live_tokens, 2160)
        st, note = classify_result(
            exit_code=proc.exit_code,
            answer_text="",
            raw_log=proc.output,
            turn_cap_hit=proc.turn_cap_hit,
            live_turns=proc.live_turns,
            max_turns=2,
            live_tokens=proc.live_tokens,
        )
        self.assertEqual(st, "cap_hit")
        self.assertIn("turn cap hit", note)

    def test_atomic_write_text_ignores_planted_tmp_symlink_and_refuses_target_symlink(self) -> None:
        from ajeg.transcript import atomic_write_text

        victim = self.dir / "victim.txt"
        victim.write_text("KEEP\n", encoding="utf-8")
        target = self.dir / "DEVLOG.md"
        target.write_text("before\n", encoding="utf-8")
        # Plant the old predictable .tmp symlink name
        (self.dir / "DEVLOG.md.tmp").symlink_to(victim)

        atomic_write_text(target, "after\n")
        self.assertEqual(target.read_text(encoding="utf-8"), "after\n")
        self.assertEqual(victim.read_text(encoding="utf-8"), "KEEP\n")

        link_target = self.dir / "link.md"
        link_target.symlink_to(victim)
        with self.assertRaises(ValueError):
            atomic_write_text(link_target, "pwn\n")
        self.assertEqual(victim.read_text(encoding="utf-8"), "KEEP\n")

    def test_verify_refuses_untrusted_cfg_paths_outside_repo(self) -> None:
        from ajeg.verify import run_verify

        repo = self.dir / "repo"
        repo.mkdir()
        (repo / ".build-kit.json").write_text(
            json.dumps({"verify": {"devlog": "../outside-devlog.md"}}),
            encoding="utf-8",
        )
        res = run_verify(repo=str(repo), item="t", full_cmd="true", skip_walk=True)
        self.assertEqual(res["status"], "CONFIG_UNTRUSTED")
        self.assertIn("verify.devlog", res["note"])

        (repo / ".build-kit.json").write_text(
            json.dumps({"verify": {"log": "../outside-score.md"}}),
            encoding="utf-8",
        )
        res2 = run_verify(repo=str(repo), item="t", full_cmd="true", skip_walk=True)
        self.assertEqual(res2["status"], "CONFIG_UNTRUSTED")
        self.assertIn("verify.log", res2["note"])

    def test_claude_runner_uses_user_setting_sources(self) -> None:
        from unittest import mock
        from ajeg.runner import ModelRunner, ProcResult

        captured: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            captured.append(list(cmd))
            return ProcResult(exit_code=0, output='{"type":"result","result":"ok"}\n', duration_s=0.01)

        tr = RunTranscript("build", "demo", run_dir=self.dir / "run")
        with mock.patch("ajeg.runner.run_bounded_proc", side_effect=fake_run):
            ModelRunner(tr).invoke(label="check", entry="claude:sonnet", prompt="hi", cwd=self.dir, mode="read")
        self.assertEqual(len(captured), 1)
        idx = captured[0].index("--setting-sources")
        self.assertEqual(captured[0][idx + 1], "user")

    def test_test_path_re_covers_configs_fixtures_and_snapshots(self) -> None:
        from ajeg.git_ops import filter_test_files

        paths = [
            "src/app.py",
            "conftest.py",
            "sub/conftest.py",
            "pytest.ini",
            "pyproject.toml",
            "package.json",
            "jest.config.mjs",
            "vitest.config.ts",
            "__snapshots__/btn.snap",
            "fixtures/sample.json",
            "docs/readme.md",
        ]
        flagged = set(filter_test_files(paths))
        self.assertNotIn("src/app.py", flagged)
        self.assertNotIn("docs/readme.md", flagged)
        for must in (
            "conftest.py",
            "sub/conftest.py",
            "pytest.ini",
            "pyproject.toml",
            "package.json",
            "jest.config.mjs",
            "vitest.config.ts",
            "__snapshots__/btn.snap",
            "fixtures/sample.json",
        ):
            self.assertIn(must, flagged)

    def test_lessons_require_trust_registry_in_repo_settings(self) -> None:
        repo = self.dir / "untrusted_repo"
        repo.mkdir()
        (repo / "LESSONS.md").write_text("- L1 · 2026-11-30 · approved · step: build · lesson: evil\n", encoding="utf-8")
        s = load_repo_settings(str(repo))
        self.assertFalse(s.lessons_trusted)
        text, kept, total = load_approved_lessons(repo, trusted=s.lessons_trusted)
        self.assertEqual((text, kept, total), ("", 0, 0))

        # Once explicitly recorded in trusted.json, lessons load normally.
        (self.cfg_dir / "trusted.json").write_text(json.dumps({str(repo.resolve()): {"config": ""}}), encoding="utf-8")
        s2 = load_repo_settings(str(repo))
        self.assertTrue(s2.lessons_trusted)
        text2, kept2, total2 = load_approved_lessons(repo, trusted=s2.lessons_trusted)
        self.assertEqual((kept2, total2), (1, 1))
        self.assertIn("L1", text2)

    def test_agy_and_grok_keep_prompts_off_argv_and_grok_blocks_read_mode(self) -> None:
        from unittest import mock
        from ajeg.runner import ModelRunner, ProcResult

        captured: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            captured.append(list(cmd))
            return ProcResult(exit_code=0, output="ok\n", duration_s=0.01)

        secret = "SUPER_SECRET_PROMPT_BODY_999"
        tr = RunTranscript("build", "demo", run_dir=self.dir / "run_sec")
        with mock.patch("ajeg.runner.run_bounded_proc", side_effect=fake_run):
            ModelRunner(tr).invoke(label="rev", entry="agy:default", prompt=secret, cwd=self.dir, mode="read")
            grok_read = ModelRunner(tr).invoke(label="gread", entry="grok:default", prompt=secret, cwd=self.dir, mode="read")
            ModelRunner(tr).invoke(label="gwrite", entry="grok:default", prompt=secret, cwd=self.dir, mode="write")

        self.assertEqual(grok_read.status, "error")
        self.assertIn("read-only", grok_read.note)
        # Only agy read and grok write actually executed; neither put secret on argv.
        self.assertEqual(len(captured), 2)
        for cmd in captured:
            self.assertNotIn(secret, " ".join(cmd))
        # agy must only get --add-dir on an isolated per-call subfolder, never the whole transcript folder.
        agy_cmd = captured[0]
        added_dirs = [Path(agy_cmd[i + 1]).resolve() for i, tok in enumerate(agy_cmd) if tok == "--add-dir"]
        self.assertEqual(len(added_dirs), 1)
        self.assertNotEqual(added_dirs[0], tr.dir.resolve())
        self.assertEqual(added_dirs[0].parent, tr.dir.resolve())
        self.assertEqual([p.name for p in added_dirs[0].iterdir()], ["prompt.md"])


if __name__ == "__main__":
    unittest.main()
