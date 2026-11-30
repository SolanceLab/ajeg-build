# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "plugin" / 'bin' / 'build-kit-lessons'
spec = importlib.util.spec_from_file_location('build_kit_lessons', SCRIPT, loader=SourceFileLoader('build_kit_lessons', str(SCRIPT)))
lessons = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lessons)
PROPOSED = re.compile(r'^- L(\d+) · \d{4}-\d{2}-\d{2} · proposed · step: \w+ · lesson: .+ · evidence: .+$')
SEP = ' · '
ENV = {**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_SYSTEM': os.devnull, 'PYTHONDONTWRITEBYTECODE': '1'}


def cli(*args, cwd=None):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, cwd=cwd, env=ENV)


class LessonsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name).resolve()
        self.file = str(self.dir / 'LESSONS.md')

    def run_(self, *args):
        return cli('--file', self.file, *args)

    def propose(self, lesson='a lesson', step='build'):
        r = self.run_('propose', '--step', step, '--lesson', lesson, '--evidence', 'seen')
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def text(self):
        return Path(self.file).read_text()

    def test_first_propose_makes_header_and_one_anchor(self):
        line = self.propose()
        self.assertRegex(line, PROPOSED)
        self.assertTrue(line.startswith('- L1 '))
        self.assertEqual(self.text().count(lessons.ANCHOR), 1)
        self.assertEqual(self.text().count('- L1 '), 1)

    def test_numbers_never_reused(self):
        for _ in range(3):
            self.propose()
        self.assertEqual(self.run_('drop', 'L3', '--who', 'Riley', '--words', 'no').returncode, 0)
        self.assertTrue(self.propose().startswith('- L4 '))

    def test_refuse_without_who_or_words(self):
        self.propose()
        before = self.text()
        for verb in ('approve', 'drop'):
            for extra in (['--words', 'ok'], ['--who', 'Riley'], ['--who', 'Riley', '--words', '   '], ['--who', ' ', '--words', 'ok']):
                r = self.run_(verb, 'L1', *extra)
                self.assertNotEqual(r.returncode, 0, (verb, extra))
                self.assertEqual(self.text(), before)
        self.assertIn(' proposed ', self.text())

    def test_approve_keeps_or_edits_lesson(self):
        self.propose('original')
        self.propose('second')
        r = self.run_('approve', 'L1', '--who', 'Riley', '--words', 'yes, that is right', '--lesson', 'edited')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('lesson: edited', r.stdout)
        self.assertTrue(r.stdout.strip().endswith(' · yes: Riley ("yes, that is right")'))
        r = self.run_('approve', 'L2', '--who', 'Riley', '--words', 'fine')
        self.assertIn('lesson: second', r.stdout)

    def test_drop_and_state_checks(self):
        self.propose()
        r = self.run_('drop', 'L1', '--who', 'Riley', '--words', 'not true')
        self.assertTrue(r.stdout.strip().endswith(' · no: Riley ("not true")'))
        before = self.text()
        r = self.run_('approve', 'L1', '--who', 'Riley', '--words', 'yes')
        self.assertEqual(r.returncode, 1)
        r2 = self.run_('approve', 'L9', '--who', 'Riley', '--words', 'yes')
        self.assertEqual(r2.returncode, 1)
        self.assertEqual(self.run_('approve', 'x1', '--who', 'R', '--words', 'y').returncode, 2)
        self.assertEqual(self.text(), before)

    def test_approved_and_list(self):
        self.assertEqual(self.run_('approved').stdout, '')
        self.propose('one')
        self.propose('two')
        self.assertEqual(self.run_('approved').stdout, '')
        self.run_('approve', 'L2', '--who', 'Riley', '--words', 'yes')
        out = self.run_('approved')
        self.assertEqual(out.returncode, 0)
        self.assertEqual(len(out.stdout.strip().splitlines()), 1)
        self.assertIn('L2', out.stdout)
        prop = self.run_('list', '--status', 'proposed').stdout.strip().splitlines()
        self.assertEqual(len(prop), 1)
        self.assertIn('L1', prop[0])

    def test_repeats(self):
        for _ in range(3):
            self.propose(step='verify')
        self.run_('approve', 'L1', '--who', 'R', '--words', 'y')
        self.assertEqual(self.run_('repeats').stdout, '')
        self.run_('approve', 'L2', '--who', 'R', '--words', 'y')
        self.run_('drop', 'L3', '--who', 'R', '--words', 'n')
        self.assertEqual(self.run_('repeats').stdout.strip(), 'verify · 2 approved lessons: L1, L2')

    def test_cleaning(self):
        line = self.propose('first\nsecond · third·fourth')
        self.assertEqual(len(line.split(SEP)), 6)
        self.run_('approve', 'L1', '--who', 'R', '--words', 'say "yes"')
        self.assertIn('("say \'yes\'")', self.text())
        self.assertEqual(len(self.text().splitlines()[-1].split(SEP)), 7)

    def test_invalid_step(self):
        r = self.run_('propose', '--step', 'nope', '--lesson', 'a', '--evidence', 'b')
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(self.file))

    def test_git_checkout_leaves_it_untracked(self):
        repo = self.dir / 'repo'
        repo.mkdir()
        g = lambda *a: subprocess.run(['git', '-C', str(repo), *a], capture_output=True, text=True, env=ENV)
        g('init', '-q')
        (repo / 'f').write_text('x')
        g('add', 'f')
        g('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'init')
        r = cli('propose', '--step', 'prep', '--lesson', 'l', '--evidence', 'e', cwd=str(repo))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(g('status', '--porcelain').stdout.strip(), '?? LESSONS.md')
        self.assertEqual(len(g('log', '--oneline').stdout.splitlines()), 1)
        self.assertEqual(g('diff', '--cached').stdout, '')

    def test_rewrite_leaves_other_lines_alone(self):
        self.propose('one')
        self.propose('two')
        lines = self.text().splitlines(keepends=True)
        self.run_('approve', 'L1', '--who', 'R', '--words', 'y')
        after = self.text().splitlines(keepends=True)
        self.assertEqual(len(lines), len(after))
        self.assertEqual([i for i in range(len(lines)) if lines[i] != after[i]], [len(lines) - 2])

    def test_missing_file_and_no_git(self):
        for cmd in ('list', 'approved', 'repeats'):
            r = cli('--file', str(self.dir / 'nope' / 'LESSONS.md'), cmd)
            self.assertEqual((r.returncode, r.stdout), (0, ''))
            r = cli(cmd, cwd=str(self.dir))
            self.assertEqual((r.returncode, r.stdout), (0, ''))
        self.assertEqual(os.listdir(self.dir), [])
        self.assertEqual(cli('propose', '--step', 'prep', '--lesson', 'l', '--evidence', 'e', cwd=str(self.dir)).returncode, 3)
        self.assertEqual(cli('--file', self.file, 'approve', 'L1', '--who', 'R', '--words', 'y').returncode, 1)
        self.assertFalse(os.path.exists(self.file))
        self.propose()
        self.assertTrue(os.path.exists(self.file))
        # --file belongs to the root position only
        self.assertNotEqual(cli('list', '--file', self.file).returncode, 0)

    def test_approved_brief_is_newest_first_without_evidence_or_words(self):
        for n in ('first', 'second'):
            self.propose(n)
        for i in ('L1', 'L2'):
            self.assertEqual(self.run_('approve', i, '--who', 'Riley', '--words', 'quoted words').returncode, 0)
        out = self.run_('approved', '--brief').stdout.splitlines()
        self.assertEqual(out, ['L2 · step: build · second', 'L1 · step: build · first'])
        self.assertNotIn('yes:', ''.join(out))
        self.assertNotIn('evidence:', ''.join(out))


class TrackedLessonsAreNotRead(unittest.TestCase):
    def test_tracked_or_symlinked_file_gives_no_lessons(self):
        import subprocess, tempfile
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull)
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(['git', 'init', '-q', d], check=True, env=env)
            f = os.path.join(d, 'LESSONS.md')
            run = lambda *a: subprocess.run([sys.executable, SCRIPT, '--file', f, *a], capture_output=True, text=True, env=env)
            run('propose', '--step', 'prep', '--lesson', 'keep plans short', '--evidence', 'e')
            run('approve', 'L1', '--who', 'Riley', '--words', 'yes')
            self.assertIn('keep plans short', run('approved').stdout)
            subprocess.run(['git', '-C', d, 'add', 'LESSONS.md'], check=True, env=env)
            r = run('approved')
            self.assertEqual(r.stdout, '')
            self.assertIn('tracked in git', r.stderr)
            self.assertEqual(run('repeats').stdout, '')
            subprocess.run(['git', '-C', d, 'rm', '-q', '--cached', 'LESSONS.md'], check=True, env=env)
            subprocess.run(['git', '-C', d, 'add', '-f', 'LESSONS.md'], check=True, env=env)
            subprocess.run(['git', '-C', d, 'mv', '-f', 'LESSONS.md', 'lessons.md'], check=False, env=env)
            if os.path.exists(os.path.join(d, 'LESSONS.md')):  # case-insensitive disk: same file, other case in git
                self.assertEqual(run('approved').stdout, '')
            link = os.path.join(d, 'link.md')
            os.symlink(f, link)
            self.assertEqual(subprocess.run([sys.executable, SCRIPT, '--file', link, 'approved'], capture_output=True, text=True, env=env).stdout, '')


if __name__ == '__main__':
    unittest.main()
