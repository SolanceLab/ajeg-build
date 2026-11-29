# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""Run unittest modules in parallel worker processes and fail if any test fails or goes missing.

Usage: python3 tests/run_parallel.py <dir> <module> [<module> ...] [--workers N]
"""
import os
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor


def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def worker(result_file, ids):
    """Run ids and write the count to a file, so test output can never change it."""
    sys.path.insert(0, os.getcwd())  # the parent starts workers in the requested directory; it must win over tests/
    result = unittest.TextTestRunner(stream=sys.stderr).run(unittest.defaultTestLoader.loadTestsFromNames(ids))
    with open(result_file, 'w') as f:
        json.dump({'testsRun': result.testsRun}, f)
    return 0 if result.wasSuccessful() else 1


def main(argv):
    if argv and argv[0] == '--worker':
        return worker(argv[1], argv[2:])
    workers = int(os.environ.get('TEST_WORKERS') or min(os.cpu_count() or 2, 8))
    args = []
    i = 0
    while i < len(argv):
        if argv[i] == '--workers':
            workers = int(argv[i + 1])
            i += 2
        else:
            args.append(argv[i])
            i += 1
    if len(args) < 2:
        print(__doc__)
        return 2
    directory = os.path.abspath(args[0])
    sys.path.insert(0, directory)
    os.environ['GIT_CONFIG_NOSYSTEM'] = '1'
    ids = []
    bad = False
    for name in args[1:]:
        for test in flatten(unittest.defaultTestLoader.loadTestsFromName(name)):
            if isinstance(test, unittest.loader._FailedTest):
                print(f'cannot load {name}: {test._exception}')
                bad = True
            else:
                ids.append(test.id())
    ids.sort()
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM='1', PYTHONDONTWRITEBYTECODE='1')
    env['PYTHONPATH'] = os.pathsep.join(p for p in (directory, os.environ.get('PYTHONPATH')) if p)
    shards = [s for s in (ids[k::max(workers, 1)] for k in range(max(workers, 1))) if s]
    start = time.time()
    tmp = tempfile.mkdtemp()
    files = [os.path.join(tmp, f'{k}.json') for k in range(len(shards))]
    procs = [subprocess.Popen([sys.executable, '-W', 'ignore', os.path.abspath(__file__), '--worker', rf, *s],
                              cwd=directory, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
             for rf, s in zip(files, shards)]
    with ThreadPoolExecutor(len(procs) or 1) as pool:
        outputs = list(pool.map(lambda p: p.communicate()[0], procs))
    ran = 0
    for p, out, rf in zip(procs, outputs, files):
        try:
            with open(rf) as f:
                ran += json.load(f)['testsRun']
        except (OSError, ValueError, KeyError):
            pass
        if p.returncode != 0:
            print(out)
            bad = True
        elif 'skipped=' in out:
            print(out.strip().splitlines()[-1])
    shutil.rmtree(tmp, True)
    if ran != len(ids):
        print(f'ran {ran} of {len(ids)} tests')
        bad = True
    print(f'ran {ran} tests in {time.time() - start:.1f} s across {len(procs)} workers')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
