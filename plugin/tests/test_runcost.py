# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import importlib.util
import io
import json
import re
import subprocess
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).parents[1] / 'bin' / 'build-kit-runcost'
spec = importlib.util.spec_from_file_location('build_kit_runcost', SCRIPT, loader=SourceFileLoader('build_kit_runcost', str(SCRIPT)))
runcost = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runcost)
ANCHOR = runcost.ANCHOR

SAMPLE = {
    'totalTokens': 1234,
    'result': {'status': 'GREEN'},
    'workflowProgress': [
        {'label': 'C', 'tokens': 300, 'durationMs': 60000},
        {'label': 'A', 'tokens': 900, 'durationMs': 60000},
        {'label': 'D', 'tokens': 100, 'durationMs': 40000},
        {'label': 'B', 'tokens': 500, 'durationMs': 30000},
        {'label': 'E', 'tokens': 50, 'durationMs': 21000},
    ],
}
LINE = re.compile(r'^- \d{4}-\d{2}-\d{2} (?:[01]\d|2[0-3]):[0-5]\d · session: S · project: P · run tag-team GREEN · tokens 1234 · time 4m · top: A 900, B 500, C 300 · timetable: \S+\.md$')


def run_main(text, *argv):
    err, out = io.StringIO(), io.StringIO()
    with mock.patch.object(sys, 'stdin', io.StringIO(text)), redirect_stderr(err), redirect_stdout(out):
        code = runcost.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class RunCostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.devlog = Path(self.temp.name) / 'DEVLOG.md'
        self.state = Path(self.temp.name) / 'state'
        patcher = mock.patch.dict(os.environ, {'XDG_STATE_HOME': str(self.state)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def record(self, text, workflow='tag-team'):
        return run_main(text, '--workflow', workflow, '--devlog', str(self.devlog), '--session', 'S', '--project', 'P')

    def test_line_shape_top3_minutes_status(self):
        code, out, err = self.record(json.dumps(SAMPLE))
        self.assertEqual(code, 0)
        self.assertRegex(out.strip(), LINE)
        self.assertEqual(err, '')
        self.assertIn(out.strip(), self.devlog.read_text())

    def test_status_ok_failed_and_bool_tokens(self):
        self.assertIn('run verify failed', runcost.run_line('t', 'S', 'P', 'verify', {'ok': False}))
        self.assertIn('run verify ok', runcost.run_line('t', 'S', 'P', 'verify', {'ok': True}))
        line = runcost.run_line('t', 'S', 'P', 'verify', {'totalTokens': True, 'status': 'x',
                                'workflowProgress': [{'label': 'a', 'tokens': True, 'durationMs': True}]})
        self.assertIn('tokens unknown', line)
        self.assertIn('time unknown', line)
        self.assertIn('top: none', line)

    def test_wrapped_and_nested_input(self):
        wrapped = 'Workflow finished. Output: ' + json.dumps(SAMPLE) + ' trailing prose'
        self.assertEqual(runcost.extract_json(wrapped)['totalTokens'], 1234)
        nested = json.dumps({'output': json.dumps(SAMPLE)})
        self.assertEqual(runcost.extract_json(nested)['totalTokens'], 1234)
        early = '{} some words ' + json.dumps(SAMPLE)
        self.assertEqual(runcost.extract_json(early)['totalTokens'], 1234)

    def test_missing_fields_exit_0_with_note(self):
        code, out, err = self.record('{"status":"x"}')
        self.assertEqual(code, 0)
        for word in ('tokens unknown', 'time unknown', 'top: none'):
            self.assertIn(word, out)
        self.assertIn('missing', err)

    def test_no_json_exit_2_writes_nothing(self):
        code, out, err = self.record('hello')
        self.assertEqual(code, 2)
        self.assertFalse(self.devlog.exists())

    def timetable_of(self, out):
        return Path(re.search(r'timetable: (\S+)$', out.strip()).group(1))

    def test_timetable_uses_duration_and_names_the_model(self):
        data = {'totalTokens': 5, 'status': 'GREEN', 'workflowProgress': [
            {'label': 'Code', 'model': 'sonnet', 'tokens': 5, 'durationMs': 90000}]}
        code, out, err = self.record(json.dumps(data))
        self.assertEqual(code, 0)
        text = self.timetable_of(out).read_text()
        self.assertRegex(text, r'\| Code \(sonnet\) \| 1\.5 \| 5 \| ')
        self.assertIn('- Code (sonnet): 1.5 min', text)
        self.assertIn('minutes unknown', text.splitlines()[0])

    def test_timetable_rows_in_start_order_with_minutes(self):
        base = 1_700_000_000_000
        data = {'totalTokens': 30, 'status': 'GREEN', 'workflowProgress': [
            {'label': 'late', 'tokens': 20, 'startedAt': base + 600000, 'lastProgressAt': base + 720000},
            {'label': 'early', 'tokens': 10, 'startedAt': base, 'lastProgressAt': base + 90000},
            {'phase': 'Code'}]}
        code, out, err = self.record(json.dumps(data))
        self.assertEqual(code, 0)
        path = self.timetable_of(out)
        self.assertTrue(str(path).startswith(str(self.state / 'build-kit' / 'runs' / 'P')))
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(path.parent).st_mode & 0o777, 0o700)
        text = path.read_text()
        self.assertTrue(text.startswith('# run tag-team GREEN · tokens 30 · minutes 12.0'))
        rows = [l for l in text.splitlines() if ' | ' in l and not l.startswith('HH:MM')]
        self.assertEqual(len(rows), 2)
        self.assertRegex(rows[0], r'^\d\d:\d\d \| early \| 1\.5 \| 10 \| $')
        self.assertRegex(rows[1], r'^\d\d:\d\d \| late \| 2\.0 \| 20 \| $')
        self.assertIn('- late: 2.0 min', text.split('3 longest steps:')[1])
        self.assertIn(' · timetable: %s' % path, self.devlog.read_text())

    def test_timetable_missing_timings_say_unknown(self):
        data = {'totalTokens': 5, 'workflowProgress': [{'label': 'x'}, {'label': 'y', 'tokens': 3, 'startedAt': 1_700_000_000_000}]}
        code, out, err = self.record(json.dumps(data))
        self.assertEqual(code, 0)
        text = self.timetable_of(out).read_text()
        self.assertIn('| y | unknown | 3 | ', text)
        self.assertIn('unknown | x | unknown | unknown | ', text)
        self.assertIn('minutes unknown', text)

    def run_cli(self, text, *extra):
        return subprocess.run([sys.executable, str(SCRIPT), '--workflow', 'verify', '--devlog', str(self.devlog),
                               '--session', 'S', '--project', 'P', *extra],
                              input=text, capture_output=True, text=True)

    def test_end_to_end_anchor_and_header(self):
        self.devlog.write_text('# P DEVLOG\n\n%s\n- old line\n' % ANCHOR)
        r = self.run_cli(json.dumps(SAMPLE))
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = self.devlog.read_text().splitlines()
        self.assertEqual(lines[2], ANCHOR)
        self.assertIn('run verify GREEN', lines[3])
        self.assertEqual(lines[4], '- old line')

    def test_new_file_gets_header_and_two_anchors_fail(self):
        r = self.run_cli(json.dumps(SAMPLE))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.devlog.read_text().startswith('# P DEVLOG\n\n%s\n- ' % ANCHOR))
        self.devlog.write_text('%s\n%s\n' % (ANCHOR, ANCHOR))
        self.assertEqual(self.run_cli(json.dumps(SAMPLE)).returncode, 3)



class LinkedDevlogRefused(unittest.TestCase):
    def test_a_linked_devlog_is_not_written_through(self):
        import subprocess, tempfile
        with tempfile.TemporaryDirectory() as d:
            real = os.path.join(d, 'elsewhere.md')
            with open(real, 'w') as fh:
                fh.write('keep\n')
            link = os.path.join(d, 'DEVLOG.md')
            os.symlink(real, link)
            r = subprocess.run([sys.executable, SCRIPT, '--workflow', 'tag-team', '--devlog', link],
                               env={**os.environ, 'XDG_STATE_HOME': os.path.join(d, 'state')},
                               input='{"totalTokens": 5, "workflowProgress": []}', capture_output=True, text=True)
            self.assertEqual(r.returncode, 3)
            with open(real) as fh:
                self.assertEqual(fh.read(), 'keep\n')

if __name__ == '__main__':
    unittest.main()
