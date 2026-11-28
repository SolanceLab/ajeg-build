# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""A settings file that exists but is malformed fails closed; a string private_words is one item."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAIL = os.path.join(ROOT, "plugin", "skills", "ship-rail")
sys.path.insert(0, RAIL)
import kit_settings  # noqa: E402


class FailClosed(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "settings.json")
        old = os.environ.get("BUILD_KIT_SETTINGS")
        os.environ["BUILD_KIT_SETTINGS"] = self.path
        self.addCleanup(lambda: os.environ.pop("BUILD_KIT_SETTINGS", None) if old is None
                        else os.environ.__setitem__("BUILD_KIT_SETTINGS", old))

    def test_missing_file_is_empty(self):
        self.assertEqual(kit_settings.load(), {})

    def test_malformed_file_raises_naming_it(self):
        with open(self.path, "w") as f:
            f.write("{not json")
        with self.assertRaises(kit_settings.SettingsError) as c:
            kit_settings.load()
        self.assertIn(self.path, str(c.exception))

    def test_cli_and_publish_gate_fail_loudly(self):
        with open(self.path, "w") as f:
            f.write("{not json")
        p = subprocess.run([sys.executable, os.path.join(RAIL, "kit_settings.py"), "get", "signer"],
                           capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn(self.path, p.stderr)
        repo = os.path.join(self.tmp.name, "r")
        subprocess.run(["git", "init", "-q", repo], check=True)
        p = subprocess.run([sys.executable, os.path.join(RAIL, "publish_gate.py"), repo],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)
        self.assertIn(self.path, p.stdout)

    def test_string_private_words_is_one_item(self):
        with open(self.path, "w") as f:
            json.dump({"private_words": "secretname", "private_ids": "12345"}, f)
        import release_check
        rx = release_check._private()
        self.assertTrue(rx.search("see secretname here"))
        self.assertTrue(rx.search("id 12345 here"))
        self.assertFalse(rx.search("a cat sat"))


if __name__ == "__main__":
    unittest.main()
