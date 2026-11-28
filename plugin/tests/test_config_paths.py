# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
from pathlib import Path
import tempfile
import unittest

WORKFLOWS = Path(__file__).resolve().parents[1] / 'workflows'

def path_helpers(name):
    source = (WORKFLOWS / (name + '.js')).read_text()
    return source[source.index('def clean(value, limit):'):source.index('a=json.loads(sys.argv[2])')]

class ConfigPaths(unittest.TestCase):
    def test_realpath_containment_and_explicit_override(self):
        # The import-free runner embeds the same small boundary helper in both workflows.
        self.assertEqual(path_helpers('work-prep'), path_helpers('debug'))
        self.assertEqual(path_helpers('tag-team'), path_helpers('debug'))
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory).resolve()
            repo = parent / 'repo'
            repo.mkdir()
            (repo / 'escape').symlink_to(parent, target_is_directory=True)
            scope = {'pathlib': __import__('pathlib'), 'repo': repo}
            exec(path_helpers('work-prep'), scope)
            resolve = scope['scoped_path']
            self.assertEqual(resolve('.', repo, False), str(repo))
            self.assertEqual(resolve('choices.txt', repo, False), str(repo / 'choices.txt'))
            for path in ['..', 'escape', 'escape/choices.txt', str(parent / 'repo-sibling')]:
                with self.assertRaises(ValueError):
                    resolve(path, repo, False)
                self.assertEqual(resolve(path, repo, True), str((repo / path).resolve()))
            outside = parent / 'outside'
            outside.mkdir()
            self.assertEqual(resolve('choices.txt', outside, False), str(outside / 'choices.txt'))
            with self.assertRaises(ValueError):
                resolve('../choices.txt', outside, False)
            (outside / 'escape').symlink_to(repo, target_is_directory=True)
            with self.assertRaises(ValueError):
                resolve('escape/choices.txt', outside, False)
            self.assertEqual(scope['clean']('owner\n\x1b' + 'x' * 500, 200), 'owner' + 'x' * 195)
