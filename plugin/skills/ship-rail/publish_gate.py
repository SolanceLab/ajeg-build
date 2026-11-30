#!/usr/bin/env python3
# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# solance-house — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""publish_gate.py - run every machine-checkable ship-rail step for one repo.

Usage: python3 publish_gate.py <repo path> [--tag vX.Y.Z] [--store] [--after-release]

--after-release (needs --tag) adds the release-proof check: the fingerprint folder holds
index.json and record.hash.ots for the tag, and the proof script reports unstamped=0.
Run it after publishing; leave it off before.
--tag also requires a full test receipt for HEAD in the repo's own DEVLOG.

Prints one line per check ("PASS  <check>: <detail>" or "FAIL  ..."), then
"RESULT: PASS|FAIL (n/m)". Exit 0 only when every check passes, 1 on any FAIL,
2 on usage error. A check that cannot run is a FAIL; the one exception is a step whose tool you have not
set (no signer, no proof scripts, no store): it prints SKIP with one plain line and does not count. It reads the
repo and runs its tests; it commits, pushes and tags nothing.

Paths and tools come from ~/.config/build-kit/settings.json (see kit_settings.py; BUILD_KIT_SETTINGS names
another file) and can be overridden with environment variables (defaults in parentheses):
  SHIP_RAIL_WORKSPACE      (settings: workspace)
  SHIP_RAIL_TEMPLATE       (settings: template_dir, else the template/ folder bundled beside this file)
  SHIP_RAIL_RELEASE_CHECK  (<template>/../release_check.py)
  SHIP_RAIL_SOLANCE_MARK   (settings: signer; no signer = the signing steps print SKIP)
  SHIP_RAIL_DECISIONS      TEST-ONLY: names the one file the publish-yes step reads. Unset, the yes is read from the
                           release repo's own DEVLOG, found by yes_record.py (work-map index, else <repo>/DEVLOG.md)
  SHIP_RAIL_STORE          (settings: store_path)
  SHIP_RAIL_HOUSE_STORE    (settings: house_store_file)  the private House store pin file
  SHIP_RAIL_GH             (gh)  the gh binary; tests point it at a mock
  SHIP_RAIL_OWNER          (settings: owner, else SolanceLab)
  SHIP_RAIL_LSREMOTE       (origin)  the remote ls-remote reads; tests point it at a local bare repo
  SHIP_RAIL_PROOF_DIR      (SOLANCE_FP_DIR, else ~/.config/solance/fingerprints)  holds <name>/<tag>/index.json + record.hash.ots
  SHIP_RAIL_PROOF_SCRIPTS  (settings: proof_scripts)  holds timestamp.py
"""
import argparse
import datetime
import hashlib
import json
import os
import posixpath
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ship_rail_sigcheck as sigcheck  # noqa: E402

import kit_settings  # noqa: E402  (the one settings file: ~/.config/build-kit/settings.json)
import yes_record  # noqa: E402  (one resolver for the publish-yes DEVLOG)


TEMPLATE_ITEMS = [
    ("README.md", False), ("LICENSE.md", False), ("NOTICE.md", False),
    ("CHANGELOG.md", False), ("CONTRACT.md", False), ("release.json", False),
    ("Makefile", False), ("tests", True),
]


class Ctx:
    def __init__(self, repo, tag, store, after_release=False):
        self.repo = os.path.abspath(repo)
        self.tag = tag
        self.store = store
        self.after_release = after_release
        env = os.environ
        home = os.path.expanduser("~")
        self.template = kit_settings.template_dir()
        # the release check that shipped beside this gate; SHIP_RAIL_RELEASE_CHECK overrides it.
        # (Not <template_dir>/../release_check.py: an owner's template folder may sit beside an older copy.)
        self.release_check = env.get("SHIP_RAIL_RELEASE_CHECK") or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "release_check.py")
        self.mark = kit_settings.signer()  # None = no signer set: the signing steps SKIP
        self.decisions = env.get("SHIP_RAIL_DECISIONS")  # test-only override; None = yes_record resolves it
        self.store_path = kit_settings.store_path()
        self.house_store_file = kit_settings.house_store_file()
        self.gh = env.get("SHIP_RAIL_GH") or "gh"
        self.owner = kit_settings.github_owner()
        self.lsremote = env.get("SHIP_RAIL_LSREMOTE") or "origin"
        # timestamp.py reads SOLANCE_FP_DIR; honour it here too so the two never point at different folders
        self.proof_dir = env.get("SHIP_RAIL_PROOF_DIR") or env.get("SOLANCE_FP_DIR") or os.path.join(
            home, ".config", "solance", "fingerprints")
        self.proof_scripts = kit_settings.proof_scripts()
        self.name = None  # set by the origin check

    def p(self, *parts):
        return os.path.join(self.repo, *parts)


def run(cmd, cwd=None, timeout=120, env=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, errors="replace",
                       timeout=timeout, stdin=subprocess.DEVNULL, env=env)
    return r.returncode, r.stdout or "", r.stderr or ""


def git(ctx, *args):
    return run(["git", "-C", ctx.repo] + list(args))


def last_line(text):
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    return lines[-1] if lines else ""


def first_line(text):
    for l in text.splitlines():
        if l.strip():
            return l.strip()
    return ""


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def read_json(path):
    return json.loads(read_text(path))


def release_kind(ctx):
    try:
        return read_json(ctx.p("release.json")).get("kind")
    except Exception:
        return None


def parse_concat_json(text):
    """Parse one or more JSON values printed back to back (gh --paginate)."""
    dec = json.JSONDecoder()
    i, n, out = 0, len(text), []
    while i < n:
        while i < n and text[i].isspace():
            i += 1
        if i >= n:
            break
        val, i = dec.raw_decode(text, i)
        out.append(val)
    return out


def gh_json_pages(ctx, args):
    """Run gh, return (list_of_items, None) or (None, error). Arrays are flattened."""
    try:
        code, out, err = run([ctx.gh] + args, timeout=120)
    except FileNotFoundError:
        return None, "gh not found: %s" % ctx.gh
    if code != 0:
        return None, "gh failed: %s" % (first_line(err) or first_line(out) or "exit %d" % code)
    if not out.strip():
        return None, "empty reply"
    try:
        vals = parse_concat_json(out)
    except ValueError as e:
        return None, "unparsable reply: %s" % e
    items = []
    for v in vals:
        if isinstance(v, list):
            items.extend(v)
        else:
            items.append(v)
    return items, None


# ---------------------------------------------------------------- checks

def check_clean_tree(ctx):
    code, out, err = git(ctx, "status", "--porcelain")
    if code != 0:
        return False, "git status failed: %s" % first_line(err)
    lines = [l for l in out.splitlines() if l.strip()]
    if lines:
        return False, "%d dirty path(s), e.g. %s" % (len(lines), lines[0].strip())
    return True, "no changes, no untracked files"


def check_clean_tree_after_tests(ctx):
    ok, detail = check_clean_tree(ctx)
    if not ok:
        return False, "the test run left changes behind: " + detail
    return True, "tests left the tree clean"


def check_branch(ctx):
    code, out, err = git(ctx, "rev-parse", "--abbrev-ref", "HEAD")
    br = out.strip()
    if code != 0:
        return False, "cannot read branch: %s" % first_line(err)
    _, head, _ = git(ctx, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    default = head.strip()[len("origin/"):] if head.strip().startswith("origin/") else None
    if default is None:  # origin/HEAD unavailable: fall back to main
        if br == "main":
            return True, "on %s" % br
    elif br == default:
        return True, "on %s (origin/HEAD points here)" % br if default != "main" else "on %s" % br
    return False, "on %s" % br


def check_origin(ctx):
    # Effective URLs (url.*.insteadOf / pushInsteadOf applied): where fetch and push really go.
    owner = re.escape(ctx.owner) if ctx.owner else r"([A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)"
    names, owners = [], set()
    for label, args in (("fetch", ("remote", "get-url", "--all", "origin")),
                        ("push", ("remote", "get-url", "--push", "--all", "origin"))):
        code, out, err = git(ctx, *args)
        urls = [u.strip() for u in out.splitlines() if u.strip()]
        if code != 0 or not urls:
            return False, "no origin remote: %s" % first_line(err)
        for url in urls:  # every URL: git pushes to all pushurls
            m = (re.fullmatch(r"https://github\.com/%s/([A-Za-z0-9._-]+?)(?:\.git)?" % owner, url)
                 or re.fullmatch(r"git@github\.com:%s/([A-Za-z0-9._-]+?)(?:\.git)?" % owner, url))
            if not m or m.group(1) in (".", ".."):
                return False, "origin %s URL is not %s/<name>: %s" % (label, ctx.owner, url)
            if ctx.owner:
                names.append(m.group(1))
            else:
                owners.add(m.group(1))
                names.append(m.group(2))
    if len(owners) > 1:
        return False, "origin fetch and push URLs name different owners: %s" % " vs ".join(sorted(owners))
    if len(set(names)) != 1:
        return False, "origin fetch and push URLs name different repos: %s" % " vs ".join(sorted(set(names)))
    ctx.name = names[0]
    if owners:
        ctx.owner = next(iter(owners))  # no owner set: the later steps use the owner the origin names
    return True, ctx.name


def _suite_cmd(ctx):
    """(command list, None) for the repo's test suite, or (None, why) when there is none."""
    makefile = ctx.p("Makefile")
    pkg = ctx.p("package.json")
    cmd = None
    if os.path.isfile(makefile) and re.search(r"(?m)^test\s*:", read_text(makefile)):
        cmd = ["make", "test"]
    elif os.path.isfile(pkg):
        try:
            if (read_json(pkg).get("scripts") or {}).get("test"):
                cmd = ["npm", "test"]
        except Exception as e:
            return None, "package.json unreadable: %s" % e
    if not cmd:
        return None, "no test command (no Makefile test target, no package.json scripts.test)"
    return cmd, None


def check_tests(ctx):
    cmd, why = _suite_cmd(ctx)
    if not cmd:
        return False, why
    # The gate owns the suite run (ship-step seams, 22 Nov 2026): the first gate call on a commit runs
    # the suite and writes a record; later calls on the same commit reuse it. Only this function writes
    # the record, and only after a real run.
    record_path = _tests_record_path(ctx)
    prev = _read_tests_record(record_path)
    sha = _head_sha(ctx)
    env_key = _test_env_key()
    if sha and _record_matches(prev, ctx, sha, cmd, env_key) and _tree_clean_now(ctx) \
            and _fingerprints_match(prev.get("ignored"), _ignored_fingerprint(ctx)):
        return True, "%s: %s (reused from the %s run on %s)" % (
            " ".join(cmd), prev.get("detail", ""), prev.get("time", "?"), sha[:7])
    clean_before = _tree_clean_now(ctx)
    ignored_before = _ignored_fingerprint(ctx)
    try:
        code, out, err = run(cmd, cwd=ctx.repo, timeout=900, env=_suite_env())
    except subprocess.TimeoutExpired:
        return False, "%s timed out after 900 s" % " ".join(cmd)
    except FileNotFoundError:
        return False, "%s not installed" % cmd[0]
    both = out + "\n" + err
    ran = re.search(r"Ran \d+ tests?", both)
    detail = "%s: %s" % (" ".join(cmd), last_line(both) or "no output")
    if ran and ran.group(0) not in detail:
        detail += " (%s)" % ran.group(0)
    when = datetime.datetime.now().strftime("%H:%M")
    # a flaky suite must show in the ship report: say when an earlier run on this very commit failed
    earlier = ""
    if (sha and isinstance(prev, dict) and prev.get("sha") == sha and prev.get("cmd") == cmd
            and prev.get("exit") not in (0, None) and isinstance(prev.get("exit"), int)):
        earlier = " (an earlier run on this commit failed at %s)" % prev.get("time", "?")
    # A receipt is reusable only if the suite ran on a clean tree that stayed clean, on an unchanged HEAD;
    # otherwise the pass proves nothing about the committed code, so no record is written.
    if (sha and clean_before and _tree_clean_now(ctx) and _head_sha(ctx) == sha
            and ignored_before is not None and _fingerprints_match(ignored_before, _ignored_fingerprint(ctx))):
        _write_tests_record(record_path, {
            "ignored": ignored_before, "env": env_key,
            "repo": os.path.realpath(ctx.repo), "sha": sha, "cmd": cmd, "exit": code,
            "ran": ran.group(0) if ran else "", "detail": detail, "time": when})
    if code != 0:
        return False, "exit %d; %s" % (code, detail)
    return True, detail + earlier


def _head_sha(ctx):
    code, out, _ = git(ctx, "rev-parse", "HEAD")
    sha = out.strip()
    return sha if code == 0 and re.fullmatch(r"[0-9a-f]{40}", sha) else None


def _tests_record_path(ctx):
    code, out, _ = git(ctx, "rev-parse", "--absolute-git-dir")
    return os.path.join(out.strip(), "ship-rail", "tests.json") if code == 0 and out.strip() else None


def _read_tests_record(path):
    if not path:
        return None
    try:
        rec = read_json(path)
    except Exception:
        return None
    return rec if isinstance(rec, dict) else None


_MAKE_FLAG_VARS = ("MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES", "MAKELEVEL")


_SUITE_ENV_ALLOW = ("PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TMPDIR", "USER", "LOGNAME",
                    "SHELL", "PWD", "CI",
                    # the variables _test_env_key records: they change the suite's result, so they must reach it
                    "NODE_ENV", "PYTHON", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "NODE_OPTIONS", "NODE_PATH",
                    # gate-set test knobs
                    "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM")


def _suite_env():
    """The environment the suite runs in: a minimal allowlist, so a project's tests never see the release
    operator's tokens, keys, cloud credentials or agent sockets. make's inherited flags (MAKEFLAGS=-n
    would let `make test` exit 0 without running tests) are not on the list either."""
    env = {k: v for k, v in os.environ.items() if k in _SUITE_ENV_ALLOW or k.startswith("LC_")}
    env["GIT_ASKPASS"] = ""
    env["GIT_TERMINAL_PROMPT"] = "0"
    env.pop("SSH_AUTH_SOCK", None)
    return env


_ENV_VARS = ("CI", "NODE_ENV", "PATH", "PYTHON", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV",
             "NODE_OPTIONS", "NODE_PATH")
_ENV_TOOLS = ("python3", "python", "node", "npm", "make")
_version_cache = {}


def _tool_version(exe, real):
    key = (exe, real)  # run the name found on PATH: a shim (Volta, busybox) dispatches on argv[0]
    if key not in _version_cache:
        try:
            r = subprocess.run([exe, "--version"], capture_output=True, text=True, errors="replace",
                               timeout=15, stdin=subprocess.DEVNULL)
            _version_cache[key] = ((r.stdout or r.stderr).strip().splitlines() or [""])[0]
        except (OSError, subprocess.SubprocessError):
            _version_cache[key] = "unreadable"
    return _version_cache[key]


def _test_env_key():
    """What the suite runs under: the variables that change its result, the python this gate runs on,
    and each tool the suite is likely to use, found on PATH, by real path and version. A receipt
    made under another value of any of these is not this run's PASS."""
    path = os.environ.get("PATH")
    tools = {}
    for name in _ENV_TOOLS:
        exe = shutil.which(name, path=path)
        real = os.path.realpath(exe) if exe else None
        tools[name] = [real, _tool_version(exe, real)] if real else None
    py = os.path.realpath(sys.executable) if sys.executable else None
    return {"vars": {k: os.environ.get(k) for k in _ENV_VARS},
            "gate_python": [py, sys.version.split()[0]],
            "tools": tools}


def _record_matches(rec, ctx, sha, cmd, env_key):
    """Reuse only a PASS the gate recorded for this repo path, this commit, this command and this environment."""
    if not rec:
        return False
    code = rec.get("exit")
    return (rec.get("sha") == sha and rec.get("cmd") == cmd and rec.get("repo") == os.path.realpath(ctx.repo)
            and rec.get("env") == env_key
            and isinstance(code, int) and not isinstance(code, bool) and code == 0)


def _tree_clean_now(ctx):
    code, out, _ = git(ctx, "status", "--porcelain")
    return code == 0 and not [l for l in out.splitlines() if l.strip()]


def _fingerprints_match(a, b):
    return a is not None and a == b


def _fingerprint_skips(rel):
    """Files the ship steps and test runs rewrite themselves: the top-level DEVLOG.md, test caches, .pyc, .DS_Store."""
    parts = rel.split("/")
    return (rel == "DEVLOG.md" or "__pycache__" in parts[:-1] or ".pytest_cache" in parts[:-1]
            or parts[-1].endswith(".pyc") or parts[-1] == ".DS_Store")


def _ignored_fingerprint(ctx):
    """Digest of every ignored file, nested ones too (node_modules, build output): size, mtime_ns and file mode
    per file, a symlink by its target string, sorted. A clean git tree says nothing about them, yet the
    suite depends on them. Any error returns None, and None never matches, so the suite runs."""
    code, out, _ = git(ctx, "ls-files", "-z", "--others", "--ignored", "--exclude-standard")
    if code != 0:
        return None
    h = hashlib.sha256()
    try:
        for rel in sorted(r for r in out.split("\0") if r):
            if _fingerprint_skips(rel):
                continue
            path = os.path.join(ctx.repo, rel)
            if os.path.islink(path):
                # the target string plus the resolved target's size and mtime; a dangling or
                # unreadable target raises OSError below, so no receipt is reused
                st = os.stat(path)
                if stat.S_ISDIR(st.st_mode):
                    return None  # a linked folder's contents are not fingerprinted here, so never reuse
                part = [rel, "link", os.readlink(path), st.st_size, st.st_mtime_ns, st.st_mode]
            else:
                st = os.stat(path)
                part = [rel, st.st_size, st.st_mtime_ns, st.st_mode]
            h.update(json.dumps(part).encode("utf-8", "surrogateescape") + b"\n")
    except (OSError, ValueError):
        return None
    return h.hexdigest()


def _write_tests_record(path, rec):
    """Best effort: a record that cannot be written only means the next gate call runs the suite."""
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # a unique temp file per write, so two gate runs never share one before the atomic replace
        fd, tmp = tempfile.mkstemp(prefix="tests.json.", suffix=".tmp", dir=os.path.dirname(path))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(rec, f)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError:
        pass


def check_release_check(ctx):
    if not os.path.isfile(ctx.release_check):
        return False, "release_check.py not found"
    cmd = ["python3", ctx.release_check, ctx.repo]
    if ctx.name:  # the room is the origin's repo name, not the local folder name (e.g. antechamber-public)
        cmd += ["--room", ctx.name]
    code, out, err = run(cmd, timeout=300)
    both = out + "\n" + err
    if code == 0:
        return True, last_line(both) or "exit 0"
    lines = [l.strip() for l in both.splitlines() if l.strip()]
    bad = [l for l in lines if re.search(r"fail|error|missing|not ", l, re.I)] or lines
    return False, "exit %d; %s" % (code, " | ".join(bad[:3]))


def check_signature(ctx):
    if not ctx.mark:
        return None, kit_settings.no_signer_line()
    if not os.path.isfile(ctx.mark):
        return False, "solance-mark.py not found"
    code, out, err = run(["python3", ctx.mark, "verify", ctx.repo], timeout=300)
    both = out + "\n" + err
    if code == 0 and "signature intact" in both.lower():
        return True, "signature intact"
    return False, "exit %d; %s" % (code, last_line(both) or "no output")


HISTORY_CAP = 50


def _export_commit(ctx, sha, dest, env):
    """Write every file of the commit's tree under dest. Returns (ok, error text).

    Uses a temporary index (read-tree + checkout-index), never git archive: archive drops
    paths marked export-ignore in .gitattributes, which would hide unsigned files."""
    idx_dir = tempfile.mkdtemp(prefix="history-index-")
    try:
        e = dict(env, GIT_INDEX_FILE=os.path.join(idx_dir, "index"))
        code, _, err = _run_env(["git", "-C", ctx.repo, "read-tree", sha], None, e)
        if code != 0:
            return False, "git read-tree failed: %s" % first_line(err)
        base = ["git", "-C", ctx.repo, "checkout-index", "-a", "-f"]
        code, _, err = _run_env(base + ["--ignore-skip-worktree-bits", "--prefix=" + dest + "/"], None, e)
        if code != 0 and "ignore-skip-worktree-bits" in err:  # an older git without the option
            code, _, err = _run_env(base + ["--prefix=" + dest + "/"], None, e)
        if code != 0:
            return False, "git checkout-index failed: %s" % first_line(err)
        return True, ""
    finally:
        shutil.rmtree(idx_dir, ignore_errors=True)


def _verify_commit(ctx, sha, skip_file):
    """Export one commit's tree to a scratch repo and run verify. Returns (ok, why)."""
    tmp = tempfile.mkdtemp(prefix="history-signed-")
    try:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        ok, err = _export_commit(ctx, sha, tmp, env)
        if not ok:
            return False, "cannot export the commit: %s" % err
        for cmd in (["git", "init", "-q"], ["git", "add", "-Af"]):
            code, _, e = _run_env(cmd, tmp, env)
            if code != 0:
                return False, "cannot prepare export: %s" % first_line(e)
        if skip_file and os.path.isfile(skip_file):
            os.makedirs(os.path.join(tmp, ".git", "info"), exist_ok=True)
            shutil.copyfile(skip_file, os.path.join(tmp, ".git", "info", "solance-mark"))
        code, out, err = _run_env(["python3", ctx.mark, "verify", tmp], tmp, env)
        both = out + "\n" + err
        if code == 0 and "signature intact" in both.lower():
            return True, ""
        return False, "unsigned content (%s)" % (last_line(both) or "exit %d" % code)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _run_env(cmd, cwd, env):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, errors="replace",
                       timeout=300, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout or "", r.stderr or ""


STANDARD_NOTICE_TAIL = "Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)"


def _exceptions_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "notice-line-exceptions.json")


def _notice_exceptions(ctx):
    """Commits the owner allowed to swap the old top notice line for the standard one:
    a JSON list of {repo, commit} in the file beside this script (no environment override: the list cannot be
    redirected). Missing or unreadable means no exception."""
    try:
        with open(_exceptions_path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return set()
    if not isinstance(data, list):
        return set()
    return {(e.get("repo"), e.get("commit")) for e in data if isinstance(e, dict)}


def _mode(ctx, rev, path):
    code, out, err = git(ctx, "ls-tree", rev, "--", path)
    return out.split()[0] if code == 0 and out.split() else None


def _only_standard_notice_swap(old, new):
    """True when the ONLY difference is the notice line within the first 3 lines (same position) and the new line is
    the standard PolyForm notice line; every other line is identical and in the same order."""
    ol, nl = old.splitlines(keepends=True), new.splitlines(keepends=True)

    def idx(lines):
        for i, ln in enumerate(lines[:3]):
            if "Copyright (c)" in ln:
                return i
        return None
    i, j = idx(ol), idx(nl)
    if i is None or i != j or len(ol) != len(nl) or ol[i] == nl[i]:
        return False
    if ol[:i] + ol[i + 1:] != nl[:i] + nl[i + 1:]:
        return False
    body = nl[i].rstrip("\r\n")
    if nl[i][len(body):] != ol[i][len(ol[i].rstrip("\r\n")):]:
        return False  # the notice line must keep its own line ending
    # a notice written inside a block comment ends with its closer; old and new must carry the SAME closer, nothing else
    old_body = ol[i].rstrip("\r\n")

    def closer_of(line):
        return next((c for c in (" -->", " */") if line.endswith(c)), "")
    closer = closer_of(body)
    if closer != closer_of(old_body):
        return False
    return body.endswith(STANDARD_NOTICE_TAIL + closer) and "PolyForm Noncommercial 1.0.0." in body


def _signature_only_file(ctx, sha, skips, markers):
    """(file, error): the first file this commit changed only by its notice and/or line order
    (renames compared against their source in the parent), else (None, None). A root commit has
    nothing to compare and gives (None, None); any other git failure is an error text."""
    code, out, err = git(ctx, "rev-list", "--parents", "-n1", sha)
    if code != 0:
        return None, "git rev-list failed: %s" % first_line(err)
    parents = out.split()[1:]
    if not parents:
        return None, None  # root commit
    parent = parents[0]
    code, out, err = git(ctx, "diff-tree", "--no-commit-id", "--name-status", "-r", "-z", "-M",
                         "--diff-filter=MR", parent, sha)
    if code != 0:
        return None, "git diff-tree failed: %s" % (first_line(err) or "exit %d" % code)
    parts = out.split("\0")
    pairs, i = [], 0
    while i < len(parts):
        st = parts[i]
        if not st:
            i += 1
        elif st[0] == "R" and i + 2 < len(parts):
            pairs.append((parts[i + 1], parts[i + 2]))
            i += 3
        elif i + 1 < len(parts):
            pairs.append((parts[i + 1], parts[i + 1]))
            i += 2
        else:
            return None, "unreadable diff-tree output"
    for src, f in pairs:
        if sigcheck.is_skipped(f, skips):
            continue
        c1, old, e1 = git(ctx, "show", "%s:%s" % (parent, src))
        c2, new, e2 = git(ctx, "show", "%s:%s" % (sha, f))
        if c1 != 0 or c2 != 0:
            return None, "git show failed for %s: %s" % (f, first_line(e1 or e2))
        if "\0" in old + new:
            continue
        if sigcheck.signature_only(new, old, markers, f):
            if ((ctx.name, sha) in _notice_exceptions(ctx) and src == f
                    and _mode(ctx, parent, src) is not None and _mode(ctx, parent, src) == _mode(ctx, sha, f)
                    and _only_standard_notice_swap(old, new)):
                continue
            return f, None
    return None, None


def check_history_signed(ctx):
    if not ctx.mark:
        return None, kit_settings.no_signer_line()
    if not os.path.isfile(ctx.mark):
        return False, "solance-mark.py not found"
    code, out, err = git(ctx, "rev-parse", "--abbrev-ref", "HEAD")
    br = out.strip()
    if code != 0:
        return False, "cannot read branch: %s" % first_line(err)
    ref_ok = git(ctx, "rev-parse", "--verify", "-q", "refs/remotes/origin/%s" % br)[0] == 0
    rng = "origin/%s..HEAD" % br if ref_ok else "HEAD"
    code, out, err = git(ctx, "rev-list", "--reverse", rng)
    if code != 0:
        return False, "git rev-list failed: %s" % first_line(err)
    shas = out.split()
    none_ahead = not shas
    if none_ahead:
        code, out, err = git(ctx, "rev-parse", "HEAD")
        if code != 0 or not out.strip():
            return False, "cannot read HEAD: %s" % first_line(err)
        shas = [out.strip()]
    if len(shas) > HISTORY_CAP:
        return False, "too many to verify (%d ahead, cap %d)" % (len(shas), HISTORY_CAP)
    code, out, err = git(ctx, "rev-parse", "--git-path", "info/solance-mark")
    skip_file = os.path.join(ctx.repo, out.strip()) if code == 0 and out.strip() else None
    skips = sigcheck.load_skips(skip_file) if skip_file else set()
    code, out, err = git(ctx, "rev-parse", "--git-path", "info/solance-mark-notice")
    notice = ""
    if code == 0 and out.strip():
        try:
            notice = read_text(os.path.join(ctx.repo, out.strip()))
        except OSError:
            notice = ""
    markers = sigcheck.notice_markers(notice)
    for sha in shas:
        if not none_ahead:
            ok, why = _verify_commit(ctx, sha, skip_file)
            if not ok:
                return False, "%s %s" % (sha[:7], why)
        f, why = _signature_only_file(ctx, sha, skips, markers)
        if why:
            return False, "%s cannot compare with its parent: %s" % (sha[:7], why)
        if f:
            if none_ahead:
                return False, "HEAD %s is signature-only (%s)" % (sha[:7], f)
            return False, "%s signature-only commit (%s)" % (sha[:7], f)
    if none_ahead:
        return True, "none ahead; HEAD %s is not signature-only" % shas[0][:7]
    return True, "%d commit(s) in %s each verify" % (len(shas), rng)


def _log_args(rng):
    """A range is one revision range or, in audit mode, "-5 HEAD" (the last five commits)."""
    return rng.split()


def _ahead_messages(ctx, audit_last=0):
    """(range, [(sha, message)]) for the commits ahead of origin, or (None, error).
    audit_last=N (the sole-author audit of an already-shipped repo): when nothing is ahead of
    origin, or origin's ref is missing, look at the last N commits instead of nothing/all."""
    code, out, err = git(ctx, "rev-parse", "--abbrev-ref", "HEAD")
    br = out.strip()
    if code != 0:
        return None, "cannot read branch: %s" % first_line(err)
    ref_ok = git(ctx, "rev-parse", "--verify", "-q", "refs/remotes/origin/%s" % br)[0] == 0
    rng = "origin/%s..HEAD" % br if ref_ok else "HEAD"
    if audit_last:
        ahead = git(ctx, "rev-list", "--count", rng)[1].strip() if ref_ok else "0"
        if not ref_ok or ahead == "0":
            rng = "-%d HEAD" % audit_last
    code, out, err = git(ctx, "log", *_log_args(rng), "--format=%H%x00%B%x01")
    if code != 0:
        return None, "git log failed: %s" % first_line(err)
    recs = []
    for rec in out.split("\x01"):
        rec = rec.strip("\n")
        if "\0" in rec:
            sha, body = rec.split("\0", 1)
            recs.append((sha.strip(), body))
    return rng, recs


def check_history_messages(ctx):
    rng, recs = _ahead_messages(ctx)
    if rng is None:
        return False, recs
    for sha, body in recs:
        if sigcheck.forbidden_message(body, committed=True):
            return False, "%s message mentions the code protection" % sha[:10]
        # work-map links name House work and chats: a public repo keeps them in a local git note
        if WORK_LINK.search(body):
            return False, ("%s message carries a private work link (Work/Session/Decision line); "
                           "move it to `git notes --ref=work-map`" % sha[:10])
    return True, "none in %s" % rng


WORK_LINK = re.compile(r"(?im)^(work|session|decision):[ \t]*\S")


def _notice_required_line(path):
    for l in read_text(path).splitlines():
        if l.startswith("Required Notice:"):
            return l
    return None


def check_licence_notice(ctx):
    if not (kit_settings.house_rules() or kit_settings.template_is_set()):
        have = [n for n in ("LICENSE", "LICENSE.md", "LICENSE.txt") if os.path.isfile(ctx.p(n))]
        return (True, "%s present (house rules off)" % have[0]) if have else (
            False, "no LICENSE, LICENSE.md or LICENSE.txt at the repo root")
    if not os.path.isdir(ctx.template):
        return False, "template not found at %s" % ctx.template
    bad = []
    try:
        with open(ctx.p("LICENSE.md"), "rb") as a, open(os.path.join(ctx.template, "LICENSE.md"), "rb") as b:
            if a.read() != b.read():
                bad.append("LICENSE.md differs from the template")
    except OSError as e:
        bad.append("LICENSE.md unreadable: %s" % e)
    try:
        want = _notice_required_line(os.path.join(ctx.template, "NOTICE.md"))
        if want is not None:
            lines = [l.rstrip("\r") for l in read_text(ctx.p("NOTICE.md")).splitlines()]
            if want not in lines:
                bad.append("NOTICE.md lacks the template Required Notice line")
    except OSError as e:
        bad.append("NOTICE.md unreadable: %s" % e)
    if bad:
        return False, "; ".join(bad)
    return True, "LICENSE.md identical, Required Notice present"


def _third_party_files(ctx):
    """Paths backticked in NOTICE.md under a heading containing 'third-party'."""
    out, active = set(), False
    try:
        text = read_text(ctx.p("NOTICE.md"))
    except OSError:
        return out
    for l in text.splitlines():
        if l.lstrip().startswith("#"):
            active = bool(re.search(r"third[- ]party", l, re.I))
            continue
        if active:
            for m in re.findall(r"`([^`]+)`", l):
                m = m.strip()
                out.add(m[2:] if m.startswith("./") else m)
    return out


# "Solance House" then optional spaces then a hyphen, en dash, em dash or colon, anywhere on a line.
HOUSE_HEADER_RE = re.compile(r"solance house[ \t]*[-\u2013\u2014:]")


# The files that define or test the header pattern hold its text on purpose; the check skips exactly these.
HOUSE_HEADER_PATTERN_FILES = frozenset({
    "plugin/skills/ship-rail/publish_gate.py",
    "plugin/skills/ship-rail/release_check.py",
    "plugin/skills/ship-rail/test_publish_gate.py",
})


def check_no_house_header(ctx):
    code, out, err = git(ctx, "ls-files", "-z")
    if code != 0:
        return False, "git ls-files failed: %s" % first_line(err)
    third = _third_party_files(ctx)
    hits = []
    for rel in [p for p in out.split("\0") if p]:
        path = ctx.p(rel)
        if os.path.islink(path) or not os.path.isfile(path):
            continue
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            continue
        if b"\0" in data:
            continue  # binary
        text = data.decode("utf-8", "replace")
        for n, line in enumerate(text.splitlines(), 1):
            low = line.lower()
            m = HOUSE_HEADER_RE.search(low)
            if m is None and "all rights reserved" in low and rel not in third:
                m = re.search("all rights reserved", low)
            if m is None:
                continue
            # the files that define and test this check hold its pattern text; they are skipped by name (their own top line is checked by the copyright-line rule)
            if rel in HOUSE_HEADER_PATTERN_FILES:
                continue
            hits.append("%s:%d" % (rel, n))
    if hits:
        return False, "%d hit(s): %s" % (len(hits), ", ".join(hits[:5]))
    return True, "no house header, no 'all rights reserved'"


AI_NAMES = ("claude", "anthropic", "noreply@anthropic.com", "openai", "chatgpt", "codex",
            "gemini", "copilot", "grok", "xai", "x.ai", "qwen", "glm", "hermes", "deepseek",
            "llama", "mistral", "perplexity")


def _word_in(needle, text):
    return re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(needle), text) is not None


def _is_ai(name, email=""):
    """Names match on whole words; an email matches by substring in its domain and by whole
    word in its local part (so a human whose address merely contains 'x.ai' is not caught)."""
    name, email = (name or "").lower(), (email or "").lower()
    local, _, domain = email.partition("@")
    for n in AI_NAMES:
        if _word_in(n, name) or _word_in(n, local) or n in domain or n == email:
            return True
    return False


def _ahead_people(ctx, rng):
    """[(sha, [(name, email), ...])] author and committer of each commit in rng, or an error text."""
    code, out, err = git(ctx, "log", *_log_args(rng), "--format=%H%x00%an%x00%ae%x00%cn%x00%ce")
    if code != 0:
        return None, "git log failed: %s" % first_line(err)
    res = []
    for ln in out.splitlines():
        f = ln.split("\0")
        if len(f) == 5:
            res.append((f[0], [(f[1], f[2]), (f[3], f[4])]))
    return res, None


def check_no_coauthor(ctx, audit_last=0):
    rng, recs = _ahead_messages(ctx, audit_last)
    if rng is None:
        return False, recs
    bad = []
    for sha, body in recs:
        for ln in body.splitlines():
            m = re.match(r"\s*co-authored-by:(.*)$", ln, re.I)
            if not m:
                continue
            em = re.match(r"\s*(.*?)\s*<([^<>]*)>\s*$", m.group(1))
            name, email = (em.group(1), em.group(2)) if em else (m.group(1), "")
            if _is_ai(name, email):
                bad.append(sha[:10])
                break
    if bad:
        return False, "AI co-author trailer in %s%s" % (", ".join(bad[:5]), " (last %d)" % audit_last if rng.startswith("-") else "")
    people, err = _ahead_people(ctx, rng)
    if people is None:
        return False, err
    for sha, who in people:
        if any(_is_ai(n, e) for n, e in who):
            bad.append(sha[:10])
    if bad:
        return False, "AI author or committer in %s" % ", ".join(bad[:5])
    return True, "no AI co-author, author or committer in %s" % (
        "the last %d commits" % audit_last if rng.startswith("-") else rng)


def check_dependabot_alerts(ctx):
    if not ctx.name:
        return False, "origin check failed, repo name unknown"
    items, err = gh_json_pages(ctx, [
        "api", "--paginate",
        "repos/%s/%s/dependabot/alerts?state=open&per_page=100" % (ctx.owner, ctx.name)])
    if err:
        return False, err
    bad = 0
    for a in items:
        if not isinstance(a, dict) or "number" not in a:
            return False, "unexpected reply shape (alert without a number)"
        sev = set()
        for key in ("security_advisory", "security_vulnerability"):
            s = (a.get(key) or {}).get("severity")
            if s:
                sev.add(str(s).lower())
        if sev & {"critical", "high"}:
            bad += 1
    if bad:
        return False, "%d open critical/high alert(s) of %d open" % (bad, len(items))
    return True, "0 critical/high of %d open" % len(items)


def check_ci_green(ctx):
    """Every CI run on the remote tip of main must be completed and successful.

    The gate runs before the push, so local HEAD may be ahead of the remote tip. That still
    passes (CI cannot have run on those commits yet) and the detail says so plainly."""
    if not ctx.name:
        return False, "origin check failed, repo name unknown"
    code, out, err = run(["git", "-C", ctx.repo, "ls-remote", ctx.lsremote, "refs/heads/main"], timeout=60)
    tip = out.split()[0] if out.split() else ""
    if code != 0 or not re.fullmatch(r"[0-9a-f]{40}", tip):
        return False, "cannot read remote tip of main: %s" % (first_line(err) or "no refs/heads/main")
    items, err = gh_json_pages(ctx, [
        "run", "list", "--repo", "%s/%s" % (ctx.owner, ctx.name), "--branch", "main",
        "--limit", "20", "--json", "conclusion,status,headSha,name,event"])
    if err:
        return False, err
    if any(not isinstance(r, dict) for r in items):
        return False, "unexpected reply shape (run entry is not an object)"
    # Dependabot's own update jobs (event "dynamic") are not the repo's CI; skip them.
    runs = [r for r in items if str(r.get("headSha", "")) == tip and r.get("event") != "dynamic"]
    if not runs:
        latest = str(items[0].get("headSha", ""))[:7] if items else "none"
        return False, "no CI run for remote main %s (latest run is for %s)" % (tip[:7], latest)
    bad = ["%s %s" % (r.get("name"), r.get("conclusion") or r.get("status") or "unknown")
           for r in runs if not (r.get("status") == "completed" and r.get("conclusion") == "success")]
    if bad:
        return False, "CI not green on %s: %s" % (tip[:7], "; ".join(bad[:5]))
    desc = "%d run(s) green on %s" % (len(runs), tip[:7])
    c2, n, _ = git(ctx, "rev-list", "--count", "%s..HEAD" % tip)
    ahead = n.strip() if c2 == 0 else "?"
    if ahead != "0":
        desc += " (%s commits ahead; CI cannot have run on them yet)" % ahead
    return True, desc


def _code_text(text):
    """Workflow text without whole-line comments."""
    return "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))


def _workflows(ctx):
    d = ctx.p(".github", "workflows")
    if not os.path.isdir(d):
        return []
    out = []
    for f in sorted(os.listdir(d)):
        if f.endswith((".yml", ".yaml")):
            out.append((f, read_text(os.path.join(d, f))))
    return out


def _on_triggers(text):
    """Names of the events under the top-level `on:` key (stdlib-only mini parser)."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"""^["']?on["']?\s*:(.*)$""", line)
        if not m:
            continue
        rest = re.sub(r"\s+#.*$", "", m.group(1)).strip()
        if rest:
            names = set()
            for part in rest.strip("[]{}").split(","):
                names.add(part.split(":")[0].strip().strip("\"'"))
            return names
        names, base = set(), None
        for l in lines[i + 1:]:
            if not l.strip() or l.lstrip().startswith("#"):
                continue
            ind = len(l) - len(l.lstrip())
            if ind == 0:
                break
            if base is None:
                base = ind
            if ind != base:
                continue
            item = re.sub(r"\s+#.*$", "", l.strip())
            item = item[1:].strip() if item.startswith("-") else item
            names.add(item.split(":")[0].strip().strip("\"'"))
        return names
    return set()


def check_ci_exists(ctx):
    wfs = _workflows(ctx)
    if not wfs:
        return False, "no .github/workflows/*.yml"
    missing = []
    for f, text in wfs:
        push = "push" in _on_triggers(text)
        code_text = _code_text(text)
        tests = any(t in code_text for t in ("make test", "npm test", "pytest", "unittest"))
        if push and tests:
            return True, "%s runs tests on push" % f
        missing.append("%s: %s" % (f, " and ".join(
            x for x, ok in (("no push trigger", push), ("no test command", tests)) if not ok)))
    return False, "; ".join(missing)


def check_ci_secret_scan(ctx):
    for f, text in _workflows(ctx):
        if "gitleaks" in _code_text(text).lower():
            return True, "gitleaks in %s" % f
    return False, "no workflow mentions gitleaks"


def check_dependabot_config(ctx):
    for n in ("dependabot.yml", "dependabot.yaml"):
        p = ctx.p(".github", n)
        if os.path.isfile(p) and os.path.getsize(p) > 0:
            return True, ".github/%s" % n
    return False, ".github/dependabot.yml missing or empty"


def tracked_paths(ctx):
    """Set of tracked paths (git ls-files), or None when git fails."""
    code, out, _ = git(ctx, "ls-files", "-z")
    return {p for p in out.split("\0") if p} if code == 0 else None


def _presence(ctx, tracked, rel, is_dir):
    """(ok, detail) for one required path: on disk and tracked by git."""
    on_disk = os.path.isdir(ctx.p(rel)) if is_dir else os.path.isfile(ctx.p(rel))
    if not on_disk:
        return False, "missing from repo"
    if tracked is None:
        return False, "cannot list tracked files"
    if is_dir:
        known = any(t.startswith(rel.rstrip("/") + "/") for t in tracked)
    else:
        known = rel in tracked
    return (True, "present") if known else (False, "present but not tracked")


def check_template(ctx):
    if not os.path.isdir(ctx.template):
        return [(False, "template", "not found at %s" % ctx.template)]
    kind = release_kind(ctx)
    tracked = tracked_paths(ctx)
    res = []
    for item, is_dir in TEMPLATE_ITEMS:
        ok, det = _presence(ctx, tracked, item, is_dir)
        res.append((ok, "template:" + (item + "/" if is_dir else item), det))
    if kind == "tool":
        res.append((True, "template:plugin/", "not needed (kind tool)"))
    else:
        ok, det = _presence(ctx, tracked, "plugin", True)
        res.append((ok, "template:plugin/", det))
    try:
        heads = [l[3:].strip() for l in read_text(os.path.join(ctx.template, "README.md")).splitlines()
                 if l.startswith("## ")]
    except OSError as e:
        res.append((False, "template:README-section", "template README unreadable: %s" % e))
        return res
    try:
        have = {l.strip().lower() for l in read_text(ctx.p("README.md")).splitlines()}
    except OSError:
        have = set()
    for h in heads:
        ok = ("## " + h).lower() in have
        res.append((ok, "template:README-section:%s" % h, "present" if ok else "missing from repo README"))
    return res


def check_parity(ctx):
    kind = release_kind(ctx)
    if not os.path.isdir(ctx.p("plugin")):
        if kind == "tool":
            return [(True, "parity", "no plugin/ (kind tool)")]
        return [(False, "parity", "no plugin/ directory")]
    res = []
    plugin = ctx.p("plugin")
    manifests = {}
    tracked = tracked_paths(ctx)
    for label, sub in (("claude-manifest", ".claude-plugin"), ("codex-manifest", ".codex-plugin")):
        path = os.path.join(plugin, sub, "plugin.json")
        if os.path.isfile(path):
            ok, det = _presence(ctx, tracked, "plugin/%s/plugin.json" % sub, False)
            if not ok:
                res.append((False, "parity:" + label, "plugin/%s/plugin.json %s" % (sub, det)))
                continue
        try:
            manifests[label] = read_json(path)
            res.append((True, "parity:" + label, "plugin/%s/plugin.json parses" % sub))
        except FileNotFoundError:
            res.append((False, "parity:" + label, "plugin/%s/plugin.json missing" % sub))
        except Exception as e:
            res.append((False, "parity:" + label, "plugin/%s/plugin.json unreadable: %s" % (sub, e)))
    if kind == "skill-room":
        res.append((True, "parity:codex-connection", "skill-room: none needed"))
        return res
    codex = manifests.get("codex-manifest")
    if codex is None:
        res.append((False, "parity:codex-connection", "Codex manifest unavailable"))
        return res
    ref = codex.get("mcpServers") if isinstance(codex, dict) else None
    if not isinstance(ref, str):
        res.append((True, "parity:codex-connection", "mcpServers is not a file reference"))
        return res
    path = os.path.normpath(os.path.join(plugin, ref))
    real_root = os.path.realpath(plugin)
    if os.path.islink(path):
        res.append((False, "parity:codex-connection", "%s is a symlink" % ref))
    elif not os.path.realpath(path).startswith(real_root + os.sep):
        res.append((False, "parity:codex-connection", "%s points outside plugin/" % ref))
    elif not os.path.isfile(path):
        res.append((False, "parity:codex-connection", "%s does not exist" % ref))
    elif not _presence(ctx, tracked, os.path.relpath(path, ctx.repo).replace(os.sep, "/"), False)[0]:
        res.append((False, "parity:codex-connection", "plugin/%s is present but not tracked" % ref.lstrip("./")))
    else:
        try:
            read_json(path)
            res.append((True, "parity:codex-connection", "%s is a real file and parses" % ref))
        except Exception as e:
            res.append((False, "parity:codex-connection", "%s unreadable: %s" % (ref, e)))
    return res


def check_changelog_version(ctx):
    if not re.fullmatch(r"v\d+\.\d+\.\d+", ctx.tag):
        return False, "tag %r is not vX.Y.Z" % ctx.tag
    for l in read_text(ctx.p("CHANGELOG.md")).splitlines():
        if l.startswith("## "):
            m = re.search(r"\d+\.\d+\.\d+", l)
            if m:
                ok = m.group(0) == ctx.tag[1:]
                return ok, "first versioned heading is %s, tag is %s" % (m.group(0), ctx.tag)
    return False, "no versioned '## ' heading in CHANGELOG.md"


# Matches the whole line build-kit-receipt writes; the cmd field is captured (group 5) and compared when verify.fullCmd is set.
RECEIPT_RE = re.compile(r'^\s*-\s+\d{4}-\d{2}-\d{2} (?:[01]\d|2[0-3]):[0-5]\d \u00b7 session: [^\u00b7\r\n]+ \u00b7 project: [^\u00b7\r\n]+ \u00b7 receipt (full|quick) ([0-9a-f]{7,64})(\+dirty)? \u00b7 cmd: ([^\u00b7\r\n]+) \u00b7 exit (-?\d+) \u00b7 [^\u00b7\r\n]+ \u00b7 \d+s\s*$')
FULL_HASH_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _commit_of(ctx, abbrev):
    code, out, _ = git(ctx, "rev-parse", "--verify", "--quiet", abbrev + "^{commit}")
    full = out.strip()
    return full if code == 0 and FULL_HASH_RE.fullmatch(full) else None


def _only_devlog_since(ctx, base, head, rel):
    """True when head descends from base and every commit between them is linear and changes only rel.
    Any failing git call returns False (fail closed)."""
    if git(ctx, "merge-base", "--is-ancestor", base, head)[0] != 0:
        return False
    code, out, _ = git(ctx, "rev-list", "--min-parents=2", "%s..%s" % (base, head))
    if code != 0 or out.strip():
        return False
    code, out, _ = git(ctx, "rev-list", "--max-count=201", "%s..%s" % (base, head))
    commits = [l for l in out.splitlines() if l.strip()]
    if code != 0 or not commits or len(commits) > 200:
        return False
    for c in commits:
        code, out, _ = git(ctx, "diff-tree", "--no-commit-id", "--name-only", "-r", c)
        if code != 0 or [l for l in out.splitlines() if l.strip()] != [rel]:
            return False
    return True


def _verify_full_cmd(ctx):
    """verify.fullCmd from .build-kit.json at the repo root, or None. A symlinked file is refused (None); nothing in it is run."""
    path = ctx.p(".build-kit.json")
    if os.path.islink(path) or not os.path.isfile(path):
        return None
    try:
        v = (read_json(path).get("verify") or {}).get("fullCmd")
    except Exception:
        return None
    return v.strip() if isinstance(v, str) and v.strip() else None


def _receipt_text(value):
    """The same clean-up build-kit-receipt applies to the cmd field (one line, no middle dot, 200 characters)."""
    return str(value).replace("\r", " ").replace("\n", " ").replace("\u00b7", "-").strip()[:200]


def _receipt_names(field, full_cmd):
    """True when the receipt's cmd field is exactly what build-kit-receipt writes for full_cmd, run either as
    `-- /bin/sh -c '<full_cmd>'` or as its own words `-- <full_cmd>`. Text is compared exactly, never re-parsed."""
    field = field.strip()
    forms = [_receipt_text(shlex.join(["/bin/sh", "-c", full_cmd]))]
    try:
        forms.append(_receipt_text(shlex.join(shlex.split(full_cmd))))
    except ValueError:
        pass
    return field in [f.strip() for f in forms]


def check_test_receipt(ctx):
    """Ship accepts only a full receipt with exit 0 naming the shipped commit, or an ancestor whose later commits each change only the DEVLOG."""
    root = yes_record.repo_root(ctx.repo)
    head = _head_sha(ctx)
    if not head:
        return False, "cannot read HEAD (no commit yet)"
    try:
        path = yes_record.resolve(root, allow_tracked=True)
    except yes_record.Refused as exc:
        return False, "refused: %s" % exc
    rel = os.path.relpath(path, os.path.realpath(root)).replace(os.sep, "/")
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        text = ""
    full_cmd = _verify_full_cmd(ctx)
    note = "" if full_cmd is not None else " (receipt command not checked: no verify.fullCmd in .build-kit.json)"
    for line in text.splitlines():
        m = RECEIPT_RE.match(line)
        if not (m and m.group(1) == "full" and not m.group(3) and m.group(5) == "0"):
            continue
        if full_cmd is not None and not _receipt_names(m.group(4), full_cmd):
            continue
        c = _commit_of(ctx, m.group(2))
        if c == head:
            return True, "full receipt with exit 0 for %s in %s%s" % (head[:7], path, note)
        if c and _only_devlog_since(ctx, c, head, rel):
            return True, "full receipt with exit 0 for %s; later commits change only %s%s" % (c[:7], rel, note)
    cmd, _ = _suite_cmd(ctx)
    suite = shlex.join(cmd) if cmd else "<your full test command>"
    if full_cmd is not None:
        suite = "/bin/sh -c %s" % shlex.quote(full_cmd)
    fix = "cd %s && build-kit-receipt --scope full --devlog %s -- %s" % (shlex.quote(root), shlex.quote(path), suite)
    if yes_record.needs_exclude(root, path):
        fix = "python3 %s exclude %s && %s" % (shlex.quote(os.path.abspath(yes_record.__file__)), shlex.quote(root), fix)
    want = " whose command is %r" % full_cmd if full_cmd is not None else ""
    return False, "no full receipt with exit 0%s names %s in %s; on this commit run: %s (the ajeg verify workflow writes the same line)" % (
        want, head[:7], path, fix)


def check_publish_yes(ctx):
    if not ctx.name:
        return False, "origin check failed, repo name unknown"
    root = yes_record.repo_root(getattr(ctx, "repo", None) or ".")
    ok, path, msg = yes_record.check_yes(root, ctx.name, ctx.tag, target_identity="github.com/%s/%s" % (ctx.owner, ctx.name),
                                         override_file=getattr(ctx, "decisions", None))
    if ok:
        return True, "publish-yes %s %s found" % (ctx.name, ctx.tag)
    if path is None:                                   # refused: no safe file to name, so no command to print
        return False, msg
    return False, "%s; record it with: %s" % (
        msg, yes_record.record_cmd(ctx.name, ctx.tag, path, root))


def check_tag_commit(ctx):
    """A tag that already exists on the remote must point at the commit about to be published."""
    if not ctx.name:
        return False, "origin check failed, repo name unknown"
    repo = "repos/%s/%s" % (ctx.owner, ctx.name)
    try:
        code, out, err = run([ctx.gh, "api", "%s/git/ref/tags/%s" % (repo, ctx.tag)], timeout=120)
    except FileNotFoundError:
        return False, "gh not found: %s" % ctx.gh
    if code != 0:
        if "404" in err or "404" in out or "not found" in (err + out).lower():
            return True, "%s not tagged yet" % ctx.tag
        return False, "gh failed: %s" % (first_line(err) or first_line(out) or "exit %d" % code)
    code, out, err = run([ctx.gh, "api", "%s/commits/%s" % (repo, ctx.tag), "--jq", ".sha"], timeout=120)
    remote = out.strip()
    if code != 0 or not re.fullmatch(r"[0-9a-f]{40}", remote):
        return False, "cannot resolve the commit of %s: %s" % (
            ctx.tag, first_line(err) or remote[:60] or "exit %d" % code)
    code, out, err = git(ctx, "rev-parse", "HEAD")
    head = out.strip()
    if code != 0:
        return False, "cannot read HEAD: %s" % first_line(err)
    if remote != head:
        return False, "%s points at %s but local HEAD is %s" % (ctx.tag, remote[:7], head[:7])
    return True, "%s points at HEAD %s" % (ctx.tag, head[:7])


def _store_expected(ctx):
    """Return ((ref, sha), None) or (None, error)."""
    ref = ctx.tag
    if not ref:
        items, err = gh_json_pages(ctx, [
            "api", "--paginate", "repos/%s/%s/tags" % (ctx.owner, ctx.name)])
        if err:
            return None, err
        vers = []
        for t in items:
            n = t.get("name", "") if isinstance(t, dict) else ""
            if re.fullmatch(r"v\d+\.\d+\.\d+", n):
                vers.append((tuple(int(x) for x in n[1:].split(".")), n))
        if not vers:
            return None, "no vX.Y.Z tag on GitHub"
        ref = max(vers)[1]
    code, out, err = run([ctx.gh, "api", "repos/%s/%s/commits/%s" % (ctx.owner, ctx.name, ref),
                          "--jq", ".sha"], timeout=120)
    sha = out.strip()
    if code != 0 or not re.fullmatch(r"[0-9a-f]{40}", sha):
        return None, "cannot resolve %s: %s" % (ref, first_line(err) or sha[:60] or "exit %d" % code)
    code, out, err = run([ctx.gh, "api", "repos/%s/%s/releases/tags/%s" % (ctx.owner, ctx.name, ref)],
                         timeout=120)
    try:
        rel = json.loads(out)
        if code != 0 or not isinstance(rel, dict):
            raise ValueError
    except ValueError:
        return None, "no published GitHub Release for %s: %s" % (ref, first_line(err) or "exit %d" % code)
    if rel.get("draft") is not False or rel.get("prerelease") is not False:
        return None, "GitHub Release %s is a draft or prerelease" % ref
    return (ref, sha), None


def _real_plugin_dir(folder):
    """True when folder has a plugin manifest that parses as a JSON object (.claude-plugin or .codex-plugin
    plugin.json) and real content: a file below skills, commands, hooks or agents; or a .mcp.json
    file; or a manifest with a non-empty mcpServers (a dict, or a string naming an existing file
    inside the folder, the same reading check_parity uses for the Codex connection file)."""
    manifests = []
    for d in (".claude-plugin", ".codex-plugin"):
        mp = os.path.join(folder, d, "plugin.json")
        if os.path.isfile(mp) and not os.path.islink(mp):
            try:
                m = read_json(mp)
            except Exception:
                continue  # a broken second manifest is parity's finding, not this check's
            if isinstance(m, dict):
                manifests.append(m)
    if not manifests:
        return False
    for sub in ("skills", "commands", "hooks", "agents"):
        top = os.path.join(folder, sub)
        if os.path.islink(top):
            continue
        for dirpath, _, files in os.walk(top, followlinks=False):
            if any(os.path.isfile(os.path.join(dirpath, f)) and not os.path.islink(os.path.join(dirpath, f))
                   for f in files):
                return True
    mcp = os.path.join(folder, ".mcp.json")
    if os.path.isfile(mcp) and not os.path.islink(mcp):
        return True
    root = os.path.realpath(folder)
    for m in manifests:
        ref = m.get("mcpServers") if isinstance(m, dict) else None
        if isinstance(ref, dict) and ref:
            return True
        if isinstance(ref, str) and ref:
            path = os.path.normpath(os.path.join(folder, ref))
            if (os.path.isfile(path) and not os.path.islink(path)
                    and os.path.realpath(path).startswith(root + os.sep)):
                return True
    return False


def _pin_path_problem(src, repo_path):
    """None, or one sentence when the entry's path does not hold a real plugin in the repo."""
    if "path" not in src:
        return None
    p = src.get("path")
    if (not isinstance(p, str) or not p or os.path.isabs(p) or p.startswith(("/", "\\"))
            or ".." in re.split(r"[\\/]", p)):
        return "path %s is not a folder inside the repo" % (p,)
    real = os.path.realpath(os.path.join(repo_path, p))
    root = os.path.realpath(repo_path)
    if real != root and not real.startswith(root + os.sep):
        return "path %s is not a folder inside the repo" % p
    if real != os.path.normpath(os.path.join(root, p)):
        return "path %s goes through a link: pin the real folder" % p
    if not _real_plugin_dir(real):
        return ("path %s holds no plugin (only a manifest or nothing): "
                "the entry would install an empty plugin" % p)
    return None


_FILE_MODES = ("100644", "100755")


def _pin_path_at_sha(src, ctx, sha):
    """None, or one sentence: the store entry's plugin path checked at the pinned sha (no path = whole repo, not checked)."""
    if "path" not in src:
        return None
    return _plugin_at_sha_problem(ctx, sha, src.get("path"))


def _tree_at_sha(ctx, sha):
    """({path: (mode, type)}, blob reader, None) for the release repo at sha, or (None, None, error).

    Local git when the commit is in the local clone, else the GitHub API at that ref (the same
    place the pin SHA itself was resolved)."""
    code, _, _ = git(ctx, "cat-file", "-e", sha + "^{commit}")
    if code == 0:
        code, out, err = run(["git", "-C", ctx.repo, "ls-tree", "-r", "-z", "--full-tree", sha])
        if code != 0:
            return None, None, "cannot list the tree at %s: %s" % (sha[:10], first_line(err))
        ents = {}
        for rec in out.split("\0"):
            meta, _, path = rec.partition("\t")
            parts = meta.split()
            if path and len(parts) == 3:
                ents[path] = (parts[0], parts[1])

        def blob(path):
            r = subprocess.run(["git", "-C", ctx.repo, "show", "%s:%s" % (sha, path)],
                               capture_output=True, stdin=subprocess.DEVNULL)
            return r.stdout if r.returncode == 0 else None
        return ents, blob, None
    code, out, err = run([ctx.gh, "api", "repos/%s/%s/git/trees/%s?recursive=1" % (ctx.owner, ctx.name, sha)],
                         timeout=120)
    try:
        data = json.loads(out)
        if code != 0 or not isinstance(data, dict) or not isinstance(data.get("tree"), list):
            raise ValueError
    except ValueError:
        return None, None, "cannot read the tree at %s: %s" % (sha[:10], first_line(err) or "exit %d" % code)
    if data.get("truncated"):
        return None, None, "the tree at %s is too large for the API to list in full" % sha[:10]
    ents = {e["path"]: (str(e.get("mode")), e.get("type")) for e in data["tree"]
            if isinstance(e, dict) and isinstance(e.get("path"), str)}

    def blob(path):
        r = subprocess.run([ctx.gh, "api", "-H", "Accept: application/vnd.github.raw",
                            "repos/%s/%s/contents/%s?ref=%s" % (ctx.owner, ctx.name, path, sha)],
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
        return r.stdout if r.returncode == 0 else None
    return ents, blob, None


def _plugin_at_sha_problem(ctx, sha, p):
    """None, or one sentence when the entry's path does not hold a real plugin AT THE PINNED SHA.

    Same rules as _real_plugin_dir, read from the commit the pin names, not from the local checkout:
    a plugin present only in the working tree is not what the store installs."""
    if (not isinstance(p, str) or not p or os.path.isabs(p) or p.startswith(("/", "\\"))
            or ".." in re.split(r"[\\/]", p)):
        return "path %s is not a folder inside the repo" % (p,)
    norm = os.path.normpath(p)
    ents, blob, err = _tree_at_sha(ctx, sha)
    if err:
        return err
    parts = [] if norm == "." else norm.split(os.sep)
    for i in range(1, len(parts) + 1):
        if ents.get("/".join(parts[:i]), ("", ""))[0] == "120000":
            return "path %s goes through a link: pin the real folder" % p
    pre = "/".join(parts) + "/" if parts else ""
    if parts and not any(k.startswith(pre) for k in ents):
        return "path %s does not exist at the pinned sha %s" % (p, sha[:10])

    def regular(rel):
        return ents.get(pre + rel, ("", ""))[0] in _FILE_MODES
    manifests = []
    for d in (".claude-plugin", ".codex-plugin"):
        rel = d + "/plugin.json"
        if regular(rel):
            raw = blob(pre + rel)
            try:
                m = json.loads(raw.decode("utf-8")) if raw is not None else None
            except ValueError:
                m = None
            if isinstance(m, dict):
                manifests.append(m)
    hollow = ("path %s holds no plugin at the pinned sha %s (only a manifest or nothing): "
              "the entry would install an empty plugin" % (p, sha[:10]))
    if not manifests:
        return hollow
    for k, (mode, _) in ents.items():
        if k.startswith(pre) and mode in _FILE_MODES and k[len(pre):].split("/")[0] in (
                "skills", "commands", "hooks", "agents") and "/" in k[len(pre):]:
            return None
    if regular(".mcp.json"):
        return None
    for m in manifests:
        ref = m.get("mcpServers")
        if isinstance(ref, dict) and ref:
            return None
        if isinstance(ref, str) and ref:
            base = "/".join(parts)
            target = posixpath.normpath(posixpath.join(base, ref))
            inside = (target.startswith(base + "/") if base
                      else not (target.startswith("..") or target.startswith("/")))
            if inside and ents.get(target, ("", ""))[0] in _FILE_MODES:
                return None
    return hollow


def _store_file_problems(store_dir, rel):
    """Return problems unless the pin file is tracked and clean in its store repo."""
    code, _, _ = run(["git", "-C", store_dir, "ls-files", "--error-unmatch", "--", rel])
    if code != 0:
        return ["%s is not tracked in the store repo" % rel]
    code, out, err = run(["git", "-C", store_dir, "status", "--porcelain", "--", rel])
    if code != 0:
        return ["cannot read store status: %s" % first_line(err)]
    if out.strip():
        return ["%s has uncommitted changes in the store repo" % rel]
    return []


def check_store(ctx):
    if not ctx.store_path:
        return [(None, "store", "no store_path set in %s" % kit_settings.SETTINGS_HINT)]
    if not ctx.name:
        return [(False, "store", "origin check failed, repo name unknown")]
    exp, err = _store_expected(ctx)
    url = "https://github.com/%s/%s.git" % (ctx.owner, ctx.name)
    res = []
    for label, rel in (("store:claude", ".claude-plugin/marketplace.json"),
                       ("store:codex", ".agents/plugins/marketplace.json")):
        path = os.path.join(ctx.store_path, rel)
        try:
            data = read_json(path)
        except FileNotFoundError:
            res.append((False, label, "%s missing" % rel))
            continue
        except Exception as e:
            res.append((False, label, "%s unparsable: %s" % (rel, e)))
            continue
        plugins = data.get("plugins") if isinstance(data, dict) else None
        hits = [p for p in (plugins or []) if isinstance(p, dict)
                and isinstance(p.get("source"), dict) and p["source"].get("url") == url]
        if len(hits) != 1:
            res.append((False, label, "%s lists %s %d time(s), need exactly 1" % (rel, url, len(hits))))
            continue
        if err:
            res.append((False, label, "cannot compare: %s" % err))
            continue
        src = hits[0]["source"]
        bad = []
        if src.get("ref") != exp[0]:
            bad.append("ref %s != %s" % (src.get("ref"), exp[0]))
        if src.get("sha") != exp[1]:
            bad.append("sha %s != %s" % (str(src.get("sha"))[:10], exp[1][:10]))
        pp = _pin_path_at_sha(src, ctx, exp[1])
        if pp:
            bad.append(pp)
        if not bad:
            bad.extend(_store_file_problems(ctx.store_path, rel))
        if bad:
            res.append((False, label, "; ".join(bad)))
        else:
            res.append((True, label, "%s @ %s" % (exp[0], exp[1][:10])))
    res.extend(_check_house_store(url, exp, err, ctx))
    return res


def _check_house_store(url, exp, err, ctx):
    """The private House store (solance-house) pins a repo only when it lists it: no file or no
    entry for this repo means nothing to compare; an entry must match the release ref and sha."""
    path = ctx.house_store_file
    if not path or not os.path.isfile(path):
        return []
    label = "store:house"
    try:
        data = read_json(path)
    except Exception as e:
        return [(False, label, "%s unparsable: %s" % (path, e))]
    plugins = data.get("plugins") if isinstance(data, dict) else None
    hits = [p for p in (plugins or []) if isinstance(p, dict)
            and isinstance(p.get("source"), dict) and p["source"].get("url") == url]
    if not hits:
        return []
    if len(hits) != 1:
        return [(False, label, "House store lists %s %d times, need exactly 1" % (url, len(hits)))]
    if err:
        return [(False, label, "cannot compare: %s" % err)]
    src = hits[0]["source"]
    bad = []
    if src.get("ref") != exp[0]:
        bad.append("ref %s != %s" % (src.get("ref"), exp[0]))
    if src.get("sha") != exp[1]:
        bad.append("sha %s != %s" % (str(src.get("sha"))[:10], exp[1][:10]))
    pp = _pin_path_at_sha(src, ctx, exp[1])
    if pp:
        bad.append(pp)
    if not bad:
        bad.extend(_store_file_problems(os.path.dirname(path), os.path.basename(path)))
    if bad:
        return [(False, label, "; ".join(bad))]
    return [(True, label, "%s @ %s" % (exp[0], exp[1][:10]))]


# ---------------------------------------------------------------- runner

def build_checks(ctx):
    checks = [
        ("clean-tree", check_clean_tree), ("branch", check_branch), ("origin", check_origin),
        ("tests", check_tests), ("clean-tree-after-tests", check_clean_tree_after_tests),
        ("release-check", check_release_check),
        ("signature", check_signature), ("history-signed", check_history_signed),
        ("history-messages", check_history_messages),
        ("licence-notice", check_licence_notice),
        ("no-house-header", check_no_house_header), ("no-coauthor", check_no_coauthor),
        ("dependabot-alerts", check_dependabot_alerts), ("ci-green", check_ci_green),
        ("ci-exists", check_ci_exists), ("ci-secret-scan", check_ci_secret_scan),
        ("dependabot-config", check_dependabot_config), ("template", check_template),
        ("parity", check_parity),
    ]
    if ctx.tag:
        checks += [("changelog-version", check_changelog_version), ("test-receipt", check_test_receipt),
                   ("publish-yes", check_publish_yes), ("tag-commit", check_tag_commit)]
    if ctx.store:
        checks.append(("store", check_store))
    if ctx.after_release:
        checks.append(("release-proof", check_release_proof))
    return checks


def check_release_proof(ctx):
    """After a release: the proof folder holds index.json and record.hash.ots (existence and size
    only, never opened) and the proof script reports unstamped=0 for this repo."""
    if not ctx.proof_scripts:
        return None, "no proof_scripts set in %s" % kit_settings.SETTINGS_HINT
    if not ctx.name:
        return False, "origin check failed, repo name unknown"
    folder = os.path.join(ctx.proof_dir, ctx.name, ctx.tag)
    for fname in ("index.json", "record.hash.ots"):
        path = os.path.join(folder, fname)
        if not os.path.isfile(path):
            return False, "%s missing in %s" % (fname, folder)
        if os.path.getsize(path) == 0:
            return False, "%s is empty in %s" % (fname, folder)
    script = os.path.join(ctx.proof_scripts, "timestamp.py")
    if not os.path.isfile(script):
        return False, "timestamp.py not found at %s" % script
    # status must read the same folder this check inspected
    code, out, err = run(["python3", "-I", script, "status"], timeout=120,
                         env=dict(os.environ, SOLANCE_FP_DIR=ctx.proof_dir))
    if code != 0:
        return False, "timestamp.py status exit %d" % code
    # real status line: "  <name>: indexed=N ... unstamped=N"; anchor to the name field, not the summary lines
    mention = re.compile(r"^\s*%s:\s+\w+=" % re.escape(ctx.name))
    lines = [l.strip() for l in out.splitlines() if mention.search(l)]
    if not lines:
        return False, "timestamp.py status has no line for %s" % ctx.name
    for l in lines:
        if not re.search(r"unstamped=0(?!\d)", l):
            return False, "not fully stamped: %s" % l[:200]
    return True, "index.json and record.hash.ots present; %s" % lines[0][:200]


def run_checks(ctx):
    results = []
    for label, fn in build_checks(ctx):
        try:
            r = fn(ctx)
            if isinstance(r, tuple):
                r = [(r[0], label, r[1])]
            results.extend((None if ok is None else bool(ok), lab, str(det)) for ok, lab, det in r)
        except Exception as e:  # a check that cannot run is a FAIL, never a traceback
            results.append((False, label, "crashed: %s" % e))
    return results


def main(argv=None):
    ap = argparse.ArgumentParser(prog="publish_gate.py", description="Run the machine-checkable ship-rail steps.")
    ap.add_argument("repo")
    ap.add_argument("--tag")
    ap.add_argument("--store", action="store_true")
    ap.add_argument("--after-release", action="store_true", dest="after_release")
    ap.add_argument("--sole-author", action="store_true", dest="sole_author",
                    help="run only the AI co-author check (rule-check's sole-author-commit): commits ahead "
                         "of origin, else the last 5; one copy of the rule")
    args = ap.parse_args(argv)
    if args.after_release and not args.tag:
        print("usage error: --after-release requires --tag", file=sys.stderr)
        return 2
    if not os.path.isdir(args.repo) or run(["git", "-C", args.repo, "rev-parse", "--git-dir"])[0] != 0:
        print("usage error: %s is not a git repo" % args.repo, file=sys.stderr)
        return 2
    try:
        ctx = Ctx(args.repo, args.tag, args.store, args.after_release)
    except kit_settings.SettingsError as e:
        print("FAIL  settings: %s" % e)
        return 1
    if args.sole_author:
        ok, detail = check_no_coauthor(ctx, audit_last=5)
        print("%s  no-coauthor: %s" % ("PASS" if ok else "FAIL", detail))
        return 0 if ok else 1
    results = run_checks(ctx)
    for ok, label, detail in results:
        print("%s  %s: %s" % ("SKIP" if ok is None else "PASS" if ok else "FAIL", label, detail))
    counted = [r for r in results if r[0] is not None]
    passed = sum(1 for r in counted if r[0])
    allok = passed == len(counted)
    print("RESULT: %s (%d/%d)" % ("PASS" if allok else "FAIL", passed, len(counted)))
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main())
