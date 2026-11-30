# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""Git snapshot, diff, test-file detection, and test-failure parsing."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

TEST_PATH_RE = re.compile(
    r"(?:^|/)(?:test|tests|__tests__|spec|__snapshots__|fixtures|test_fixtures)/"
    r"|\.(?:test|spec|snap)\.[jt]sx?$"
    r"|\.snap$"
    r"|(?:^|/)test_[^/]+\.py$"
    r"|_test\.(?:py|go)$"
    r"|(?:^|/)conftest\.py$"
    r"|(?:^|/)(?:pytest|tox)\.ini$"
    r"|(?:^|/)\.coveragerc$"
    r"|(?:^|/)pyproject\.toml$"
    r"|(?:^|/)setup\.cfg$"
    r"|(?:^|/)package\.json$"
    r"|(?:^|/)(?:jest|vitest|playwright|cypress)\.config\.[mc]?[jt]s$",
    re.IGNORECASE,
)


def _git(repo: Path, args: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
    )


def is_git_repo(repo: Path) -> bool:
    r = _git(repo, ["rev-parse", "--is-inside-work-tree"])
    return r.returncode == 0 and r.stdout.strip() == "true"


def head_sha(repo: Path) -> str:
    r = _git(repo, ["rev-parse", "HEAD"])
    return r.stdout.strip() if r.returncode == 0 else ""


def branch_name(repo: Path) -> str:
    r = _git(repo, ["rev-parse", "--abbrev-ref", "HEAD"])
    return r.stdout.strip() if r.returncode == 0 else ""


def snapshot_tree(repo: Path) -> str:
    """Write a git tree object reflecting the current working tree (incl. untracked non-ignored files)
    without modifying the repository's real index."""
    tmp_dir = tempfile.mkdtemp(prefix="ajeg-snap-")
    try:
        idx = Path(tmp_dir) / "index"
        env = dict(os.environ, GIT_INDEX_FILE=str(idx))
        # Seed temp index from real index if present, else from HEAD.
        real_idx_r = _git(repo, ["rev-parse", "--git-path", "index"])
        if real_idx_r.returncode == 0:
            real_idx = Path(real_idx_r.stdout.strip())
            if not real_idx.is_absolute():
                real_idx = repo / real_idx
            if real_idx.is_file():
                shutil.copy2(real_idx, idx)
        add = _git(repo, ["add", "-A"], env=env)
        if add.returncode != 0:
            raise RuntimeError(f"git add -A failed: {add.stderr.strip()}")
        wt = _git(repo, ["write-tree"], env=env)
        if wt.returncode != 0:
            raise RuntimeError(f"git write-tree failed: {wt.stderr.strip()}")
        tree = wt.stdout.strip()
        if not re.match(r"^[0-9a-f]{40,64}$", tree):
            raise RuntimeError(f"unexpected tree hash: {tree!r}")
        return tree
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def diff_trees(repo: Path, from_tree: str, to_tree: str) -> str:
    r = _git(repo, ["diff", from_tree, to_tree])
    if r.returncode != 0:
        raise RuntimeError(f"git diff failed: {r.stderr.strip()}")
    return r.stdout


def changed_files(repo: Path, from_tree: str, to_tree: str) -> list[str]:
    r = _git(repo, ["diff", "--name-only", "--no-renames", "-z", from_tree, to_tree])
    if r.returncode != 0:
        raise RuntimeError(f"git diff --name-only failed: {r.stderr.strip()}")
    return [p for p in r.stdout.split("\0") if p]


def diff_stat(repo: Path, from_tree: str, to_tree: str) -> str:
    r = _git(repo, ["diff", "--stat", from_tree, to_tree])
    return r.stdout.strip() if r.returncode == 0 else ""


def filter_test_files(paths: list[str]) -> list[str]:
    return [p for p in paths if TEST_PATH_RE.search(p)]


def parse_failing_tests(output: str) -> tuple[list[str], str]:
    """Extract stable failing-test IDs from unittest, pytest, or node --test output.

    Returns (sorted_ids, runner_kind) where runner_kind is 'unittest'|'pytest'|'node'|'unknown'.
    """
    ids: set[str] = set()
    kind = "unknown"

    # Python unittest: FAIL: test_name (module.Class) / ERROR: test_name (module.Class)
    for m in re.finditer(r"^(?:FAIL|ERROR):\s+(\S+\s+\([^)]+\))", output, re.M):
        ids.add(m.group(1).strip())
        kind = "unittest"

    # pytest: FAILED path/to/test.py::test_name
    for m in re.finditer(r"^FAILED\s+(\S+)", output, re.M):
        ids.add(m.group(1).strip())
        kind = "pytest"

    # node --test: ✖ test name (12.3ms)
    for m in re.finditer(r"^\s*✖\s+(.+?)(?:\s+\([0-9.]+m?s\))?$", output, re.M):
        name = m.group(1).strip()
        if name and not name.startswith("failing tests"):
            ids.add(name)
            kind = "node"

    return sorted(ids), kind
