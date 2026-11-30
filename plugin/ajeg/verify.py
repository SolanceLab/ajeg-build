# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""ajeg verify — Run full test suite once, write DEVLOG test receipt, prepare owner's walk.

Zero LLM tokens! 100% deterministic local execution with approve-once trust gating
for commands read from <repo>/.build-kit.json.
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import load_repo_settings
from .git_ops import head_sha, is_git_repo, parse_failing_tests, snapshot_tree
from .runner import run_bounded_proc
from .transcript import DEVLOG_ANCHOR, RunTranscript, atomic_write_text


def _is_dirty(repo: Path) -> bool:
    if not is_git_repo(repo):
        return False
    r = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True, timeout=30)
    return r.returncode == 0 and bool(r.stdout.strip())


def _serialize_receipt_cmd(cmd: str) -> str:
    """Serialize shell command in the exact '/bin/sh -c ...' form expected by publish_gate.py."""
    clean = cmd.strip()
    if clean.startswith("/bin/sh -c "):
        return clean[:200]
    return ("/bin/sh -c " + shlex.quote(clean))[:200]


def write_devlog_receipt(
    devlog: Path,
    *,
    project: str,
    scope: str,
    commit: str,
    dirty: bool,
    cmd: str,
    exit_code: int,
    summary: str,
    duration_s: float,
    session: str = "ajeg",
) -> bool:
    if not devlog.exists() or devlog.is_symlink() or not devlog.is_file():
        return False
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    rev = f"{commit}+dirty" if dirty else commit
    short_cmd = _serialize_receipt_cmd(cmd)
    short_sum = re.sub(r"\s+", " ", summary).strip()[:160] or ("PASS" if exit_code == 0 else "FAIL")
    line = (
        f"- {stamp} · session: {session} · project: {project} · "
        f"receipt {scope} {rev} · cmd: {short_cmd} · exit {exit_code} · {short_sum} · {int(round(duration_s))}s"
    )
    content = devlog.read_text(encoding="utf-8")
    if DEVLOG_ANCHOR in content:
        updated = content.replace(DEVLOG_ANCHOR, f"{DEVLOG_ANCHOR}\n{line}", 1)
    else:
        updated = content.rstrip("\n") + "\n" + line + "\n"
    atomic_write_text(devlog, updated)
    return True


SCORE_COLUMNS = [
    "Item", "Ask", "Nod", "Walkable", "Walked",
    "Asked → walkable", "Rework rounds", "Tokens", "Status", "Lesson",
]


def _find_score_row_bin() -> str | None:
    found = shutil.which("build-kit-score-row")
    if found:
        return found
    sibling = Path(__file__).resolve().parents[1] / "bin" / "build-kit-score-row"
    if sibling.is_file() and os.access(sibling, os.X_OK):
        return str(sibling)
    return None


def _update_score_row(score_log: Path, item: str, status: str, *, walkable: bool = False, lesson: str = "", rework: bool = False) -> None:
    """Update one item row in the 10-column build-kit score table without truncating columns or surrounding prose."""
    if score_log.is_symlink():
        raise ValueError(f"score log must not be a symlink: {score_log}")
    score_log.parent.mkdir(parents=True, exist_ok=True)
    status_label = status.replace("_", " ")

    tool = _find_score_row_bin()
    if tool:
        subprocess.run([tool, "--log", str(score_log), "init"], capture_output=True, text=True, check=True)
        set_cmd = [tool, "--log", str(score_log), "set", "--item", item, "--status", status_label]
        if walkable:
            set_cmd.extend(["--walkable", "now"])
        if status_label == "walked":
            set_cmd.extend(["--walked", "now"])
        if lesson:
            set_cmd.extend(["--lesson", lesson])
        subprocess.run(set_cmd, capture_output=True, text=True, check=True)
        if rework:
            subprocess.run([tool, "--log", str(score_log), "rework", "--item", item], capture_output=True, text=True, check=True)
        return

    # Pure-Python fallback using the exact same 10-column schema, preserving all prose outside the table.
    header = "| " + " | ".join(SCORE_COLUMNS) + " |"
    sep = "| " + " | ".join(["---"] * len(SCORE_COLUMNS)) + " |"
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    if not score_log.is_file():
        lines = [header, sep]
    else:
        lines = score_log.read_text(encoding="utf-8").splitlines()
        if header not in lines:
            lines.extend(["", header, sep])

    hdr_idx = lines.index(header)
    row_start = hdr_idx + 2
    row_end = row_start
    while row_end < len(lines) and lines[row_end].strip().startswith("|"):
        row_end += 1

    updated = False
    for idx in range(row_start, row_end):
        parts = [c.strip() for c in lines[idx].strip().strip("|").split("|")]
        while len(parts) < len(SCORE_COLUMNS):
            parts.append("")
        if parts[0] == item:
            if walkable:
                parts[3] = now_str
            if status_label == "walked":
                parts[4] = now_str
            if rework:
                try:
                    parts[6] = str(int(parts[6] or "0") + 1)
                except ValueError:
                    parts[6] = "1"
            parts[8] = status_label
            if lesson:
                parts[9] = lesson
            lines[idx] = "| " + " | ".join(parts) + " |"
            updated = True
            break

    if not updated:
        new_row = [
            item, "", "",
            now_str if walkable else "",
            now_str if status_label == "walked" else "",
            "", "1" if rework else "0", "", status_label, lesson,
        ]
        lines.insert(row_end, "| " + " | ".join(new_row) + " |")

    atomic_write_text(score_log, "\n".join(lines) + "\n")


def _wait_url(url: str, timeout_s: float = 30.0, proc: subprocess.Popen[bytes] | None = None) -> tuple[bool, int | None]:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc is not None:
            rc = proc.poll()
            if rc is not None and rc != 0:
                return False, rc
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if 200 <= resp.status < 500:
                    return True, None
        except Exception:
            time.sleep(0.3)
    return False, None


def run_verify(
    *,
    repo: str,
    item: str,
    full_cmd: str = "",
    score_log: str = "",
    devlog: str = "",
    scope: str = "full",
    session: str = "ajeg",
    trust_config: bool = False,
    skip_walk: bool = False,
    run_dir: Path | None = None,
) -> dict[str, Any]:
    if scope not in ("full", "quick"):
        return {"status": "INVALID_SCOPE", "note": "scope must be 'full' or 'quick'"}

    settings = load_repo_settings(repo)
    repo_path = settings.repo
    cfg = settings.raw_config.get("verify") if isinstance(settings.raw_config.get("verify"), dict) else {}

    uses_repo_cmd = False
    eff_full = full_cmd.strip()
    if not eff_full and cfg.get("fullCmd"):
        eff_full = str(cfg["fullCmd"]).strip()
        uses_repo_cmd = True
    walk_update = "" if skip_walk else str(cfg.get("walkUpdateCmd", "")).strip()
    walk_story = "" if skip_walk else str(cfg.get("walkStoryCmd", "")).strip()
    walk_start = "" if skip_walk else str(cfg.get("walkStartCmd", "")).strip()
    walk_url = "" if skip_walk else str(cfg.get("walkUrl", "")).strip()
    if walk_update or walk_story or walk_start:
        uses_repo_cmd = True

    if uses_repo_cmd and not trust_config and not settings.trusted:
        return {
            "status": "CONFIG_UNTRUSTED",
            "note": f"verify commands in {repo_path}/.build-kit.json are not approved; run build-kit-trust {repo_path} or pass --trust-config",
        }
    if not eff_full:
        return {"status": "NO_TEST_CMD", "note": "pass --full-cmd or configure verify.fullCmd in .build-kit.json"}

    repo_root_real = repo_path.resolve()
    cfg_log = str(cfg.get("log", "")).strip()
    cfg_devlog = str(cfg.get("devlog", "")).strip()
    if not trust_config and not settings.trusted:
        for field_name, raw_p, cli_override in (
            ("verify.log", cfg_log, score_log.strip()),
            ("verify.devlog", cfg_devlog, devlog.strip()),
        ):
            if raw_p and not cli_override:
                cand = (repo_path / raw_p).resolve()
                try:
                    cand.relative_to(repo_root_real)
                except ValueError:
                    return {
                        "status": "CONFIG_UNTRUSTED",
                        "note": f"{field_name} in {repo_path}/.build-kit.json points outside the repo; run build-kit-trust {repo_path} or pass --trust-config",
                    }

    eff_log = score_log.strip() or cfg_log
    eff_devlog = Path(devlog).resolve() if devlog.strip() else (
        (repo_path / cfg_devlog).resolve() if cfg_devlog else (repo_path / "DEVLOG.md")
    )

    transcript = RunTranscript(
        "verify",
        repo_path.name,
        run_dir=run_dir,
        meta={"repo": str(repo_path), "item": item, "scope": scope, "full_cmd": eff_full},
    )

    def finish(status: str, extra: dict[str, Any], bullets: list[str]) -> dict[str, Any]:
        transcript.finish(status, extra)
        report = transcript.render_report("ajeg verify REPORT", bullets)
        return {
            "status": status,
            "item": item,
            "run_dir": str(transcript.dir),
            "report": str(report),
            "totals": transcript.totals(),
            **extra,
        }

    # 1. Run full test suite once and record receipt
    head_before = head_sha(repo_path) or "no-git"
    dirty_before = _is_dirty(repo_path)
    test_log = transcript.dir / f"{transcript.next_prefix('verify-full')}.log"
    proc = run_bounded_proc(
        ["/bin/sh", "-c", eff_full],
        cwd=repo_path,
        timeout_s=900.0,
        idle_s=300.0,
        log_path=test_log,
        env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
    )
    failing_ids, kind = parse_failing_tests(proc.output)
    head_after = head_sha(repo_path) or "no-git"
    dirty = dirty_before or _is_dirty(repo_path) or (head_before != head_after)
    last_line = next((ln.strip() for ln in reversed(proc.output.splitlines()) if ln.strip()), "")

    transcript.record_step(
        label="verify:full",
        provider="shell",
        model=kind,
        status="ok" if proc.exit_code == 0 else "fail",
        duration_s=proc.duration_s,
        exit_code=proc.exit_code,
        raw_log=test_log.name,
        note=last_line[:160],
    )
    receipt_written = write_devlog_receipt(
        eff_devlog,
        project=repo_path.name,
        scope=scope,
        commit=head_before,
        dirty=dirty,
        cmd=eff_full,
        exit_code=proc.exit_code,
        summary=last_line,
        duration_s=proc.duration_s,
        session=session,
    )

    score_path = (repo_path / eff_log).resolve() if eff_log else None
    if proc.exit_code != 0:
        if score_path:
            _update_score_row(score_path, item, "verify failed", walkable=False, rework=True)
        return finish(
            "VERIFY_FAILED",
            {
                "exit_code": proc.exit_code,
                "failing": failing_ids,
                "receipt_written": receipt_written,
                "tail": proc.output[-2000:],
            },
            [
                f"- **Full tests FAILED** (exit {proc.exit_code}, {round(proc.duration_s, 1)}s)",
                f"- **Receipt written:** {'yes' if receipt_written else 'no'}",
            ],
        )

    if skip_walk:
        return finish(
            "VERIFIED",
            {
                "exit_code": 0,
                "commit": head_before,
                "dirty": dirty,
                "receipt_written": receipt_written,
                "walk_prepared": False,
                "snapshot": snapshot_tree(repo_path) if is_git_repo(repo_path) else None,
            },
            [
                f"- **Full tests PASSED** ({round(proc.duration_s, 1)}s, commit `{head_before[:8]}{'+dirty' if dirty else ''}`)",
                f"- **Receipt written:** {'yes' if receipt_written else 'no'} (walk skipped via --skip-walk)",
            ],
        )

    # 2. Optional walk prep (update -> story -> start server)
    for label, cmd in (("walk:update", walk_update), ("walk:story", walk_story)):
        if not cmd:
            continue
        wlog = transcript.dir / f"{transcript.next_prefix(label)}.log"
        wproc = run_bounded_proc(["/bin/sh", "-c", cmd], cwd=repo_path, timeout_s=600.0, idle_s=300.0, log_path=wlog)
        transcript.record_step(
            label=label,
            provider="shell",
            model="walk",
            status="ok" if wproc.exit_code == 0 else "fail",
            duration_s=wproc.duration_s,
            exit_code=wproc.exit_code,
            raw_log=wlog.name,
        )
        if wproc.exit_code != 0:
            if score_path:
                _update_score_row(score_path, item, "verify failed", walkable=False, rework=True)
            return finish(
                "WALK_PREP_FAILED",
                {"failed_step": label, "exit_code": wproc.exit_code, "tail": wproc.output[-1500:]},
                [f"- Full tests passed, but `{label}` failed (exit {wproc.exit_code})."],
            )

    walk_pid: int | None = None
    url_ready: bool | None = None
    if walk_start:
        srv_log = transcript.dir / "walk-server.log"
        with open(srv_log, "wb") as out_fh:
            srv = subprocess.Popen(
                ["/bin/sh", "-c", walk_start],
                cwd=str(repo_path),
                stdin=subprocess.DEVNULL,
                stdout=out_fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            walk_pid = srv.pid
        if walk_url:
            url_ready, exited_rc = _wait_url(walk_url, timeout_s=30.0, proc=srv)
            if exited_rc is not None:
                return finish(
                    "WALK_START_FAILED",
                    {"walk_pid": walk_pid, "exit_code": exited_rc, "walk_url": walk_url},
                    [f"- Walk start command exited immediately with status {exited_rc} before serving {walk_url}."],
                )
            if not url_ready:
                return finish(
                    "WALK_URL_TIMEOUT",
                    {"walk_pid": walk_pid, "walk_url": walk_url},
                    [f"- Walk server (pid {walk_pid}) did not answer at {walk_url} within 30s."],
                )
        else:
            time.sleep(0.3)
            rc_now = srv.poll()
            if rc_now is not None and rc_now != 0:
                return finish(
                    "WALK_START_FAILED",
                    {"walk_pid": walk_pid, "exit_code": rc_now},
                    [f"- Walk start command exited immediately with status {rc_now}."],
                )

    if score_path:
        _update_score_row(score_path, item, "ready to walk", walkable=True)

    return finish(
        "READY_TO_WALK",
        {
            "exit_code": 0,
            "commit": head_before,
            "dirty": dirty,
            "receipt_written": receipt_written,
            "walk_pid": walk_pid,
            "walk_url": walk_url or None,
            "url_ready": url_ready,
            "snapshot": snapshot_tree(repo_path) if is_git_repo(repo_path) else None,
        },
        [
            f"- **Full tests PASSED** ({round(proc.duration_s, 1)}s, commit `{head_before[:8]}{'+dirty' if dirty else ''}`)",
            f"- **Receipt written:** {'yes' if receipt_written else 'no'}",
            *( [f"- **Walk URL:** {walk_url} (pid {walk_pid})"] if walk_url else [] ),
        ],
    )
