# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""Tests for banner README opening, plugin update-notice check, and yes_record anchor hint."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "plugin", "skills", "ship-rail"))
import release_check  # noqa: E402
import yes_record  # noqa: E402

UPDATE_RULE = "plugin: ships update check hook and auto-update note"
TOP = release_check.TOP_LINE
BANNER = '<div align="center">\n\n<picture><img src="banner.svg" alt="Demo"></picture>\n\n</div>\n\n'
PLAIN_DIV = '<div align="center">\n\nJust words.\n\n</div>\n\n'


def _git_init(repo):
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)


def _shape2_body(with_title=False, with_top=True):
    parts = []
    if with_title:
        parts.append("# Demo")
    if with_top:
        parts.append(TOP)
    parts.extend([
        "A short plain sentence explaining what this does.",
        "![shot](shot.png)",
        "## Quick start",
        "claude plugin marketplace add SolanceLab/plugins",
        "## What it is",
        "A tool.",
        "## Where it fits",
        "Fits here.",
        "## What you need",
        "Python 3.",
        "## Limits",
        "None yet.",
        "## How it works",
        "One step.",
        "## Credit and use",
        "Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)\nCommercial use needs our permission.",
        "## Licence",
        "PolyForm Noncommercial 1.0.0.",
    ])
    return "\n\n".join(parts) + "\n"


class BannerReadmeTest(unittest.TestCase):
    def _check(self, readme, house=True):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t) / "repo"
            repo.mkdir()
            (repo / "README.md").write_text(readme, encoding="utf-8")
            (repo / "release.json").write_text(json.dumps({"kind": "tool", "readme_shape": 2}), encoding="utf-8")
            _git_init(repo)
            cfg = {"house_rules": house}
            if house:
                tmpl = Path(t) / "template"
                tmpl.mkdir()
                (tmpl / "README.md").write_text("# Name\n\n" + TOP + "\n", encoding="utf-8")
                cfg["template_dir"] = str(tmpl)
            settings = Path(t) / "settings.json"
            settings.write_text(json.dumps(cfg), encoding="utf-8")
            env = {"BUILD_KIT_SETTINGS": str(settings)}
            if house:
                env["SHIP_RAIL_HOUSE_RULES"] = "1"
            with mock.patch.dict(os.environ, env, clear=False):
                if not house:
                    os.environ.pop("SHIP_RAIL_HOUSE_RULES", None)
                results = release_check.check(repo, "demo", False)
        return {name: (ok, detail) for name, ok, detail in results}

    def test_banner_without_title_passes_house_shape2(self):
        res = self._check(BANNER + _shape2_body(with_title=False, with_top=True), house=True)
        self.assertTrue(res["readme: title, then the top line"][0], res["readme: title, then the top line"])
        self.assertTrue(res["readme: one plain sentence under the top line"][0], res["readme: one plain sentence under the top line"])

    def test_banner_with_title_passes_house_shape2(self):
        res = self._check(BANNER + _shape2_body(with_title=True, with_top=True), house=True)
        self.assertTrue(res["readme: title, then the top line"][0])
        self.assertTrue(res["readme: one plain sentence under the top line"][0])

    def test_banner_without_title_passes_non_house_shape2(self):
        res = self._check(BANNER + _shape2_body(with_title=False, with_top=False), house=False)
        self.assertTrue(res["readme: a title"][0], res["readme: a title"])
        self.assertTrue(res["readme: one plain sentence under the top line"][0], res["readme: one plain sentence under the top line"])

    def test_div_without_image_and_commented_image_fail(self):
        res = self._check(PLAIN_DIV + _shape2_body(with_title=False, with_top=True), house=True)
        self.assertFalse(res["readme: title, then the top line"][0])
        commented = '<div align="center">\n<!-- <img src="x.png"> -->\n</div>\n\n'
        res2 = self._check(commented + _shape2_body(with_title=False, with_top=True), house=True)
        self.assertFalse(res2["readme: title, then the top line"][0])


class UpdateNoticeRuleTest(unittest.TestCase):
    def _run(self, include_py=True, hooks_json=None, readme="# Demo\n\nEnable auto-update.\n", house=True):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "README.md").write_text(readme, encoding="utf-8")
            (repo / "release.json").write_text(json.dumps({"kind": "skill-room", "readme_shape": 2}), encoding="utf-8")
            (repo / "plugin" / ".claude-plugin").mkdir(parents=True)
            (repo / "plugin" / ".claude-plugin" / "plugin.json").write_text(
                json.dumps({"name": "demo", "version": "0.1.0", "author": {"name": "House of Solance"}}),
                encoding="utf-8",
            )
            if include_py:
                (repo / "plugin" / "hooks").mkdir(parents=True, exist_ok=True)
                (repo / "plugin" / "hooks" / "update_check.py").write_text("# check\n", encoding="utf-8")
            if hooks_json is not None:
                (repo / "plugin" / "hooks").mkdir(parents=True, exist_ok=True)
                (repo / "plugin" / "hooks" / "hooks.json").write_text(json.dumps(hooks_json), encoding="utf-8")
            _git_init(repo)
            settings = Path(t) / "settings.json"
            settings.write_text(json.dumps({"house_rules": house}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"BUILD_KIT_SETTINGS": str(settings)}, clear=False):
                if house:
                    os.environ["SHIP_RAIL_HOUSE_RULES"] = "1"
                else:
                    os.environ.pop("SHIP_RAIL_HOUSE_RULES", None)
                results = release_check.check(repo, "demo", False)
        return {name: (ok, detail) for name, ok, detail in results}

    def test_wired_plugin_passes(self):
        hooks = {
            "hooks": {
                "SessionStart": [
                    {"matcher": "startup", "hooks": [{"type": "command", "command": "python3 update_check.py"}]}
                ]
            }
        }
        res = self._run(include_py=True, hooks_json=hooks, readme="# Demo\n\nEnable auto-update.\n", house=True)
        self.assertTrue(res[UPDATE_RULE][0], res[UPDATE_RULE])

    def test_missing_pieces_reported(self):
        res = self._run(include_py=False, hooks_json={"hooks": {}}, readme="# Demo\n\nNo note.\n", house=True)
        ok, detail = res[UPDATE_RULE]
        self.assertFalse(ok)
        self.assertIn("update_check.py missing", detail)
        self.assertIn("SessionStart", detail)
        self.assertIn("auto-update", detail)

    def test_non_house_skips_rule(self):
        res = self._run(include_py=False, hooks_json=None, readme="# Demo\n", house=False)
        self.assertNotIn(UPDATE_RULE, res)


class YesAnchorHintTest(unittest.TestCase):
    def test_missing_anchor_hints_exact_comment(self):
        with tempfile.TemporaryDirectory() as t:
            devlog = Path(t) / "DEVLOG.md"
            devlog.write_text("# Demo DEVLOG\n\n- 2026-11-30 · some note\n", encoding="utf-8")
            ok, path, msg = yes_record.check_yes(t, "demo", "v0.1.0", override_file=str(devlog))
        self.assertFalse(ok)
        self.assertEqual(path, str(devlog))
        self.assertIn("<!-- work-map: newest first -->", msg)

    def test_present_anchor_has_no_extra_hint(self):
        with tempfile.TemporaryDirectory() as t:
            devlog = Path(t) / "DEVLOG.md"
            devlog.write_text("# Demo DEVLOG\n\n<!-- work-map: newest first -->\n", encoding="utf-8")
            ok, _, msg = yes_record.check_yes(t, "demo", "v0.1.0", override_file=str(devlog))
        self.assertFalse(ok)
        self.assertNotIn("add `<!-- work-map: newest first -->`", msg)


if __name__ == "__main__":
    unittest.main()
