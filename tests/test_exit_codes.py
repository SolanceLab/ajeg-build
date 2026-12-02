# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parents[1] / "plugin"))
from ajeg import cli
from ajeg.transcript import ReceiptError, RunTranscript, receipt_failures, reset_receipt_failures


class ExitCodeTests(unittest.TestCase):
    def test_three_way_mapping_for_new_commands(self):
        for cmd in ("review", "clarify"):
            self.assertEqual(cli.exit_code_for(cmd, {"status": "OK"}), 0)
            self.assertEqual(cli.exit_code_for(cmd, {"status": "FIX"}), 1)
            self.assertEqual(cli.exit_code_for(cmd, {"status": "CANNOT_RUN"}), 2)
            self.assertEqual(cli.exit_code_for(cmd, {"status": "UNAVAILABLE_REVIEWER"}), 2)

    def test_older_steps_keep_exit_1(self):
        self.assertEqual(cli.exit_code_for("prep", {"status": "UNREVIEWED"}), 1)
        self.assertEqual(cli.exit_code_for("verify", {"status": "RED"}), 1)
        self.assertEqual(cli.exit_code_for("verify", {"status": "VERIFIED"}), 0)


class ReceiptFailureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        reset_receipt_failures()
        self.addCleanup(reset_receipt_failures)

    def test_ledger_write_failure_is_recorded(self):
        state = Path(self.tmp.name) / "state"
        state.mkdir()
        (state / "costs.jsonl").mkdir()  # cannot be opened as a file
        with mock.patch.dict(os.environ, {"AJEG_STATE_DIR": str(state)}):
            t = RunTranscript("verify", "p", run_dir=Path(self.tmp.name) / "run")
            t.finish("OK")
        self.assertEqual(len(receipt_failures()), 1)
        self.assertIn("cost line", receipt_failures()[0])

    def test_transcript_write_failure_raises(self):
        with mock.patch.dict(os.environ, {"AJEG_STATE_DIR": self.tmp.name}):
            t = RunTranscript("verify", "p", run_dir=Path(self.tmp.name) / "run")
            t.events_path = Path(self.tmp.name) / "missing-dir" / "events.jsonl"
            with self.assertRaises(ReceiptError):
                t.event("x")

    def test_cli_exits_2_when_receipt_fails(self):
        def fake_verify(*a, **k):
            from ajeg import transcript
            transcript._RECEIPT_FAILURES.append("could not write the cost line")
            return {"status": "VERIFIED"}

        with mock.patch.object(cli, "run_verify", fake_verify):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(["verify", "--repo", self.tmp.name, "--item", "x"])
        self.assertEqual(code, 2)
        self.assertIn("receipt_error", out.getvalue())

    def test_cli_exits_2_on_receipt_error(self):
        with mock.patch.object(cli, "run_verify", side_effect=ReceiptError("disk full")):
            out = io.StringIO()
            with redirect_stdout(out):
                code = cli.main(["verify", "--repo", self.tmp.name, "--item", "x"])
        self.assertEqual(code, 2)
        self.assertIn("RECEIPT_ERROR", out.getvalue())

    def test_first_run_json_write_failure_is_receipt_error(self):
        with mock.patch.dict(os.environ, {"AJEG_STATE_DIR": self.tmp.name}):
            with mock.patch("ajeg.transcript.atomic_write_text", side_effect=OSError("disk full")):
                with self.assertRaises(ReceiptError):
                    RunTranscript("verify", "p", run_dir=Path(self.tmp.name) / "run")

    def test_record_step_write_failure_is_receipt_error(self):
        with mock.patch.dict(os.environ, {"AJEG_STATE_DIR": self.tmp.name}):
            t = RunTranscript("verify", "p", run_dir=Path(self.tmp.name) / "run")
            with mock.patch("ajeg.transcript.atomic_write_text", side_effect=OSError("disk full")):
                with self.assertRaises(ReceiptError):
                    t.record_step(label="a", provider="claude", model="m", status="ok", duration_s=1, exit_code=0)

    def test_file_as_run_dir_is_receipt_error(self):
        f = Path(self.tmp.name) / "afile"
        f.write_text("x")
        with mock.patch.dict(os.environ, {"AJEG_STATE_DIR": self.tmp.name}):
            with self.assertRaises(ReceiptError):
                RunTranscript("verify", "p", run_dir=f)

    def test_recorded_ledger_failure_wins_over_later_error(self):
        def fake_verify(*a, **k):
            from ajeg import transcript
            transcript._RECEIPT_FAILURES.append("could not write the cost line")
            raise OSError("report write failed")

        with mock.patch.object(cli, "run_verify", fake_verify):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(["verify", "--repo", self.tmp.name, "--item", "x"])
        self.assertEqual(code, 2)
        self.assertIn("receipt_error", out.getvalue())


if __name__ == "__main__":
    unittest.main()
