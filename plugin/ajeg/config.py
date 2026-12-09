# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""Configuration and owner-layer loading for ajeg.

Public engine defaults contain zero private names or vendor-internal model IDs.
Personal overrides (your own layer) live outside the repo in ~/.config/build-kit/
(overrideable via BUILD_KIT_CONFIG_DIR or BUILD_KIT_SETTINGS for tests).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Generic public defaults — override per role in ~/.config/build-kit/models.json
DEFAULT_MODELS: dict[str, list[str]] = {
    "frame": ["claude:haiku", "codex:default"],
    "research": ["codex:default", "claude:haiku", "agy:default"],
    "mapping": ["codex:default", "claude:haiku"],
    "plan": ["claude:sonnet", "codex:default"],
    "review": ["codex:default", "agy:default"],
    "judge": ["claude:opus", "codex:default", "agy:default"],
    "handoff": ["claude:sonnet"],
    "planner": ["claude:sonnet"],
    "coder": ["claude:sonnet"],
    "checker": ["codex:default", "agy:default"],
    "design": ["claude:sonnet", "agy:default"],
    "debug": ["claude:sonnet"],
    "ship": ["claude:sonnet"],
}

COMPANY_OF: dict[str, str] = {
    "claude": "anthropic",
    "codex": "openai",
    "agy": "google",
    "grok": "xai",
}

_OPENAI_O_RE = re.compile(r"^o[0-9]")


def company_of(entry: str) -> str:
    """Return the company for a model entry (provider:model) or provider name.

    For provider `agy`, the company is inferred from the model name because
    Antigravity runs models from multiple companies. Unknown providers raise KeyError.
    """
    provider, _, model = entry.partition(":")
    if provider == "agy":
        m = model.lower()
        if m.startswith("claude"):
            return "anthropic"
        if m.startswith("gpt") or _OPENAI_O_RE.match(m):
            return "openai"
        if m.startswith("grok"):
            return "xai"
        return "google"
    return COMPANY_OF[provider]

DEFAULT_MAX_STEP_SECONDS = 480.0
DEFAULT_MAX_STEP_TURNS = 15
LESSONS_CAP = 4000
SHAPE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
ENTRY_RE = re.compile(r"^([a-z]+):([A-Za-z0-9][A-Za-z0-9._-]{0,63})$")


class ConfigError(ValueError):
    pass


def home_dir() -> Path:
    return Path(os.environ.get("HOME") or os.path.expanduser("~"))


def config_dir() -> Path:
    override = os.environ.get("BUILD_KIT_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    return home_dir() / ".config" / "build-kit"


def state_dir() -> Path:
    override = os.environ.get("AJEG_STATE_DIR")
    if override:
        return Path(override).expanduser()
    return home_dir() / ".local" / "state" / "ajeg"


def settings_path() -> Path:
    override = os.environ.get("BUILD_KIT_SETTINGS")
    if override:
        return Path(override).expanduser()
    return config_dir() / "settings.json"


def _read_json_optional(path: Path) -> Any:
    if not path.exists() or path.is_symlink():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ConfigError(f"Invalid JSON in {path}: {exc}") from exc


def clean_text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        raise ConfigError("setting must be text")
    return "".join(ch for ch in value if ch.isprintable())[:limit]


def scoped_path(value: Any, base: Path, explicit: bool) -> str:
    if not isinstance(value, str) or not value.strip() or any(not ch.isprintable() for ch in value):
        raise ConfigError("invalid configured path")
    resolved = (base / Path(value)).resolve()
    if not explicit and resolved != base and base not in resolved.parents:
        raise ConfigError("configured path escapes base")
    return str(resolved)


def read_repo_config(repo: Path, allow_symlink: bool = False) -> tuple[bool, bool, dict[str, Any], str]:
    """Read <repo>/.build-kit.json once and return (exists, is_symlink, data, sha256_hex)."""
    p = repo / ".build-kit.json"
    is_link = p.is_symlink()
    if is_link and not allow_symlink:
        return True, True, {}, ""
    try:
        raw = p.read_bytes()
    except FileNotFoundError:
        return False, is_link, {}, ""
    digest = hashlib.sha256(raw).hexdigest()
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ConfigError(f"Invalid .build-kit.json in {repo}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(".build-kit.json must be a JSON object")
    return True, is_link, data, digest


def is_repo_trusted(repo: Path, digest: str) -> bool:
    if not digest:
        return False
    trust_file = config_dir() / "trusted.json"
    try:
        entries = json.loads(trust_file.read_text(encoding="utf-8"))
    except Exception:
        return False
    entry = entries.get(str(repo.resolve())) if isinstance(entries, dict) else None
    return isinstance(entry, dict) and entry.get("config") == digest


def is_repo_in_trust_registry(repo: Path, digest: str = "") -> bool:
    """True only when repo is explicitly recorded in ~/.config/build-kit/trusted.json (matching digest if present)."""
    trust_file = config_dir() / "trusted.json"
    try:
        entries = json.loads(trust_file.read_text(encoding="utf-8"))
    except Exception:
        return False
    entry = entries.get(str(repo.resolve())) if isinstance(entries, dict) else None
    if not isinstance(entry, dict):
        return False
    return (entry.get("config") == digest) if digest else True


def validate_chain(role: str, chain: list[str]) -> list[str]:
    if not isinstance(chain, list):
        raise ConfigError(f"model chain for '{role}' must be a list")
    out: list[str] = []
    for raw in chain:
        m = ENTRY_RE.match(str(raw))
        if not m or m.group(1) not in COMPANY_OF:
            raise ConfigError(f"invalid model entry '{raw}' in role '{role}'")
        out.append(str(raw))
    return out


def load_models(overrides: dict[str, list[str]] | None = None) -> dict[str, list[str]]:
    """Load default model chains, layered with ~/.config/build-kit/models.json and CLI overrides."""
    chains = {k: list(v) for k, v in DEFAULT_MODELS.items()}
    layer = _read_json_optional(config_dir() / "models.json")
    if layer is not None:
        if not isinstance(layer, dict):
            raise ConfigError("models.json must be a JSON object")
        for role, val in layer.items():
            if role.startswith("_"):
                continue
            chains[role] = validate_chain(role, val)
    if overrides:
        for role, val in overrides.items():
            chains[role] = validate_chain(role, val)
    return chains


def load_handoff_setting() -> dict[str, Any]:
    """Read hand-off preference from ~/.config/build-kit/settings.json, resolving bundled shapes."""
    try:
        data = _read_json_optional(settings_path())
    except ConfigError as exc:
        return {"ok": False, "state": "", "reason": str(exc)}
    if not isinstance(data, dict) or "handoff" not in data or data["handoff"] is None:
        return {"ok": True, "state": "UNSET", "reason": ""}
    h = data["handoff"]
    if not isinstance(h, dict):
        return {"ok": True, "state": "INVALID", "reason": "handoff must be an object"}
    shape = h.get("shape")
    if not (isinstance(shape, str) and SHAPE_RE.match(shape.strip())):
        return {"ok": True, "state": "INVALID", "reason": "invalid handoff shape"}
    shape = shape.strip()
    raw_tpl = h.get("templatePath") or h.get("template")
    if isinstance(raw_tpl, str) and raw_tpl.strip():
        expanded = os.path.expanduser(raw_tpl.strip())
        if not (expanded.startswith("/") and "\0" not in expanded and "\n" not in expanded):
            return {"ok": True, "state": "INVALID", "reason": "invalid handoff templatePath"}
        tpl = os.path.realpath(expanded)
    else:
        bundled = Path(__file__).resolve().parent / "handoffs" / f"{shape}.md"
        if not bundled.is_file():
            return {"ok": True, "state": "INVALID", "reason": f"unknown bundled handoff shape '{shape}'"}
        tpl = str(bundled.resolve())
    notes = h.get("notes") if isinstance(h.get("notes"), str) else ""
    return {
        "ok": True,
        "state": "SET",
        "shape": shape,
        "templatePath": tpl,
        "notes": notes,
        "reason": "",
    }


def load_approved_lessons(repo: Path, *, trusted: bool = True) -> tuple[str, int, int]:
    """Read approved lessons from <repo>/LESSONS.md (non-symlink), capped at LESSONS_CAP on a line boundary.

    Untrusted repos (trusted=False) never inject repo-authored LESSONS.md into prompts.
    Returns (text, kept_lines, total_lines).
    """
    if not trusted:
        return "", 0, 0
    p = repo / "LESSONS.md"
    if not p.exists() or p.is_symlink() or not p.is_file():
        return "", 0, 0
    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", 0, 0
    approved = [
        line.strip()
        for line in raw.splitlines()
        if line.strip().startswith("- L") and " · approved · " in line
    ]
    if not approved:
        return "", 0, 0
    full = "\n".join(approved)
    if len(full) <= LESSONS_CAP:
        return full, len(approved), len(approved)
    kept_lines: list[str] = []
    size = 0
    for line in approved:
        if size + len(line) + 1 > LESSONS_CAP:
            break
        kept_lines.append(line)
        size += len(line) + 1
    if not kept_lines:
        return approved[0][:LESSONS_CAP], 1, len(approved)
    return "\n".join(kept_lines), len(kept_lines), len(approved)


def load_coder_rules() -> str:
    p = config_dir() / "coder-rules.md"
    if not p.exists() or p.is_symlink() or not p.is_file():
        return ""
    try:
        return p.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


@dataclass
class RepoSettings:
    repo: Path
    workspace: Path
    decisions: str | None
    owner: str
    trusted: bool
    lessons_trusted: bool = False
    raw_config: dict[str, Any] = field(default_factory=dict)
    models: dict[str, list[str]] = field(default_factory=dict)
    coder_rules: str = ""
    max_step_turns: int = DEFAULT_MAX_STEP_TURNS
    max_step_seconds: float = DEFAULT_MAX_STEP_SECONDS


def load_repo_settings(
    repo_arg: str,
    *,
    owner_arg: str | None = None,
    workspace_arg: str | None = None,
    decisions_arg: str | None = None,
    model_overrides: dict[str, list[str]] | None = None,
) -> RepoSettings:
    repo = Path(repo_arg).resolve()
    exists, is_link, cfg, digest = read_repo_config(repo, allow_symlink=False)
    if is_link:
        raise ConfigError(".build-kit.json must not be a symlink")
    rec = cfg.get("record", {})
    if rec is None:
        rec = {}
    if not isinstance(rec, dict):
        raise ConfigError("record must be an object")

    # Read your own defaults from ~/.config/build-kit/settings.json (supports owner_name, owner, workspace).
    user_settings = _read_json_optional(settings_path()) or {}
    if not isinstance(user_settings, dict):
        user_settings = {}
    user_ws = user_settings.get("workspace")
    if workspace_arg is not None:
        ws_str = scoped_path(workspace_arg, repo, True)
    elif cfg.get("workspace") is not None:
        ws_str = scoped_path(cfg.get("workspace"), repo, False)
    elif isinstance(user_ws, str) and user_ws.strip():
        ws_str = scoped_path(os.path.expanduser(user_ws.strip()), repo, True)
    else:
        ws_str = str(repo)
    ws = Path(ws_str)

    configured_dec = rec.get("decisions")
    decisions: str | None = None
    if decisions_arg is not None or configured_dec is not None:
        val = decisions_arg if decisions_arg is not None else clean_text(configured_dec, 1024)
        decisions = scoped_path(val, ws, decisions_arg is not None)

    # Owner from untrusted repo .build-kit.json never enters prompts; use CLI arg or personal settings.json.
    user_owner = user_settings.get("owner_name") or user_settings.get("owner")
    if owner_arg is not None:
        owner = clean_text(owner_arg, 200).strip() or "the owner"
    elif isinstance(user_owner, str) and user_owner.strip():
        owner = clean_text(user_owner, 200).strip()
    else:
        owner = "the owner"

    limits = user_settings.get("limits") if isinstance(user_settings.get("limits"), dict) else {}
    raw_turns = limits.get("max_step_turns", DEFAULT_MAX_STEP_TURNS)
    raw_sec = limits.get("max_step_seconds", DEFAULT_MAX_STEP_SECONDS)
    max_step_turns = int(raw_turns) if isinstance(raw_turns, (int, float)) and raw_turns >= 0 else DEFAULT_MAX_STEP_TURNS
    max_step_seconds = float(raw_sec) if isinstance(raw_sec, (int, float)) and raw_sec >= 0 else DEFAULT_MAX_STEP_SECONDS

    trusted = is_repo_trusted(repo, digest) if exists else True
    lessons_trusted = is_repo_in_trust_registry(repo, digest if exists else "")
    return RepoSettings(
        repo=repo,
        workspace=ws,
        decisions=decisions,
        owner=owner,
        trusted=trusted,
        lessons_trusted=lessons_trusted,
        raw_config=cfg,
        models=load_models(model_overrides),
        coder_rules=load_coder_rules(),
        max_step_turns=max_step_turns,
        max_step_seconds=max_step_seconds,
    )
