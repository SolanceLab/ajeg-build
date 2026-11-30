# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""Verbatim run transcript and live event recorder.

Every run creates one private (0700) folder containing:
  - events.jsonl        append-only timeline flushed after every step
  - run.json            live summary (updated every step; survives Ctrl-C / crashes)
  - <nn>-<label>-*      exact prompt, raw stdout/stderr (or Claude stream-json), reply, diff
  - REPORT.md           30-second human summary linking every file
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import state_dir

DEVLOG_ANCHOR = "<!-- work-map: newest first -->"


def atomic_write_text(path: Path, text: str) -> None:
    """Write text via a freshly created unique temp file (O_EXCL, no symlink follow) and atomic replace."""
    if path.is_symlink():
        raise ValueError(f"refusing to write through symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = (os.stat(path).st_mode & 0o777) if path.exists() else None
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if mode is not None:
            os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local_stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _safe_slug(text: str, limit: int = 40) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "-", text).strip("-").lower()
    return (cleaned or "run")[:limit]


class RunTranscript:
    def __init__(
        self,
        workflow: str,
        project: str,
        run_dir: Path | None = None,
        meta: dict[str, Any] | None = None,
    ) -> None:
        self.workflow = workflow
        self.project = project
        self.started_mono = time.monotonic()
        self.started_at = _utc_iso()
        self.step_seq = 0
        self.steps: list[dict[str, Any]] = []

        if run_dir is None:
            stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
            rand = secrets.token_hex(4)
            run_dir = state_dir() / "runs" / _safe_slug(project) / f"{stamp}-{workflow}-{rand}"
        self.dir = run_dir.resolve()
        if self.dir.is_symlink():
            raise ValueError(f"run dir must not be a symlink: {self.dir}")
        os.umask(0o77)
        self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.dir, 0o700)

        self.events_path = self.dir / "events.jsonl"
        self.run_json_path = self.dir / "run.json"
        self.meta: dict[str, Any] = dict(meta or {})
        self.status = "RUNNING"
        self.event("run_start", workflow=workflow, project=project, meta=self.meta)
        self._save_run_json()

    def event(self, kind: str, **fields: Any) -> None:
        rec = {"ts": _utc_iso(), "elapsed_s": round(time.monotonic() - self.started_mono, 2), "kind": kind, **fields}
        with open(self.events_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
        if kind == "step_start":
            print(f"[ajeg:{self.workflow}] ▶ {fields.get('label', '')} ({fields.get('provider')}/{fields.get('model')})", file=sys.stderr, flush=True)
        elif kind == "step_done":
            tok = f" · {fields.get('tokens', 0):,} tok" if fields.get("tokens") else ""
            mark = "✓" if fields.get("status") == "ok" else "✗"
            print(f"[ajeg:{self.workflow}] {mark} {fields.get('label', '')} ({fields.get('duration_s', 0)}s{tok})", file=sys.stderr, flush=True)

    def next_prefix(self, label: str) -> str:
        self.step_seq += 1
        return f"{self.step_seq:02d}-{_safe_slug(label, 36)}"

    def write_artifact(self, filename: str, content: str) -> Path:
        p = self.dir / filename
        p.write_text(content, encoding="utf-8")
        return p

    def record_step(
        self,
        *,
        label: str,
        provider: str,
        model: str,
        status: str,
        duration_s: float,
        exit_code: int | None,
        tokens: int = 0,
        cost_usd: float = 0.0,
        prompt_file: str = "",
        raw_log: str = "",
        reply_file: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        entry = {
            "seq": self.step_seq,
            "label": label,
            "provider": provider,
            "model": model,
            "status": status,
            "duration_s": round(duration_s, 2),
            "exit_code": exit_code,
            "tokens": int(tokens or 0),
            "cost_usd": round(float(cost_usd or 0.0), 6),
            "prompt_file": prompt_file,
            "raw_log": raw_log,
            "reply_file": reply_file,
            "note": note,
        }
        self.steps.append(entry)
        self.event("step_done", **entry)
        self._save_run_json()
        return entry

    def totals(self) -> dict[str, Any]:
        claude_tokens = sum(s["tokens"] for s in self.steps if s["provider"] == "claude")
        all_tokens = sum(s["tokens"] for s in self.steps)
        cost_usd = round(sum(s["cost_usd"] for s in self.steps), 6)
        duration_s = round(time.monotonic() - self.started_mono, 2)
        return {
            "claude_tokens": claude_tokens,
            "total_tokens": all_tokens,
            "cost_usd": cost_usd,
            "duration_s": duration_s,
            "step_count": len(self.steps),
        }

    def finish(self, status: str, summary: dict[str, Any] | None = None) -> dict[str, Any]:
        self.status = status
        payload = self._build_run_json(summary=summary)
        self.event("run_end", status=status, totals=payload["totals"])
        self._write_json_atomic(self.run_json_path, payload)
        self._append_cost_ledger(payload["totals"])
        return payload

    def _append_cost_ledger(self, totals: dict[str, Any]) -> None:
        """Append one JSONL cost record to ~/.local/state/ajeg/costs.jsonl (never dirties repo git)."""
        try:
            ledger = state_dir() / "costs.jsonl"
            ledger.parent.mkdir(parents=True, exist_ok=True)
            rec = {
                "ts": _utc_iso(),
                "workflow": self.workflow,
                "project": self.project,
                "status": self.status,
                "claude_tokens": totals.get("claude_tokens", 0),
                "total_tokens": totals.get("total_tokens", 0),
                "cost_usd": totals.get("cost_usd", 0.0),
                "duration_s": totals.get("duration_s", 0.0),
                "run_dir": str(self.dir),
            }
            fd = os.open(str(ledger), os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _build_run_json(self, summary: dict[str, Any] | None = None) -> dict[str, Any]:
        return {
            "workflow": self.workflow,
            "project": self.project,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": _utc_iso() if self.status != "RUNNING" else None,
            "run_dir": str(self.dir),
            "meta": self.meta,
            "totals": self.totals(),
            "steps": self.steps,
            "summary": summary or {},
        }

    def _save_run_json(self) -> None:
        self._write_json_atomic(self.run_json_path, self._build_run_json())

    @staticmethod
    def _write_json_atomic(path: Path, data: Any) -> None:
        atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")

    def render_report(self, title: str, bullets: list[str]) -> Path:
        t = self.totals()
        lines = [
            f"# {title}",
            "",
            f"- **Status:** {self.status}",
            f"- **Time:** {t['duration_s']}s ({round(t['duration_s'] / 60, 1)}m)",
            f"- **Claude tokens:** {t['claude_tokens']:,}",
            f"- **Transcript folder:** `{self.dir}`",
            "",
        ]
        if bullets:
            lines.extend(bullets)
            lines.append("")
        lines.extend([
            "## Step timeline",
            "",
            "| # | Step | Provider | Status | Time | Tokens | Raw log |",
            "|---|---|---|---|---|---|---|",
        ])
        for s in self.steps:
            log_cell = f"`{s['raw_log']}`" if s["raw_log"] else "-"
            tok_cell = f"{s['tokens']:,}" if s["tokens"] else "-"
            lines.append(
                f"| {s['seq']} | {s['label']} | {s['provider']}/{s['model']} | {s['status']} | {s['duration_s']}s | {tok_cell} | {log_cell} |"
            )
        lines.append("")
        return self.write_artifact("REPORT.md", "\n".join(lines))

    def append_devlog_cost(self, devlog: Path) -> bool:
        """Append one run-cost line under <!-- work-map: newest first --> if DEVLOG exists and is not a symlink."""
        if not devlog.exists() or devlog.is_symlink() or not devlog.is_file():
            return False
        t = self.totals()
        top = sorted(
            (s for s in self.steps if s["tokens"] > 0),
            key=lambda s: s["tokens"],
            reverse=True,
        )[:3]
        top_str = ", ".join(f"{s['label']} {s['tokens']}" for s in top) or "no-claude-tokens"
        mins = max(1, round(t["duration_s"] / 60)) if t["duration_s"] >= 30 else f"{int(t['duration_s'])}s"
        dur = f"{mins}m" if isinstance(mins, int) else mins
        line = (
            f"- {_local_stamp()} · session: ajeg · project: {self.project} · "
            f"run ajeg:{self.workflow} {self.status} · tokens {t['claude_tokens']} · "
            f"time {dur} · top: {top_str} · transcript: {self.dir}"
        )
        content = devlog.read_text(encoding="utf-8")
        if DEVLOG_ANCHOR in content:
            updated = content.replace(DEVLOG_ANCHOR, f"{DEVLOG_ANCHOR}\n{line}", 1)
        else:
            updated = content.rstrip("\n") + "\n" + line + "\n"
        atomic_write_text(devlog, updated)
        return True
