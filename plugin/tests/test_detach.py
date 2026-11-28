# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest

DETACH = Path(__file__).resolve().parents[1] / "bin" / "build-kit-detach"


def cli(*a, cwd=None):
    return subprocess.run(
        [sys.executable, str(DETACH), *a],
        capture_output=True,
        text=True,
        timeout=30,
        cwd=cwd,
    )


def wait_done(run, limit=10):
    end = time.monotonic() + limit
    while time.monotonic() < end:
        r = cli("status", str(run))
        out = r.stdout.strip()
        if out.startswith("done"):
            return out
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for done in {run}")


def cleanup_pgid(run):
    try:
        pid = int((Path(run) / "pid").read_text().strip())
        if pid > 1:
            os.killpg(pid, signal.SIGKILL)
    except (OSError, ValueError):
        pass


class DetachLauncher(unittest.TestCase):
    def test_child_outlives_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            run.mkdir()
            self.addCleanup(cleanup_pgid, run)
            child = [
                sys.executable,
                "-c",
                'import time\nwhile True:\n    print("tick", flush=True); time.sleep(0.05)',
            ]
            parent = subprocess.Popen(
                [
                    "/bin/sh",
                    "-c",
                    '"$@"; exit 0',
                    "sh",
                    sys.executable,
                    str(DETACH),
                    "start",
                    str(run),
                    "--log",
                    "out.log",
                    "--",
                    *child,
                ],
                start_new_session=True,
            )
            self.assertEqual(parent.wait(timeout=10), 0)
            try:
                os.killpg(parent.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

            pid = int((run / "pid").read_text().strip())
            def size():
                try:
                    return (run / "out.log").stat().st_size
                except FileNotFoundError:
                    return 0

            def grows_past(n, limit=10):  # poll, so a busy machine is slower, not a failure
                end = time.monotonic() + limit
                while time.monotonic() < end:
                    if size() > n:
                        return size()
                    time.sleep(0.05)
                self.fail(f"log did not grow past {n} bytes within {limit}s")

            s1 = grows_past(0)
            grows_past(s1)
            os.killpg(pid, 0)
            self.assertEqual(cli("status", str(run)).stdout.strip(), "running")

            r = cli("stop", str(run), "--grace", "5")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), "done 143")
            self.assertEqual((run / "done").read_text().strip(), "143")
            with self.assertRaises(ProcessLookupError):
                os.killpg(pid, 0)
            self.assertEqual(cli("status", str(run)).stdout.strip(), "done 143")

    def test_done_records_exit_code_and_private_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            run.mkdir()
            self.addCleanup(cleanup_pgid, run)
            r = cli(
                "start",
                str(run),
                "--log",
                "out.log",
                "--",
                sys.executable,
                "-c",
                'import sys; print("hi"); sys.exit(7)',
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(wait_done(run), "done 7")
            self.assertIn("hi", (run / "out.log").read_text())
            for name in ("pid", "out.log", "done"):
                self.assertEqual(stat.S_IMODE((run / name).stat().st_mode), 0o600, name)
            self.assertFalse((run / "done.detach.tmp").exists())

    def test_existing_done_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            run.mkdir()
            self.addCleanup(cleanup_pgid, run)
            r = cli(
                "start",
                str(run),
                "--",
                "/bin/sh",
                "-c",
                "echo 125 > done; exit 0",
                cwd=str(run),
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(wait_done(run), "done 125")

    def test_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "empty"
            run.mkdir()
            st = cli("status", str(run))
            self.assertEqual(st.returncode, 1)
            self.assertEqual(st.stdout.strip(), "missing")
            sp = cli("stop", str(run))
            self.assertEqual(sp.returncode, 1)
            self.assertEqual(sp.stdout.strip(), "missing")

    def test_second_start_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            run.mkdir()
            self.addCleanup(cleanup_pgid, run)
            r1 = cli("start", str(run), "--", sys.executable, "-c", "import time; time.sleep(30)")
            self.assertEqual(r1.returncode, 0, r1.stderr)
            pid_text = (run / "pid").read_text()
            r2 = cli("start", str(run), "--", sys.executable, "-c", "print('second')")
            self.assertNotEqual(r2.returncode, 0)
            self.assertEqual((run / "pid").read_text(), pid_text)
            stop_r = cli("stop", str(run), "--grace", "5")
            self.assertEqual(stop_r.returncode, 0, stop_r.stderr)

    def test_bad_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            run.mkdir()
            self.addCleanup(cleanup_pgid, run)
            r = cli("start", str(run), "--", "/nonexistent/definitely-not-here")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(wait_done(run), "done 127")

    def test_usage_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            run.mkdir()
            self.assertEqual(cli("start", str(run), "echo", "hi").returncode, 2)
            self.assertEqual(cli("start", str(Path(tmp) / "nope"), "--", "echo", "hi").returncode, 2)
            self.assertEqual(cli("start", str(run), "--log", "a/b", "--", "echo", "hi").returncode, 2)
