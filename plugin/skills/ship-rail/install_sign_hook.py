#!/usr/bin/env python3
# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# solance-house — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""install_sign_hook.py - install a git pre-commit hook that keeps every commit signed.

Usage: python3 install_sign_hook.py <repo> [--notice "..."] [--uninstall] [--check] [--force-global]
       python3 install_sign_hook.py <repo> --save-notice "..."   (saves only the notice; installs nothing)

It also installs a commit-msg hook that refuses messages mentioning the code protection,
and the pre-commit hook refuses signature-only changes. Both embed ship_rail_sigcheck.py.

The hook copies the staged files (and only those) into a scratch repo, runs solance-mark `apply`
there, writes the signed bytes back to those working files and re-stages them, then runs `verify`
on the scratch repo, so what gets committed is what was verified. A file nobody staged is never
read, changed or checked, even when the commit is refused. It fails closed: any error refuses the commit.

It refuses (exit 2) when core.hooksPath points outside the repo (global hooks), unless
--force-global is given.

Exit codes: 0 ok, 1 --check found no usable or an outdated hook, 2 refused or usage error.
SHIP_RAIL_SOLANCE_MARK overrides the tool path (default: the signer in ~/.config/build-kit/settings.json,
else ~/.claude/scripts/solance-mark.py; none of them = the hook skips signing with one plain line),
read when the hook runs. The notice lives in <git dir>/info/solance-mark-notice,
which git never publishes.
"""
import argparse
import os
import re
import stat
import subprocess
import sys

VERSION = 2
MARKER = "# ship-rail sign hook v%d" % VERSION
NOTICE_FILE = "info/solance-mark-notice"
MARKER_RE = re.compile(r"# ship-rail sign hook(?: v(\d+))?")

# The hook is stdlib-only and standalone: it cannot import from this file.
HOOK = r'''#!/usr/bin/env python3
# ship-rail sign hook v2
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

@@SIGCHECK@@

def refuse(msg):
    print("pre-commit refused: " + msg, file=sys.stderr)
    sys.exit(1)


def show(top, spec):
    """Bytes of a blob ("HEAD:path" or ":path"), or None when it does not exist."""
    r = subprocess.run(["git", "show", spec], cwd=top, capture_output=True,
                       stdin=subprocess.DEVNULL)
    return r.stdout if r.returncode == 0 else None


def as_text(data):
    return data.decode("utf-8", "replace")


def run(cmd, cwd=None, env=None):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True,
                       errors="replace", stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout, r.stderr


def clean_env():
    # A hook runs with GIT_DIR / GIT_INDEX_FILE set; a scratch repo must not see them.
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def names(cmd, top):
    code, out, err = run(cmd, cwd=top)
    if code != 0:
        refuse("git failed: " + (err.strip() or "exit %d" % code))
    return [p for p in out.split("\0") if p]


def staged_changes(top):
    """(staged paths, {renamed path: its source path in HEAD}) from the index, renames detected."""
    code, out, err = run(["git", "diff", "--cached", "-M", "--name-status", "-z",
                          "--diff-filter=ACMRT"], cwd=top)
    if code != 0:
        refuse("git failed: " + (err.strip() or "exit %d" % code))
    parts = out.split("\0")
    staged, src, i = [], {}, 0
    while i < len(parts):
        st = parts[i]
        if not st:
            i += 1
        elif st[0] in "RC" and i + 2 < len(parts):
            staged.append(parts[i + 2])
            src[parts[i + 2]] = parts[i + 1]
            i += 3
        elif i + 1 < len(parts):
            staged.append(parts[i + 1])
            i += 2
        else:
            refuse("could not read the staged file list")
    return staged, src


def index_modes(top, paths):
    """{path: file mode in the index} for the given paths."""
    code, out, err = run(["git", "ls-files", "-s", "-z", "--"] + list(paths), cwd=top)
    if code != 0:
        refuse("git failed: " + (err.strip() or "exit %d" % code))
    modes = {}
    for rec in out.split("\0"):
        meta, _, path = rec.partition("\t")
        if path:
            modes[path] = meta.split()[0]
    return modes


def git_path(top, rel):
    code, out, err = run(["git", "rev-parse", "--git-path", rel], cwd=top)
    if code != 0:
        refuse("cannot locate git path " + rel)
    return os.path.join(top, out.strip())


def sync_main_index(top, changed, modes, signed):
    """`git commit -- <paths>` (-o, -i, -a) runs this hook against a TEMPORARY index (GIT_INDEX_FILE).
    The signed blobs are now in that one; put the same blobs into the repo's MAIN index too, for paths it
    already has, so no un-sign is left staged afterwards. Never adds a path; never fails the commit."""
    cur = os.environ.get("GIT_INDEX_FILE")
    if not cur:
        return
    env = {k: v for k, v in os.environ.items() if k != "GIT_INDEX_FILE"}
    code, out, err = run(["git", "rev-parse", "--git-path", "index"], cwd=top, env=env)
    main = os.path.join(top, out.strip()) if code == 0 and out.strip() else ""
    if not main or os.path.realpath(os.path.join(top, cur)) == os.path.realpath(main):
        return
    # git holds the index it will install after the commit as MAIN.lock (built before this hook ran, so it
    # still has the unsigned blobs). Fix only that; with no lock held, the real index is not ours to touch.
    lock = main + ".lock"
    if not os.path.isfile(lock):
        return
    failed = []
    menv = dict(os.environ, GIT_INDEX_FILE=lock)
    code, out, err = run(["git", "ls-files", "-z", "--"] + list(changed), cwd=top, env=menv)
    have = set(p for p in out.split("\0") if p) if code == 0 else set()
    for f in changed:
        if f not in have:
            if code != 0:
                failed.append(f)
            continue
        r = subprocess.run(["git", "hash-object", "-w", "--no-filters", "--stdin"], cwd=top,
                           input=signed[f], capture_output=True)
        sha = r.stdout.decode().strip()
        if r.returncode != 0 or not sha or run(
                ["git", "update-index", "--cacheinfo", "%s,%s,%s" % (modes[f], sha, f)],
                cwd=top, env=menv)[0] != 0:
            failed.append(f)
    failed = sorted(set(failed))
    if failed:
        print("pre-commit warning: could not update the main index for %s; after the commit run: "
              "git restore --staged -- %s" % (", ".join(failed[:5]), " ".join(shlex.quote(f) for f in failed[:5])),
              file=sys.stderr)


def tool_cmd(mark, *args):
    return ([sys.executable, mark] if mark.endswith(".py") else [mark]) + list(args)


def first_lines(text, n=3):
    return " | ".join([l.strip() for l in text.splitlines() if l.strip()][:n]) or "no output"


def main():
    code, out, err = run(["git", "rev-parse", "--show-toplevel"])
    if code != 0:
        refuse("cannot find the repo top: " + err.strip())
    top = out.strip()
    staged, renamed = staged_changes(top)
    if not staged:
        return 0
    both = sorted(set(staged) & set(names(["git", "diff", "--name-only", "-z"], top)))
    if both:
        refuse("these staged files also have unstaged changes: %s. "
               "Stage the whole file or stash the rest." % ", ".join(both[:5]))
    try:
        with open(git_path(top, "info/solance-mark-notice"), encoding="utf-8") as f:
            notice = f.read().strip()
    except OSError:
        notice = ""
    if not notice:
        refuse("no notice saved for this repo; run: python3 " + "@@INSTALLER@@"
               + " %s --save-notice \"<the Required Notice line from "
               "the template NOTICE.md>\", then commit again" % shlex.quote(top))
    mark = os.environ.get("SHIP_RAIL_SOLANCE_MARK")
    if not mark:  # the signer set in ~/.config/build-kit/settings.json (the hook is standalone, so it reads it itself)
        import json
        cfg = os.environ.get("BUILD_KIT_SETTINGS") or os.path.join(
            os.path.expanduser("~"), ".config", "build-kit", "settings.json")
        try:
            with open(cfg, encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                raise ValueError("not a JSON object")
            val = data.get("signer")
            mark = os.path.expanduser(val) if isinstance(val, str) and val.strip() else None
        except FileNotFoundError:
            mark = None
        except (OSError, ValueError) as e:  # exists but unreadable or malformed: fail closed
            refuse("cannot read settings file %s (%s), so the signer is unknown" % (cfg, e))
    if not mark:
        mark = os.path.join(os.path.expanduser("~"), ".claude", "scripts", "solance-mark.py")
        if not os.path.isfile(mark):
            print("pre-commit: SKIP signing, no signer set in ~/.config/build-kit/settings.json", file=sys.stderr)
            return 0
    if not os.path.isfile(mark):
        refuse("the notice tool is missing at " + mark)

    skips = load_skips(git_path(top, "info/solance-mark"))
    markers = notice_markers(notice)
    checked = [f for f in staged if not is_skipped(f, skips)]
    blobs = {f: show(top, ":" + f) for f in staged}
    pre_sign = {f: blobs[f] for f in checked}

    # Sign and verify the STAGED files only, in a scratch repo that holds nothing else: a file nobody
    # staged is never read, stamped or checked, so older unsigned files cannot block a commit or change.
    modes = index_modes(top, staged)
    tmp = tempfile.mkdtemp(prefix="sign-hook-")
    try:
        env = clean_env()
        code, out, err = run(["git", "init", "-q"], cwd=tmp, env=env)
        if code != 0:
            refuse("could not prepare the scratch tree: " + first_lines(err))
        skip = git_path(top, "info/solance-mark")
        if os.path.isfile(skip):
            os.makedirs(os.path.join(tmp, ".git", "info"), exist_ok=True)
            shutil.copyfile(skip, os.path.join(tmp, ".git", "info", "solance-mark"))
        sent = []
        for f in staged:
            blob = blobs[f]
            if modes.get(f) not in ("100644", "100755") or blob is None:
                continue  # a link or submodule: not code to sign
            dest = os.path.join(tmp, f)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as fh:
                fh.write(blob)
            sent.append(f)
        if sent:
            code, out, err = run(["git", "add", "-Af"], cwd=tmp, env=env)
            if code != 0:
                refuse("could not prepare the scratch tree: " + first_lines(err))
        code, out, err = run(tool_cmd(mark, "apply", tmp, "--notice", notice), cwd=tmp, env=env)
        if code != 0:
            refuse("the notice tool failed: " + first_lines(err + "\n" + out))
        signed = {}
        for f in sent:
            with open(os.path.join(tmp, f), "rb") as fh:
                signed[f] = fh.read()
        changed = [f for f in sent if signed[f] != blobs[f]]
        if changed:
            # Put the signed bytes into the INDEX itself (no filter runs on them), then let git's own
            # conversion (eol, working-tree-encoding, filters) refresh those working files from the index.
            for f in changed:
                r = subprocess.run(["git", "hash-object", "-w", "--no-filters", "--stdin"], cwd=top,
                                   input=signed[f], capture_output=True)
                sha = r.stdout.decode().strip()
                if r.returncode != 0 or not sha:
                    refuse("could not store the signed %s: %s" % (f, first_lines(r.stderr.decode("utf-8", "replace"))))
                code, out, err = run(["git", "update-index", "--cacheinfo", "%s,%s,%s" % (modes[f], sha, f)], cwd=top)
                if code != 0:
                    refuse("could not re-stage %s: %s" % (f, first_lines(err)))
            code, out, err = run(["git", "checkout-index", "-f", "--"] + changed, cwd=top)
            if code != 0:
                refuse("could not refresh %s in the working tree: %s" % (", ".join(changed[:5]), first_lines(err)))
            for f in changed:  # what is committed is what gets verified
                if show(top, ":" + f) != signed[f]:
                    refuse("the staged copy of %s differs from the signed one" % f)
        code, out, err = run(tool_cmd(mark, "verify", tmp), cwd=tmp, env=env)
        both_out = out + "\n" + err
        if code != 0 or "signature intact" not in both_out.lower():
            named = [f for f in staged if f in both_out]
            refuse("the staged content does not verify%s: %s" % (
                " (" + ", ".join(named[:5]) + ")" if named else "", first_lines(both_out)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=top)[0] == 0:
        only = []
        for f in checked:
            old, new = show(top, "HEAD:" + renamed.get(f, f)), show(top, ":" + f)
            if old is None or new is None or b"\0" in old or b"\0" in new:
                continue  # new file, or binary: nothing to compare
            if signature_only(as_text(new), as_text(old), markers, f) or (
                    new == old and pre_sign[f] != old):
                only.append(f)
        if only:
            refuse("this change to %s is signature work only; sign together with a real change"
                   % ", ".join(only[:5]))
    if changed:
        sync_main_index(top, changed, modes, signed)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException as e:  # never fail open
        refuse("unexpected error: %s" % e)
'''

MSG_HOOK = r'''#!/usr/bin/env python3
# ship-rail sign hook v2
import re
import subprocess
import sys

@@SIGCHECK@@

def main():
    try:
        with open(sys.argv[1], encoding="utf-8", errors="replace") as f:
            msg = f.read()
        r = subprocess.run(["git", "config", "core.commentChar"], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL)
        cc = r.stdout.strip() if r.returncode == 0 else ""
        if len(cc) != 1:  # unset, "auto" or odd: git's default
            cc = "#"
        if forbidden_message(msg, committed=False, comment_char=cc):
            print("commit-msg refused: the message mentions the House's code protection; "
                  "describe the code change instead", file=sys.stderr)
            return 1
        return 0
    except BaseException as e:  # never fail open
        print("commit-msg refused: unexpected error: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
'''

HOOKS = (("pre-commit", HOOK), ("commit-msg", MSG_HOOK))


def sigcheck_source():
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ship_rail_sigcheck.py"),
              encoding="utf-8") as f:
        return f.read()


def expected_hooks():
    """{hook name: exact text the installer writes}."""
    shared = sigcheck_source()
    installer = os.path.abspath(__file__)  # the hook may run as lib/house_pre_commit.py: name the installer, which owns --save-notice
    return {name: template.replace("@@SIGCHECK@@", shared).replace("@@INSTALLER@@", installer)
            for name, template in HOOKS}


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True,
                       errors="replace", stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def git_path(repo, rel):
    code, out, err = git(repo, "rev-parse", "--git-path", rel)
    if code != 0:
        raise RuntimeError("not a git repo: %s (%s)" % (repo, err))
    return os.path.join(repo, out)  # absolute paths pass through join unchanged


def hook_version(path):
    """Version of a ship-rail hook (an unversioned marker is 1), or None when it is not ours."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            head = [f.readline() for _ in range(4)]
    except OSError:
        return None
    for l in head:
        m = MARKER_RE.fullmatch(l.strip())
        if m:
            return int(m.group(1) or 1)
    return None


def is_ours(path):
    return hook_version(path) is not None


def hooks_outside_repo(repo, hooks_dir):
    """True when the hooks directory lies outside the repo (a global core.hooksPath)."""
    inside = []
    for flag in ("--show-toplevel", "--git-common-dir", "--absolute-git-dir"):
        code, out, _ = git(repo, "rev-parse", flag)
        if code == 0 and out:
            inside.append(os.path.realpath(os.path.join(repo, out)))
    h = os.path.realpath(hooks_dir)
    return not any(h == d or h.startswith(d + os.sep) for d in inside)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="install_sign_hook.py", description=__doc__.splitlines()[0])
    ap.add_argument("repo")
    ap.add_argument("--notice")
    ap.add_argument("--save-notice", metavar="TEXT",
                    help="write only the repo's notice file, install nothing (works under a global hooks path)")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--force-global", action="store_true",
                    help="install even when core.hooksPath points outside the repo")
    args = ap.parse_args(argv)
    repo = os.path.abspath(args.repo)
    try:
        hooks_dir = git_path(repo, "hooks")
        notice_path = git_path(repo, NOTICE_FILE)
    except (RuntimeError, OSError) as e:
        print("usage error: %s" % e, file=sys.stderr)
        return 2
    paths = {name: os.path.join(hooks_dir, name) for name, _ in HOOKS}

    if args.save_notice is not None:
        text = args.save_notice.strip()
        if not text:
            print("no notice: --save-notice needs the notice text", file=sys.stderr)
            return 2
        os.makedirs(os.path.dirname(notice_path), exist_ok=True)
        with open(notice_path, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        print("saved notice: %s" % notice_path)
        return 0

    if args.check:
        bad = [n for n, h in paths.items()
               if not (os.path.isfile(h) and is_ours(h) and os.access(h, os.X_OK))]
        old = [n for n, h in paths.items() if n not in bad and hook_version(h) < VERSION]
        if old:
            print("outdated hook, reinstall (%s): %s" % (", ".join(old), hooks_dir))
            return 1
        if bad:
            print("not installed (%s): %s" % (", ".join(bad), hooks_dir))
            return 1
        try:
            expected = expected_hooks()
            changed = []
            for n, h in paths.items():
                with open(h, encoding="utf-8", errors="replace", newline="") as f:
                    if f.read() != expected[n]:
                        changed.append(n)
        except OSError as e:
            print("cannot verify hooks: %s" % e, file=sys.stderr)
            return 1
        if changed:
            print("hook was modified or outdated, reinstall (%s): %s" % (", ".join(changed), hooks_dir))
            return 1
        print("installed: %s" % hooks_dir)
        return 0

    if args.uninstall:
        left = 0
        for name, h in paths.items():
            if not os.path.lexists(h):
                continue
            if not is_ours(h):
                print("refused: %s is not a ship-rail hook, left alone" % h, file=sys.stderr)
                left = 2
                continue
            os.remove(h)
            print("removed %s" % h)
        return left

    if hooks_outside_repo(repo, hooks_dir) and not args.force_global:
        print("refused: core.hooksPath points outside the repo (%s); these would be global hooks. "
              "Pass --force-global to install there anyway." % hooks_dir, file=sys.stderr)
        return 2
    for name, h in paths.items():
        if os.path.lexists(h) and not is_ours(h):
            print("refused: a different %s hook exists at %s" % (name, h), file=sys.stderr)
            return 2
    notice = (args.notice or "").strip()
    if not notice:
        try:
            with open(notice_path, encoding="utf-8") as f:
                notice = f.read().strip()
        except OSError:
            notice = ""
    if not notice:
        print("no notice: pass --notice", file=sys.stderr)
        return 2
    try:
        texts = expected_hooks()
    except OSError as e:
        print("cannot read ship_rail_sigcheck.py: %s" % e, file=sys.stderr)
        return 2
    os.makedirs(os.path.dirname(notice_path), exist_ok=True)
    with open(notice_path, "w", encoding="utf-8") as f:
        f.write(notice + "\n")
    os.makedirs(hooks_dir, exist_ok=True)
    for name, template in HOOKS:
        h = paths[name]
        with open(h, "w", encoding="utf-8") as f:
            f.write(texts[name])
        os.chmod(h, os.stat(h).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        print("installed %s" % h)
    return 0


if __name__ == "__main__":
    sys.exit(main())
