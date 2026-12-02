# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""ajeg verify — Run full test suite once, write DEVLOG test receipt, prepare owner's walk.

Zero LLM tokens! 100% deterministic local execution with approve-once trust gating
for commands read from <repo>/.build-kit.json.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import ConfigError, load_repo_settings
from .git_ops import head_sha, is_git_repo, parse_failing_tests, snapshot_tree
from .runner import run_bounded_proc
from .ui_check import VIEWPORTS, PlaywrightBrowser, UiCannotRun, app_already_listening, changed_files, parse_ui_config, run_ui_check, touches_ui
from .transcript import DEVLOG_ANCHOR, ReceiptError, RunTranscript, atomic_write_text, has_shared_history, open_artifact


def _is_dirty(repo: Path) -> bool:
    try:
        if not is_git_repo(repo):
            return False
        r = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return True  # git failed: never claim a clean tree
    return r.returncode == 0 and bool(r.stdout.strip())


def _head(repo: Path) -> str:
    try:
        return head_sha(repo) or "no-git"
    except (OSError, subprocess.SubprocessError):
        return "no-git"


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
    """devlog comes from _pin_parent, taken before the tests ran: its folder must still be that same real path."""
    if devlog.parent.resolve() != devlog.parent:
        raise ReceiptError(f"could not write the test receipt to {devlog}: its folder became a link during the run")
    if not os.path.lexists(devlog):
        return False
    if devlog.is_symlink() or not devlog.is_file():
        raise ReceiptError(f"could not write the test receipt to {devlog}: it is not a regular file")
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    rev = f"{commit}+dirty" if dirty else commit
    short_cmd = _serialize_receipt_cmd(cmd)
    short_sum = re.sub(r"\s+", " ", summary).strip()[:160] or ("PASS" if exit_code == 0 else "FAIL")
    line = (
        f"- {stamp} · session: {session} · project: {project} · "
        f"receipt {scope} {rev} · cmd: {short_cmd} · exit {exit_code} · {short_sum} · {int(round(duration_s))}s"
    )
    try:
        content = devlog.read_text(encoding="utf-8")
        if DEVLOG_ANCHOR in content:
            updated = content.replace(DEVLOG_ANCHOR, f"{DEVLOG_ANCHOR}\n{line}", 1)
        else:
            updated = content.rstrip("\n") + "\n" + line + "\n"
        atomic_write_text(devlog, updated)
    except (OSError, ValueError) as exc:
        raise ReceiptError(f"could not write the test receipt to {devlog}: {exc}") from exc
    return True


def _pin_parent(path: Path) -> Path:
    """Resolve the folder now and leave the file name unresolved, so the writer can still refuse a symlink."""
    return path.parent.resolve() / path.name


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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _wait_url(url: str, timeout_s: float = 30.0, proc: subprocess.Popen[bytes] | None = None, *, any_answer: bool = False) -> tuple[bool, int | None]:
    """any_answer: any HTTP reply (404, 503, a redirect) counts as up (only the screen check's base-address probe uses it)."""
    # The screen check's probe does not follow redirects: the redirect itself is already a reply.
    open_url = urllib.request.build_opener(_NoRedirect).open if any_answer else urllib.request.urlopen
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc is not None:
            rc = proc.poll()
            if rc is not None and rc != 0:
                return False, rc
        try:
            with open_url(url, timeout=2) as resp:
                if any_answer or 200 <= resp.status < 500:
                    return True, None
        except urllib.error.HTTPError:
            if any_answer:  # the app answered; errors on the routes themselves are the browser's findings
                return True, None
            time.sleep(0.3)
        except Exception:
            time.sleep(0.3)
    return False, None


def _stop_server(proc: subprocess.Popen[bytes], grace_s: float = 5.0) -> None:
    """Stop the app's whole process group and wait for it, so its port is free for what comes next."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except OSError:
            break
        deadline = time.monotonic() + grace_s
        while time.monotonic() < deadline:
            proc.poll()  # reap the shell, or its group never empties
            try:
                os.killpg(proc.pid, 0)
            except OSError:
                return
            time.sleep(0.05)
    proc.poll()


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
    ui: bool = False,
    ui_base: str = "",
    ui_browser_factory: Any = None,
) -> dict[str, Any]:
    if scope not in ("full", "quick"):
        return {"status": "INVALID_SCOPE", "note": "scope must be 'full' or 'quick'"}
    # Verify has no --share-ask, so it never reuses a folder that has held a shared ask.
    if run_dir is not None and has_shared_history(Path(run_dir).expanduser()):
        return {
            "status": "ABORT_SHARED_HISTORY",
            "dir": str(run_dir),
            "note": f"{run_dir} has held a shared ask (--share-ask), so Verify will not reuse it: pick another --run-dir (or delete the folder by hand).",
        }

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

    # Screen check: runs when asked (--ui), and on its own only in a repo that has a verify.ui block.
    # Anything wrong with it is held until the tests have run, so the run still ends with a receipt and exit 2.
    ui_raw = cfg.get("ui")
    ui_trusted = trust_config or settings.trusted
    ui_globs: list[str] = []
    ui_pre_problem = ""
    ui_required = bool(ui)
    ui_auto = False
    if ui_raw is not None and not ui_trusted:
        # Nothing inside an unapproved verify.ui is read, so whether the check is needed is unknown: it counts as needed.
        ui_pre_problem = f"verify.ui in {repo_path}/.build-kit.json is not approved; run build-kit-trust {repo_path} or pass --trust-config"
        ui_auto = not ui_required
        ui_required = True
    elif ui_raw is not None:
        cfg_base: Any = None
        if not isinstance(ui_raw, dict):
            ui_pre_problem = "verify.ui must be an object"
        else:
            g = ui_raw.get("files", [])
            cfg_base = ui_raw.get("base")
            if not isinstance(g, list) or not all(isinstance(x, str) for x in g):
                ui_pre_problem = "verify.ui.files must be a list of path patterns"
            elif cfg_base is not None and not isinstance(cfg_base, str):
                ui_pre_problem = "verify.ui.base must be a string"
            else:
                ui_globs = g
        if not ui_required:
            if ui_pre_problem:
                ui_required = ui_auto = True
            else:
                base = ui_base.strip() or (cfg_base or "").strip()
                try:
                    files = changed_files(repo_path, base)
                except (OSError, subprocess.SubprocessError):
                    files = None
                if files is None:
                    ui_required = ui_auto = True
                    hint = f" (check the base {base!r})" if base else " (not a git repository, or git failed)"
                    ui_pre_problem = f"could not read which files changed{hint}, so it is unknown whether the screen check is needed"
                elif touches_ui(files, ui_globs):
                    ui_required = ui_auto = True

    cmd_blocked = uses_repo_cmd and not trust_config and not settings.trusted
    if cmd_blocked and not ui_required:
        return {
            "status": "CONFIG_UNTRUSTED",
            "note": f"verify commands in {repo_path}/.build-kit.json are not approved; run build-kit-trust {repo_path} or pass --trust-config",
        }
    if not eff_full and not cmd_blocked and not ui_required:
        return {"status": "NO_TEST_CMD", "note": "pass --full-cmd or configure verify.fullCmd in .build-kit.json"}

    repo_root_real = repo_path.resolve()
    cfg_log = str(cfg.get("log", "")).strip()
    cfg_devlog = str(cfg.get("devlog", "")).strip()
    # Pinned once, before any command runs: this is both what gets checked and what gets written.
    eff_devlog = _pin_parent(Path(devlog).absolute() if devlog.strip() else repo_path / (cfg_devlog or "DEVLOG.md"))
    if not trust_config and not settings.trusted and not cmd_blocked:
        for field_name, raw_p, cli_override in (
            ("verify.log", cfg_log, score_log.strip()),
            ("verify.devlog", cfg_devlog, devlog.strip()),
        ):
            if raw_p and not cli_override:
                cand = (repo_path / raw_p).resolve()
                try:
                    cand.relative_to(repo_root_real)
                    if field_name == "verify.devlog":
                        eff_devlog.parent.relative_to(repo_root_real)
                except ValueError:
                    return {
                        "status": "CONFIG_UNTRUSTED",
                        "note": f"{field_name} in {repo_path}/.build-kit.json points outside the repo; run build-kit-trust {repo_path} or pass --trust-config",
                    }

    eff_log = score_log.strip() or cfg_log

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

    if cmd_blocked or not eff_full:
        # No test command can run, but the screen check was required, so the run ends with a receipt and exit 2.
        note = (
            f"verify commands in {repo_path}/.build-kit.json are not approved; run build-kit-trust {repo_path} or pass --trust-config"
            if cmd_blocked
            else "no test command: pass --full-cmd or configure verify.fullCmd in .build-kit.json"
        )
        reason = ui_pre_problem or note
        transcript.record_step(label="verify:ui", provider="browser", model="playwright", status="fail", duration_s=0.0, exit_code=2, note=reason[:160])
        return finish(
            "CANNOT_RUN",
            {"ui": {"ran": False, "auto": ui_auto, "reason": reason}, "note": note, "exit_code": 0, "receipt_written": False},
            [f"- Nothing ran: {note}", "- A screen check that could not run is not a pass."],
        )

    # What the screen check is missing is known before the tests run, so a failing test cannot hide it.
    ui_settings: Any = None
    if ui_required and not ui_pre_problem:
        try:
            ui_settings, ui_pre_problem = parse_ui_config(ui_raw)
        except ConfigError as exc:
            ui_pre_problem = str(exc)

    # 1. Run full test suite once and record receipt
    head_before = _head(repo_path)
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
    head_after = _head(repo_path)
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
    try:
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
    except ReceiptError as exc:
        return finish(
            "RECEIPT_ERROR",
            {"exit_code": proc.exit_code, "note": str(exc), "receipt_written": False},
            [f"- Tests ran (exit {proc.exit_code}), but the receipt could not be written: {exc}"],
        )

    score_path = (repo_path / eff_log).resolve() if eff_log else None
    if proc.exit_code != 0:
        if score_path:
            _update_score_row(score_path, item, "verify failed", walkable=False, rework=True)
        if ui_required and not ui_pre_problem:
            # Start and close the browser only, so a missing Playwright is not hidden; no page is opened.
            try:
                (ui_browser_factory or PlaywrightBrowser)().close()
            except UiCannotRun as exc:
                ui_pre_problem = str(exc)
            # Without startCmd the app must already be running: ask it for a reply.
            if not ui_pre_problem and not ui_settings.start_cmd and not _wait_url(ui_settings.url, timeout_s=5.0, any_answer=True)[0]:
                ui_pre_problem = f"the app did not answer at {ui_settings.url}"
            # With startCmd, something already listening means the check could not run on the right app.
            if not ui_pre_problem and ui_settings.start_cmd and app_already_listening(ui_settings.url):
                ui_pre_problem = f"something already answers at {ui_settings.url} before startCmd ran, so the check could look at the wrong app: stop it, or remove verify.ui.startCmd to check the running one"
        if ui_required and ui_pre_problem:
            # A needed screen check is already known to be impossible: "could not run", with the test failure kept beside it.
            reason = ui_pre_problem
            transcript.record_step(label="verify:ui", provider="browser", model="playwright", status="fail", duration_s=0.0, exit_code=2, note=reason[:160])
            return finish(
                "CANNOT_RUN",
                {
                    "ui": {"ran": False, "auto": ui_auto, "reason": reason},
                    "exit_code": proc.exit_code,
                    "failing": failing_ids,
                    "receipt_written": receipt_written,
                    "tail": proc.output[-2000:],
                },
                [
                    f"- **Full tests FAILED** (exit {proc.exit_code}, {round(proc.duration_s, 1)}s)",
                    f"- The screen check could not run: {reason}",
                    f"- **Receipt written:** {'yes' if receipt_written else 'no'}",
                ],
            )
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

    ui_extra: dict[str, Any] = {}
    ui_bullets: list[str] = []
    if ui_required:
        reason = ui_pre_problem
        ui_out: dict[str, Any] | None = None
        started = time.monotonic()
        if ui_settings is not None:
            srv_proc = None
            try:
                if ui_settings.start_cmd:
                    if app_already_listening(ui_settings.url):
                        raise UiCannotRun(f"something already answers at {ui_settings.url} before startCmd ran, so the check could look at the wrong app: stop it, or remove verify.ui.startCmd to check the running one")
                    with os.fdopen(open_artifact(transcript.dir / "ui-server.log"), "wb") as out_fh:
                        srv_proc = subprocess.Popen(
                            ["/bin/sh", "-c", ui_settings.start_cmd], cwd=str(repo_path), stdin=subprocess.DEVNULL,
                            stdout=out_fh, stderr=subprocess.STDOUT, start_new_session=True,
                        )
                    ready, rc = _wait_url(ui_settings.url, timeout_s=30.0, proc=srv_proc, any_answer=True)
                    if ready and srv_proc.poll() not in (None, 0):
                        ready, rc = False, srv_proc.returncode
                    if not ready:
                        raise UiCannotRun(
                            f"the app start command exited with status {rc} before serving {ui_settings.url}" if rc is not None
                            else f"the app did not answer at {ui_settings.url} within 30s"
                        )
                ui_out = run_ui_check(ui_settings, transcript.dir, ui_browser_factory)
            except UiCannotRun as exc:
                reason = str(exc)
            finally:
                if srv_proc is not None:
                    _stop_server(srv_proc)
        ui_secs = time.monotonic() - started
        if ui_out is None:
            transcript.record_step(label="verify:ui", provider="browser", model="playwright", status="fail", duration_s=ui_secs, exit_code=2, note=reason[:160])
            if score_path:
                _update_score_row(score_path, item, "verify failed", walkable=False, rework=True)
            return finish(
                "CANNOT_RUN",
                {"ui": {"ran": False, "auto": ui_auto, "reason": reason}, "exit_code": 0, "receipt_written": receipt_written},
                [
                    f"- Full tests passed, but the screen check could not run: {reason}",
                    "- A screen check that could not run is not a pass." + (" (It was required on its own: this repo has a verify.ui block.)" if ui_auto else ""),
                ],
            )
        n = ui_out["findings_total"]
        summary = {
            "ran": True, "auto": ui_auto, "touch_target_px": ui_settings.touch_target, "url": ui_settings.url,
            "routes": ui_settings.routes, "sizes": [w for w, _h, _l in VIEWPORTS], "findings_total": n, "results": ui_out["results"],
        }
        transcript.write_artifact("ui-findings.json", json.dumps(summary, indent=2, ensure_ascii=False))
        transcript.record_step(label="verify:ui", provider="browser", model="playwright", status="ok" if n == 0 else "fail", duration_s=ui_secs, exit_code=0 if n == 0 else 1, note=f"{n} findings")
        ui_extra = {"ui": summary}
        ui_bullets = [f"- **Screen check:** {n} finding(s) across {len(ui_settings.routes)} route(s) at {len(VIEWPORTS)} sizes; touch targets under {ui_settings.touch_target}px counted; screenshots kept in the run folder"]
        for r in ui_out["results"]:
            for f_ in r["findings"]:
                ui_bullets.append(f"  - {r['route']} @ {r['width']}px · {f_['kind']}: {f_['detail']}")
        if n:
            if score_path:
                _update_score_row(score_path, item, "verify failed", walkable=False, rework=True)
            return finish("UI_FAILED", {"exit_code": 0, "receipt_written": receipt_written, **ui_extra}, [f"- Full tests passed, but the screen check found problems.", *ui_bullets])

    if skip_walk:
        return finish(
            "VERIFIED",
            {
                "exit_code": 0,
                **ui_extra,
                "commit": head_before,
                "dirty": dirty,
                "receipt_written": receipt_written,
                "walk_prepared": False,
                "snapshot": snapshot_tree(repo_path) if is_git_repo(repo_path) else None,
            },
            [
                f"- **Full tests PASSED** ({round(proc.duration_s, 1)}s, commit `{head_before[:8]}{'+dirty' if dirty else ''}`)",
                f"- **Receipt written:** {'yes' if receipt_written else 'no'} (walk skipped via --skip-walk)",
                *ui_bullets,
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
        with os.fdopen(open_artifact(transcript.dir / "walk-server.log"), "wb") as out_fh:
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
            **ui_extra,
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
            *ui_bullets,
        ],
    )
