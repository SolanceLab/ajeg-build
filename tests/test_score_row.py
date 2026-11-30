# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import importlib.util
from importlib.machinery import SourceFileLoader
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime

SCRIPT = Path(__file__).resolve().parents[1] / "plugin" / 'bin' / 'build-kit-score-row'
spec = importlib.util.spec_from_file_location('score_row', SCRIPT, loader=SourceFileLoader('score_row', str(SCRIPT)))
score = importlib.util.module_from_spec(spec)
spec.loader.exec_module(score)


class ScoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.log = Path(self.temp.name) / 'scores.md'
        self.run_cli('init')

    def run_cli(self, *args, code=0):
        result = subprocess.run([sys.executable, str(SCRIPT), '--log', str(self.log), *args],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout

    def row(self, item='Task'):
        return score.cells(self.run_cli('show', '--item', item).strip())

    def test_init_idempotent(self):
        original = self.log.read_bytes()
        self.run_cli('init')
        self.assertEqual(self.log.read_bytes(), original)

    def test_set_updates_only_given_cell(self):
        self.run_cli('set', '--item', 'Task', '--ask', '2026-01-01 10:00', '--tokens', '100', '--lesson', 'Keep')
        before = self.row()
        self.run_cli('set', '--item', 'Task', '--status', 'in build')
        after = self.row()
        before[8] = 'in build'
        self.assertEqual(after, before)

    def test_preserve_cell_whitespace_and_exact_item(self):
        self.run_cli('set', '--item', ' Task ', '--lesson', ' padded ')
        self.run_cli('set', '--item', ' Task ', '--tokens', '10')
        self.assertEqual(self.row(' Task ')[9], ' padded ')
        self.assertEqual(self.row(' Task ')[0], ' Task ')

    def test_rework(self):
        self.run_cli('rework', '--item', 'Task')
        self.run_cli('rework', '--item', 'Task')
        self.assertEqual(self.row()[6], '2')

    def test_now(self):
        start = datetime.now().strftime(score.TIME_FORMAT)
        self.run_cli('set', '--item', 'Task', '--walkable', 'now', '--walked', 'now')
        end = datetime.now().strftime(score.TIME_FORMAT)
        self.assertIn(self.row()[3], [start, end])
        self.assertIn(self.row()[4], [start, end])

    def test_midnight_and_walked_excluded(self):
        self.run_cli('set', '--item', 'Task', '--ask', '2026-01-01 23:30', '--walkable', '2026-01-02 02:35', '--walked', '2026-01-03 12:00')
        self.assertEqual(self.row()[5], '3 h 05 min')
        self.run_cli('set', '--item', 'Task', '--walkable', '2026-01-02 00:11')
        self.assertEqual(self.row()[5], '41 min')

    def test_bad_status_and_date_do_not_write(self):
        original = self.log.read_bytes()
        self.run_cli('set', '--item', 'Task', '--status', 'invalid', code=2)
        self.run_cli('set', '--item', 'Task', '--ask', 'yesterday', code=2)
        self.assertEqual(self.log.read_bytes(), original)

    def test_escape_and_exact_key(self):
        name = r'Task\ | details'
        self.run_cli('set', '--item', name, '--lesson', 'a|b\nc')
        self.run_cli('set', '--item', name, '--tokens', '42')
        self.assertEqual(self.row(name)[9], 'a|b c')
        self.assertEqual(self.row(name)[7], '42')
        self.assertEqual(len(self.run_cli('show').splitlines()), 1)
        self.assertIn(r'a\|b c', self.log.read_text())

    def test_old_format_untouched(self):
        old = b'# Old\r\n| Item | Status |\r\n| --- | --- |\r\n| Task | old |\r\n'
        self.log.write_bytes(old)
        self.run_cli('set', '--item', 'Task', '--status', 'walked')
        self.assertTrue(self.log.read_bytes().startswith(old))
        self.assertEqual(self.row()[8], 'walked')

    def test_unrelated_table_after_own_table_untouched(self):
        tail = '\nOther table\n| A | B |\n| --- | --- |\n| X | Y |\n'
        with self.log.open('a') as handle:
            handle.write(tail)
        self.run_cli('rework', '--item', 'Task')
        self.assertTrue(self.log.read_text().endswith(tail))

    def test_negative_duration_preserves_log(self):
        original = self.log.read_bytes()
        self.run_cli('set', '--item', 'Task', '--ask', '2026-01-02 00:00', '--walkable', '2026-01-01 23:00', code=2)
        self.assertEqual(self.log.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
