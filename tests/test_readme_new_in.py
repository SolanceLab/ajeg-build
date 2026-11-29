# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""The release check refuses a README "New in" line that names a different version than the release."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "plugin", "skills", "ship-rail"))
import release_check  # noqa: E402

NAME = 'readme: "New in" line matches the version'


class NewInLine(unittest.TestCase):
    def row(self, readme, changelog="# Changelog\n\n## 0.8.4\n\n- x\n", manifest=None):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "README.md").write_text(readme)
            (repo / "CHANGELOG.md").write_text(changelog)
            if manifest:
                (repo / "plugin" / ".claude-plugin").mkdir(parents=True)
                (repo / "plugin" / ".claude-plugin" / "plugin.json").write_text('{"version": "%s"}' % manifest)
            os.system("cd %s && git init -q && git add -A" % t)
            results = release_check.check(repo, "demo", False)
        rows = [r for r in results if r[0] == NAME]
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_comment_opener_inside_a_fence_does_not_hide_a_callout(self):
        readme = "# demo\n\n```html\n<!-- example\n```\n\n> \U0001f195 **New in 0.8.2:** stale\n\n<!-- maintainer note -->\n"
        self.assertFalse(self.row(readme)[1])

    def test_matching_version_passes(self):
        self.assertTrue(self.row("# demo\n\n> 🆕 **New in 0.8.4:** things.\n")[1])

    def test_stale_version_fails_naming_both(self):
        _, ok, detail = self.row("# demo\n\n> 🆕 **New in 0.8.2:** things.\n")
        self.assertFalse(ok)
        self.assertIn("0.8.2", detail)
        self.assertIn("0.8.4", detail)

    def test_no_line_passes(self):
        self.assertTrue(self.row("# demo\n\nNothing new here.\n")[1])

    def test_variation_selector_after_emoji_is_checked(self):
        self.assertFalse(self.row("# demo\n\n> 🆕\ufe0f **New in 0.8.2:** things.\n")[1])

    def test_v_prefix_is_ignored(self):
        self.assertTrue(self.row("# demo\n\n> 🆕 **New in v0.8.4:** x.\n", changelog="# Changelog\n\n## v0.8.4\n")[1])

    def test_every_callout_must_match_but_fenced_and_commented_ones_do_not_count(self):
        self.assertFalse(self.row("# demo\n\n> 🆕 **New in 0.8.4:** a.\n\n> 🆕 **New in 0.8.2:** b.\n")[1])
        ok = ("# demo\n\n> 🆕 **New in 0.8.4:** a.\n\n```\n> 🆕 **New in 0.1.0:** ex\n```\n\n"
              "~~~\n> 🆕 **New in 0.2.0:** ex\n~~~\n\n<!--\n> 🆕 **New in 0.3.0:** ex\n-->\n")
        self.assertTrue(self.row(ok)[1])

    def test_unreleased_heading_is_skipped(self):
        cl = "# Changelog\n\n## Unreleased\n\n- y\n\n## 0.8.4\n\n- x\n"
        self.assertFalse(self.row("# demo\n\n> 🆕 **New in 0.8.2:** a.\n", changelog=cl, manifest="0.8.2")[1])
        self.assertTrue(self.row("# demo\n\n> 🆕 **New in 0.8.4:** a.\n", changelog=cl, manifest="0.8.2")[1])

    def test_fence_closes_only_on_same_marker(self):
        stale = "> 🆕 **New in 0.8.2:** x.\n"
        self.assertTrue(self.row("# d\n\n> 🆕 **New in 0.8.4:** a.\n\n```\n" + stale + "```\n")[1])
        self.assertFalse(self.row("# d\n\n> 🆕 **New in 0.8.4:** a.\n\n````\n```\n~~~\n````\n\n" + stale)[1])
        self.assertFalse(self.row("# d\n\n```\n~~~\n```\n\n" + stale)[1])
        self.assertFalse(self.row("# d\n\n```\n```x\n" + stale + "```\n\n" + stale)[1])

    def test_no_space_after_quote_marker_is_checked(self):
        self.assertFalse(self.row("# d\n\n>🆕 **New in 0.8.2:** x.\n")[1])
        self.assertFalse(self.row("# d\n\n   > 🆕 **New in 0.8.2:** x.\n")[1])

    def test_only_one_v_is_stripped(self):
        self.assertFalse(self.row("# d\n\n> 🆕 **New in vv0.8.4:** x.\n")[1])

    def test_prerelease_unreleased_heading_is_a_version(self):
        cl = "# Changelog\n\n## [Unreleased]\n\n## 0.8.5-unreleased\n"
        self.assertTrue(self.row("# d\n\n> 🆕 **New in 0.8.5-unreleased:** x.\n", changelog=cl, manifest="0.8.2")[1])


if __name__ == "__main__":
    unittest.main()
