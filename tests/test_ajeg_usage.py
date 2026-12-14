# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""Token and cost records for the agy, grok and codex model steps."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))

from ajeg.runner import ModelRunner, ProcResult, parse_agy_json, parse_codex_tokens, parse_grok_json
from ajeg.transcript import RunTranscript

AGY_USAGE = {"input_tokens": 15416, "output_tokens": 226, "thinking_tokens": 224, "cache_read_tokens": 0, "total_tokens": 15642}
AGY_OUT = json.dumps(
    {"conversation_id": "x", "status": "SUCCESS", "response": "ok\n", "duration_seconds": 6.2, "num_turns": 1, "usage": AGY_USAGE},
    separators=(",", ":"),
)
GROK_USAGE = {"input_tokens": 30000, "output_tokens": 400, "reasoning_tokens": 21, "total_tokens": 30421}
GROK_OUT = json.dumps({"type": "result", "result": "ok", "usage": GROK_USAGE, "total_cost_usd": 0.01996684}, indent=2)


class ParserTests(unittest.TestCase):
    def test_agy_real_shape(self) -> None:
        self.assertEqual(parse_agy_json(AGY_OUT), ("ok", 15642, 0.0, AGY_USAGE))

    def test_agy_with_log_noise(self) -> None:
        raw = 'warming up {not json}\n{"level":"info"}\n' + AGY_OUT + "\n"
        self.assertEqual(parse_agy_json(raw), ("ok", 15642, 0.0, AGY_USAGE))

    def test_agy_without_total(self) -> None:
        raw = json.dumps({"response": "ok", "usage": {"input_tokens": 10, "output_tokens": 2, "thinking_tokens": 3}})
        self.assertEqual(parse_agy_json(raw)[1], 15)

    def test_agy_plain_text(self) -> None:
        self.assertEqual(parse_agy_json("  just words\n"), ("just words", 0, 0.0, {}))

    def test_grok_pretty_printed(self) -> None:
        self.assertEqual(parse_grok_json("log line\n" + GROK_OUT + "\n"), ("ok", 30421, 0.01996684, GROK_USAGE))

    def test_grok_without_total(self) -> None:
        raw = json.dumps({"result": "ok", "usage": {"input_tokens": 10, "output_tokens": 2, "reasoning_tokens": 3}})
        self.assertEqual(parse_grok_json(raw)[1:3], (15, 0.0))

    def test_grok_plain_text(self) -> None:
        self.assertEqual(parse_grok_json("done\n"), ("done", 0, 0.0, {}))

    def test_codex_tokens(self) -> None:
        self.assertEqual(parse_codex_tokens("tokens used\n13.218"), 13218)
        self.assertEqual(parse_codex_tokens("tokens used\n1,234,567\n"), 1234567)
        self.assertEqual(parse_codex_tokens("tokens used\n100\nmore\ntokens used\n250\nok"), 250)
        self.assertEqual(parse_codex_tokens("no count here"), 0)


class StepRecordTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        env = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.dir / "state")})
        env.start()
        self.addCleanup(env.stop)

    def _run(self, entry: str, output: str, mode: str):
        cmds: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            cmds.append(cmd)
            return ProcResult(exit_code=0, output=output, duration_s=0.1)

        tr = RunTranscript("test", project="p", run_dir=self.dir / f"run-{entry.split(':')[0]}-{mode}")
        with mock.patch("ajeg.runner.run_bounded_proc", side_effect=fake_run):
            res = ModelRunner(tr).invoke(label="check", entry=entry, prompt="hi", cwd=self.dir, mode=mode)
        return cmds[0], res, tr

    def _assert_json_flag(self, cmd: list[str]) -> None:
        self.assertEqual(cmd[cmd.index("--output-format") + 1], "json")

    def test_agy_read_and_write(self) -> None:
        for mode in ("read", "write"):
            cmd, res, tr = self._run("agy:default", AGY_OUT, mode)
            self._assert_json_flag(cmd)
            self.assertEqual((res.status, res.text, res.tokens), ("ok", "ok", 15642))
            self.assertEqual(tr.steps[0]["usage"], AGY_USAGE)
            self.assertEqual(tr.totals()["total_tokens"], 15642)

    def test_grok_write(self) -> None:
        cmd, res, tr = self._run("grok:default", GROK_OUT, "write")
        self._assert_json_flag(cmd)
        self.assertEqual((res.text, res.tokens, res.cost_usd), ("ok", 30421, 0.01996684))
        self.assertEqual(tr.steps[0]["usage"], GROK_USAGE)
        self.assertEqual(tr.totals()["cost_usd"], 0.019967)

    def test_codex_tokens_reach_totals_and_devlog(self) -> None:
        _, res, tr = self._run("codex:default", "answer\ntokens used\n13.218\n", "read")
        self.assertEqual(res.tokens, 13218)
        self.assertNotIn("usage", tr.steps[0])
        devlog = self.dir / "DEVLOG.md"
        devlog.write_text("# log\n", encoding="utf-8")
        self.assertTrue(tr.append_devlog_cost(devlog))
        line = devlog.read_text(encoding="utf-8")
        self.assertIn("· tokens 13218 ·", line)
        self.assertIn("top: check 13218", line)


if __name__ == "__main__":
    unittest.main()
