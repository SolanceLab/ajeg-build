# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# solance-house — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""Sole-author audit (publish_gate.py --sole-author): the gate's own AI co-author test, run on
the commits ahead of origin, or the last 5 when nothing is ahead (an after-ship audit).
Fixture mirrors stack-guard 22 Nov: a dependabot trailer in already-public history."""
import contextlib
import io
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import publish_gate  # noqa: E402
from test_publish_gate import GateCase  # noqa: E402

DEPENDABOT = "bump x\n\nCo-authored-by: dependabot[bot] <49699333+dependabot[bot]@users.noreply.github.com>"
AI = "x\n\nCo-Authored-By: Claude Sonnet <noreply@anthropic.com>"


class TestSoleAuthor(GateCase):
    def audit(self):
        buf, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
            code = publish_gate.main([self.repo, "--sole-author"])
        return code, buf.getvalue()

    def push(self):
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def test_old_grep_flags_a_public_dependabot_trailer(self):
        # the old rule-check grep: this is the false alarm
        self.git("commit", "-q", "--allow-empty", "-m", DEPENDABOT)
        out = subprocess.run(["git", "-C", self.repo, "log", "-5", "--format=%B"], capture_output=True,
                             text=True).stdout.lower()
        self.assertIn("co-authored-by", out)

    def test_dependabot_trailer_in_public_history_passes(self):
        self.git("commit", "-q", "--allow-empty", "-m", DEPENDABOT)
        self.push()
        code, text = self.audit()
        self.assertEqual(code, 0, text)
        self.assertIn("PASS  no-coauthor", text)

    def test_ai_trailer_in_unpushed_commit_fails(self):
        self.git("commit", "-q", "--allow-empty", "-m", AI)
        code, text = self.audit()
        self.assertEqual(code, 1, text)
        self.assertIn("FAIL  no-coauthor", text)

    def test_ai_trailer_in_pushed_commit_with_empty_range_fails(self):
        self.git("commit", "-q", "--allow-empty", "-m", AI)
        self.push()
        code, text = self.audit()
        self.assertEqual(code, 1, text)
        self.assertIn("last 5", text)

    def test_missing_tracking_ref_falls_back_to_last_five(self):
        self.git("commit", "-q", "--allow-empty", "-m", AI)
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        code, text = self.audit()
        self.assertEqual(code, 1, text)

    def test_fallback_ignores_an_old_ai_trailer_beyond_five(self):
        self.git("commit", "-q", "--allow-empty", "-m", AI)
        for i in range(5):
            self.git("commit", "-q", "--allow-empty", "-m", "plain %d" % i)
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        code, text = self.audit()
        self.assertEqual(code, 0, text)

    def test_gate_itself_unchanged_for_empty_range(self):
        # the full gate keeps its own policy: an AI trailer already at origin is not this gate's concern
        self.git("commit", "-q", "--allow-empty", "-m", AI)
        self.push()
        self.assertPasses("no-coauthor")


if __name__ == "__main__":
    unittest.main()
