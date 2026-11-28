# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""readme_byline and private_words settings; plugin_name and general_skill fields of release.json."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "plugin", "skills", "ship-rail"))
import kit_settings  # noqa: E402
import release_check  # noqa: E402


class Settings(unittest.TestCase):
    def with_settings(self, data):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        path = os.path.join(t.name, "s.json")
        with open(path, "w") as f:
            json.dump(data, f)
        old = os.environ.get("BUILD_KIT_SETTINGS")
        os.environ["BUILD_KIT_SETTINGS"] = path
        self.addCleanup(lambda: os.environ.pop("BUILD_KIT_SETTINGS") if old is None
                        else os.environ.__setitem__("BUILD_KIT_SETTINGS", old))

    def test_byline_default_none_and_set(self):
        self.with_settings({})
        self.assertIsNone(kit_settings.readme_byline())
        self.with_settings({"readme_byline": "*Built by Alex Example*  "})
        self.assertEqual(kit_settings.readme_byline(), "*Built by Alex Example*")

    def test_private_words_joined(self):
        self.with_settings({})
        self.assertIsNone(kit_settings.private_words())
        self.with_settings({"private_words": ["Alex", "Robin"]})
        self.assertEqual(kit_settings.private_words(), "Alex|Robin")
        self.with_settings({"private_words": "Alex"})
        self.assertEqual(kit_settings.private_words(), "Alex")


class ReleaseFields(unittest.TestCase):
    def field(self, data, key):
        with tempfile.TemporaryDirectory() as t:
            Path(t, "release.json").write_text(json.dumps(data))
            return release_check.read_release_field(Path(t), {"release.json"}, key)

    def test_field_read_or_none(self):
        self.assertEqual(self.field({"plugin_name": "ajeg"}, "plugin_name"), "ajeg")
        self.assertIsNone(self.field({"kind": "tool"}, "plugin_name"))
        self.assertIsNone(self.field({"plugin_name": 3}, "plugin_name"))
        with tempfile.TemporaryDirectory() as t:
            self.assertIsNone(release_check.read_release_field(Path(t), set(), "plugin_name"))

    def test_general_skill_outside_repo_fails_not_crashes(self):
        with tempfile.TemporaryDirectory() as t:
            repo = Path(t)
            (repo / "plugin").mkdir()
            (repo / "plugin" / "x.txt").write_text("x")
            (repo / "release.json").write_text(json.dumps({"kind": "tool", "general_skill": "/etc/hosts"}))
            os.system("cd %s && git init -q && git add -A" % t)
            results = release_check.check(repo, "demo", False)
        row = [r for r in results if r[0].startswith("plugin: general skill")]
        self.assertEqual(len(row), 1)
        self.assertFalse(row[0][1])


if __name__ == "__main__":
    unittest.main()
