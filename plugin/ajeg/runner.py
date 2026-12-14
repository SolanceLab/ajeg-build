# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""Bounded subprocess runner and direct model CLI adapters (claude, codex, agy, grok).

Zero mini-AI wrappers: ajeg invokes each CLI directly, streams raw output to disk,
kills the whole process group on timeout or idle hang, and classifies provider errors
deterministically.
"""
from __future__ import annotations

import codecs
import json
import os
import re
import selectors
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .transcript import ReceiptError, RunTranscript, atomic_write_text, open_artifact

LIMIT_RE = re.compile(
    r"(usage limit|rate limit|quota exceeded|too many requests|out of credits|credit balance|"
    r"429 too many|hit your limit|spending cap)",
    re.IGNORECASE,
)
LOGGED_OUT_RE = re.compile(
    r"(not logged in|please log in|sign in required|authentication required|not authenticated|"
    r"authrequired|invalid api key|expired session|login required|unauthorized)",
    re.IGNORECASE,
)
EMPTY_HARNESS_RE = re.compile(
    r"(^|\b)(no output produced|permission required)(\b|$)|^interrupted\.?$",
    re.IGNORECASE,
)


@dataclass
class ProcResult:
    exit_code: int
    output: str
    duration_s: float
    timed_out: bool = False
    stuck: bool = False
    turn_cap_hit: bool = False
    live_turns: int = 0
    live_tokens: int = 0


@dataclass
class ModelResult:
    status: str  # ok | logged_out | limit | cap_hit | error | empty
    text: str
    note: str
    exit_code: int
    duration_s: float
    tokens: int = 0
    cost_usd: float = 0.0
    prompt_file: str = ""
    raw_log: str = ""
    reply_file: str = ""


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        for _ in range(40):
            if proc.poll() is not None:
                return
            time.sleep(0.05)


def _usage_total(usage: dict) -> int:
    return int(
        (usage.get("input_tokens") or 0)
        + (usage.get("output_tokens") or 0)
        + (usage.get("cache_read_input_tokens") or 0)
        + (usage.get("cache_creation_input_tokens") or 0)
    )


def run_bounded_proc(
    cmd: list[str],
    *,
    cwd: Path,
    timeout_s: float = 570.0,
    idle_s: float = 240.0,
    stdin_bytes: bytes | None = None,
    log_path: Path | None = None,
    env: dict[str, str] | None = None,
    max_turns: int | None = None,
) -> ProcResult:
    """Run cmd in its own process group with wall-clock, idle, and optional live stream-json turn caps."""
    stdin_fh = None
    stdin_arg: object = subprocess.DEVNULL
    if stdin_bytes is not None:
        stdin_fh = tempfile.TemporaryFile()
        stdin_fh.write(stdin_bytes)
        stdin_fh.seek(0)
        stdin_arg = stdin_fh

    log_fh = None
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    chunks: list[str] = []
    if log_path is not None:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            fd = open_artifact(log_path)
            os.fchmod(fd, 0o600)
            log_fh = os.fdopen(fd, "w", encoding="utf-8")
        except OSError as exc:
            raise ReceiptError(f"could not write the run log {log_path}: {exc}") from exc

    def log_write(chunk: str) -> None:
        if log_fh is None:
            return
        try:
            log_fh.write(chunk)
            log_fh.flush()
        except (OSError, ValueError) as exc:
            raise ReceiptError(f"could not write the run log {log_path}: {exc}") from exc

    start = last = time.monotonic()
    timed_out = False
    stuck = False
    turn_cap_hit = False
    live_turns = 0
    live_tokens = 0
    line_buf = ""
    msg_usage: dict[str, int] = {}
    anon_seq = 0
    rc = 1
    try:
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(cwd),
                stdin=stdin_arg,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env=env,
            )
        except FileNotFoundError as exc:
            msg = f"command not found: {cmd[0]} ({exc})"
            log_write(msg + "\n")
            return ProcResult(exit_code=127, output=msg, duration_s=time.monotonic() - start)
        except OSError as exc:
            msg = f"failed to start {cmd[0]}: {exc}"
            log_write(msg + "\n")
            return ProcResult(exit_code=126, output=msg, duration_s=time.monotonic() - start)

        sel = selectors.DefaultSelector()
        assert proc.stdout is not None
        sel.register(proc.stdout, selectors.EVENT_READ)
        try:
            while True:
                for key, _ in sel.select(timeout=0.5):
                    data = os.read(key.fileobj.fileno(), 65536)
                    if data:
                        last = time.monotonic()
                        text = decoder.decode(data)
                        chunks.append(text)
                        log_write(text)
                        if max_turns and max_turns > 0:
                            line_buf += text
                            while "\n" in line_buf:
                                ln, line_buf = line_buf.split("\n", 1)
                                s = ln.strip()
                                if not s.startswith("{"):
                                    continue
                                try:
                                    obj = json.loads(s)
                                except ValueError:
                                    continue
                                if not isinstance(obj, dict):
                                    continue
                                if obj.get("type") == "assistant":
                                    msg = obj.get("message")
                                    if isinstance(msg, dict):
                                        mid = msg.get("id")
                                        if not isinstance(mid, str) or not mid:
                                            anon_seq += 1
                                            mid = f"anon-{anon_seq}"
                                        usage = msg.get("usage")
                                        tok = _usage_total(usage) if isinstance(usage, dict) else msg_usage.get(mid, 0)
                                        msg_usage[mid] = max(msg_usage.get(mid, 0), tok)
                                        live_turns = len(msg_usage)
                                        live_tokens = sum(msg_usage.values())
                                        if live_turns > max_turns:
                                            _kill_tree(proc)
                                            rc = 128
                                            turn_cap_hit = True
                                            break
                                elif obj.get("type") == "result" and isinstance(obj.get("usage"), dict):
                                    live_tokens = max(live_tokens, _usage_total(obj["usage"]))
                            if turn_cap_hit:
                                break
                    else:
                        sel.unregister(key.fileobj)
                if turn_cap_hit:
                    break
                if proc.poll() is not None and not sel.get_map():
                    rc = proc.returncode
                    break
                now = time.monotonic()
                if timeout_s > 0 and now - start > timeout_s:
                    _kill_tree(proc)
                    rc = 124
                    timed_out = True
                    break
                if idle_s > 0 and now - last > idle_s:
                    _kill_tree(proc)
                    rc = 125
                    stuck = True
                    break
        finally:
            sel.close()
            try:
                proc.stdout.close()
            except Exception:
                pass
            if proc.poll() is None:
                _kill_tree(proc)
        tail = decoder.decode(b"", final=True)
        if tail:
            chunks.append(tail)
            log_write(tail)
    finally:
        if stdin_fh is not None:
            stdin_fh.close()
        if log_fh is not None:
            try:
                log_fh.close()
            except OSError as exc:
                raise ReceiptError(f"could not write the run log {log_path}: {exc}") from exc

    return ProcResult(
        exit_code=rc,
        output="".join(chunks),
        duration_s=time.monotonic() - start,
        timed_out=timed_out,
        stuck=stuck,
        turn_cap_hit=turn_cap_hit,
        live_turns=live_turns,
        live_tokens=live_tokens,
    )


def parse_claude_stream(raw: str) -> tuple[str, int, float, bool]:
    """Parse claude -p --output-format stream-json (or json) output.

    Returns (final_text, total_tokens, cost_usd, is_error).
    """
    final_text = ""
    tokens = 0
    cost_usd = 0.0
    is_error = False
    parsed_any = False

    for line in raw.splitlines():
        s = line.strip()
        if not s or not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        parsed_any = True
        if obj.get("type") == "result" or ("result" in obj and "usage" in obj):
            if isinstance(obj.get("result"), str):
                final_text = obj["result"]
            if obj.get("is_error") is True:
                is_error = True
            usage = obj.get("usage")
            if isinstance(usage, dict):
                tokens = int(
                    (usage.get("input_tokens") or 0)
                    + (usage.get("output_tokens") or 0)
                    + (usage.get("cache_read_input_tokens") or 0)
                    + (usage.get("cache_creation_input_tokens") or 0)
                )
            if isinstance(obj.get("total_cost_usd"), (int, float)):
                cost_usd = float(obj["total_cost_usd"])

    if not parsed_any:
        return raw.strip(), 0, 0.0, False
    return final_text.strip(), tokens, cost_usd, is_error


def _last_json_object(raw: str, wanted: Callable[[dict], bool]) -> dict | None:
    """Last top-level JSON object in mixed CLI output (one line or pretty-printed) that passes wanted()."""
    decoder = json.JSONDecoder()
    found: dict | None = None
    pos = raw.find("{")
    while pos != -1:
        try:
            obj, end = decoder.raw_decode(raw, pos)
        except (ValueError, RecursionError):
            end = pos + 1
        else:
            if isinstance(obj, dict) and wanted(obj):
                found = obj
        pos = raw.find("{", end)
    return found


def _token_total(usage: dict, parts: tuple[str, ...]) -> int:
    """usage.total_tokens when the CLI reports it, else the sum of the named parts."""
    def num(key: str) -> int:
        val = usage.get(key)
        return int(val) if isinstance(val, (int, float)) else 0

    if isinstance(usage.get("total_tokens"), (int, float)):
        return num("total_tokens")
    return sum(num(key) for key in parts)


def parse_agy_json(raw: str) -> tuple[str, int, float, dict]:
    """Parse agy --output-format json into (text, tokens, cost_usd, usage). agy reports no cost.

    Output without such an object is returned whole, with no tokens.
    """
    obj = _last_json_object(raw, lambda o: "response" in o)
    if obj is None:
        return raw.strip(), 0, 0.0, {}
    text = obj["response"].strip() if isinstance(obj["response"], str) else ""
    usage = obj["usage"] if isinstance(obj.get("usage"), dict) else {}
    return text, _token_total(usage, ("input_tokens", "output_tokens", "thinking_tokens")), 0.0, usage


def parse_grok_json(raw: str) -> tuple[str, int, float, dict]:
    """Parse grok --output-format json into (text, tokens, cost_usd, usage).

    Output without a result object is returned whole, with no tokens.
    """
    obj = _last_json_object(raw, lambda o: o.get("type") == "result" or "result" in o)
    if obj is None:
        return raw.strip(), 0, 0.0, {}
    text = obj["result"].strip() if isinstance(obj.get("result"), str) else ""
    usage = obj["usage"] if isinstance(obj.get("usage"), dict) else {}
    cost = obj.get("total_cost_usd")
    cost_usd = float(cost) if isinstance(cost, (int, float)) else 0.0
    return text, _token_total(usage, ("input_tokens", "output_tokens", "reasoning_tokens")), cost_usd, usage


def parse_codex_tokens(raw: str) -> int:
    """The count after codex's last "tokens used" line ("." or "," group thousands); 0 when absent."""
    counts = re.findall(r"^[ \t]*tokens used\b[ \t]*:?\s*(\d+(?:[.,]\d+)*)", raw, re.IGNORECASE | re.MULTILINE)
    return int(re.sub(r"[.,]", "", counts[-1])) if counts else 0


def classify_result(
    *,
    exit_code: int,
    answer_text: str,
    raw_log: str,
    timed_out: bool = False,
    stuck: bool = False,
    turn_cap_hit: bool = False,
    live_turns: int = 0,
    max_turns: int | None = None,
    live_tokens: int = 0,
    timeout_s: float = 0.0,
    is_error: bool = False,
) -> tuple[str, str]:
    """Deterministically classify a model call into (status, one_line_note)."""
    if turn_cap_hit or exit_code == 128:
        cap_str = str(max_turns) if max_turns else "limit"
        tok_str = f", {live_tokens:,} tokens" if live_tokens else ""
        return "cap_hit", f"turn cap hit ({live_turns} > {cap_str} turns{tok_str})"
    if timed_out or exit_code == 124:
        return "cap_hit", f"time cap hit after {int(round(timeout_s))}s" if timeout_s else "time cap hit"
    if stuck or exit_code == 125:
        return "error", "stuck (no output before idle cap)"

    # Check auth / limit on failure OR when answer is empty/error.
    check_text = raw_log if (exit_code != 0 or is_error or not answer_text.strip()) else ""
    if check_text:
        m = LOGGED_OUT_RE.search(check_text)
        if m:
            return "logged_out", f"auth error: {m.group(0)}"
        m = LIMIT_RE.search(check_text)
        if m:
            return "limit", f"provider limit: {m.group(0)}"

    if exit_code != 0 or is_error:
        snippet = next((ln.strip() for ln in reversed(raw_log.splitlines()) if ln.strip()), f"exit {exit_code}")
        return "error", f"exit {exit_code}: {snippet[:180]}"

    clean = answer_text.strip()
    if not clean or EMPTY_HARNESS_RE.search(clean):
        return "empty", "no substantive answer produced"

    return "ok", ""


ModelInvokeFn = Callable[..., ModelResult]


def _refuse_non_file(path: Path) -> None:
    """A run log path already taken by a symlink or a folder cannot be written safely."""
    if os.path.lexists(path) and (path.is_symlink() or not path.is_file()):
        raise ReceiptError(f"could not write the run log {path}: it is a symlink or not a file")


class ModelRunner:
    """Dispatches prompts to claude / codex / agy / grok and logs every artifact to RunTranscript."""

    def __init__(self, transcript: RunTranscript, *, invoker: ModelInvokeFn | None = None) -> None:
        self.transcript = transcript
        self._invoker = invoker

    def invoke(
        self,
        *,
        label: str,
        entry: str,
        prompt: str,
        cwd: Path,
        mode: str = "read",  # "read" | "write"
        timeout_s: float = 570.0,
        idle_s: float = 240.0,
        max_turns: int | None = None,
        extra_dirs: list[Path] | None = None,
        require_reply_file: bool = False,  # codex: only its fresh -o file counts, never its console output
    ) -> ModelResult:
        provider, model = entry.split(":", 1)
        prefix = self.transcript.next_prefix(label)
        prompt_name = f"{prefix}-prompt.md"
        raw_name = f"{prefix}-raw.log"
        reply_name = f"{prefix}-reply.md"

        prompt_path = self.transcript.write_artifact(prompt_name, prompt)
        raw_path = self.transcript.dir / raw_name

        self.transcript.event("step_start", seq=self.transcript.step_seq, label=label, provider=provider, model=model, mode=mode)

        if self._invoker is not None:
            res = self._invoker(
                label=label,
                provider=provider,
                model=model,
                prompt=prompt,
                cwd=cwd,
                mode=mode,
                prompt_path=prompt_path,
                raw_path=raw_path,
            )
            res.prompt_file = prompt_name
            res.raw_log = raw_name
            _refuse_non_file(raw_path)
            if not raw_path.exists():
                self.transcript.write_artifact(raw_name, res.text or res.note or "")
            if res.text:
                self.transcript.write_artifact(reply_name, res.text)
                res.reply_file = reply_name
            self.transcript.record_step(
                label=label,
                provider=provider,
                model=model,
                status=res.status,
                duration_s=res.duration_s,
                exit_code=res.exit_code,
                tokens=res.tokens,
                cost_usd=res.cost_usd,
                prompt_file=res.prompt_file,
                raw_log=res.raw_log,
                reply_file=res.reply_file,
                note=res.note,
            )
            return res

        answer_text = ""
        tokens = 0
        cost_usd = 0.0
        is_error = False
        usage: dict = {}

        if provider == "claude":
            cmd = [
                "claude",
                "-p",
                "--output-format",
                "stream-json",
                "--verbose",
                "--no-session-persistence",
                "--setting-sources",
                "user",
                "--strict-mcp-config",
                "--disable-slash-commands",
            ]
            if model != "default":
                cmd.extend(["--model", model])
            if mode == "read":
                cmd.extend(["--permission-mode", "default", "--tools", "Read,Glob,Grep,WebSearch,WebFetch"])
            else:
                cmd.extend(["--permission-mode", "bypassPermissions"])
            for d in extra_dirs or []:
                cmd.extend(["--add-dir", str(d)])
            proc = run_bounded_proc(
                cmd,
                cwd=cwd,
                timeout_s=timeout_s,
                idle_s=idle_s,
                stdin_bytes=prompt.encode("utf-8"),
                log_path=raw_path,
                env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
                max_turns=max_turns,
            )
            answer_text, tokens, cost_usd, is_error = parse_claude_stream(proc.output)
            if proc.live_tokens > tokens:
                tokens = proc.live_tokens
        elif provider == "codex":
            # codex writes this one itself. The run id makes the name new even in a reused run folder,
            # so a reply left by another run can never be read as this one.
            out_raw = self.transcript.dir / f"{prefix}-codex-last-{self.transcript.run_id}.md"
            if os.path.lexists(out_raw):
                raise ReceiptError(f"could not write the reply: {out_raw} is there before the call")
            sandbox = "read-only" if mode == "read" else "workspace-write"
            cmd = [
                "codex",
                "exec",
                "-s",
                sandbox,
                "-C",
                str(cwd),
                "--skip-git-repo-check",
                "--ephemeral",
                "-o",
                str(out_raw),
            ]
            if model != "default":
                cmd.extend(["-m", model])
            else:
                cmd.extend(["-c", "model_reasoning_effort=medium"])
            for d in extra_dirs or []:
                cmd.extend(["--add-dir", str(d)])
            cmd.append("-")
            proc = run_bounded_proc(
                cmd,
                cwd=cwd,
                timeout_s=timeout_s,
                idle_s=idle_s,
                stdin_bytes=prompt.encode("utf-8"),
                log_path=raw_path,
            )
            tokens = parse_codex_tokens(proc.output)
            if out_raw.is_file() and not out_raw.is_symlink():
                # Written after this call started: compared with the prompt just written, on the same clock.
                if out_raw.stat().st_mtime_ns >= prompt_path.stat().st_mtime_ns:
                    answer_text = out_raw.read_text(encoding="utf-8", errors="replace").strip()
            elif not require_reply_file:
                answer_text = proc.output.strip()
        elif provider == "agy":
            effective_prompt = prompt
            if mode == "read":
                cmd = ["agy", "--sandbox", "--mode", "plan"]
                effective_prompt = (
                    prompt
                    + "\n\nHEADLESS READ-ONLY RULE: Use your file-read and search tools only. "
                    "Do NOT call run_command or execute any shell/terminal commands (they are auto-denied in headless read-only mode)."
                )
            else:
                cmd = ["agy", "--mode", "accept-edits", "--dangerously-skip-permissions", "--disable-slash-commands"]
            # Write effective prompt to its own 0700 per-call folder (0600 file) so prompts stay off argv/ps
            # AND agy never gets --add-dir access to sibling steps' private prompts in self.transcript.dir.
            agy_prompt_dir = self.transcript.dir / f"agy-{prefix}"
            if agy_prompt_dir.is_symlink():
                raise ReceiptError(f"could not write the prompt: {agy_prompt_dir} is a symlink")
            try:
                agy_prompt_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            except OSError as exc:
                raise ReceiptError(f"could not create {agy_prompt_dir}: {exc}") from exc
            try:
                os.chmod(agy_prompt_dir, 0o700)
            except OSError:
                pass
            eff_prompt_path = agy_prompt_dir / "prompt.md"
            try:
                atomic_write_text(eff_prompt_path, effective_prompt)
            except (OSError, ValueError) as exc:
                raise ReceiptError(f"could not write {eff_prompt_path}: {exc}") from exc
            try:
                os.chmod(eff_prompt_path, 0o600)
            except OSError:
                pass
            cmd.extend(["--output-format", "json"])
            if model != "default":
                cmd.extend(["--model", model])
            agy_dirs = [d for d in (extra_dirs or []) if Path(d).resolve() != self.transcript.dir.resolve()]
            agy_dirs.append(agy_prompt_dir)
            for d in agy_dirs:
                cmd.extend(["--add-dir", str(d)])
            cmd.append(f"-p=Read and follow every instruction in {eff_prompt_path}.")
            proc = run_bounded_proc(
                cmd,
                cwd=cwd,
                timeout_s=timeout_s,
                idle_s=max(idle_s, timeout_s),  # agy prints only at end
                log_path=raw_path,
                env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
            )
            answer_text, tokens, cost_usd, usage = parse_agy_json(proc.output)
        elif provider == "grok":
            if mode == "read":
                res = ModelResult(
                    status="error",
                    text="",
                    note="grok does not support read-only mode (no sandboxed read flag); use claude, codex, or agy for read steps",
                    exit_code=2,
                    duration_s=0.0,
                    prompt_file=prompt_name,
                    raw_log=raw_name,
                )
                self.transcript.record_step(
                    label=label,
                    provider=provider,
                    model=model,
                    status="error",
                    duration_s=0.0,
                    exit_code=2,
                    prompt_file=prompt_name,
                    raw_log=raw_name,
                    note=res.note,
                )
                return res
            try:
                os.chmod(prompt_path, 0o600)
            except OSError:
                pass
            cmd = ["grok", "-p", f"Read and follow every instruction in {prompt_path}.", "--cwd", str(cwd), "--output-format", "json"]
            if model != "default":
                cmd.extend(["-m", model])
            proc = run_bounded_proc(
                cmd,
                cwd=cwd,
                timeout_s=timeout_s,
                idle_s=max(idle_s, timeout_s),
                log_path=raw_path,
            )
            answer_text, tokens, cost_usd, usage = parse_grok_json(proc.output)
        else:
            res = ModelResult(
                status="error",
                text="",
                note=f"unknown provider: {provider}",
                exit_code=2,
                duration_s=0.0,
                prompt_file=prompt_name,
                raw_log=raw_name,
            )
            self.transcript.record_step(
                label=label,
                provider=provider,
                model=model,
                status="error",
                duration_s=0.0,
                exit_code=2,
                prompt_file=prompt_name,
                raw_log=raw_name,
                note=res.note,
            )
            return res

        status, note = classify_result(
            exit_code=proc.exit_code,
            answer_text=answer_text,
            raw_log=proc.output,
            timed_out=proc.timed_out,
            stuck=proc.stuck,
            turn_cap_hit=proc.turn_cap_hit,
            live_turns=proc.live_turns,
            max_turns=max_turns,
            live_tokens=proc.live_tokens,
            timeout_s=timeout_s,
            is_error=is_error,
        )
        reply_file = ""
        if answer_text:
            self.transcript.write_artifact(reply_name, answer_text)
            reply_file = reply_name

        res = ModelResult(
            status=status,
            text=answer_text,
            note=note,
            exit_code=proc.exit_code,
            duration_s=proc.duration_s,
            tokens=tokens,
            cost_usd=cost_usd,
            prompt_file=prompt_name,
            raw_log=raw_name,
            reply_file=reply_file,
        )
        self.transcript.record_step(
            label=label,
            provider=provider,
            model=model,
            status=status,
            duration_s=proc.duration_s,
            exit_code=proc.exit_code,
            tokens=tokens,
            cost_usd=cost_usd,
            prompt_file=prompt_name,
            raw_log=raw_name,
            reply_file=reply_file,
            note=note,
            usage=usage,
        )
        return res
