# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

RUNNER = Path(__file__).resolve().parents[1] / 'bin' / 'run-bounded'


def run(*args):
    return subprocess.run([sys.executable, str(RUNNER), *args], capture_output=True, text=True)


class StdinOption(unittest.TestCase):
    def test_file_is_fed_to_child(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / 'p.txt'
            f.write_text('hello prompt')
            r = run('--stdin', str(f), '--', 'cat')
            self.assertEqual(r.returncode, 0)
            self.assertIn('hello prompt', r.stdout)

    def test_missing_file_exits_2(self):
        r = run('--stdin', '/nonexistent/nope', '--', 'cat')
        self.assertEqual(r.returncode, 2)
        self.assertIn('--stdin', r.stderr)

    def test_default_stdin_is_empty(self):
        r = run('--', 'cat')
        self.assertEqual(r.returncode, 0)
        self.assertNotIn('hello', r.stdout.split('RUN-BOUNDED')[0])
        self.assertEqual(r.stdout.split('RUN-BOUNDED')[0].strip(), '')


if __name__ == '__main__':
    unittest.main()
