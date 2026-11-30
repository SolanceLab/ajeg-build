# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).parents[1] / "plugin"
CLI = PLUGIN / 'bin' / 'build-kit-handoff'
SKILL_DIR = PLUGIN / 'skills' / 'talk-first'
SHIP = PLUGIN / 'skills' / 'ship-rail'
sys.path.insert(0, str(SHIP))
import kit_settings  # noqa: E402


def owner_words(private=None):
    """Generic file names the scan bars, plus the owner's own terms from the settings (kit_settings.private_words)."""
    parts = ['Key' + 'chain', 'MAP' + r'\.md', 'DECISIONS' + r'\.md']
    if private is None:
        private = kit_settings.private_words()
    if private:
        parts.append(private)
    return re.compile('|'.join(parts))


OWNER_WORDS = owner_words()
FIRST_LINE = re.compile(r'^Goal: <goal> \(from: <source>\)$')
from release_check import REQUIRED_NOTICE  # noqa: E402  (the one place the public notice is written)
HOLDER = re.search(r'Copyright \(c\) 2026 (.+?) \(', REQUIRED_NOTICE).group(1)
COPYRIGHT = re.compile(r'(?:build-kit|ajeg) — Copyright \(c\) 2026 ' + re.escape(HOLDER))
BASE_ENV = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}


def cli(settings, *args, env=None):
    e = {**BASE_ENV, 'BUILD_KIT_SETTINGS': str(settings), **(env or {})}
    return subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, stdin=subprocess.DEVNULL, env=e)


class HandoffCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name).resolve()
        self.file = self.dir / 'settings.json'

    def seed(self, data):
        self.file.write_text(json.dumps(data))

    def test_get_unset(self):
        r = cli(self.file, 'get')
        self.assertEqual((r.returncode, r.stdout.strip()), (0, 'UNSET'))
        self.seed({'owner_name': 'x'})
        r = cli(self.file, 'get')
        self.assertEqual((r.returncode, r.stdout.strip()), (0, 'UNSET'))

    def test_shapes(self):
        r = cli(self.file, 'shapes')
        self.assertEqual(r.stdout.split(), ['chat-summary', 'one-page', 'sketch-and-plan', 'slide-deck'])

    def test_set_keeps_other_keys(self):
        self.seed({'owner_name': 'x', 'signer': '/s'})
        r = cli(self.file, 'set', '--shape', 'one-page', '--who', 'w', '--words', 'this one')
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(self.file.read_text())
        self.assertEqual(data, {'owner_name': 'x', 'signer': '/s', 'handoff': {'shape': 'one-page'}})
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ['settings.json'])
        got = json.loads(cli(self.file, 'get').stdout)
        self.assertEqual(got['shape'], 'one-page')
        self.assertEqual(got['templatePath'], os.path.realpath(SKILL_DIR / 'handoffs' / 'one-page.md'))

    def test_set_notes_and_template(self):
        tpl = self.dir / 'mine.md'
        tpl.write_text('Goal: x')
        r = cli(self.file, 'set', '--shape', 'mine', '--template', str(tpl), '--notes', 'short\nplease', '--who', 'w', '--words', 'w')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(self.file.read_text())['handoff'], {'shape': 'mine', 'template': str(tpl), 'notes': 'short please'})

    def test_bundled_shape_with_missing_template_refused(self):
        self.seed({'a': 1})
        before = self.file.read_text()
        r = cli(self.file, 'set', '--shape', 'one-page', '--template', str(self.dir / 'missing.md'), '--who', 'w', '--words', 'w')
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.file.read_text(), before)

    def test_unknown_shape_refused(self):
        self.seed({'a': 1})
        before = self.file.read_text()
        for extra in ([], ['--template', str(self.dir / 'missing.md')]):
            r = cli(self.file, 'set', '--shape', 'nope', *extra, '--who', 'w', '--words', 'w')
            self.assertEqual(r.returncode, 2)
            self.assertEqual(self.file.read_text(), before)
        tpl = self.dir / 't.md'
        tpl.write_text('Goal: x')
        self.assertEqual(cli(self.file, 'set', '--shape', 'nope', '--template', str(tpl), '--who', 'w', '--words', 'w').returncode, 0)

    def test_shape_name_rule_matches_prep(self):
        tpl = self.dir / 't.md'
        tpl.write_text('Goal: x')
        r = cli(self.file, 'set', '--shape', 'my shape', '--template', str(tpl), '--who', 'w', '--words', 'w')
        self.assertEqual(r.returncode, 2)
        self.assertFalse(self.file.exists())

    def test_who_words_required(self):
        self.seed({'a': 1})
        before = self.file.read_text()
        self.assertEqual(cli(self.file, 'set', '--shape', 'one-page', '--words', 'w').returncode, 2)
        self.assertEqual(cli(self.file, 'set', '--shape', 'one-page', '--who', 'w').returncode, 2)
        self.assertEqual(cli(self.file, 'set', '--shape', 'one-page', '--who', ' ', '--words', 'w').returncode, 2)
        self.assertEqual(self.file.read_text(), before)

    def test_symlink_refused(self):
        target = self.dir / 'real.json'
        target.write_text('{"a": 1}')
        self.file.symlink_to(target)
        r = cli(self.file, 'set', '--shape', 'one-page', '--who', 'w', '--words', 'w')
        self.assertEqual(r.returncode, 3)
        self.assertEqual(target.read_text(), '{"a": 1}')

    def test_invalid_json_refused(self):
        self.file.write_text('{')
        r = cli(self.file, 'set', '--shape', 'one-page', '--who', 'w', '--words', 'w')
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.file.read_text(), '{')
        self.assertEqual(cli(self.file, 'get').returncode, 1)

    def test_path_parity_with_kit_settings(self):
        old = os.environ.get('BUILD_KIT_SETTINGS')
        os.environ['BUILD_KIT_SETTINGS'] = str(self.file)
        try:
            self.assertEqual(kit_settings.settings_path(), str(self.file))
        finally:
            if old is None:
                del os.environ['BUILD_KIT_SETTINGS']
            else:
                os.environ['BUILD_KIT_SETTINGS'] = old
        env = {**BASE_ENV, 'HOME': str(self.dir)}
        env.pop('BUILD_KIT_SETTINGS', None)
        r = subprocess.run([sys.executable, str(CLI), 'set', '--shape', 'one-page', '--who', 'w', '--words', 'w'],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.dir / '.config' / 'build-kit' / 'settings.json').is_file())


class GetNormaliseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name).resolve()
        self.file = self.dir / 'settings.json'

    def test_whitespace_shape_is_unset(self):
        self.file.write_text(json.dumps({'handoff': {'shape': '   '}}))
        r = cli(self.file, 'get')
        self.assertEqual((r.returncode, r.stdout.strip()), (0, 'UNSET'))

    def test_tilde_template_expanded(self):
        (self.dir / 'm.md').write_text('x')
        self.file.write_text(json.dumps({'handoff': {'shape': 'mine', 'template': '~/m.md'}}))
        r = cli(self.file, 'get', env={'HOME': str(self.dir)})
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)['templatePath'], str(self.dir / 'm.md'))

    def test_unreadable_template_fails_closed(self):
        self.file.write_text(json.dumps({'handoff': {'shape': 'one-page', 'template': str(self.dir / 'gone.md')}}))
        r = cli(self.file, 'get')
        self.assertEqual(r.returncode, 1)
        self.assertIn('not a readable file', r.stderr)

    def test_unknown_shape_without_template_fails_closed(self):
        self.file.write_text(json.dumps({'handoff': {'shape': 'nope'}}))
        self.assertEqual(cli(self.file, 'get').returncode, 1)

    def test_symlink_target_with_newline_fails_closed(self):
        target = self.dir / 'a\nb.md'
        target.write_text('x')
        link = self.dir / 'link.md'
        link.symlink_to(target)
        self.file.write_text(json.dumps({'handoff': {'shape': 'mine', 'template': str(link)}}))
        self.assertEqual(cli(self.file, 'get').returncode, 1)
        r = cli(self.file, 'set', '--shape', 'mine', '--template', str(link), '--who', 'a', '--words', 'b')
        self.assertEqual(r.returncode, 2)

    @unittest.skipIf(os.geteuid() == 0, 'root reads mode 000 files')
    def test_unreadable_bundled_template_fails_closed(self):
        b = self.dir / 'locked.md'
        b.write_text('x')
        os.chmod(b, 0)
        self.addCleanup(os.chmod, b, 0o600)
        self.file.write_text(json.dumps({'handoff': {'shape': 'one-page', 'template': str(b)}}))
        self.assertEqual(cli(self.file, 'get').returncode, 1)

    def test_nul_in_template_fails_closed(self):
        self.file.write_text(json.dumps({'handoff': {'shape': 'one-page', 'template': 'bad\u0000path'}}))
        r = cli(self.file, 'get')
        self.assertEqual(r.returncode, 1)
        self.assertNotIn('Traceback', r.stderr)

    def test_bad_shape_name_fails_closed(self):
        for bad in ('has space', 'bad\u0000name'):
            self.file.write_text(json.dumps({'handoff': {'shape': bad}}))
            r = cli(self.file, 'get')
            self.assertEqual(r.returncode, 1, bad)
            self.assertNotIn('Traceback', r.stderr)

    def test_non_string_template_fails_closed(self):
        self.file.write_text(json.dumps({'handoff': {'shape': 'one-page', 'template': 42}}))
        self.assertEqual(cli(self.file, 'get').returncode, 1)

    def test_symlinked_install_resolves_bundled(self):
        link = self.dir / 'build-kit-handoff'
        link.symlink_to(CLI)
        self.file.write_text(json.dumps({'handoff': {'shape': 'one-page'}}))
        e = {**BASE_ENV, 'BUILD_KIT_SETTINGS': str(self.file)}
        r = subprocess.run([sys.executable, str(link), 'get'], capture_output=True, text=True, env=e)
        self.assertEqual(json.loads(r.stdout)['templatePath'], os.path.realpath(SKILL_DIR / 'handoffs' / 'one-page.md'))


class AccessorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.file = Path(self.temp.name) / 's.json'
        self.old = os.environ.get('BUILD_KIT_SETTINGS')
        os.environ['BUILD_KIT_SETTINGS'] = str(self.file)
        self.addCleanup(self.restore)

    def restore(self):
        if self.old is None:
            os.environ.pop('BUILD_KIT_SETTINGS', None)
        else:
            os.environ['BUILD_KIT_SETTINGS'] = self.old

    def test_accessor(self):
        self.assertIsNone(kit_settings.handoff())
        self.file.write_text(json.dumps({'handoff': {'shape': 'one-page', 'notes': 'short'}}))
        self.assertEqual(kit_settings.handoff(), {'shape': 'one-page', 'notes': 'short'})
        self.file.write_text(json.dumps({'handoff': {'shape': '  '}}))
        self.assertIsNone(kit_settings.handoff())
        self.file.write_text(json.dumps({'handoff': 'one-page'}))
        self.assertIsNone(kit_settings.handoff())
        self.file.write_text(json.dumps({'handoff': {'shape': 'm', 'template': '~/t.md'}}))
        self.assertEqual(kit_settings.handoff()['template'], os.path.expanduser('~/t.md'))


class SkillAndTemplateTests(unittest.TestCase):
    def test_templates_first_line(self):
        files = sorted((SKILL_DIR / 'handoffs').glob('*.md'))
        self.assertEqual([f.stem for f in files], ['chat-summary', 'one-page', 'sketch-and-plan', 'slide-deck'])
        for f in files:
            first = f.read_text().splitlines()[0]
            self.assertRegex(first, FIRST_LINE, f.name)

    def test_skill_frontmatter(self):
        text = (SKILL_DIR / 'SKILL.md').read_text()
        self.assertTrue(text.startswith('---\n'))
        end = text.index('\n---\n', 4)
        front = text[4:end]
        self.assertNotIn('\t', front)
        self.assertIn('name: talk-first', front.splitlines())
        lines = front.splitlines()
        i = lines.index('description: >-')
        body = lines[i + 1:]
        self.assertTrue(body and all(l.startswith('  ') and l.strip() for l in body))
        rest = text[end:]
        for word in ('work-prep', 'goalSource', 'plan.md', 'build-kit-handoff'):
            self.assertIn(word, rest)

    def test_no_owner_names(self):
        for f in list(SKILL_DIR.rglob('*.md')):
            self.assertIsNone(OWNER_WORDS.search(f.read_text()), f.name)
        for n, line in enumerate(CLI.read_text().splitlines(), 1):
            if n > 2:
                self.assertIsNone(OWNER_WORDS.search(line), 'cli line %d' % n)

    def test_owner_words_include_settings_terms(self):
        words = owner_words('Zorblat|Quuxville')
        self.assertIsNotNone(words.search('hello Zorblat'))
        self.assertIsNotNone(words.search('Quuxville'))
        self.assertIsNone(words.search('plain text'))

    def test_copyright_on_code_files_only(self):
        lines = CLI.read_text().splitlines()
        self.assertEqual(lines[0], '#!/usr/bin/env python3')
        self.assertRegex(lines[1], COPYRIGHT)
        self.assertRegex(Path(__file__).read_text().splitlines()[0], COPYRIGHT)
        for f in SKILL_DIR.rglob('*.md'):
            self.assertIsNone(COPYRIGHT.search(f.read_text()), f.name)


if __name__ == '__main__':
    unittest.main()
