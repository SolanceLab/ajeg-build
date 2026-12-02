# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugin"))
from ajeg import cli
from ajeg.review import rank_findings, run_review
from ajeg.runner import ModelResult
from ajeg.transcript import reset_receipt_failures

CLEAN = "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- none\n"
FIX = "VERDICT: FIX\n## Blocking\n- [MEDIUM] second point\n- [HIGH] the claim in section 2 is unsupported\n## Noted\n- [LOW] typo\n"
APPROVE = "VERDICT: APPROVE\n## Blocking\n- none\n## Noted\n- [LOW] tighten the opening\n"


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name).resolve()
        self.repo = self.dir / "repo"
        self.repo.mkdir()
        self.doc = self.dir / "essay.md"
        self.doc.write_text("# Essay\nA claim.\n", encoding="utf-8")
        (self.dir / "cfg").mkdir()
        self._old = {k: os.environ.get(k) for k in ("BUILD_KIT_CONFIG_DIR", "BUILD_KIT_SETTINGS", "AJEG_STATE_DIR")}
        os.environ["BUILD_KIT_CONFIG_DIR"] = str(self.dir / "cfg")
        os.environ["BUILD_KIT_SETTINGS"] = str(self.dir / "cfg" / "settings.json")
        os.environ["AJEG_STATE_DIR"] = str(self.dir / "state")
        reset_receipt_failures()
        self.addCleanup(self._restore)
        self.calls = []

    def _restore(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def invoker(self, replies):
        def fn(*, label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            self.calls.append((provider, prompt, mode))
            r = replies.get(provider, ("ok", CLEAN))
            return ModelResult(status=r[0], text=r[1], note="" if r[0] == "ok" else "boom", exit_code=0, duration_s=0.1)
        return fn

    def run_it(self, replies=None, **kw):
        args = dict(file=str(self.doc), brief="Persuade a sceptical reader", repo=str(self.repo), author_company="anthropic", run_dir=self.dir / "run", invoker=self.invoker(replies or {}))
        args.update(kw)
        return run_review(**args)

    def test_clean_review_records_hash_author_and_reviewer(self):
        res = self.run_it()
        self.assertEqual(res["status"], "OK")
        self.assertEqual(cli.exit_code_for("review", res), 0)
        self.assertEqual(res["file_sha256"], hashlib.sha256(self.doc.read_bytes()).hexdigest())
        self.assertEqual(res["author_company"], "anthropic")
        self.assertEqual(res["reviewer"], "codex:default")
        self.assertEqual(res["reviewer_company"], "openai")
        run = json.loads((self.dir / "run" / "run.json").read_text())
        self.assertEqual(run["meta"]["file_sha256"], res["file_sha256"])
        self.assertEqual(run["meta"]["author_company"], "anthropic")
        self.assertTrue((self.dir / "state" / "costs.jsonl").is_file())

    def test_reviewer_gets_whole_file_and_brief(self):
        self.run_it()
        prompt = self.calls[0][1]
        self.assertIn("A claim.", prompt)
        self.assertIn("Persuade a sceptical reader", prompt)
        self.assertEqual(self.calls[0][2], "read")

    def test_findings_ranked_and_exit_1(self):
        res = self.run_it({"codex": ("ok", FIX)})
        self.assertEqual(res["status"], "FIX")
        self.assertEqual([f["severity"] for f in res["findings"]], ["HIGH", "MEDIUM", "LOW"])
        self.assertEqual([f["rank"] for f in res["findings"]], [1, 2, 3])
        self.assertEqual(cli.exit_code_for("review", res), 1)

    def test_same_company_reviewer_is_never_used(self):
        res = self.run_it(author_company="openai")
        self.assertEqual({c[0] for c in self.calls}, {"agy"})
        self.assertEqual(res["reviewer_company"], "google")

    def test_no_different_company_reviewer_exits_2(self):
        res = self.run_it(reviewer=["claude:sonnet"], author_company="anthropic")
        self.assertEqual(res["status"], "UNAVAILABLE_REVIEWER")
        self.assertEqual(self.calls, [])
        self.assertEqual(cli.exit_code_for("review", res), 2)

    def test_all_reviewers_failing_exits_2_never_passes(self):
        res = self.run_it({"codex": ("error", ""), "agy": ("logged_out", "")})
        self.assertEqual(res["status"], "UNAVAILABLE_REVIEWER")
        self.assertEqual(cli.exit_code_for("review", res), 2)

    def test_falls_through_to_next_different_company_reviewer(self):
        res = self.run_it({"codex": ("error", ""), "agy": ("ok", CLEAN)})
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["reviewer"], "agy:default")

    def test_unparseable_reply_is_not_a_pass(self):
        res = self.run_it({"codex": ("ok", "looks fine"), "agy": ("ok", "great")})
        self.assertEqual(res["status"], "UNAVAILABLE_REVIEWER")

    def test_unknown_author_company_exits_2(self):
        res = self.run_it(author_company="")
        self.assertEqual(res["status"], "CANNOT_RUN")
        self.assertIn("--author-company", res["note"])
        self.assertEqual(self.calls, [])
        self.assertEqual(cli.exit_code_for("review", res), 2)

    def test_invalid_author_company_exits_2(self):
        self.assertEqual(self.run_it(author_company="nobody")["status"], "CANNOT_RUN")

    def test_provider_name_accepted_as_author(self):
        self.assertEqual(self.run_it(author_company="claude")["author_company"], "anthropic")

    def test_author_is_never_looked_up_from_run_records(self):
        prior = self.dir / "state" / "runs" / "repo" / "20260101-review-aa"
        prior.mkdir(parents=True)
        (prior / "run.json").write_text(json.dumps({"meta": {"file": str(self.doc), "file_sha256": self.sha(), "author_company": "openai"}}), encoding="utf-8")
        res = self.run_it(author_company="")
        self.assertEqual(res["status"], "CANNOT_RUN")
        self.assertEqual(self.calls, [])

    def test_author_record_flag_is_gone(self):
        with self.assertRaises(SystemExit):
            with redirect_stderr(io.StringIO()):
                cli.main(["review", str(self.doc), "--brief", "b", "--author-record", "x"])

    def sha(self, p=None):
        return hashlib.sha256(Path(p or self.doc).read_bytes()).hexdigest()

    def test_nonblocking_findings_exit_1_and_keep_labels(self):
        res = self.run_it({"codex": ("ok", APPROVE)})
        self.assertEqual(res["status"], "FIX")
        self.assertEqual(res["verdict"], "APPROVE")
        self.assertEqual([(f["severity"], f["blocking"]) for f in res["findings"]], [("LOW", False)])
        self.assertEqual(cli.exit_code_for("review", res), 1)

    def test_input_inside_run_dir_is_not_overwritten(self):
        report = self.dir / "run" / "REPORT.md"
        report.parent.mkdir()
        report.write_text("# original\n", encoding="utf-8")
        res = self.run_it(file=str(report))
        self.assertEqual(res["status"], "CANNOT_RUN")
        self.assertEqual(report.read_text(), "# original\n")
        self.assertNotEqual(Path(res["run_dir"]), report.parent)
        self.assertTrue((Path(res["run_dir"]) / "run.json").is_file())
        self.assertEqual(self.calls, [])

    def test_missing_file_empty_brief_binary_and_empty_file(self):
        self.assertEqual(self.run_it(file=str(self.dir / "gone.md"))["status"], "CANNOT_RUN")
        self.assertEqual(self.run_it(brief="  ")["status"], "CANNOT_RUN")
        blob = self.dir / "b.bin"
        blob.write_bytes(b"\xff\xfe\x00")
        self.assertEqual(self.run_it(file=str(blob))["status"], "CANNOT_RUN")
        empty = self.dir / "e.md"
        empty.write_text("\n")
        self.assertEqual(self.run_it(file=str(empty))["status"], "CANNOT_RUN")

    def test_oversize_file_is_refused_not_cut(self):
        big = self.dir / "big.md"
        big.write_text("x" * 200_001)
        self.assertEqual(self.run_it(file=str(big))["status"], "CANNOT_RUN")
        self.assertEqual(self.calls, [])

    def test_file_changed_during_review_exits_2(self):
        doc = self.doc

        def fn(*, label, provider, model, prompt, cwd, mode, prompt_path, raw_path):
            doc.write_text("changed", encoding="utf-8")
            return ModelResult(status="ok", text=APPROVE, note="", exit_code=0, duration_s=0.1)
        res = run_review(file=str(doc), brief="b", repo=str(self.repo), author_company="anthropic", run_dir=self.dir / "run", invoker=fn)
        self.assertEqual(res["status"], "CANNOT_RUN")

    def test_cannot_run_still_leaves_transcript_and_cost_line(self):
        self.run_it(author_company="")
        self.assertTrue((self.dir / "run" / "run.json").is_file())
        self.assertIn("review", (self.dir / "state" / "costs.jsonl").read_text())

    def test_rank_findings_blocking_never_low(self):
        out = rank_findings(["[LOW] odd"], ["fine"])
        self.assertEqual(out[0]["severity"], "MEDIUM")
        self.assertTrue(out[0]["blocking"])
        self.assertEqual(out[1]["severity"], "LOW")

    def _cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue()

    def test_cli_exits_2_without_author(self):
        code, out = self._cli(["review", str(self.doc), "--brief", "b", "--repo", str(self.repo), "--run-dir", str(self.dir / "r2")])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["status"], "CANNOT_RUN")

    def test_cli_bad_reviewer_entry_exits_2(self):
        code, _ = self._cli(["review", str(self.doc), "--brief", "b", "--author-company", "openai", "--reviewer", "bogus", "--repo", str(self.repo)])
        self.assertEqual(code, 2)

    def test_cli_missing_brief_file_exits_2(self):
        code, out = self._cli(["review", str(self.doc), "--brief", "@/nonexistent/brief.md", "--author-company", "openai", "--repo", str(self.repo), "--run-dir", str(self.dir / "r3")])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out)["status"], "CANNOT_RUN")
        self.assertTrue((self.dir / "r3" / "run.json").is_file())
        self.assertIn("review", (self.dir / "state" / "costs.jsonl").read_text())

    def test_cli_non_utf8_brief_exits_2_with_receipt(self):
        bad = self.dir / "brief.bin"
        bad.write_bytes(b"\xff\xfe\x00")
        code, out = self._cli(["review", str(self.doc), "--brief", f"@{bad}", "--author-company", "openai", "--repo", str(self.repo), "--run-dir", str(self.dir / "r4")])
        self.assertEqual(code, 2)
        self.assertTrue((self.dir / "r4" / "run.json").is_file())

    def test_brief_file_inside_run_dir_is_not_overwritten(self):
        run = self.dir / "r6"
        run.mkdir()
        brief = run / "REPORT.md"
        brief.write_text("persuade a sceptical reader\n", encoding="utf-8")
        code, out = self._cli(["review", str(self.doc), "--brief", f"@{brief}", "--author-company", "anthropic", "--repo", str(self.repo), "--run-dir", str(run)])
        self.assertEqual(code, 2)
        self.assertEqual(brief.read_text(), "persuade a sceptical reader\n")

    def test_unwritable_report_exits_2(self):
        run = self.dir / "r5"
        run.mkdir()
        (run / "REPORT.md").mkdir()  # a folder where the report must go: the write fails
        code, out = self._cli(["review", str(self.doc), "--brief", "b", "--author-company", "anthropic", "--repo", str(self.repo), "--run-dir", str(run)])
        self.assertEqual(code, 2)
        self.assertIn("RECEIPT_ERROR", out)


if __name__ == "__main__":
    unittest.main()
