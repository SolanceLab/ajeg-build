#!/usr/bin/env python3
# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# release_check — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""release-check: does a public room repo meet the launch-set release standard?

The standard: specs/2026-10-13-launch-set-release-standard.md (workspace).
Every rule below is one line of it. A repo launches only on a full pass.

  release_check.py <repo> [--room NAME] [--launch]

--room   the room's name (default: the repo folder's name)
--launch also require the launch-day rules: one-commit history, version matches the newest CHANGELOG entry, signed
Exit 0 on pass, 1 on any failure. Prints one line per rule.
"""
import argparse
import json
import os
import posixpath
import re
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kit_settings  # noqa: E402
from urllib.parse import parse_qsl, unquote, urlsplit

PLUGIN_JSON = "plugin/.claude-plugin/plugin.json"
CODEX_KEY = ".codex-plugin/plugin.json"
README_SECTIONS_2 = ["Quick start", "What it is", "What you need", "Settings", "Tools", "Limits",
                     "How it works", "Credit and use", "Licence"]
SOURCE_SUFFIXES = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".sh", ".rs", ".go", ".swift"}
REQUIRED_NOTICE = "Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)"
REQUIRED_FILES = ["README.md", "CHANGELOG.md", "LICENSE.md", "NOTICE.md", "CONTRACT.md", "Makefile",
                  ".github/workflows/test.yml"]
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
LICENCE_ID = "PolyForm-Noncommercial-1.0.0"
ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]*")  # always used with fullmatch
OWNER = "House of Solance"
SENTENCE_NOT_START = ("#", "<", "!", "|", "```", ">", "-", "*")
README_SECTIONS = ["What it is", "What you need", "Install", "Settings", "Tools", "Limits",
                   "How it works", "Credit and use", "Licence"]
TOP_LINE = "Made by House of Solance · free for noncommercial use · credit required"
CODEX_RULE = "plugin (Codex): server is local and its key comes from an environment variable"
KIND_DIRS = {"mcp-room": ["engine", "mcp", "plugin"], "skill-room": ["plugin"], "bundle": ["plugin"], "tool": []}
COPYRIGHT_LINE = "Copyright (c) 2026 House of Solance"
CODEX_JSON = "plugin/.codex-plugin/plugin.json"
# Credential words, matched against whole words of a name (split on punctuation and camelCase), never as
# substrings: X-Monkey and authority_mode are safe, X-API-Key and access_token are not.
SECRET_WORDS = frozenset({"token", "secret", "password", "apikey", "authorization", "bearer", "credential", "credentials"})
# names that mark a credential in a url or header (a superset: urls spell keys many ways)
URL_SECRET_WORDS = SECRET_WORDS | {"key", "auth", "passwd", "pwd", "sig"}
# two words that together spell one credential word (api + key, access + key)
SECRET_PAIRS = frozenset({"apikey", "accesskey", "secretkey", "privatekey"})
KINDS = ("mcp-room", "skill-room", "bundle", "tool")
# The README's closing byline, if the owner set one (settings key readme_byline), is allowed exactly, and
# only as a line of the top-level README. Every other private name stays banned. Default: no exemption.
LICENCE_TITLE = "PolyForm Noncommercial License 1.0.0"
# House-private words that must never appear in a public repo. The brand ("House of Solance",
# "Solance", "SolanceLab") is allowed.
COMMENT_START = re.compile(r"^\s*(#|//|/\*|\*|--)")
def _private():
    """Your own private names and ids, from private_words (regex fragments) / private_ids in the settings file; none by default."""
    cfg = kit_settings.load()
    words, ids = cfg.get("private_words") or [], cfg.get("private_ids") or []
    words = [words] if isinstance(words, str) else words  # a lone string is one item, never split into characters
    ids = [ids] if isinstance(ids, str) else ids
    words = [w for w in words if isinstance(w, str) and w.strip()]
    ids = [str(i) for i in ids if str(i).strip()]
    alts = []
    if words:
        alts.append(r"(?<![a-z])(" + "|".join(w.strip() for w in words) + r")s?(?![a-z])")
    if ids:
        alts.append(r"(?<!\d)(" + "|".join(re.escape(i) for i in ids) + r")(?!\d)")
    return re.compile("|".join(alts) if alts else r"(?!)", re.IGNORECASE)


PRIVATE = _private()
CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
# The House-private copyright header never ships: a public room is PolyForm Noncommercial and carries the Required
# Notice instead (benchmark 5 Nov 2026: Antechamber 1.1.0 passed every rule while 34 synced engine files still carried
# the House header). Any line counts, not only line 1 (a shebang may come first).
# Both header patterns ignore case: 'solance house —' is the same header (Codex review 5 Nov 2026).
# The files that define or test the header patterns hold their text on purpose (same list as publish_gate).
HOUSE_HEADER = re.compile(r"Solance House —", re.IGNORECASE)
HEADER_PATTERN_FILES = frozenset({
    "plugin/skills/ship-rail/publish_gate.py",
    "plugin/skills/ship-rail/release_check.py",
    "plugin/skills/ship-rail/test_publish_gate.py",
})
# The generic phrase is the only marker a third-party file declared in NOTICE.md's Third-party section may keep.
ALL_RIGHTS = re.compile(r"all rights reserved", re.IGNORECASE)
# Hyphen variant: at line start after any comment marker (#, //, /*, ;, %, --, <!--, REM, ::, ...) or none at all.
HOUSE_HEADER_HYPHEN = re.compile(r"^\s*(?:[^\w\s]*|rem)\s*Solance House -", re.IGNORECASE)
# People of the House's circle (names, nicknames, Discord ids) live in a list OUTSIDE every repo, so this file
# never has to name them: ~/.solance/release-private-extra.txt, one word or id per line (# comments allowed).
# Built from the people roster and the bot's ignore lists (25 Oct 2026: a guest's name and id had shipped in
# public test files since Tertúlia 1.0.0 because this check only knew the House's own names).
EXTRA_PRIVATE_FILE = Path.home() / ".solance/release-private-extra.txt"


def _extra_private():
    try:
        words = [w.strip() for w in EXTRA_PRIVATE_FILE.read_text(encoding="utf-8").splitlines()]
    except OSError:
        return None
    words = [w for w in words if w and not w.startswith("#") and len(w) >= 3]
    if not words:
        return None
    alts = "|".join(sorted({re.escape(w) for w in words}, key=len, reverse=True))
    return re.compile(r"(?<![A-Za-z0-9])(" + alts + r")(?![A-Za-z0-9])", re.IGNORECASE)


EXTRA_PRIVATE = _extra_private()


def private_hit(text):
    """A House-private word, also inside an identifier (readOwnerOnline-style camelCase parts)."""
    hit = PRIVATE.search(text) or PRIVATE.search(CAMEL.sub(" ", text))
    if hit or EXTRA_PRIVATE is None:
        return hit
    return EXTRA_PRIVATE.search(text) or EXTRA_PRIVATE.search(CAMEL.sub(" ", text))
def extra_hit(text, credits=frozenset()):
    """First roster (outside list) match in text, raw or camelCase-split, that is not a declared credit."""
    if EXTRA_PRIVATE is None:
        return None
    for s in (text, CAMEL.sub(" ", text)):
        for m in EXTRA_PRIVATE.finditer(s):
            if m.group(0).casefold() not in credits:
                return m
    return None


SIGNER = Path(kit_settings.signer()) if kit_settings.signer() else None
# the canonical PolyForm text for house_rules repos is the owner template's LICENSE.md (kit_settings.template_dir()); the bundled template/LICENSE.md is a neutral placeholder for everyone else
CANONICAL_LICENCE = Path(__file__).parent / "template/LICENSE.md"
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".pytest_cache"}


def norm(text):
    return " ".join((text or "").split())


def files(repo):
    """What gets published: git's tracked files when the folder is a repo, else everything on disk."""
    r = subprocess.run(["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                       capture_output=True, text=True)
    if r.returncode == 0 and (repo / ".git").exists():
        paths = [repo / f for f in r.stdout.split("\0") if f]
    else:
        paths = list(repo.rglob("*"))
    for p in sorted(paths):
        if p.is_file() and not (set(p.relative_to(repo).parts) & SKIP_DIRS):
            yield p


def read(p):
    try:
        return p.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


# NOTICE.md declares third-party files ONLY under a heading naming 'Third-party' / 'Third party' (any case), as
# backticked paths (spaces allowed); the section ends at the next heading of the same or higher level. Fenced code is
# skipped CommonMark-style: a fence closes only on the same character, at least as long, with nothing after it; an
# unclosed fence runs to end of file. Codex review 5 Nov 2026: any backticked token used to count.
DECLARED_PATH = re.compile(r"`([^`\n]+)`")
THIRD_PARTY_HEADING = re.compile(r"third[ -]party", re.IGNORECASE)
ATX_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
FENCE_CLOSE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")


CREDITS_HEADING = re.compile(r"credits?", re.IGNORECASE)


def _clean_title(t):
    """A heading title without its optional CommonMark closing hashes ('Credits ##' -> 'Credits')."""
    return re.sub(r"(?:^|[ \t]+)#+[ \t]*$", "", t.strip()).strip()


def _section_tokens(repo, heading_ok):
    """Backticked tokens NOTICE.md carries under any heading whose title passes heading_ok, in file order."""
    notice = read(repo / "NOTICE.md") or ""
    declared, level, fence = [], None, None
    for line in notice.splitlines():
        if fence is not None:
            c = FENCE_CLOSE.match(line)
            if c and c.group(1)[0] == fence[0] and len(c.group(1)) >= len(fence):
                fence = None
            continue
        o = FENCE_OPEN.match(line)
        if o and not (o.group(1)[0] == "`" and "`" in o.group(2)):
            fence = o.group(1)
            continue
        h = ATX_HEADING.match(line)
        if h:
            depth = len(h.group(1))
            if level is not None and depth <= level:
                level = None
            if level is None and heading_ok(h.group(2) or ""):
                level = depth
            continue
        if level is not None:
            declared.extend(DECLARED_PATH.findall(line))
    return declared


def third_party(repo):
    """Paths NOTICE.md declares under its Third-party heading; they keep their own headers. No such section: nothing is exempt."""
    return set(_section_tokens(repo, lambda t: bool(THIRD_PARTY_HEADING.search(t))))


def credit_tokens(repo):
    """Every backticked token under a heading that is exactly 'Credits' or 'Credit' (any case, any level)."""
    return _section_tokens(repo, lambda t: CREDITS_HEADING.fullmatch(_clean_title(t)) is not None)


def plain_name(tok):
    """A credit counts only as a plain name: letters of any script, spaces, apostrophes, hyphens; 2-40 chars."""
    t = tok.strip()
    return (2 <= len(t) <= 40 and all(c.isalpha() or c in " '\u2019-." for c in t) and any(c.isalpha() for c in t)
            and not t.isdigit() and not any(c in t for c in "@/:") and not re.search(r"\d{5,}", t))


def declared_credits(repo):
    """Casefolded plain names NOTICE.md declares as credits; anything else never excuses."""
    return {t.strip().casefold() for t in credit_tokens(repo) if plain_name(t)}


def published(repo):
    """The set of published paths (repo-relative, posix): what everyone else will receive."""
    return {p.relative_to(repo).as_posix() for p in files(repo)}


def active_template():
    """What the template in use asks for: (README '## ' headings, its Required Notice line or None, whether it is the House layout)."""
    t = Path(kit_settings.template_dir())
    readme = read(t / "README.md") or ""
    heads = [l[3:].strip() for l in readme.splitlines() if l.startswith("## ")]
    notice = next((l.rstrip("\r") for l in (read(t / "NOTICE.md") or "").splitlines() if l.startswith("Required Notice:")), None)
    return heads, notice, TOP_LINE in readme


def read_readme_shape(repo, pub):
    """The README shape a repo opts into in release.json; (shape, ok, detail). Missing file or key means 1."""
    p = repo / "release.json"
    if "release.json" not in pub or not p.is_file():
        return 1, True, "1"
    try:
        data = json.loads(read(p) or "")
    except json.JSONDecodeError:
        return 1, True, "1"  # the kind rule already reports an unparseable release.json
    if not isinstance(data, dict) or "readme_shape" not in data:
        return 1, True, "1"
    shape = data["readme_shape"]
    if shape in (1, 2) and not isinstance(shape, bool):
        return shape, True, str(shape)
    return 1, False, repr(shape)


def read_release_field(repo, pub, key):
    """A string field of release.json, or None when the file, the key or a string value is missing."""
    p = repo / "release.json"
    if "release.json" not in pub or not p.is_file():
        return None
    try:
        data = json.loads(read(p) or "")
    except json.JSONDecodeError:
        return None
    v = data.get(key) if isinstance(data, dict) else None
    return v if isinstance(v, str) and v.strip() else None


def read_kind(repo, pub):
    """The kind a repo declares in release.json; (kind, ok, detail). No file means mcp-room."""
    p = repo / "release.json"
    # only a release.json that gets published counts; an ignored one is absent for everyone else
    if "release.json" not in pub or not p.is_file():
        return "mcp-room", True, "mcp-room (no release.json)"
    try:
        data = json.loads(read(p) or "")
    except json.JSONDecodeError as e:
        return "mcp-room", False, f"unparseable release.json: {e}"
    kind = data.get("kind") if isinstance(data, dict) else None
    if kind in KINDS:
        return kind, True, kind
    return "mcp-room", False, repr(kind) if isinstance(data, dict) else f"not an object: {type(data).__name__}"


HEADING = re.compile(r"^ {0,3}##[ \t]+")
_PRE = r"(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
_NUM = r"(?:0|[1-9]\d*)"
SEMVER_TOKEN = re.compile(
    r"(?<![\w.])v?(" + _NUM + r"\." + _NUM + r"\." + _NUM + r"(?:-" + _PRE + r"(?:\." + _PRE + r")*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?)(?![\w.+-])")


def newest_version(changelog):
    """(version, problem): the FIRST `##` heading decides; it must hold a whole semver and not say unreleased."""
    for line in changelog.splitlines():
        hm = HEADING.match(line)
        if not hm:
            continue
        h = line[hm.end():].strip()
        if "unreleased" in h.lower():
            return None, "unreleased entry on top"
        m = SEMVER_TOKEN.search(re.sub(r"\]\([^)]*\)", "]", h))
        if m:
            return m.group(1), None
        return None, f"newest CHANGELOG heading names no version: {h}"
    return None, "no version heading in CHANGELOG.md"


def declared_versions(repo, pj, pub, codex=None):
    """Versions the repo's manifests declare: plugin.json plus EVERY published package.json, pyproject.toml, Cargo.toml, plus the Codex manifest when given."""
    out = {}
    if isinstance(pj.get("version"), str):
        out["plugin.json"] = pj["version"]
    if isinstance(codex, dict) and isinstance(codex.get("version"), str):
        out[CODEX_KEY] = codex["version"]
    tables = {"pyproject.toml": ("project", "tool.poetry"), "Cargo.toml": ("package", "workspace.package")}
    for rel in sorted(pub):
        if "node_modules" in rel.split("/"):
            continue
        name = rel.rsplit("/", 1)[-1]
        p = repo / rel
        if name == "package.json" and p.is_file():
            try:
                pkg = json.loads(read(p) or "{}")
            except json.JSONDecodeError:
                pkg = None
            if isinstance(pkg, dict) and isinstance(pkg.get("version"), str):
                out[rel] = pkg["version"]
        elif name in tables and p.is_file():
            sec = None
            for line in (read(p) or "").splitlines():
                if re.match(r"\s*\[\[", line):
                    sec = None
                    continue
                h = re.match(r"\s*\[([^\]]+)\]\s*(#.*)?$", line)
                if h:
                    sec = h.group(1).strip()
                m = re.match(r'\s*version\s*=\s*["\']([^"\']+)["\']', line)
                if m and sec in tables[name]:
                    out.setdefault(f"{rel} [{sec}]", m.group(1))
    return out


def plugin_surfaces(pub):
    """Published plugin files at any depth: (plugin.json paths, marketplace.json paths, every .mcp.json path)."""
    low = {p: "/" + p.lower() for p in pub}
    plugins = sorted(p for p, l in low.items() if l.endswith("/.claude-plugin/plugin.json"))
    markets = sorted(p for p, l in low.items() if l.endswith("/.claude-plugin/marketplace.json"))
    mcps = [p for p, l in low.items() if l.endswith("/.mcp.json") and "node_modules" not in p.split("/")]
    return plugins, markets, sorted(mcps)


def plugin_scan(repo, pub, skip=frozenset()):
    """(servers, mcp_keys, errors) over every plugin surface except the standard plugin.json.
    skip: exact published paths left out (the Codex server file).
    servers: {"path:name": entry}; mcp_keys: paths that carry an mcpServers key or define servers; errors: unparseable files."""
    plugins, markets, mcps = plugin_surfaces(pub)
    servers, keys, errors = {}, [], []

    def load(rel):
        try:
            return json.loads(read(repo / rel) or "")
        except json.JSONDecodeError as e:
            errors.append(f"{rel} unparseable: {e}")
            return None

    def add(rel, block):
        if isinstance(block, dict):
            servers.update({f"{rel}:{k}": v for k, v in block.items()})
        elif block is not None:
            errors.append(f"{rel} mcpServers is not an object")

    for rel in plugins:
        if rel == PLUGIN_JSON:
            continue
        data = load(rel)
        if isinstance(data, dict) and "mcpServers" in data:
            keys.append(rel)
            add(rel, data["mcpServers"])
    for rel in markets:
        data = load(rel)
        entries = data.get("plugins") if isinstance(data, dict) else None
        for e in entries if isinstance(entries, list) else []:
            if isinstance(e, dict) and "mcpServers" in e:
                if rel not in keys:
                    keys.append(rel)
                add(rel, e["mcpServers"])
    for rel in mcps:
        if rel in skip:
            continue
        data = load(rel)
        if isinstance(data, dict) and "mcpServers" in data:
            data = data["mcpServers"]
        if data is None:
            continue
        if not isinstance(data, dict):
            errors.append(f"{rel} is not an object")
            continue
        if data:
            keys.append(rel)
        add(rel, data)
    return servers, keys, errors


def linked_or_outside(repo, rel):
    """Why a published path cannot be trusted as itself: a symbolic link, or a real path outside plugin/; else None.
    files() follows links, so a link would be read here while the release ships only the link."""
    path = repo / rel
    if path.is_symlink():
        return f"{rel} is a symbolic link; publish the file itself"
    try:
        path.resolve().relative_to((repo / "plugin").resolve())
    except ValueError:
        return f"{rel} resolves outside plugin/"
    return None


def ignored(repo, rel):
    """True when git ignores rel (an ignored path is not published, so it cannot fail the check)."""
    if not (repo / ".git").exists():
        return False
    return subprocess.run(["git", "-C", str(repo), "check-ignore", "-q", rel], capture_output=True).returncode == 0


# credential compounds written without a word break; bare stems (token, secret, key) stay out so that
# tokenizer, max_tokens and secretary pass
SECRET_COMPOUNDS = ("bearertoken", "accesstoken", "refreshtoken", "idtoken", "authtoken", "apitoken",
                    "clientsecret", "apisecret", "appsecret", "secretkey", "apikey", "accesskey", "privatekey")


def secret_name(name, words=URL_SECRET_WORDS, stems=True):
    """True when a name holds a credential word as a whole word (X-API-Key, access_token, apiKey), not as a
    fragment of another word (X-Monkey, authority_mode)."""
    raw = str(name)
    # run-together spellings (bearertoken, ClientSecret) hold no word break, so look for a known compound
    # inside the squeezed name; route words (passwd-reset in a url path) opt out with stems=False
    if stems and any(c in re.sub(r"[^a-z0-9]", "", raw.casefold()) for c in SECRET_COMPOUNDS):
        return True
    # read it both ways: camelCase split (apiKey) and plain case-folded (aUTHORIZATION, X-API-KEY)
    for text in (re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", raw), raw):
        toks = [t for t in re.split(r"[^a-z0-9]+", text.casefold()) if t]
        pairs = {a + b for a, b in zip(toks, toks[1:])}
        if any(t in words for t in toks) or pairs & SECRET_PAIRS:
            return True
    return False


def decoded(text, rounds=5):
    """Percent-decode text until it stops changing (%2561 -> %61 -> a); too deep returns a marker that
    reads as a credential name so the url fails."""
    for _ in range(rounds):
        nxt = unquote(text)
        if nxt == text:
            return text
        text = nxt
    return text if unquote(text) == text else "url encoding too deep token"


def secret_header(name):
    """A header name that looks like it carries a key (X-API-Key, Authorization, X-Auth-Token ...)."""
    return secret_name(name)


def nested_secret_fields(value, path):
    """Paths of every credential-named field inside value, at any depth through objects and lists."""
    found = []
    if isinstance(value, dict):
        for k, v in value.items():
            here = f"{path}.{k}"
            if secret_name(k, SECRET_WORDS):
                found.append(here)
            found.extend(nested_secret_fields(v, here))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            found.extend(nested_secret_fields(v, f"{path}[{i}]"))
    return found


def read_codex(repo, pub):
    """The Codex manifest, when published: (present, data, problem, server_rel).
    data is the parsed object (None if unusable); problem says why its server file cannot be checked;
    server_rel is the published path its mcpServers names, resolved inside plugin/."""
    folder = posixpath.dirname(CODEX_JSON)
    if (repo / folder).is_symlink() and not ignored(repo, folder):
        # files() does not walk into a linked folder, so the manifest never reaches pub; refuse it by name
        return True, None, f"{folder} is a symbolic link; publish the folder itself", None
    if CODEX_JSON not in pub or not (repo / CODEX_JSON).is_file():
        return False, None, None, None
    bad = linked_or_outside(repo, CODEX_JSON)
    if bad:
        return True, None, bad, None
    try:
        data = json.loads(read(repo / CODEX_JSON) or "")
    except json.JSONDecodeError as e:
        return True, None, f"{CODEX_JSON} unparseable: {e}", None
    if not isinstance(data, dict):
        return True, None, f"{CODEX_JSON} is not an object: {type(data).__name__}", None
    if "mcpServers" not in data:
        return True, data, f"{CODEX_JSON} names no mcpServers file", None
    ref = data["mcpServers"]
    if not isinstance(ref, str) or not ref.strip():
        return True, data, f"{CODEX_JSON} mcpServers is not a file path: {ref!r}", None
    target = posixpath.normpath(posixpath.join("plugin", ref))
    if ref.startswith("/") or not target.startswith("plugin/"):
        return True, data, f"{CODEX_JSON} mcpServers leaves plugin/: {ref}", None
    return True, data, None, target


# A plugin may start its server itself: a command, not an address. It must be `uvx --from <pin> <script>`, where
# the pin is this room's own repo at the plugin's version (git+https://github.com/SolanceLab/<room>@vX.Y.Z), or the
# one engine room (git+https://github.com/SolanceLab/antechamber@vX.Y.Z, any release tag) run as antechamber-mcp.
# After the script it may add one `--route scriptorium` pair. Besides command and args it may carry only `env` and
# `env_vars`, each from a fixed allowlist of names (and, for env, values), so no credential rides in a manifest
# and a person installing it runs only a tagged SolanceLab release. headers and every other key are refused.
# Messages name a rejected key, value or argument by its position, never by what the manifest says.
COMMAND_RULE = ("plugin: server is uvx pinned to this room's tag or the antechamber engine's tag, with only "
                "allowlisted env, env_vars and --route; no credentials")
COMMAND_SCRIPT = re.compile(r"[a-z0-9][a-z0-9_-]*")
COMMAND_PIN = re.compile(r"git\+https://github\.com/SolanceLab/([A-Za-z0-9._-]+)@v(\d+\.\d+\.\d+)")
# a bundle's command servers run the rooms it installs: any SolanceLab repo, at a release tag or a full commit
BUNDLE_PIN = re.compile(r"git\+https://github\.com/SolanceLab/([A-Za-z0-9._-]+)@(v\d+\.\d+\.\d+|[0-9a-f]{40})")
# the one engine room a plugin may run besides its own, and the script it runs from there
ENGINE_ROOM = "antechamber"
ENGINE_SCRIPT = "antechamber-mcp"
# literal environment a command server may set: each name with the only values it may take
COMMAND_ENV = {
    "ANTECHAMBER_APP": frozenset({"claude-code", "codex", "antigravity"}),
    "SCRIPTORIUM_EXTENSION_DIR": frozenset({"${CLAUDE_PLUGIN_ROOT}/engine-bundle", "${PLUGIN_ROOT}/engine-bundle"}),
}
# names a command server may pass through from the person's own environment
COMMAND_ENV_VARS = frozenset({"CODEX_HOME", "CLAUDE_CONFIG_DIR", "ANTECHAMBER_AGENT"})
COMMAND_ROUTE_FLAG = "--route"
COMMAND_ROUTES = frozenset({"scriptorium"})


def is_command_server(entry):
    return isinstance(entry, dict) and "command" in entry


def _server_label(name, index):
    if isinstance(name, str) and COMMAND_SCRIPT.fullmatch(name):
        return name
    return f"server {index}" if index is not None else "server"


def command_problems(name, entry, room, version, bundle=False, index=None):
    """What is wrong with one command server entry (empty list = fine). index is the server's 1-based position,
    used in messages when its name is not a plain word."""
    name = _server_label(name, index)
    bad = []
    if not isinstance(entry, dict):
        return [f"{name}: not an object"]
    extra = [i for i, k in enumerate(entry, 1) if k not in ("command", "args", "env", "env_vars")]
    if extra:
        bad.append(f"{name}: carries a key it may not (key {', '.join(map(str, extra))}); "
                   "a command server has only command, args, env and env_vars")
    if entry.get("command") != "uvx":
        bad.append(f"{name}: command must be uvx")
    if "env" in entry:
        env = entry["env"]
        if not isinstance(env, dict):
            bad.append(f"{name}: env is not an object")
        else:
            for i, (k, v) in enumerate(env.items(), 1):
                if k not in COMMAND_ENV:
                    bad.append(f"{name}: env key {i} is not allowed (only {', '.join(sorted(COMMAND_ENV))})")
                elif not isinstance(v, str) or v not in COMMAND_ENV[k]:
                    bad.append(f"{name}: env entry {i} ({k}) value is not allowed (only {', '.join(sorted(COMMAND_ENV[k]))})")
    if "env_vars" in entry:
        ev = entry["env_vars"]
        if not isinstance(ev, list):
            bad.append(f"{name}: env_vars is not a list")
        else:
            seen = set()
            for i, k in enumerate(ev, 1):
                if not isinstance(k, str) or k not in COMMAND_ENV_VARS:
                    bad.append(f"{name}: env_vars name {i} is not allowed (only {', '.join(sorted(COMMAND_ENV_VARS))})")
                elif k in seen:
                    bad.append(f"{name}: env_vars name {i} repeats {k}")
                else:
                    seen.add(k)
    args = entry.get("args")
    if not (isinstance(args, list) and len(args) >= 3 and all(isinstance(a, str) for a in args) and args[0] == "--from"):
        bad.append(f"{name}: args must be --from, a pinned address, and the script name")
        return bad
    tail = args[3:]
    if tail:
        if len(tail) != 2:
            bad.append(f"{name}: after the script name only one {COMMAND_ROUTE_FLAG} <route> pair is allowed "
                       f"(argument {', '.join(str(i) for i in range(4, len(args) + 1))})")
        elif tail[0] != COMMAND_ROUTE_FLAG:
            bad.append(f"{name}: argument 4 is not allowed; only {COMMAND_ROUTE_FLAG} may follow the script name")
        elif tail[1] not in COMMAND_ROUTES:
            bad.append(f"{name}: argument 5 is not an allowed route (only {', '.join(sorted(COMMAND_ROUTES))})")
    if not COMMAND_SCRIPT.fullmatch(args[2]):
        bad.append(f"{name}: script name (argument 3) is not a plain name")
    if bundle:
        if not BUNDLE_PIN.fullmatch(args[1]):
            bad.append(f"{name}: --from (argument 2) must be git+https://github.com/SolanceLab/<room>@vX.Y.Z or a full commit")
        return bad
    m = COMMAND_PIN.fullmatch(args[1])
    if not m:
        bad.append(f"{name}: --from (argument 2) must be git+https://github.com/SolanceLab/{room}@vX.Y.Z "
                   f"or git+https://github.com/SolanceLab/{ENGINE_ROOM}@vX.Y.Z")
    elif m.group(1) == room:
        if version and m.group(2) != version:
            bad.append(f"{name}: --from tag does not match the plugin version")
    elif m.group(1) == ENGINE_ROOM:
        if args[2] != ENGINE_SCRIPT:
            bad.append(f"{name}: the {ENGINE_ROOM} engine runs only as {ENGINE_SCRIPT}")
    else:
        bad.append(f"{name}: --from points at another room, not this room ({room}) or {ENGINE_ROOM}")
    return bad


def codex_servers(repo, pub, problem, server_rel, room=None, version=None, bundle=False):
    """(ok, detail): every Codex server is local and takes its key from an environment variable."""
    if problem:
        return False, problem
    bad_path = linked_or_outside(repo, server_rel)
    if bad_path:
        return False, bad_path
    path = repo / server_rel
    if server_rel not in pub or not path.is_file():
        return False, f"{server_rel} is missing or not published"
    try:
        data = json.loads(read(path) or "")
    except json.JSONDecodeError as e:
        return False, f"{server_rel} unparseable: {e}"
    block = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(block, dict) or not block:
        return False, f"{server_rel} has no servers under mcpServers"
    auth = "authorization"
    bad = []
    for index, (name, s) in enumerate(block.items(), 1):
        if not isinstance(s, dict):
            bad.append(f"{name}: not an object")
            continue
        if is_command_server(s):
            bad += command_problems(name, s, room, version, bundle, index)
            continue
        url = s.get("url")
        try:
            parts = urlsplit(url) if isinstance(url, str) else None
            host = parts.hostname if parts else None
            if parts:
                parts.port  # raises ValueError on a non-numeric or out-of-range port
        except ValueError:
            parts, host = None, None
        if parts is None or parts.scheme not in ("http", "https") or host not in LOCAL_HOSTS:
            bad.append(f"{name}: url is not local ({url})")
        if parts is not None and (parts.username is not None or parts.password is not None):
            bad.append(f"{name}: url carries a literal credential")
        if parts is not None:
            # query and fragment are both read as name=value lists; a fragment may also be a bare name
            for piece in (parts.query, parts.fragment):
                for qk, _ in parse_qsl(piece, keep_blank_values=True):
                    if secret_name(decoded(qk)):
                        bad.append(f"{name}: url {qk} may carry a literal credential; only bearer_token_env_var holds the key")
            # a path segment or ;param named like a key (/mcp/access_token/abc) hides the key in the url
            # only unambiguous credential words: /auth/mcp or /key/status are ordinary routes, not keys
            if any(secret_name(seg, SECRET_WORDS, stems=False) for seg in re.split(r"[/;=,]", decoded(parts.path))):
                bad.append(f"{name}: url path names a credential; only bearer_token_env_var holds the key")
        for k, v in s.items():
            lk = str(k).casefold()
            if k == "bearer_token_env_var":
                continue
            if secret_name(k, SECRET_WORDS) or (
                    lk == "headers" and isinstance(v, dict) and any(secret_header(h) for h in v)):
                bad.append(f"{name}: {k} may carry a literal credential; only bearer_token_env_var holds the key")
            elif k != "env_http_headers":  # its values are environment variable names, checked below
                for found in nested_secret_fields(v, k):
                    bad.append(f"{name}: {found} may carry a literal credential; only bearer_token_env_var holds the key")
        tok = s.get("bearer_token_env_var")
        if not (isinstance(tok, str) and ENV_NAME.fullmatch(tok)):
            bad.append(f"{name}: bearer_token_env_var is not an environment variable name ({tok!r})")
        hh = s.get("http_headers")
        if isinstance(hh, dict) and any(secret_header(k) for k in hh):
            bad.append(f"{name}: http_headers carries a literal Authorization or key header")
        eh = s.get("env_http_headers")
        if isinstance(eh, dict):
            for k, v in eh.items():
                if secret_header(k) and not (isinstance(v, str) and ENV_NAME.fullmatch(v)):
                    bad.append(f"{name}: env_http_headers {k} is not an environment variable name ({v!r})")
    return not bad, "; ".join(bad) or ", ".join(sorted(block))


def bundle_codex_file(repo, pub, present, problem, server_rel):
    """(ok, detail, servers): a bundle's Codex manifest names a published, parseable, unlinked JSON object file.
    servers is the non-empty mcpServers dict, else None (an empty one passes without the server rule)."""
    if not present:
        return False, f"{CODEX_JSON} is not published", None
    if problem:
        return False, problem, None
    bad = linked_or_outside(repo, server_rel)
    if bad:
        return False, bad, None
    if server_rel not in pub or not (repo / server_rel).is_file():
        return False, f"{server_rel} is missing or not published", None
    try:
        data = json.loads(read(repo / server_rel) or "")
    except json.JSONDecodeError as e:
        return False, f"{server_rel} unparseable: {e}", None
    block = data.get("mcpServers", {}) if isinstance(data, dict) else None
    if not isinstance(block, dict):
        return False, f"{server_rel} is not an object with an mcpServers object", None
    return True, server_rel, block or None


def _strip_fences(text):
    """Drop fenced code blocks: a fence closes only on the same character, at least as long, nothing after it."""
    out, fence = [], None
    for line in text.splitlines():
        m = re.match(r" {0,3}(`{3,}|~{3,})", line)
        if fence is None:
            if m:
                fence = m.group(1)
                continue
            out.append(line)
        elif m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line.strip()[len(m.group(1)):].strip():
            fence = None
    return "\n".join(out)


def check(repo, room, launch):
    results = []
    pub = published(repo)

    def rule(name, ok, detail=""):
        results.append((name, None if ok is None else bool(ok), detail))

    # house=True: a rule that imposes our own identity (House author, PolyForm, our notice) runs only with
    # house rules on; every other rule, security and leak checks included, runs for every repo as before.
    hr_on = kit_settings.house_rules()

    def rule(name, ok, detail="", house=False, _rule=rule):
        if house and not hr_on:
            return
        _rule(name, ok, detail)

    # 1. name
    rule("name: room name, lowercase, no accents",
         re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", room) is not None, room)

    # kind: what the room is decides which folders and plugin rules apply
    kind, kind_ok, kind_detail = read_kind(repo, pub)
    rule("kind: release.json names a known kind (mcp-room, skill-room, bundle, tool)", kind_ok, kind_detail)
    # a plugin/ folder counts only if it gets published; a gitignored one ships nothing
    has_plugin = any(p.startswith("plugin/") for p in pub) or bool(plugin_surfaces(pub)[0])
    # a Codex plugin's server file is held to the Codex rule, never the Claude settings rule (exact path only)
    codex_present, codex_data, codex_problem, codex_server = read_codex(repo, pub)
    scan_servers, scan_keys, scan_errors = plugin_scan(repo, pub, {codex_server} if codex_server else frozenset())
    # a tool that ships a plugin is held to the skill-room rules
    plugin_kind = "skill-room" if kind == "tool" and has_plugin else kind
    plugin_rules = plugin_kind in ("mcp-room", "skill-room", "bundle")
    # the plugin's own name: the room name unless release.json says plugin_name
    plugin_name = read_release_field(repo, pub, "plugin_name") or room

    # 4. files and folders
    required = REQUIRED_FILES + ([PLUGIN_JSON] if plugin_rules else [])
    missing = [f for f in required if f not in pub]
    missing += [d + "/" for d in KIND_DIRS[kind] if not any(p.startswith(d + "/") for p in pub)]
    rule("files: the standard set, in the standard places", not missing, ", ".join(missing))
    if plugin_rules and kind != "bundle":
        skill = repo / (read_release_field(repo, pub, "general_skill") or ("plugin/skills/%s/SKILL.md" % plugin_name))
        try:
            skill_rel = skill.resolve().relative_to(repo.resolve()).as_posix()
        except ValueError:
            skill_rel = None
        rule("plugin: general skill at plugin/skills/<name>/SKILL.md", skill_rel is not None and skill_rel in pub,
             skill_rel or "general_skill points outside the repo")

    # 3. licence + notice
    hr = kit_settings.house_rules()
    lic = read(repo / "LICENSE.md") or ""
    notice = read(repo / "NOTICE.md") or ""
    tmpl_heads, tmpl_notice, house = active_template()
    if hr:
        rule("licence: LICENSE.md is PolyForm Noncommercial 1.0.0, word for word",
             lic.startswith("# " + LICENCE_TITLE) and norm(lic) == norm(read(Path(kit_settings.template_dir()) / "LICENSE.md") or ""))
        rule("licence: NOTICE.md carries the Required Notice", tmpl_notice is None or tmpl_notice in notice.splitlines())
    else:
        rule("licence: a LICENSE, LICENSE.md or LICENSE.txt file exists at the repo root",
             any((repo / n).is_file() for n in ("LICENSE", "LICENSE.md", "LICENSE.txt")))

    # 2 + 6. plugin manifest
    pj = {}
    if plugin_rules:
        try:
            pj = json.loads(read(repo / PLUGIN_JSON) or "{}")
        except json.JSONDecodeError as e:
            rule("plugin: plugin.json parses", False, str(e))
        if not isinstance(pj, dict):
            rule("plugin: plugin.json is an object", False, type(pj).__name__)
            pj = {}
        author = pj.get("author")
        author = author.get("name") if isinstance(author, dict) else None
        cx = codex_data if isinstance(codex_data, dict) else {}
        cx_author = cx.get("author")
        cx_author = cx_author.get("name") if isinstance(cx_author, dict) else None

        def also(detail, value):
            return detail + (f"; {CODEX_KEY}: {value}" if codex_present else "")
        rule("plugin: name is the room name", pj.get("name") == plugin_name and (not codex_present or cx.get("name") == plugin_name),
             also(str(pj.get("name")), cx.get("name")))
        rule("plugin: author is House of Solance", author == OWNER and (not codex_present or cx_author == OWNER),
             also(str(author), cx_author), house=True)
        if hr:
            rule("plugin: licence is PolyForm-Noncommercial-1.0.0",
                 pj.get("license") == LICENCE_ID and (not codex_present or cx.get("license") == LICENCE_ID),
                 also(str(pj.get("license")), cx.get("license")))
        uc = pj.get("userConfig")
        uc = uc if isinstance(uc, dict) else {}
        servers = pj.get("mcpServers")

        def setting(key, sensitive):
            v = uc.get(key)
            return (isinstance(v, dict) and v.get("type") == "string" and v.get("required") is True
                    and bool(v.get("title")) and (v.get("sensitive") is True) == sensitive)
        if plugin_kind == "mcp-room":
            servers = servers if isinstance(servers, dict) else {}
            servers = {**servers, **scan_servers}
            position = {k: i for i, k in enumerate(servers, 1)}  # manifest position, kept before filtering
            commands = {k: v for k, v in servers.items() if is_command_server(v)}
            addressed = {k: v for k, v in servers.items() if k not in commands}
            if commands:
                cbad = [m for k, v in commands.items()
                        for m in command_problems(k, v, room, pj.get("version"), index=position[k])]
                rule(COMMAND_RULE, not cbad and not scan_errors, "; ".join(cbad + scan_errors) or ", ".join(sorted(commands)))
            if addressed or not commands:
                rule("plugin: server address and key are settings (the key kept secret)",
                     setting("server_url", False) and setting("api_key", True), ", ".join(sorted(uc)))
                urls = [s.get("url", "") for s in addressed.values() if isinstance(s, dict)]
                urls = urls if len(urls) == len(addressed) else urls + ["(malformed server entry)"]
                urls = urls + ([] if commands else scan_errors)
                rule("plugin: server address comes from the setting, never built in",
                     urls and all(u == "${user_config.server_url}" for u in urls), ", ".join(urls))
            if codex_present:
                rule(CODEX_RULE, *codex_servers(repo, pub, codex_problem, codex_server, room, cx.get("version")))
        elif plugin_kind != "bundle":
            # a skill-only plugin must not ask for a server it cannot reach
            found = (["mcpServers"] if "mcpServers" in pj else []) + [k for k in ("server_url", "api_key") if k in uc]
            if isinstance(codex_data, dict) and "mcpServers" in codex_data:
                found.append(f"{CODEX_JSON} mcpServers")
            found += scan_keys + scan_errors
            rule("plugin: skill-only, no server it cannot reach", not found, ", ".join(found))
        if plugin_kind == "bundle":
            # a bundle only installs other plugins: it lists them, and its Codex manifest names a server file
            deps = pj.get("dependencies")
            rule("plugin: bundle lists the plugins it installs (dependencies)",
                 isinstance(deps, list) and len(deps) > 0 and all(isinstance(d, str) and d.strip() for d in deps),
                 ", ".join(map(str, deps)) if isinstance(deps, list)
                 else f"dependencies is {type(deps).__name__ if deps is not None else 'missing'}")
            cx_ok, cx_detail, bundle_servers = bundle_codex_file(repo, pub, codex_present, codex_problem, codex_server)
            rule("plugin (Codex): mcpServers names a published, parseable JSON file in plugin/", cx_ok, cx_detail)
            if cx_ok and bundle_servers:
                rule(CODEX_RULE, *codex_servers(repo, pub, codex_problem, codex_server, room, cx.get("version"), True))
            # the Claude side owns no server; the Codex manifest's own mcpServers key is required, so it is not read here
            found = (["mcpServers"] if "mcpServers" in pj else []) + [k for k in ("server_url", "api_key") if k in uc or k in pj]
            found += scan_keys + scan_errors
            rule("plugin: bundle owns no server surface of its own beyond the Codex file", not found, ", ".join(found))

        if plugin_kind != "bundle" and hr:
            upd_missing = []
            if "plugin/hooks/update_check.py" not in pub:
                upd_missing.append("plugin/hooks/update_check.py missing")
            hook_wired = False
            if "plugin/hooks/hooks.json" in pub:
                try:
                    hdata = json.loads(read(repo / "plugin/hooks/hooks.json") or "{}")
                except json.JSONDecodeError:
                    hdata = None
                sessions = (hdata.get("hooks") or {}).get("SessionStart") if isinstance(hdata, dict) and isinstance(hdata.get("hooks"), dict) else None
                if isinstance(sessions, list):
                    for entry in sessions:
                        if not isinstance(entry, dict):
                            continue
                        cmds = []
                        if isinstance(entry.get("command"), str):
                            cmds.append(entry["command"])
                        if isinstance(entry.get("hooks"), list):
                            cmds.extend(h.get("command", "") for h in entry["hooks"] if isinstance(h, dict) and isinstance(h.get("command"), str))
                        if any("update_check.py" in c for c in cmds):
                            hook_wired = True
                            break
            if not hook_wired:
                upd_missing.append("plugin/hooks/hooks.json has no SessionStart hook running update_check.py")
            readme_text = read(repo / "README.md") or ""
            if not re.search(r"auto-update", readme_text, re.I):
                upd_missing.append("README.md does not mention auto-update")
            rule("plugin: ships update check hook and auto-update note", not upd_missing, "; ".join(upd_missing))

    # a tool with no standard plugin still may not ship a server surface it cannot reach
    if kind == "tool" and not plugin_rules:
        found = scan_keys + scan_errors
        rule("plugin: skill-only, no server it cannot reach", not found, ", ".join(found))

    # package manifests agree on the licence
    for name in ("package.json",):
        p = repo / name
        if hr and p.is_file():
            try:
                pkg = json.loads(read(p) or "{}")
            except json.JSONDecodeError:
                pkg = None
            lic_field = pkg.get("license") if isinstance(pkg, dict) else None
            rule(f"licence: {name} says {LICENCE_ID}", lic_field == LICENCE_ID, str(lic_field))
    pp = repo / "pyproject.toml"
    if hr and pp.is_file():
        rule("licence: pyproject.toml names PolyForm Noncommercial",
             re.search(r"polyform.noncommercial", read(pp) or "", re.I) is not None)

    # 7. README shape
    def skip_banner(lines):
        """A leading centred <div> holding a picture is a banner: drop it, say whether it was there."""
        if lines and lines[0].startswith("<div") and 'align="center"' in lines[0]:
            depth = 0
            for i, l in enumerate(lines):
                depth += len(re.findall(r"<div\b", l)) - len(re.findall(r"</div\s*>", l))
                if depth <= 0:
                    block = "\n".join(lines[:i + 1])
                    if "<picture" in block or "<img" in block:
                        return lines[i + 1:], True
                    break
        return lines, False

    def readme_lines(text):
        lines, banner = skip_banner([l.strip() for l in text.splitlines() if l.strip()])
        if banner and lines and ((house and lines[0] == TOP_LINE) or (not house and not lines[0].startswith("# "))):
            lines = ["# "] + lines  # a stand-in title keeps the rest of the shape checks on one footing
        return lines, banner

    raw_readme = read(repo / "README.md") or ""
    # an optional "New in" line must name the version being released; no line passes
    prose = _strip_fences(raw_readme)  # fences first: a literal <!-- inside a code example must not hide a real callout
    prose = re.sub(r"<!--.*?-->", "", prose, flags=re.S)
    # HTML comments do not render, so they never count as a banner, a picture or an install command
    readme = re.sub(r"<!--.*?-->", "", raw_readme, flags=re.S)
    lines, banner = readme_lines(readme)
    if house:
        rule("readme: title, then the top line", len(lines) >= 2 and lines[0].startswith("# ") and lines[1] == TOP_LINE,
             lines[1] if len(lines) > 1 else "")
    else:
        rule("readme: a title", bool(lines) and lines[0].startswith("# "), lines[0] if lines else "")
    shape, shape_ok, shape_detail = read_readme_shape(repo, pub)
    rule("release.json: readme_shape is 1 or 2", shape_ok, shape_detail)
    sections = ((README_SECTIONS_2 if house or not tmpl_heads else tmpl_heads) if shape == 2 else README_SECTIONS)   # House READMEs keep the House list; a stranger's template sets its own
    found = [h[3:].strip() for h in lines if h.startswith("## ")]
    order = [h for h in found if h in sections]
    rule("readme: the standard sections, in order", order == sections, " → ".join(found))
    said = re.findall(r"^ {0,3}>[ \t]*🆕\ufe0f? \*\*New in (\S+?):\*\*", prose, re.M)
    cl_ver = None
    for line in (read(repo / "CHANGELOG.md") or "").splitlines():
        hm = HEADING.match(line)
        if hm and not re.fullmatch(r"\[?unreleased\]?", line[hm.end():].strip(), re.I):
            tok = SEMVER_TOKEN.search(re.sub(r"\]\([^)]*\)", "]", line[hm.end():]))
            cl_ver = tok.group(1) if tok else None
            if cl_ver:
                break
    release_ver = cl_ver or (pj.get("version") if isinstance(pj.get("version"), str) else None)
    stale = [v for v in said if re.sub(r"^[vV]", "", v) != release_ver]
    rule('readme: "New in" line matches the version', not stale,
         f"README says {', '.join(stale)}, release is {release_ver}" if stale else "")
    if shape == 2:
        at = 2 if house else 1
        third = lines[at] if len(lines) > at else ""
        rule("readme: one plain sentence under the top line",
             bool(third) and not third.startswith(SENTENCE_NOT_START) and len(third) <= 200 and third.endswith("."),
             third[:80])
        qs = re.search(r"^ {0,3}## Quick start[ \t]*$", readme, re.M)
        before = readme[:qs.start()] if qs else readme
        if house:
            rule("readme: a picture before Quick start",
                 qs is not None and ("```mermaid" in before or "![" in before or "<img" in before))
        qtext = readme[qs.end():].split("\n## ", 1)[0] if qs else ""
        if house:
            rule("readme: quick start installs from the public store", "marketplace add SolanceLab/plugins" in qtext)
    credit = readme.split("\n## Credit and use", 1)[1].split("\n## ", 1)[0] if "\n## Credit and use" in readme else ""
    if hr and house:
        rule("readme: credit section carries the Required Notice and the commercial rule",
             REQUIRED_NOTICE.split(": ", 1)[1] in credit and "Commercial use needs our permission" in credit)

    # 3. a copyright line at the top of every source file
    exempt = third_party(repo)
    bare = []
    for p in files(repo):
        rel = str(p.relative_to(repo))
        if p.suffix in SOURCE_SUFFIXES and rel not in exempt:
            head = (read(p) or "").splitlines()[:6]
            if not any(COMMENT_START.match(l) and COPYRIGHT_LINE in l for l in head):
                bare.append(rel)
    if hr:
        rule("credit: copyright line at the top of every source file", not bare,
             ", ".join(bare[:8]) + (f" (+{len(bare) - 8} more)" if len(bare) > 8 else ""))

    # 9. no House-private names anywhere
    hits = []
    byline = kit_settings.readme_byline()
    credits = declared_credits(repo)
    for p in files(repo):
        rel = str(p.relative_to(repo))
        m = private_hit(rel)
        if m:
            hits.append(f"{rel} (file name: {m.group(0)})")
        text = read(p)
        binary = text is None
        if binary:
            try:
                text = p.read_bytes().decode("latin-1")
            except OSError:
                continue
        for n, line in enumerate(text.splitlines(), 1):
            if rel == "README.md" and byline and line.rstrip() == byline:
                continue
            # The circle's names are short words; inside binary bytes they match by chance, so only text is checked for them.
            m = PRIVATE.search(line) if binary else (
                PRIVATE.search(line) or PRIVATE.search(CAMEL.sub(" ", line)) or extra_hit(line, credits))
            if m:
                hits.append(f"{p.relative_to(repo)}:{n} ({m.group(0)})")
    rule("clean: no House-private names", not hits,
         "; ".join(hits[:8]) + (f" (+{len(hits) - 8} more)" if len(hits) > 8 else ""))

    bad = [t for t in credit_tokens(repo) if not plain_name(t)]
    rule("credit: declared credits are plain names", not bad, ", ".join(bad))

    # no House-private copyright header in any published file, any type, any line. Files NOTICE.md declares under its Third-party heading may keep their own generic "All rights reserved", but never the House-specific header. A file that is not UTF-8 is binary and skipped:
    # font and image metadata often says "All rights reserved", so it is not decoded loosely as the names rule does.
    vendored = third_party(repo)
    headers = []
    for p in files(repo):
        rel = p.relative_to(repo).as_posix()
        text = read(p)
        if text is None:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            m = (HOUSE_HEADER.search(line) or HOUSE_HEADER_HYPHEN.match(line)
                 or (ALL_RIGHTS.search(line) if rel not in vendored else None))
            if m is None:
                continue
            # the files that define and test this check hold its pattern text; they are skipped by name (their own top line is checked by the copyright-line rule)
            if rel in HEADER_PATTERN_FILES:
                continue
            headers.append(f"{rel}:{n}")
    rule("clean: no House-private copyright header", not headers,
         ", ".join(headers[:10]) + (f" (+{len(headers) - 10} more)" if len(headers) > 10 else ""))

    # a room's page ships as a dashboard module (manifest + pages), never a page served by the engine
    dash = repo / "dashboard"
    if dash.is_dir() and any(dash.rglob("*.js*")):
        rule("dashboard: page ships as a module (dashboard/manifest.js + pages/)",
             any((dash / f).is_file() for f in ("manifest.js", "manifest.ts", "manifest.mjs")) and (dash / "pages").is_dir())

    # the House layer never ships: no house/ folder anywhere in a public repo
    layer = sorted({str(p.relative_to(repo)) for p in files(repo) if "house" in p.relative_to(repo).parts[:-1]})
    rule("clean: no House layer (house/) in the public repo", not layer,
         ", ".join(layer[:8]) + (f" (+{len(layer) - 8} more)" if len(layer) > 8 else ""))

    # tests run with one command
    mk = read(repo / "Makefile") or ""
    rule("tests: `make test` exists", re.search(r"^test:", mk, re.M) is not None)

    if launch:
        try:
            n = subprocess.run(["git", "-C", str(repo), "rev-list", "--count", "HEAD"],
                               capture_output=True, text=True, check=True).stdout.strip()
        except (subprocess.CalledProcessError, FileNotFoundError):
            n = "?"
        rule("launch: history is one launch commit", n == "1", f"{n} commits")
        try:
            t = subprocess.run(["make", "-C", str(repo), "test"], capture_output=True, text=True, timeout=1800)
            tail = (t.stdout + t.stderr).strip().splitlines()[-1:] or [""]
            rule("launch: `make test` passes", t.returncode == 0, tail[0][:160])
        except (subprocess.TimeoutExpired, FileNotFoundError) as e:
            rule("launch: `make test` passes", False, type(e).__name__)
        # A new room's first release is 1.0.0 by this same rule; a room that already shipped continues its numbering.
        ver, problem = newest_version(read(repo / "CHANGELOG.md") or "")
        decl = declared_versions(repo, pj, pub, codex_data)
        shown = ", ".join(f"{k} {v}" for k, v in decl.items()) or "no manifest version"
        # a plugin that publishes must declare a version; all() over nothing would pass a stripped manifest
        no_plugin_version = plugin_rules and "plugin.json" not in decl
        no_codex_version = plugin_rules and isinstance(codex_data, dict) and CODEX_KEY not in decl
        rule("launch: version matches the newest CHANGELOG entry",
             ver is not None and not no_plugin_version and not no_codex_version and all(v == ver for v in decl.values()),
             problem or ("plugin.json declares no version" if no_plugin_version else
                         f"{CODEX_KEY} declares no version" if no_codex_version else f"CHANGELOG {ver} vs {shown}"))
        if SIGNER is None:
            rule("launch: signed", None, "SKIP, " + kit_settings.no_signer_line())
        elif SIGNER.is_file():
            r = subprocess.run([sys.executable, str(SIGNER), "verify", str(repo)], capture_output=True, text=True)
            rule("launch: signed", r.returncode == 0, (r.stdout + r.stderr).strip().splitlines()[-1:] and
                 (r.stdout + r.stderr).strip().splitlines()[-1] or "")
        else:
            rule("launch: signed", False, "signer not found")
    return results


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("repo")
    ap.add_argument("--room")
    ap.add_argument("--launch", action="store_true")
    a = ap.parse_args(argv)
    repo = Path(a.repo).resolve()
    if not repo.is_dir():
        print(f"no such folder: {repo}")
        return 1
    room = a.room or repo.name
    results = check(repo, room, a.launch)
    print("house rules: " + ("on" if kit_settings.house_rules() else "off"))
    failed = 0
    for name, ok, detail in results:
        failed += ok is False
        show = detail and (ok is not True or name.startswith("kind:"))
        print(("SKIP " if ok is None else "PASS " if ok else "FAIL ") + name + (f" — {detail}" if show else ""))
    counted = len([r for r in results if r[1] is not None])
    print(f"\n{room}: {counted - failed}/{counted} rules pass" + ("" if failed else " — ready"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
