# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import os
import re
import subprocess
import sys
import tempfile
import importlib.util
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "plugin" / 'bin' / 'build-kit-receipt'
spec = importlib.util.spec_from_file_location('build_kit_receipt', SCRIPT, loader=SourceFileLoader('build_kit_receipt', str(SCRIPT)))
receipt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receipt)
# Same text as the ship gate's RECEIPT_RE (these tests must not import from skills/ship-rail/).
ANCHOR = receipt.ANCHOR
SHAPE = re.compile(r'^\s*-\s+\d{4}-\d{2}-\d{2} (?:[01]\d|2[0-3]):[0-5]\d · session: [^·\r\n]+ · project: [^·\r\n]+ · receipt (full|quick) ([0-9a-f]{7,64})(\+dirty)? · cmd: [^·\r\n]+ · exit (-?\d+) · [^·\r\n]+ · \d+s\s*$')


class ReceiptTests(unittest.TestCase):
    def test_unset_session_falls_back_to_unknown(self):
        line = receipt.receipt_line('2026-11-26 10:00', None, 'p', 'full', 'a' * 40, False, 'make test', 0, 'ok', 1)
        self.assertIn('session: unknown', line)
        self.assertNotIn('None', line)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.repo = base / 'repo'
        self.repo.mkdir()
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
        for cmd in (['init', '-q', '-b', 'main'], ['config', 'user.name', 'T'], ['config', 'user.email', 't@example.com']):
            self.git(*cmd)
        (self.repo / 'a.txt').write_text('a\n')
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'init')
        (self.repo / '.git' / 'info' / 'exclude').write_text('DEVLOG.md\n')
        self.devlog = self.repo / 'DEVLOG.md'

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.repo), *args], check=True, capture_output=True, text=True, env=self.env).stdout.strip()

    def wrap(self, *args, cwd=None):
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd or self.repo, capture_output=True, text=True, env=self.env)

    def receipts(self, path=None):
        return [l for l in (path or self.devlog).read_text().splitlines() if SHAPE.match(l)]

    def test_line_shape_and_sanitising(self):
        line = receipt.receipt_line('2026-11-26 10:00', 's', 'p', 'full', 'a' * 40, False, 'echo a·b\nc', 0, '', 3)
        m = SHAPE.match(line)
        self.assertTrue(m, line)
        self.assertEqual((m.group(1), m.group(3), m.group(4)), ('full', None, '0'))
        self.assertIn('echo a-b c', line)
        self.assertIn('no output', line)

    def test_writes_one_line_and_streams(self):
        r = self.wrap('--', 'sh', '-c', 'echo first; echo Ran 2 tests; exit 0')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('first', r.stdout)
        self.assertIn('Ran 2 tests', r.stdout)
        lines = self.devlog.read_text().splitlines()
        self.assertEqual(lines[0], '# repo DEVLOG')
        self.assertEqual(lines[2], ANCHOR)
        rs = self.receipts()
        self.assertEqual(len(rs), 1)
        m = SHAPE.match(rs[0])
        self.assertEqual(m.group(1), 'full')
        self.assertEqual(m.group(2), self.git('rev-parse', 'HEAD'))
        self.assertIsNone(m.group(3))
        self.assertTrue(rs[0].split(' · ')[-2] == 'Ran 2 tests')
        self.assertEqual(self.git('diff', '--cached', '--name-only'), '')

    def test_line_lands_under_anchor(self):
        old = '- older entry'
        self.devlog.write_text('# repo DEVLOG\n\n%s\n%s\n' % (ANCHOR, old))
        before = self.devlog.read_text().splitlines()
        self.assertEqual(self.wrap('--', 'true').returncode, 0)
        after = self.devlog.read_text().splitlines()
        self.assertEqual(len(after), len(before) + 1)
        self.assertTrue(SHAPE.match(after[3]))
        self.assertEqual([l for l in after if l not in before], [after[3]])

    def test_child_exit_code_passes_through(self):
        r = self.wrap('--', 'sh', '-c', 'exit 5')
        self.assertEqual(r.returncode, 5)
        self.assertIn('exit 5', self.receipts()[0])

    def test_untracked_file_marks_dirty(self):
        (self.repo / 'other.txt').write_text('x')
        self.wrap('--', 'true')
        self.assertEqual(SHAPE.match(self.receipts()[0]).group(3), '+dirty')

    def test_two_anchors_refuse_and_leave_file(self):
        self.devlog.write_text('%s\n%s\n' % (ANCHOR, ANCHOR))
        before = self.devlog.read_bytes()
        self.assertEqual(self.wrap('--', 'true').returncode, 3)
        self.assertEqual(self.devlog.read_bytes(), before)

    def test_devlog_outside_repo_refused(self):
        outside = Path(self.temp.name) / 'sibling' / 'DEVLOG.md'
        outside.parent.mkdir()
        self.assertEqual(self.wrap('--devlog', str(outside), '--', 'true').returncode, 3)
        self.assertFalse(outside.exists())

    def test_outside_git_passes_exit_code_through(self):
        plain = Path(self.temp.name) / 'plain'
        plain.mkdir()
        self.assertEqual(self.wrap('--', 'sh', '-c', 'exit 7', cwd=plain).returncode, 7)
        self.assertEqual(self.wrap('--', 'true', cwd=plain).returncode, 0)
        asked = plain / 'DEVLOG.md'
        self.assertEqual(self.wrap('--devlog', str(asked), '--', 'true', cwd=plain).returncode, 3)
        self.assertEqual(self.wrap('--devlog', str(asked), '--', 'sh', '-c', 'exit 7', cwd=plain).returncode, 7)
        self.assertFalse(asked.exists())

    def test_quick_scope(self):
        self.wrap('--scope', 'quick', '--', 'true')
        self.assertEqual(SHAPE.match(self.receipts()[0]).group(1), 'quick')

    def test_partial_line_streams(self):
        r = self.wrap('--', 'sh', '-c', 'printf partial')
        self.assertEqual(r.returncode, 0)
        self.assertIn('partial', r.stdout)
        self.assertTrue(self.receipts()[0].split(' · ')[-2] == 'partial')

    def test_missing_command_is_127(self):
        env = dict(self.env, PATH='/usr/bin:/bin')
        r = subprocess.run([sys.executable, str(SCRIPT), '--', 'no-such-cmd-xyz'], cwd=self.repo, capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 127)


if __name__ == '__main__':
    unittest.main()
