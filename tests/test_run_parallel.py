# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""The parallel runner passes, fails, reports import errors, and gives workers the cwd, path and env they need."""
import os
import subprocess
import sys
import shutil
import tempfile
import unittest

RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'run_parallel.py')
PASS3 = 'import unittest\nclass T(unittest.TestCase):\n    def test_a(self): pass\n    def test_b(self): pass\n    def test_c(self): pass\n'


def runner(directory, *args, cwd=None):
    return subprocess.run([sys.executable, RUNNER, directory, *args], cwd=cwd, capture_output=True, text=True)


class TestRunParallel(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, name, text):
        with open(os.path.join(self.tmp, name + '.py'), 'w') as f:
            f.write(text)

    def test_passing_modules_sum(self):
        self.write('mod_a', PASS3)
        self.write('mod_b', PASS3)
        r = runner(self.tmp, 'mod_a', 'mod_b', '--workers', '3')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('ran 6 tests', r.stdout)

    def test_failing_test_fails_and_is_named(self):
        self.write('mod_f', 'import unittest\nclass T(unittest.TestCase):\n    def test_boom_marker(self): self.fail("x")\n')
        r = runner(self.tmp, 'mod_f')
        self.assertEqual(r.returncode, 1)
        self.assertIn('test_boom_marker', r.stdout)

    def test_import_error_fails(self):
        self.write('mod_i', 'import no_such_module_xyz\n')
        self.assertEqual(runner(self.tmp, 'mod_i').returncode, 1)

    def test_worker_counts_agree(self):
        self.write('mod_a', PASS3)
        for n in ('1', '8'):
            r = runner(self.tmp, 'mod_a', '--workers', n)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn('ran 3 tests', r.stdout)

    def test_count_ignores_fixture_output(self):
        self.write('mod_n', 'import atexit, unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        atexit.register(print, "fixture: Ran 99 tests")\n')
        r = runner(self.tmp, 'mod_n')
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn('ran 1 tests', r.stdout)

    def test_cwd_pythonpath_and_env_reach_workers(self):
        self.write('helper_base', 'import unittest\nclass Base(unittest.TestCase):\n    pass\n')
        self.write('mod_s', 'import os\nfrom helper_base import Base\nclass T(Base):\n    def test_env(self):\n        self.assertEqual(os.environ.get("GIT_CONFIG_NOSYSTEM"), "1")\n        self.assertEqual(os.path.realpath(os.getcwd()), os.path.realpath(os.path.dirname(__file__)))\n')
        env_free = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, env_free, True)
        r = runner(self.tmp, 'mod_s', '--workers', '2', cwd=env_free)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('ran 1 test', r.stdout)


if __name__ == '__main__':
    unittest.main()
