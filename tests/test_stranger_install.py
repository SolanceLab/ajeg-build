# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# solance-house — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""A stranger installs the kit: no settings file, an empty HOME. Nothing of ours shows, signing steps SKIP."""
import getpass
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAIL = os.path.join(ROOT, "plugin", "skills", "ship-rail")
sys.path.insert(0, RAIL)
import global_sign_hook  # noqa: E402
import kit_settings  # noqa: E402

OURS = (getpass.getuser(),) + tuple(kit_settings.private_words().split("|") if kit_settings.private_words() else ())


class Stranger(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home")
        os.makedirs(self.home)
        self.repo = os.path.join(self.tmp.name, "widget")
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        subprocess.run(["git", "-C", self.repo, "remote", "add", "origin",
                        "https://github.com/SolanceLab/widget.git"], check=True)
        with open(os.path.join(self.repo, "a.py"), "w") as f:
            f.write("x = 1\n")
        with open(os.path.join(self.repo, "CHANGELOG.md"), "w") as f:
            f.write("## v1.0.0\n")

    def env(self):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("GIT_", "GH_", "SIGN_", "SHIP_RAIL_", "BUILD_KIT_", "WORK_MAP_"))}
        env.update(HOME=self.home, SHIP_RAIL_GH="false")
        return env

    def assert_clean(self, text):
        text = text.replace(ROOT, "<kit>")  # where the kit itself is installed is the stranger's own path
        for word in OURS:
            self.assertNotIn(word, text)

    def test_publish_gate_names_nothing_of_ours_and_signing_skips(self):
        p = subprocess.run([sys.executable, os.path.join(RAIL, "publish_gate.py"), self.repo, "--tag", "v1.0.0"],
                           capture_output=True, text=True, env=self.env(), timeout=300)
        out = p.stdout + p.stderr
        self.assert_clean(out)
        lines = {l.split(":")[0].split(None, 1)[1]: l for l in out.splitlines() if l[:4] in ("PASS", "FAIL", "SKIP")}
        for step in ("signature", "history-signed"):
            self.assertTrue(lines[step].startswith("SKIP"), lines[step])
            self.assertIn("no signer set in ~/.config/build-kit/settings.json", lines[step])
        self.assertNotIn("SKIP", "".join(l for k, l in lines.items() if k not in ("signature", "history-signed")))

    def test_pre_push_check_names_nothing_of_ours(self):
        hooks = os.path.join(self.tmp.name, "hooks")
        global_sign_hook.write_folder(hooks)
        env = self.env()
        env["SIGN_GATE_GH"] = "false"
        p = subprocess.run([os.path.join(hooks, "pre-push"), "origin", "https://github.com/SolanceLab/widget.git"],
                           input="refs/heads/main %s refs/heads/main %s\n" % ("1" * 40, "0" * 40),
                           cwd=self.repo, capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("no signer set in ~/.config/build-kit/settings.json", p.stderr)
        self.assert_clean(p.stderr)

    def test_the_code_has_no_path_to_this_mac(self):
        hits = []
        for top in ("plugin",):
            for d, dirs, files in os.walk(os.path.join(ROOT, top)):
                dirs[:] = [x for x in dirs if x not in ("__pycache__", "node_modules")]
                for fn in files:
                    try:
                        with open(os.path.join(d, fn), encoding="utf-8") as f:
                            if os.path.expanduser("~") in f.read():
                                hits.append(os.path.join(d, fn))
                    except (UnicodeDecodeError, OSError):
                        pass
        self.assertEqual(hits, [])


class Settings(unittest.TestCase):
    def test_file_values_and_env_precedence(self):
        with tempfile.TemporaryDirectory() as t:
            path = os.path.join(t, "s.json")
            with open(path, "w") as f:
                json.dump({"owner_name": "Alex Example", "workspace": "/ws", "signer": "/x/sign.py"}, f)
            old = dict(os.environ)
            try:
                os.environ["BUILD_KIT_SETTINGS"] = path
                os.environ.pop("SHIP_RAIL_SOLANCE_MARK", None)
                os.environ.pop("SHIP_RAIL_WORKSPACE", None)
                self.assertEqual(kit_settings.owner_name(), "Alex Example")
                self.assertEqual(kit_settings.workspace(), "/ws")
                self.assertEqual(kit_settings.signer(), "/x/sign.py")
                self.assertEqual(kit_settings.root_pipeline(), "/ws/PIPELINE.md")
                os.environ["SHIP_RAIL_SOLANCE_MARK"] = "/env/sign.py"
                self.assertEqual(kit_settings.signer(), "/env/sign.py")
                os.environ["BUILD_KIT_SETTINGS"] = os.path.join(t, "missing.json")
                self.assertEqual(kit_settings.owner_name(), "the owner")
                self.assertIsNone(kit_settings.workspace())
                self.assertTrue(os.path.isdir(kit_settings.template_dir()))
            finally:
                os.environ.clear()
                os.environ.update(old)


if __name__ == "__main__":
    unittest.main()
