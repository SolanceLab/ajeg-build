# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""ajeg ship — Pre-flight release gate: rule-check (script laws + judgment rules) + publish_gate.

Read-only verification step: NEVER pushes, tags, or publishes without owner authorization.
Reads your own rules from ~/.config/build-kit/rules.json (or repo .build-kit.json when trusted,
or explicit --rules) and invokes existing publish_gate.py when present.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import sys
from pathlib import Path
from typing import Any

from .config import config_dir, home_dir, load_repo_settings
from .runner import ModelInvokeFn, ModelRunner, run_bounded_proc
from .transcript import RunTranscript

PATH_TOKEN_RE = re.compile(r"(?:~/|/)[^\s\"'`,;()<>]+")
GATHER_RULE_LIMIT = 60_000
GATHER_COMMAND_LIMIT = 20_000
KEY_RE = re.compile(r"^[a-z][a-z0-9-]*$")
TRUNCATED = "\n[truncated]"
GIT_GATHER_COMMANDS = {"log", "show", "diff", "status", "rev-parse", "ls-files", "grep", "blame", "cat-file"}
FILE_GATHER_COMMANDS = {"cat", "head", "tail", "ls", "find", "wc"}
GATHER_TIMEOUT = 30


def _git_gather_subcommand(argv: list[str]) -> int:
    # Allow -C <directory> ahead of the subcommand, but no config or pager overrides.
    index = 1
    while index + 1 < len(argv) and argv[index] == "-C":
        index += 2
    return index


def _gather_violation(commands: Any) -> str:
    if not isinstance(commands, list):
        raise ValueError(f"gather command not allowed: {commands!r} (gather must be a list of argv lists)")
    for argv in commands:
        if (
            not isinstance(argv, list) or not argv
            or not all(isinstance(arg, str) and "\0" not in arg for arg in argv)
            or not argv[0]
        ):
            raise ValueError(f"gather command not allowed: {argv!r} (expected a nonempty argv list)")

    for argv in commands:
        if not _gather_allowed(argv):
            return f"gather command not allowed: {shlex.join(argv)}"
    return ""


def _gather_allowed(argv: list[str]) -> bool:
    command = argv[0]
    if command == "find":
        forbidden = {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fls"}
        return not any(arg in forbidden or arg.startswith("-fprint") for arg in argv[1:])
    if command != "git":
        return command in FILE_GATHER_COMMANDS

    index = _git_gather_subcommand(argv)
    if index >= len(argv) or argv[index] not in GIT_GATHER_COMMANDS:
        return False
    subcommand = argv[index]
    # Git accepts abbreviations of long options and groups short flags.
    forbidden = {"--output", "--ext-diff", "--textconv", "--show-signature"}
    if subcommand == "grep":
        forbidden.add("--open-files-in-pager")
    if subcommand == "cat-file":
        forbidden.add("--filters")
    for arg in argv[index + 1:]:
        if arg == "--":
            break
        if arg.startswith("--"):
            option = arg.split("=", 1)[0]
            if any(name.startswith(option) for name in forbidden):
                return False
        elif arg.startswith("-") and ("o" in arg or (subcommand == "grep" and "O" in arg)):
            return False
    return True


def _gather_exec_argv(argv: list[str]) -> list[str]:
    if argv[0] != "git":
        return argv
    index = _git_gather_subcommand(argv)
    subcommand = argv[index]
    # Keep repo-configured Git helpers and optional index writes out of evidence collection.
    git = ["git", "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "log.showSignature=false"]
    flags = []
    if subcommand in {"diff", "log", "show"}:
        flags.extend(["--no-ext-diff", "--no-textconv"])
    elif subcommand == "blame":
        flags.append("--no-textconv")
    return git + argv[1:index + 1] + flags + argv[index + 1:]


def _cap_evidence(evidence: str, limit: int) -> str:
    if len(evidence) <= limit:
        return evidence
    return evidence[:limit - len(TRUNCATED)] + TRUNCATED


def _gather_evidence(commands: list[list[str]], repo_path: Path) -> tuple[str, str]:
    commands = [[arg.replace("{repo}", str(repo_path)) for arg in argv] for argv in commands]
    violation = _gather_violation(commands)
    if violation:
        return "", violation

    evidence = ""
    rule_truncated = False
    for argv in commands:
        proc = run_bounded_proc(_gather_exec_argv(argv), cwd=repo_path, timeout_s=GATHER_TIMEOUT, idle_s=0)
        header = f"$ {shlex.join(argv)}\nExit code: {proc.exit_code}\n"
        if proc.timed_out:
            header += f"Timed out after {GATHER_TIMEOUT} seconds.\n"
            # Keep the timeout explanation visible even if earlier commands filled the budget.
            failure = f"gather command timed out after {GATHER_TIMEOUT} seconds: {shlex.join(argv)}"
            return _cap_evidence(header + proc.output, GATHER_COMMAND_LIMIT), failure
        if not rule_truncated:
            block = _cap_evidence(header + proc.output, GATHER_COMMAND_LIMIT)
            combined = f"{evidence}\n\n{block}" if evidence else block
            rule_truncated = len(combined) > GATHER_RULE_LIMIT
            evidence = _cap_evidence(combined, GATHER_RULE_LIMIT)
    return evidence, ""


def _semver_key(path: Path) -> tuple[int, ...]:
    nums = re.findall(r"\d+", path.parent.parent.parent.name)
    return tuple(int(n) for n in nums) if nums else (0,)


def _find_publish_gate(explicit: str = "") -> str | None:
    if explicit:
        p = Path(explicit).expanduser().resolve()
        return str(p) if p.is_file() else None
    env_p = os.environ.get("AJEG_PUBLISH_GATE") or os.environ.get("RULE_LIGHT_GATE")
    if env_p and Path(env_p).expanduser().is_file():
        return str(Path(env_p).expanduser().resolve())

    # 1. Check installed Claude plugins registry (~/.claude/plugins/installed_plugins.json)
    home = home_dir()
    installed_json = home / ".claude" / "plugins" / "installed_plugins.json"
    if installed_json.is_file():
        try:
            plugins = json.loads(installed_json.read_text(encoding="utf-8")).get("plugins")
            if isinstance(plugins, dict):
                # Prefer ajeg / build-kit plugins first, then any plugin shipping publish_gate.py
                keys = sorted(
                    plugins.keys(),
                    key=lambda k: (0 if ("ajeg" in k.lower() or "build-kit" in k.lower()) else 1, k),
                )
                for k in keys:
                    entries = plugins.get(k)
                    if not isinstance(entries, list):
                        continue
                    for entry in entries:
                        inst = entry.get("installPath") if isinstance(entry, dict) else None
                        if isinstance(inst, str) and inst:
                            cand = Path(inst) / "skills" / "ship-rail" / "publish_gate.py"
                            if cand.is_file():
                                return str(cand.resolve())
        except Exception:
            pass

    # 2. Check plugin cache (~/.claude/plugins/cache/<org>/<plugin>/<ver>/skills/ship-rail/publish_gate.py)
    cache_root = home / ".claude" / "plugins" / "cache"
    if cache_root.is_dir():
        cached = [
            p
            for p in cache_root.glob("*/*/*/skills/ship-rail/publish_gate.py")
            if p.is_file()
        ]
        if cached:
            cached.sort(
                key=lambda p: (
                    0 if ("ajeg" in str(p).lower() or "build-kit" in str(p).lower()) else 1,
                    tuple(-n for n in _semver_key(p)),
                    str(p),
                )
            )
            return str(cached[0].resolve())

    # 3. Sibling build-kit checkout or legacy ~/.claude/skills copy
    sibling = Path(__file__).resolve().parents[1] / "skills" / "ship-rail" / "publish_gate.py"
    if sibling.is_file():
        return str(sibling)
    legacy = home / ".claude" / "skills" / "ship-rail" / "publish_gate.py"
    if legacy.is_file():
        return str(legacy)
    return None


def _rule_extra_dirs(rule_key: str, prompt: str, repo_path: Path, workspace: Path) -> list[Path]:
    """Collect read-only extra directories referenced by a judgment rule (e.g. ~/.claude/projects/.../memory)."""
    dirs: list[Path] = []
    seen: set[Path] = set()

    def add(d: Path) -> None:
        try:
            rd = d.expanduser().resolve()
        except (OSError, RuntimeError):
            return
        if rd.is_dir() and rd != repo_path and rd not in seen:
            seen.add(rd)
            dirs.append(rd)

    for raw in PATH_TOKEN_RE.findall(prompt):
        cleaned = raw.rstrip(".:")
        if not cleaned or cleaned.startswith("//"):
            continue
        if cleaned.startswith("~") and cleaned != "~" and not cleaned.startswith("~/"):
            continue
        try:
            p = Path(cleaned).expanduser()
        except (OSError, RuntimeError):
            continue
        if p.is_dir():
            add(p)
        elif p.parent.is_dir() and str(p.parent) not in ("/", str(home_dir())):
            add(p.parent)

    if "memory" in rule_key.lower() or "memory" in prompt.lower():
        proj_root = home_dir() / ".claude" / "projects"
        if proj_root.is_dir():
            for base in (workspace, repo_path):
                encoded = "-" + str(base.resolve()).lstrip("/").replace("/", "-")
                mem = proj_root / encoded / "memory"
                if mem.is_dir():
                    add(mem)
            # Also check parent workspace encoding if repo is nested under a Claude project folder
            for anc in repo_path.parents:
                encoded = "-" + str(anc).lstrip("/").replace("/", "-")
                mem = proj_root / encoded / "memory"
                if mem.is_dir():
                    add(mem)
                    break

    return dirs


def _extract_gate_failures(output: str) -> tuple[list[str], str]:
    """Return (all_fail_lines, result_line) from publish_gate output without truncating FAIL lines."""
    fails: list[str] = []
    result_line = ""
    for raw in output.splitlines():
        ln = raw.strip()
        if not ln:
            continue
        if re.match(r"^(?:FAIL\b|\[FAIL\]|✗|❌)", ln):
            fails.append(ln)
        elif re.match(r"^RESULT:\s*(?:PASS|FAIL)\b", ln):
            result_line = ln
    return fails, result_line


def _load_rules(repo_path: Path, explicit_rules: str, trust_config: bool, settings_trusted: bool, raw_cfg: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """Return (status_code, parsed_rules) where status_code is 'OK'|'NO_RULES'|'CONFIG_UNTRUSTED'."""
    data = None
    base = repo_path
    from_repo = False

    if explicit_rules:
        src = (repo_path / explicit_rules).resolve()
        if not src.is_file():
            raise ValueError(f"rules file not found: {src}")
        data = json.loads(src.read_text(encoding="utf-8"))
        base = src.parent
    else:
        rc = raw_cfg.get("ruleCheck")
        if isinstance(rc, dict) and rc.get("rules") is not None:
            if not trust_config and not settings_trusted:
                return "CONFIG_UNTRUSTED", None
            data = rc["rules"]
            from_repo = True
        if data is None:
            home_rules = config_dir() / "rules.json"
            if home_rules.is_file() and not home_rules.is_symlink():
                data = json.loads(home_rules.read_text(encoding="utf-8"))
                base = home_rules.parent
        if data is None:
            return "NO_RULES", None

    if not isinstance(data, dict):
        raise ValueError("rules must be a JSON object")
    script = data.get("script")
    laws = data.get("scriptLaws", [])
    rules = data.get("rules", [])
    if not isinstance(laws, list) or not isinstance(rules, list):
        raise ValueError("scriptLaws and rules must be lists")
    if script is not None:
        sp = Path(script)
        if not sp.is_absolute():
            sp = base / sp
        sp = sp.resolve()
        if from_repo and (sp == repo_path or repo_path in sp.parents):
            raise ValueError("repo config may only name a rules script outside the repo")
        script = str(sp)
    if (script is None) != (len(laws) == 0):
        raise ValueError("script and scriptLaws go together")

    seen: set[str] = set()
    out_laws: list[dict[str, Any]] = []
    for o in laws:
        k = o.get("key") if isinstance(o, dict) else None
        if not isinstance(k, str) or not KEY_RE.match(k) or k in seen:
            raise ValueError(f"invalid or duplicate law key: {k!r}")
        seen.add(k)
        out_laws.append({"key": k, "needsRepo": bool(o.get("needsRepo", False))})

    out_rules: list[dict[str, Any]] = []
    for o in rules:
        k = o.get("key") if isinstance(o, dict) else None
        if not isinstance(k, str) or not KEY_RE.match(k) or k in seen:
            raise ValueError(f"invalid or duplicate rule key: {k!r}")
        seen.add(k)
        prompt = o.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError(f"rule {k} needs a prompt")
        rule = {"key": k, "prompt": prompt, "needsRepo": bool(o.get("needsRepo", False))}
        if "gather" in o:
            rule["gather"] = o["gather"]
            rule["gather_violation"] = _gather_violation(o["gather"])
        out_rules.append(rule)

    return "OK", {"script": script, "scriptLaws": out_laws, "rules": out_rules}


def parse_script_law_lines(output: str, laws: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Parse PASS/FAIL <key> lines; any missing law fails closed."""
    seen: dict[str, tuple[bool, str, str]] = {}
    for ln in output.splitlines():
        m = re.match(r"^(PASS|FAIL)\s+([a-z][a-z0-9-]*)(?::\s*(.*))?$", ln.strip())
        if m and m.group(2) not in seen:
            seen[m.group(2)] = (m.group(1) == "PASS", ln.strip(), m.group(3) or "")
    results: list[dict[str, Any]] = []
    for law in laws:
        k = law["key"]
        if k not in seen:
            results.append({"key": k, "pass": False, "evidence": "", "violation": "rules script did not report this law"})
        else:
            ok, raw, why = seen[k]
            results.append({"key": k, "pass": ok, "evidence": raw, "violation": "" if ok else (why or raw)})
    return results


def run_ship(
    *,
    repo: str,
    rules_path: str = "",
    gate_script: str = "",
    tag: str = "",
    skip_gate: bool = False,
    trust_config: bool = False,
    model_overrides: dict[str, list[str]] | None = None,
    invoker: ModelInvokeFn | None = None,
    run_dir: Path | None = None,
) -> dict[str, Any]:
    settings = load_repo_settings(repo, model_overrides=model_overrides)
    repo_path = settings.repo

    transcript = RunTranscript(
        "ship",
        repo_path.name,
        run_dir=run_dir,
        meta={"repo": str(repo_path), "skip_gate": skip_gate, "tag": tag or None},
    )
    runner = ModelRunner(transcript, invoker=invoker)

    def finish(status: str, extra: dict[str, Any], bullets: list[str]) -> dict[str, Any]:
        # Ship is strictly read-only on the target repo: NEVER modify tracked DEVLOG.md here.
        transcript.finish(status, extra)
        report = transcript.render_report("ajeg ship REPORT", bullets)
        return {
            "status": status,
            "run_dir": str(transcript.dir),
            "report": str(report),
            "totals": transcript.totals(),
            **extra,
        }

    # Resolve publish gate once upfront so both rules scripts (RULE_LIGHT_GATE) and step 2 share it.
    gate_bin = None if skip_gate else _find_publish_gate(gate_script)
    if not skip_gate and gate_script and not gate_bin:
        return finish(
            "SHIP_BLOCKED",
            {"laws": [], "rules": [], "violations": [], "gate_ran": False, "gate_ok": False, "gate_failures": [], "note": f"gate script not found: {gate_script}"},
            [f"- Explicit `--gate-script` not found: `{gate_script}`"],
        )

    # 1. Rule-check
    r_status, rules_cfg = _load_rules(repo_path, rules_path, trust_config, settings.trusted, settings.raw_config)
    if r_status == "CONFIG_UNTRUSTED":
        return finish("CONFIG_UNTRUSTED", {"note": f"repo ruleCheck.rules in {repo_path} is not approved"}, ["- Repo rules config is untrusted."])

    law_results: list[dict[str, Any]] = []
    rule_results: list[dict[str, Any]] = []

    if rules_cfg is not None:
        if rules_cfg["script"] and rules_cfg["scriptLaws"]:
            log_p = transcript.dir / f"{transcript.next_prefix('ship-script-laws')}.log"
            law_env = dict(os.environ)
            resolved_gate = gate_bin or _find_publish_gate(gate_script)
            if resolved_gate and not law_env.get("RULE_LIGHT_GATE"):
                law_env["RULE_LIGHT_GATE"] = resolved_gate
            proc = run_bounded_proc([rules_cfg["script"], str(repo_path)], cwd=repo_path, timeout_s=900, idle_s=300, log_path=log_p, env=law_env)
            law_results = parse_script_law_lines(proc.output, rules_cfg["scriptLaws"])
            # Add actionable fix hint for map-current when refresh-map.sh exists.
            refresh_hint = None
            for cand_root in (settings.workspace, repo_path, *repo_path.parents):
                if (cand_root / "scripts" / "refresh-map.sh").is_file():
                    refresh_hint = "scripts/refresh-map.sh"
                    break
            if refresh_hint:
                for lr in law_results:
                    if lr["key"] == "map-current" and not lr["pass"] and refresh_hint not in lr["violation"]:
                        lr["violation"] = f"{lr['violation']} (fix: run {refresh_hint})"
            transcript.record_step(
                label="ship:script-laws",
                provider="shell",
                model="rules-script",
                status="ok" if all(x["pass"] for x in law_results) else "fail",
                duration_s=proc.duration_s,
                exit_code=proc.exit_code,
                raw_log=log_p.name,
            )

        judge_entry = (settings.models.get("ship") or settings.models.get("planner") or ["claude:sonnet"])[0]
        for rule in rules_cfg["rules"]:
            heading = f"RULE CHECKER for repo {repo_path}.\nRule '{rule['key']}':\n"
            rule_text = rule["prompt"].replace("{repo}", str(repo_path))
            if "gather" in rule:
                evidence, violation = "", rule["gather_violation"]
                if not violation:
                    evidence, violation = _gather_evidence(rule["gather"], repo_path)
                if violation:
                    rule_results.append({"key": rule["key"], "pass": False, "evidence": evidence, "violation": violation})
                    continue
                instructions = "Evidence gathered by Ajeg (read this; you cannot run commands)\n" + evidence + "\n\n"
            else:
                instructions = "You cannot run commands; judge only from files you can read.\n"
            r_prompt = (
                heading + instructions + rule_text
                + '\nReturn ONLY valid JSON: {"pass": true|false, "evidence": "...", "violation": "..."}'
            )
            extra_dirs = _rule_extra_dirs(rule["key"], heading + rule_text, repo_path, settings.workspace)
            res = runner.invoke(
                label=f"ship:rule:{rule['key']}",
                entry=judge_entry,
                prompt=r_prompt,
                cwd=repo_path,
                mode="read",
                extra_dirs=extra_dirs or None,
            )
            passed = False
            evidence = ""
            violation = res.note or "rule check did not return valid JSON"
            if res.status == "ok":
                m = re.search(r"(\{[\s\S]*\})", res.text)
                if m:
                    try:
                        obj = json.loads(m.group(1))
                        if isinstance(obj, dict) and isinstance(obj.get("pass"), bool):
                            passed = obj["pass"]
                            evidence = str(obj.get("evidence", ""))
                            violation = "" if passed else str(obj.get("violation", "failed"))
                    except ValueError:
                        pass
            rule_results.append({"key": rule["key"], "pass": passed, "evidence": evidence, "violation": violation})

    # 2. Publish gate (existing ship-rail/publish_gate.py)
    gate_ran = False
    gate_ok = True
    gate_output = ""
    gate_failures: list[str] = []
    gate_result = ""
    if not skip_gate and gate_bin:
        gate_ran = True
        log_p = transcript.dir / f"{transcript.next_prefix('ship-publish-gate')}.log"
        cmd = [sys.executable, gate_bin, str(repo_path)]
        if tag.strip():
            cmd.extend(["--tag", tag.strip()])
        proc = run_bounded_proc(cmd, cwd=repo_path, timeout_s=900, idle_s=300, log_path=log_p)
        gate_ok = proc.exit_code == 0
        gate_output = proc.output
        gate_failures, gate_result = _extract_gate_failures(gate_output)
        transcript.record_step(
            label="ship:publish-gate",
            provider="shell",
            model="publish_gate",
            status="ok" if gate_ok else "fail",
            duration_s=proc.duration_s,
            exit_code=proc.exit_code,
            raw_log=log_p.name,
        )

    if not law_results and not rule_results and not gate_ran:
        return finish(
            "NO_CHECKS_RUN",
            {"laws": [], "rules": [], "violations": [], "gate_ran": False, "gate_ok": False, "gate_failures": [], "note": "no rules file and no publish gate ran"},
            ["- Refused READY_TO_SHIP: neither rule-check nor publish_gate ran."],
        )

    violations = [x for x in (*law_results, *rule_results) if not x["pass"]]
    if violations or not gate_ok:
        bullets = [
            f"- **Rule violations:** {len(violations)}",
            *(f"  - `{v['key']}`: {v['violation']}" for v in violations),
            f"- **Publish gate:** {gate_result or ('FAIL' if (gate_ran and not gate_ok) else ('PASS' if gate_ran else 'skipped'))}",
            *(f"  - {fl}" for fl in gate_failures),
        ]
        return finish(
            "SHIP_BLOCKED",
            {
                "laws": law_results,
                "rules": rule_results,
                "violations": violations,
                "gate_ran": gate_ran,
                "gate_ok": gate_ok,
                "gate_result": gate_result,
                "gate_failures": gate_failures,
                "gate_tail": gate_output[-1500:],
            },
            bullets,
        )

    return finish(
        "READY_TO_SHIP",
        {
            "laws": law_results,
            "rules": rule_results,
            "violations": [],
            "gate_ran": gate_ran,
            "gate_ok": gate_ok,
            "note": "All checks passed. Ask the owner for explicit authorization before any push or release.",
        },
        [
            f"- **Rules:** {len(law_results)} script law(s) + {len(rule_results)} judgment rule(s) — all PASS",
            f"- **Publish gate:** {'PASS' if gate_ran else 'not configured / skipped'}",
            "- **Next:** ask the owner for explicit authorization before pushing or publishing.",
        ],
    )
