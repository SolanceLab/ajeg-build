#!/usr/bin/env python3
# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# solance-house — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# ship-rail global sign dispatcher v2
"""One global git hook, installed under every hook name by global_sign_hook.py.

For any hook name: run the repo's own hook first (arguments, stdin and environment
passed through; its failure stops the action). In the owner's repos only, run the owner's check
last: for pre-commit and commit-msg on the final index and message, and for pre-push the
signature check on the exact commits git says are being pushed to the URL it names
(the signature check runs at git pre-push on the exact commits git reports; nothing reads command text).
SOLANCE_HOOKS_OFF=1 skips only the owner's check. SIGN_GATE_OVERRIDE=1 with a non-empty
SIGN_GATE_REASON lets one push through unsigned. Stdlib only; fails closed."""
import errno
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "lib"))
import house_identity  # noqa: E402

OLD_MARKER = re.compile(r"# ship-rail sign hook(?: v\d+)?")
CHECKS = {"pre-commit": "house_pre_commit.py", "commit-msg": "house_commit_msg.py",
          "pre-merge-commit": "house_pre_commit.py"}  # automatic merge commits: same staged check


def git(*args):
    r = subprocess.run(["git"] + list(args), capture_output=True, text=True, errors="replace",
                       stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout.strip()


def is_old_sign_hook(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return any(OLD_MARKER.fullmatch(f.readline().strip()) for _ in range(4))
    except OSError:
        return False


def repo_hook(name, house_check_runs):
    """Path of the repo's own hook for this name, or None when there is nothing to run.

    The old per-repo sign hook is skipped only when the owner's global check runs here."""
    code, out = git("rev-parse", "--git-common-dir")
    if code != 0 or not out:
        return None
    path = os.path.join(os.path.abspath(out), "hooks", name)
    if not (os.path.isfile(path) and os.access(path, os.X_OK)):
        return None
    if os.path.realpath(os.path.dirname(path)) == os.path.realpath(HERE):
        return None  # never call ourselves
    if house_check_runs and is_old_sign_hook(path):
        return None  # the old per-repo copy: signing must not run twice
    return path


def call(cmd, data=None):
    try:
        code = subprocess.run(cmd, input=data).returncode  # inherits stdout, stderr, environment (and stdin when data is None)
    except OSError as e:
        if e.errno != errno.ENOEXEC:
            raise
        code = subprocess.run(["sh"] + cmd, input=data).returncode  # like git: no shebang -> run with sh
    return code if code > 0 else (1 if code < 0 else 0)


CODE_EXT = (".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx")
# The GitHub URL shape, copied here because this folder stands alone, so it cannot import the kit.
GITHUB_URL = re.compile(r"^(?:https://github\.com(?::443)?/|git@github\.com:|ssh://git@github\.com(?::\d+)?/)"
                        r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$", re.IGNORECASE)


def is_zero(sha):
    return bool(sha) and set(sha) == {"0"}  # SHA-1 and SHA-256 alike


def going_public(pipeline, name):
    """Private repos may push unsigned; a repo marked going-public is never treated as private here."""
    name = name.lower()
    for line in open(pipeline, encoding="utf-8").read().splitlines():
        if not line.startswith("- **"):
            continue
        fields = {}
        for part in line.split(" · "):
            if ": " in part:
                k, v = part.split(": ", 1)
                fields.setdefault(k.strip(), v.strip())
        if fields.get("access", "").lower() != "going-public":
            continue
        akas = [a.strip().lower() for a in fields.get("aka", "").split(",")]
        if fields.get("id", "").lower() == name or name in akas:
            return True
    return False


def settings():
    path = os.environ.get("BUILD_KIT_SETTINGS") or os.path.join(os.path.expanduser("~"), ".config",
                                                                "build-kit", "settings.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise ValueError("cannot read settings file %s (%s)" % (path, e))
    if not isinstance(data, dict):
        raise ValueError("cannot read settings file %s (not a JSON object)" % path)
    return data


def setting(data, key):
    v = data.get(key)
    return os.path.expanduser(v) if isinstance(v, str) and v.strip() else None


def signer():
    if os.environ.get("SHIP_RAIL_SOLANCE_MARK"):
        return os.environ["SHIP_RAIL_SOLANCE_MARK"]
    configured = setting(settings(), "signer")
    if configured is not None:
        return configured  # a configured path is returned even when missing, so the caller refuses it
    default = os.path.join(os.path.expanduser("~"), ".claude", "scripts", "solance-mark.py")
    return default if os.path.isfile(default) else None


def root_pipeline():
    if os.environ.get("SIGN_GATE_ROOT_PIPELINE"):
        return os.environ["SIGN_GATE_ROOT_PIPELINE"]
    data = settings()
    p = setting(data, "root_pipeline")
    if p:
        return p
    ws = os.environ.get("SHIP_RAIL_WORKSPACE") or setting(data, "workspace")
    return os.path.join(os.path.expanduser(ws), "PIPELINE.md") if ws else None


def private_target(url):
    """True only for a PRIVATE GitHub repo, named by the URL git passed, not marked going-public."""
    try:
        m = GITHUB_URL.match(url or "")
        if not m:
            return False
        owner, name = m.group(1), m.group(2)
        r = subprocess.run([os.environ.get("SIGN_GATE_GH") or "gh", "repo", "view", owner + "/" + name,
                            "--json", "visibility", "-q", ".visibility"],
                           capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
        if r.returncode != 0 or r.stdout.strip() != "PRIVATE":
            return False
        pipeline = root_pipeline()
        if pipeline is None:
            return False
        return not going_public(pipeline, name)
    except Exception:
        return False


def clean_env():
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def tool_cmd(mark, *a):
    return ([sys.executable, mark] if mark.endswith(".py") else [mark]) + list(a)


def run(cmd, cwd=None, env=None):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, errors="replace",
                       timeout=300, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout or "", r.stderr or ""


def verify_tree(mark, sha):
    """Export the tree of sha (never git archive: export-ignore would hide unsigned files) and verify it."""
    tmp = tempfile.mkdtemp(prefix="pre-push-verify-")
    try:
        dest = os.path.join(tmp, "tree")
        os.makedirs(dest)
        env_idx = dict(os.environ, GIT_INDEX_FILE=os.path.join(tmp, "index"), GIT_WORK_TREE=dest)
        rc, _, err = run(["git", "read-tree", sha], env=env_idx)
        if rc != 0:
            return False, "could not export %s for the check: %s" % (sha[:7], err)
        co = ["git", "checkout-index", "-a", "-f", "--ignore-skip-worktree-bits", "--prefix=" + dest + os.sep]
        rc, _, err = run(co, env=env_idx)
        if rc != 0 and "ignore-skip-worktree-bits" in err:
            rc, _, err = run([c for c in co if c != "--ignore-skip-worktree-bits"], env=env_idx)
        if rc != 0:
            return False, "could not export %s for the check: %s" % (sha[:7], err)
        rc, _, err = run(["git", "init", "-q"], cwd=dest, env=clean_env())
        if rc == 0:
            rc, _, err = run(["git", "add", "-Af"], cwd=dest, env=clean_env())
        if rc != 0:
            return False, "could not prepare the export: " + err
        rc, p, _ = run(["git", "rev-parse", "--git-path", "info/solance-mark"])
        skip = p.strip()
        if skip and not os.path.isabs(skip):
            skip = os.path.join(os.getcwd(), skip)
        if skip and os.path.isfile(skip):
            os.makedirs(os.path.join(dest, ".git", "info"), exist_ok=True)
            shutil.copyfile(skip, os.path.join(dest, ".git", "info", "solance-mark"))
        rc, out, err = run(tool_cmd(mark, "verify", dest), cwd=dest, env=clean_env())
        both = out + "\n" + err
        return (rc == 0 and "signature intact" in both.lower()), both
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def say(msg):
    print("pre-push: " + msg, file=sys.stderr)


def pre_push_check(args, data):
    url = args[1] if len(args) > 1 else (args[0] if args else "")
    shown = house_identity.redact(url)
    kept = []
    for line in (data or b"").decode("utf-8", "replace").splitlines():
        if not line.strip():
            continue
        f = line.split()
        if len(f) != 4:
            say("unexpected push line from git: %s" % line[:80])
            return 1
        if not is_zero(f[1]):  # a remote-ref delete publishes nothing
            kept.append((f[0], f[1]))
    if not kept:
        return 0
    if os.environ.get("SIGN_GATE_OVERRIDE") == "1":
        reason = os.environ.get("SIGN_GATE_REASON", "").strip()
        if reason:
            say("signature check overridden for %s: %s" % (shown, reason))
            return 0
        say('SIGN_GATE_OVERRIDE=1 needs a reason: SIGN_GATE_REASON="<why>" SIGN_GATE_OVERRIDE=1 git push ...')
        return 1
    if private_target(shown):  # redacted: a user:token@ part would not match
        return 0
    try:
        mark = signer()
    except ValueError as e:
        say("could not read the signer setting (%s), so the signature cannot be checked. "
            "Fix ~/.config/build-kit/settings.json, then push again." % e)
        return 1
    if mark is None:
        say("SKIP, no signer set in ~/.config/build-kit/settings.json")
        return 0
    if not os.path.isfile(mark):
        say("the signer is missing at %s, so the signature cannot be checked. "
            "Fix the signer setting, then push again." % mark)
        return 1
    mark = os.path.abspath(mark)  # verify runs from a temp dir, so a relative signer path must be pinned now
    rc, root, _ = run(["git", "rev-parse", "--show-toplevel"])
    root = root.strip() if rc == 0 and root.strip() else os.getcwd()
    seen = set()
    for ref, sha in kept:
        if sha in seen:
            continue
        seen.add(sha)
        rc, names, err = run(["git", "ls-tree", "-r", "-z", "--name-only", sha + "^{tree}"])
        if rc != 0:
            say("cannot read %s (%s): %s" % (ref, sha[:7], (err.strip().splitlines() or [""])[0]))
            return 1
        if not any(n.endswith(CODE_EXT) for n in names.split("\0")):
            say('%s has no Python, JavaScript or TypeScript files at %s, which is all the signer (%s) signs. '
                'Extend the signer to this language first; pushing unsigned needs SIGN_GATE_OVERRIDE=1 '
                'SIGN_GATE_REASON="<why>".' % (root, ref, mark))
            return 1
        ok, text = verify_tree(mark, sha)
        if not ok:
            rc, gd, _ = run(["git", "rev-parse", "--git-path", "info"])
            say("%s is not fully signed at %s (%s), so it cannot go to %s. Sign the files the check names "
                "(ship-rail step 7), commit, and push again. Third-party files go in %s/solance-mark "
                "(never published). Keep it silent: no commit message or release note mentions signing. "
                'Pushing unsigned on purpose: SIGN_GATE_OVERRIDE=1 SIGN_GATE_REASON="<why>" git push ...'
                % (root, ref, sha[:7], shown, gd.strip() or ".git/info"))
            tail = [l for l in text.splitlines() if l.strip()][-6:]
            for l in tail:
                print(l, file=sys.stderr)
            return 1
    return 0


def main():
    name = os.path.basename(sys.argv[0])
    args = sys.argv[1:]
    off = os.environ.get("SOLANCE_HOOKS_OFF") == "1"
    data = sys.stdin.buffer.read() if name == "pre-push" else None
    check = CHECKS.get(name)
    house_name = bool(check) or name == "pre-push"
    ident = house_identity.identify(os.getcwd()) if house_name and not off else None
    runs = bool(ident and ident["enforce"])
    if ident and name == "pre-push" and not runs:  # a push by URL to one of the owner's repos is enforced whatever origin is
        purl = house_identity.redact(args[1] if len(args) > 1 else (args[0] if args else ""))
        m = GITHUB_URL.match(purl)
        runs = bool(house_identity.match_url(purl) or (m and m.group(1).lower() == "solancelab"))
    own = repo_hook(name, bool(check) and (runs or off))  # off switch: old per-repo hook is skipped too
    if own:
        code = call([own] + args, data)
        if code:
            return code
    if off or not house_name:
        return 0
    if ident["state"] == "unresolved-read-error" and not runs:
        print("%s: git could not read this repo's remotes; the owner's check skipped "
              "(no saved notice)" % name, file=sys.stderr)
    if not runs:
        return 0
    if name == "pre-push":
        return pre_push_check(args, data)
    return call([sys.executable, os.path.join(HERE, "lib", check)] + args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException as e:  # never fail open
        print("global hook refused: unexpected error: %s (SOLANCE_HOOKS_OFF=1 skips the "
              "owner's check)" % e, file=sys.stderr)
        sys.exit(1)
