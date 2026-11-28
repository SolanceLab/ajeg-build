# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

RUNNER = Path(__file__).resolve().parents[1] / 'bin' / 'run-bounded'

class LogSecurity(unittest.TestCase):
    def test_private_log_and_symlink_refusal(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'output.log'
            def run():
                return subprocess.run([sys.executable, str(RUNNER), '--log', str(log), '--', sys.executable, '-c', 'print("ok")'], capture_output=True)
            previous = os.umask(0)
            try:
                self.assertEqual(run().returncode, 0)
            finally:
                os.umask(previous)
            self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
            log.chmod(0o644)
            self.assertEqual(run().returncode, 0)
            self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
            target = Path(directory) / 'target'
            target.write_text('keep')
            log.unlink()
            log.symlink_to(target)
            self.assertNotEqual(run().returncode, 0)
            self.assertEqual(target.read_text(), 'keep')

    def test_split_multibyte_char_in_log(self):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'output.log'
            child = "import sys,time; o=sys.stdout.buffer; o.write(b'\\xc3'); o.flush(); time.sleep(0.3); o.write(b'\\xa9\\n'); o.flush()"
            done = subprocess.run([sys.executable, str(RUNNER), '--log', str(log), '--', sys.executable, '-c', child], capture_output=True)
            self.assertEqual(done.returncode, 0)
            text = log.read_text(encoding='utf-8')
            self.assertIn('\u00e9', text)
            self.assertNotIn('\ufffd', text)

    def test_timeout_still_fires(self):
        done = subprocess.run([sys.executable, str(RUNNER), '--timeout', '1', '--idle', '30', '--', sys.executable, '-c', 'import time; time.sleep(30)'], capture_output=True, timeout=20)
        self.assertEqual(done.returncode, 124)
        self.assertIn(b'RUN-BOUNDED: TIMEOUT', done.stdout)
