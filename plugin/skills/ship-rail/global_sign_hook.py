#!/usr/bin/env python3
# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# solance-house — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""global_sign_hook.py - one global git hooks folder for every House repo.

Usage: python3 global_sign_hook.py report    [--root DIR ...] [--dir HOOKS_DIR] [--json]
       python3 global_sign_hook.py setup     [--root DIR ...] [--dir HOOKS_DIR] [--apply] [--upgrade]
       python3 global_sign_hook.py rollback  [--dir HOOKS_DIR]
       python3 global_sign_hook.py check     [--dir HOOKS_DIR]
       python3 global_sign_hook.py update    [--dir HOOKS_DIR]

report    read-only coverage report: per checkout, House or not and why, effective
          core.hooksPath and where it is set, saved notice, old hook copies.
setup     preflight (the report plus stop points, and a refused-commit check on a throwaway clone of every
          House checkout with a saved notice: stops if a refused commit changes any file nobody staged
          or a plain commit is refused); it writes the folder and sets the global
          core.hooksPath only with --apply. Switching on is the owner's yes, not part of the build.
          --upgrade also replaces files in the folder that are an older copy of our own (marker line
          or house_identity.py header); a foreign file, a newer copy or a symbolic link still stops it.
rollback  the off switch, one action: unsets the global core.hooksPath when it points at our folder
          (exit 0 also when already unset: "nothing to roll back"). A path pointing elsewhere is refused
          (exit 2, nothing changed); a value that stays after the unset (set by an include file) exits 2
          naming that file. The folder is left in place (git ignores it while core.hooksPath is unset);
          every repo's own hooks stay. Safe to run any number of times.
check     the folder matches what setup writes and git config points at it.
update    refresh the live folder from the current hook code: writes a fresh folder beside it, verifies it,
          swaps it in (the old one is removed only after `check` passes; any failure puts it back).
          Refused (exit 2, nothing changed) unless the global core.hooksPath points at the folder and
          every file in it is one setup writes, carrying our marker line. Never touches core.hooksPath
          or any repo. Prints "updated: N files changed" or "already current".

Exit codes: 0 ok, 1 a check or preflight failed, 2 refused or usage error.
The git config it touches is `git config --global` (GIT_CONFIG_GLOBAL redirects it for tests).
"""
import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import hashlib
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import house_identity  # noqa: E402
import install_sign_hook  # noqa: E402

# The only place the folder path is written (a later move to the build-kit plugin is one line).
DEFAULT_HOOKS_DIR = os.path.join(os.path.expanduser("~"), ".claude", "git-hooks")
DEFAULT_ROOTS = [os.path.join(os.path.expanduser("~"), "Developer"),
                 os.path.join(os.path.expanduser("~"), ".claude")]
SKIP_DIRS = {"node_modules", ".git"}
MAX_DEPTH = 6
# every hook name `git help githooks` documents, except proc-receive: it speaks a protocol
# on stdin/stdout, so a global stand-in that exits 0 would break pushes (no handler = no file)
LIB_SOURCES = ("house_identity.py",)
HOOK_NAMES = (
    "applypatch-msg", "pre-applypatch", "post-applypatch", "pre-commit", "pre-merge-commit",
    "prepare-commit-msg", "commit-msg", "post-commit", "pre-rebase", "post-checkout",
    "post-merge", "pre-push", "pre-receive", "update", "post-receive",
    "post-update", "reference-transaction", "push-to-checkout", "pre-auto-gc", "post-rewrite",
    "sendemail-validate", "fsmonitor-watchman", "p4-changelist", "p4-prepare-changelist",
    "p4-post-changelist", "p4-pre-submit", "post-index-change")


def run(*cmd):
    r = subprocess.run(list(cmd), capture_output=True, text=True, errors="replace",
                       stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def read_text(path):
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        return f.read()


def global_hooks_info():
    """(value or None, origin file or "", error text). Reads include/includeIf files too.

    A set-but-empty value counts as set."""
    r = subprocess.run(["git", "config", "--global", "--includes", "--show-origin",
                        "--get", "core.hooksPath"], capture_output=True, text=True,
                       errors="replace", stdin=subprocess.DEVNULL)
    if r.returncode == 0:
        origin, _, value = r.stdout.rstrip("\n").partition("\t")
        if origin.startswith("file:"):
            origin = origin[len("file:"):]
        return value, origin, ""
    return None, "", ("" if r.returncode == 1 else r.stderr.strip())


def global_hooks_path():
    """(value or None, error text)."""
    value, _, err = global_hooks_info()
    return value, err


def same_dir(a, b):
    return os.path.realpath(os.path.expanduser(a)) == os.path.realpath(os.path.expanduser(b))


# ---- the folder's expected contents -----------------------------------------------------

def expected_files(hooks_dir):
    """{path: (text, executable)} for everything setup writes."""
    out = {}
    disp = read_text(os.path.join(HERE, "global_dispatcher.py"))
    for n in HOOK_NAMES:
        out[os.path.join(hooks_dir, n)] = (disp, True)
    for f in LIB_SOURCES:
        out[os.path.join(hooks_dir, "lib", f)] = (read_text(os.path.join(HERE, f)), False)
    hooks = install_sign_hook.expected_hooks()
    out[os.path.join(hooks_dir, "lib", "house_pre_commit.py")] = (hooks["pre-commit"], True)
    out[os.path.join(hooks_dir, "lib", "house_commit_msg.py")] = (hooks["commit-msg"], True)
    return out


def folder_problems(hooks_dir):
    bad = []
    for path, (text, execu) in expected_files(hooks_dir).items():
        try:
            same = read_text(path) == text
        except OSError:
            same = False
        if not same:
            bad.append("missing or modified: " + path)
        elif execu and not os.access(path, os.X_OK):
            bad.append("not executable: " + path)
    return bad


# ---- coverage scan ----------------------------------------------------------------------

def find_checkouts(roots):
    """(checkout paths, unreadable lines, skipped note lines). Nothing is dropped silently."""
    found, problems, skipped = {}, [], {}

    def onerr(e):
        problems.append("unreadable: %s (%s)" % (e.filename, e.strerror))

    for root in roots:
        if not os.path.isdir(root):
            problems.append("scan root missing: " + root)
            continue
        base = root.rstrip(os.sep).count(os.sep)
        for cur, dirs, files in os.walk(root, onerror=onerr):
            if ".git" in dirs or ".git" in files:
                found[os.path.realpath(cur)] = cur
            for d in [d for d in dirs if d in SKIP_DIRS]:
                if d == "node_modules":
                    skipped[root] = skipped.get(root, 0) + 1
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS
                       and not os.path.islink(os.path.join(cur, d))]
            if cur.count(os.sep) - base >= MAX_DEPTH:
                dirs[:] = []
    notes = ["excluded: %d node_modules folder(s) under %s" % (n, r) for r, n in skipped.items()]
    return found, problems, notes


def linked_worktrees(path):
    code, out, _ = run("git", "-C", path, "worktree", "list", "--porcelain")
    if code != 0:
        return []
    return [l[len("worktree "):] for l in out.splitlines() if l.startswith("worktree ")]


def hooks_path_info(path):
    """(value, scope, file) of the effective core.hooksPath, or (None, '', '')."""
    # not run(): its strip() would eat the trailing tab of an empty value, hiding the override
    r = subprocess.run(["git", "-C", path, "config", "--show-origin", "--show-scope",
                        "--get", "core.hooksPath"], capture_output=True, text=True,
                       errors="replace", stdin=subprocess.DEVNULL)
    out = r.stdout.rstrip("\n")
    if r.returncode != 0 or not out:
        return None, "", ""
    parts = out.split("\t")  # --show-scope prints scope, file:path, value (value may be empty)
    if len(parts) != 3:
        return None, "", ""
    return parts[2], parts[0], parts[1]


def old_hook_copies(path):
    """(marked names, old unmarked names) among pre-commit / commit-msg in the repo's own hooks.

    Unmarked counts as old only when its text calls solance-mark (the two older bash
    verify hooks); a repo's own unrelated hook is chained, not a stop."""
    code, out, _ = run("git", "-C", path, "rev-parse", "--git-common-dir")
    if code != 0:
        return [], []
    hdir = os.path.join(os.path.abspath(os.path.join(path, out)), "hooks")
    marked, unmarked = [], []
    for n in ("pre-commit", "commit-msg"):
        h = os.path.join(hdir, n)
        if os.path.isfile(h):
            if install_sign_hook.is_ours(h):
                marked.append(n)
            elif "solance-mark" in read_text(h):
                unmarked.append(n)
    return marked, unmarked


def has_proc_receive(path):
    """True when the repo's own hooks folder holds an executable proc-receive hook."""
    code, out, _ = run("git", "-C", path, "rev-parse", "--git-common-dir")
    if code != 0:
        return False
    h = os.path.join(os.path.abspath(os.path.join(path, out)), "hooks", "proc-receive")
    return os.path.isfile(h) and os.access(h, os.X_OK)


def inspect(path, hooks_dir):
    ident = house_identity.identify(path)
    value, scope, where = hooks_path_info(path)
    marked, unmarked = old_hook_copies(path)
    if value is None:
        cover = "not covered: core.hooksPath not set"
    elif scope == "global" and same_dir(value, hooks_dir):
        cover = "covered"
    elif scope == "global":
        cover = "not covered: another global core.hooksPath"
    else:
        cover = "not covered: %s core.hooksPath override" % scope
    return {"path": path, "state": ident["state"], "house": ident["enforce"],
            "reason": ident["reason"], "unknown_urls": ident["unknown"],
            "hooks_path": value, "hooks_path_scope": scope, "hooks_path_file": where,
            "coverage": cover, "notice": house_identity.has_notice(path),
            "old_marked_hooks": marked, "old_unmarked_hooks": unmarked,
            "proc_receive": has_proc_receive(path)}


def build_report(roots, hooks_dir):
    found, problems, notes = find_checkouts(roots)
    paths = dict(found)
    for p in list(found.values()):
        for w in linked_worktrees(p):
            paths.setdefault(os.path.realpath(w), w)
    rows, unreadable = [], list(problems)
    for real in sorted(paths):
        try:
            rows.append(inspect(paths[real], hooks_dir))
        except Exception as e:  # one broken checkout never hides the rest
            unreadable.append("unreadable: %s (%s)" % (paths[real], e))
    return {"hooks_dir": hooks_dir, "checkouts": rows, "unreadable": unreadable, "excluded": notes}


def global_includes():
    """The global config's include / includeIf entries (["key value", ...]), or None when git cannot answer.
    Conditional includes apply per checkout, so one read cannot see every hooksPath they might set."""
    # no scope flag, run outside any repo: git reads every non-repo level it would use (system, the
    # XDG ~/.config/git/config and ~/.gitconfig), so an include in any of them is seen
    home = os.path.expanduser("~")
    xdg = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config"), "git", "config")
    for f in (os.environ.get("GIT_CONFIG_GLOBAL") or os.path.join(home, ".gitconfig"), xdg):
        if os.path.exists(f) and not os.access(f, os.R_OK):
            return None   # git skips an unreadable user config silently; cannot tell, so setup stops
    env = {k: v for k, v in os.environ.items()
           if k not in ("GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT") and not k.startswith("GIT_CONFIG_KEY_")
           and not k.startswith("GIT_CONFIG_VALUE_")}
    env["GIT_DIR"] = os.devnull
    r = subprocess.run(["git", "-C", home, "-c", "safe.directory=*", "config",
                        "--show-origin", "--get-regexp", r"^include(if\..*)?\.path$"],
                       capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL, env=env)
    if r.returncode == 1 and not r.stderr.strip():
        return []
    if r.returncode != 0:
        return None   # a warning (an unreadable file) or any other error: cannot tell, so setup stops
    return [l for l in r.stdout.splitlines() if l.strip()]


IDENTITY_HEAD = "house_identity.py - is this checkout a House"
DISPATCHER_MARKER = re.compile(r"# ship-rail global sign dispatcher v\d+")


def upgradable(path, text):
    """True when `path` is an older copy of a file setup writes (ours by marker, never newer than `text`)."""
    try:
        head = [l.strip() for l in read_text(path).splitlines()[:4]]
    except OSError:
        return False
    new_head = [l.strip() for l in text.splitlines()[:4]]
    if any(h.startswith(IDENTITY_HEAD) for h in head):
        return any(h.startswith(IDENTITY_HEAD) for h in new_head)
    old_v = install_sign_hook.hook_version(path)
    if old_v is not None:  # a ship-rail sign hook: upgrade only to the same or a higher version
        m = [install_sign_hook.MARKER_RE.fullmatch(h) for h in new_head]
        new_v = next((int(x.group(1) or 1) for x in m if x), None)
        return new_v is not None and old_v <= new_v
    old_d = [DISPATCHER_MARKER.fullmatch(h) for h in head]
    new_d = [DISPATCHER_MARKER.fullmatch(h) for h in new_head]
    if any(old_d) and any(new_d):
        ver = lambda ms: int(next(x for x in ms if x).group(0).rsplit("v", 1)[1])
        return ver(old_d) <= ver(new_d)
    return False


def preflight_stops(report, current_global, origin="", upgrade=False):
    stops = []
    inc = global_includes()
    if inc is None:
        stops.append("cannot read the global git config's include lines; nothing changed")
    elif inc:
        stops.append("the global git config includes other files (%s); an include can set core.hooksPath "
                     "per checkout, which one check cannot follow; move those settings into the global "
                     "config or remove the include first; nothing changed" % "; ".join(inc))
    if current_global is not None and not same_dir(current_global, report["hooks_dir"]):
        stops.append("a global core.hooksPath is already set (%s, from %s); nothing changed"
                     % (current_global, origin or "the global git config"))
    for path, (text, _) in expected_files(report["hooks_dir"]).items():
        if os.path.islink(path):
            stops.append("%s is a symbolic link; setup will not write through it" % path)
        elif os.path.lexists(path):
            try:
                same = read_text(path) == text
            except OSError:
                same = False
            if not same and not (upgrade and upgradable(path, text)):
                stops.append("%s already exists with other content; setup will not overwrite it%s" % (
                    path, "" if not upgrade else " (not a recognised older copy of ours)"))
    for r in report["checkouts"]:
        if r["proc_receive"] and r["hooks_path"] is None:
            stops.append("%s has its own proc-receive hook; the global folder has no proc-receive "
                         "(it would stop running); remove or move it first" % r["path"])
        if r["house"] and r["old_unmarked_hooks"]:
            stops.append("older unmarked hook(s) %s in House checkout %s; remove them first" % (
                "/".join(r["old_unmarked_hooks"]), r["path"]))
    return stops


PROBE = "zz_preflight_probe.py"


def tree_hashes(top, skip=()):
    """{relative path: sha256} of every file in the working tree (not .git), minus the skipped names."""
    out = {}
    for cur, dirs, files in os.walk(top):
        dirs[:] = [d for d in dirs if d != ".git"]
        for f in files:
            path = os.path.join(cur, f)
            rel = os.path.relpath(path, top)
            if rel in skip:
                continue
            try:
                if os.path.islink(path):
                    out[rel] = "link:" + os.readlink(path)
                else:
                    with open(path, "rb") as fh:
                        out[rel] = hashlib.sha256(fh.read()).hexdigest()
            except OSError as e:
                out[rel] = "unreadable:%s" % e
    return out


def commit_try(clone, msg):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_DIR") and k != "GIT_INDEX_FILE"}
    r = subprocess.run(["git", "-C", clone, "-c", "core.hooksPath=" + os.path.join(clone, ".git", "hooks"),
                        "-c", "commit.gpgSign=false", "-c", "tag.gpgSign=false",
                        "-c", "user.name=preflight", "-c", "user.email=preflight@example.invalid",
                        "commit", "-q", "-m", msg], capture_output=True, text=True, errors="replace",
                       stdin=subprocess.DEVNULL, env=env)
    return r.returncode, (r.stderr or r.stdout).strip().splitlines()[:1]


def refused_commit_problem(path):
    """None, or one sentence, after trying the hooks setup writes on a throwaway clone of a House checkout.

    Stages one new code file in the clone, then (1) a commit the message hook refuses must leave every
    other working-tree file byte-identical, and (2) a clean commit must go through. Shortcut: the clone
    holds the committed files only (not the checkout's uncommitted ones), so this proves the hooks do not
    stamp or refuse over older unsigned history, not over this checkout's loose files."""
    tmp = tempfile.mkdtemp(prefix="sign-preflight-")
    try:
        clone = os.path.join(tmp, "clone")
        code, _, err = run("git", "clone", "-q", "--shared", path, clone)
        if code != 0:
            return "cannot clone %s for the refused-commit check: %s" % (path, err.splitlines()[0] if err else "git failed")
        for rel in (house_identity.NOTICE_FILE, "info/solance-mark"):
            code, out, _ = run("git", "-C", path, "rev-parse", "--git-path", rel)
            src = os.path.join(path, out) if code == 0 and out else None
            if src and os.path.isfile(src):
                dest = os.path.join(clone, ".git", rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copyfile(src, dest)
        hdir = os.path.join(clone, ".git", "hooks")
        os.makedirs(hdir, exist_ok=True)
        for name, text in install_sign_hook.expected_hooks().items():
            h = os.path.join(hdir, name)
            with open(h, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            os.chmod(h, 0o755)
        before = tree_hashes(clone, skip=(PROBE,))
        with open(os.path.join(clone, PROBE), "w", encoding="utf-8") as f:
            f.write("probe = 1\n")
        code, _, err = run("git", "-C", clone, "add", "-f", "--", PROBE)  # -f: the probe lives only in this throwaway clone; a repo ignoring *.py must not block it
        if code != 0:
            return "cannot stage the probe in the clone of %s: %s" % (path, err)
        code, why = commit_try(clone, "preflight: the signature check")  # the message hook refuses this one
        if code == 0:
            return "%s: a commit that should be refused went through" % path
        after = tree_hashes(clone, skip=(PROBE,))
        moved = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        if moved:
            return "%s: a refused commit changed %d working-tree file(s) nobody staged (%s)" % (
                path, len(moved), ", ".join(moved[:5]))
        code, why = commit_try(clone, "preflight")
        if code != 0:
            return "%s: a plain commit would be refused: %s" % (path, " ".join(why) or "exit %d" % code)
        after = tree_hashes(clone, skip=(PROBE,))
        moved = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        if moved:
            return "%s: a commit changed %d working-tree file(s) nobody staged (%s)" % (
                path, len(moved), ", ".join(moved[:5]))
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def hook_simulation_stops(report):
    """One stop per House checkout with a saved notice whose throwaway clone shows the hooks stamping or refusing."""
    stops = []
    for r in report["checkouts"]:
        if r["house"] and r["notice"]:
            try:
                why = refused_commit_problem(r["path"])
            except Exception as e:  # never pass a checkout we could not test
                why = "%s: the refused-commit check failed to run (%s)" % (r["path"], e)
            if why:
                stops.append("refused-commit check: " + why)
    return stops


def render(report):
    lines = ["Coverage report (hooks folder %s)" % report["hooks_dir"], ""]
    for r in report["checkouts"]:
        lines.append("%s" % r["path"])
        lines.append("  identity: %s (%s)%s" % (r["state"], r["reason"],
                     "; unknown URL form: " + ", ".join(r["unknown_urls"]) if r["unknown_urls"] else ""))
        lines.append("  hooks: %s%s" % (r["coverage"], (" [%s -> %s, %s]" % (
            r["hooks_path_scope"], r["hooks_path"], r["hooks_path_file"])) if r["hooks_path"] is not None else ""))
        lines.append("  notice saved: %s" % ("yes" if r["notice"] else "no"))
        if r["proc_receive"]:
            lines.append("  own proc-receive hook (activation stops while no hooksPath override)")
        if r["old_marked_hooks"]:
            lines.append("  old sign-hook copies (skipped by the dispatcher): " + ", ".join(r["old_marked_hooks"]))
        if r["old_unmarked_hooks"]:
            lines.append("  OLDER UNMARKED hooks (activation stops): " + ", ".join(r["old_unmarked_hooks"]))
    house = [r for r in report["checkouts"] if r["house"]]
    lines += ["", "%d checkouts, %d House, %d House without a saved notice (their next commit "
              "would be refused until one is saved)" % (
                  len(report["checkouts"]), len(house), sum(1 for r in house if not r["notice"]))]
    for key, label in (("mixed", "mixed URLs"), ("unresolved-no-remote", "unresolved, no remote"),
                       ("unresolved-read-error", "unresolved, remote unreadable")):
        names = [r["path"] for r in report["checkouts"] if r["state"] == key]
        if names:
            lines.append("%s: %s" % (label, ", ".join(names)))
    over = [r["path"] for r in report["checkouts"]
            if r["hooks_path_scope"] in ("local", "worktree") and r["hooks_path"] is not None]
    if over:
        lines.append("local/worktree core.hooksPath overrides (git never reaches the global folder): "
                     + ", ".join(over))
    lines += report["unreadable"] + report["excluded"]
    return "\n".join(lines)


# ---- commands ---------------------------------------------------------------------------

def write_folder(hooks_dir):
    for path, (text, execu) in expected_files(hooks_dir).items():
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        mode = os.stat(path).st_mode
        os.chmod(path, mode | (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH if execu else 0))


def cmd_report(args):
    rep = build_report(args.root or DEFAULT_ROOTS, args.dir)
    print(json.dumps(rep, indent=1) if args.json else render(rep))
    return 0


def cmd_setup(args):
    cur, origin, err = global_hooks_info()
    if err:
        print("cannot read the global git config: " + err, file=sys.stderr)
        return 2
    rep = build_report(args.root or DEFAULT_ROOTS, args.dir)
    print(render(rep))
    stops = preflight_stops(rep, cur, origin, args.upgrade)
    if not stops:
        stops = hook_simulation_stops(rep)
    for s in stops:
        print("STOP: " + s, file=sys.stderr)
    if stops:
        return 2
    replaced = [p for p, (t, _) in expected_files(args.dir).items()
                if args.upgrade and os.path.isfile(p) and read_text(p) != t]
    for p in replaced:
        print("will upgrade (older copy of ours): " + p)
    if not args.apply:
        print("\nPreflight clean. Nothing written: rerun with --apply to switch on.")
        return 0
    write_folder(args.dir)
    code, _, err = run("git", "config", "--global", "core.hooksPath", args.dir)
    if code != 0:
        print("could not set the global core.hooksPath: " + err, file=sys.stderr)
        return 2
    print("switched on: global core.hooksPath = %s. Undo: global_sign_hook.py rollback" % args.dir)
    return 0


def cmd_rollback(args):
    """One action: unset the global core.hooksPath when it points at our folder. The folder stays."""
    cur, origin, err = global_hooks_info()
    if err:
        print("cannot read the global git config: " + err, file=sys.stderr)
        return 2
    if cur is None:
        print("nothing to roll back: global core.hooksPath is not set")
        return 0
    if not same_dir(cur, args.dir):
        print("refused: global core.hooksPath is %s, not %s; left alone" % (cur, args.dir),
              file=sys.stderr)
        return 2
    code, _, err = run("git", "config", "--global", "--unset", "core.hooksPath")
    left, origin2, err2 = global_hooks_info()
    if err2 or left is not None:
        print("could not roll back: core.hooksPath is still %s%s; remove it from %s" % (
            left, " (read error: %s)" % err2 if err2 else "",
            origin2 or origin or "the global git config"), file=sys.stderr)
        return 2
    print("rolled back: global core.hooksPath is not set. Every repo's own hooks are untouched.")
    return 0


def cmd_check(args):
    cur, err = global_hooks_path()
    bad = folder_problems(args.dir)
    if cur is None or not same_dir(cur, args.dir):
        bad.append("global core.hooksPath is %s" % (cur if cur is not None else "not set"))
    for b in bad:
        print(b)
    if not bad:
        print("installed: %s" % args.dir)
    return 1 if bad else 0


def is_ours_file(path):
    """True when the file is a regular file carrying a header marker our generator writes."""
    if os.path.islink(path) or not os.path.isfile(path):
        return False
    try:
        head = [l.strip() for l in read_text(path).splitlines()[:4]]
    except OSError:
        return False
    return (any(IDENTITY_HEAD in h for h in head)
            or any(DISPATCHER_MARKER.fullmatch(h) for h in head)
            or install_sign_hook.hook_version(path) is not None)


def foreign_in_folder(hooks_dir):
    """Paths in the folder that are not a file setup writes, or lack our marker line.

    Allowed extras: lib/__pycache__ and its regular house_identity.*.pyc files (CPython writes
    them after the first hook run). Unreadable or unexpected directories are flagged."""
    expected = set(expected_files(hooks_dir))
    ok_dirs = {hooks_dir}
    for e in expected:
        d = os.path.dirname(e)
        while len(d) >= len(hooks_dir):
            ok_dirs.add(d)
            d = os.path.dirname(d)
    pyc_dir = os.path.join(hooks_dir, "lib", "__pycache__")
    odd = []

    def on_error(err):
        odd.append(getattr(err, "filename", None) or hooks_dir)

    for cur, dirs, files in os.walk(hooks_dir, onerror=on_error):
        for d in dirs:
            full = os.path.join(cur, d)
            if os.path.islink(full) or (full not in ok_dirs and full != pyc_dir):
                odd.append(full)
        for f in files:
            full = os.path.join(cur, f)
            if cur == pyc_dir:
                if (os.path.islink(full) or not os.path.isfile(full)
                        or not re.fullmatch(r"house_identity\..+\.pyc", f)):
                    odd.append(full)
            elif full not in expected or not is_ours_file(full):
                odd.append(full)
    return sorted(set(odd))


def cmd_update(args):
    D = args.dir.rstrip(os.sep)
    cur, err = global_hooks_path()
    if err:
        print("cannot read the global git config: " + err, file=sys.stderr)
        return 2
    if cur is None or not same_dir(cur, D):
        print("refused: global core.hooksPath is %s, not %s; nothing changed" % (
            cur if cur is not None else "not set", D), file=sys.stderr)
        return 2
    if os.path.islink(D) or not os.path.isdir(D):
        print("refused: %s is not a plain folder; nothing changed" % D, file=sys.stderr)
        return 2
    odd = foreign_in_folder(D)
    if odd:
        print("refused: not ours (not a file setup writes, or no marker line): %s; nothing changed"
              % ", ".join(odd), file=sys.stderr)
        return 2
    changed = 0
    for path, (text, execu) in expected_files(D).items():
        try:
            same = read_text(path) == text and (not execu or os.access(path, os.X_OK))
        except OSError:
            same = False
        changed += 0 if same else 1
    if not changed:
        print("already current")
        return 0
    new = None
    old = "%s.old-%d-%d" % (D, time.time_ns(), os.getpid())
    moved = False
    try:
        new = tempfile.mkdtemp(prefix=os.path.basename(D) + ".new-", dir=os.path.dirname(D))
        os.chmod(new, 0o755)
        write_folder(new)
        bad = folder_problems(new)
        if bad:
            raise RuntimeError("fresh folder failed its check: " + "; ".join(bad))
        os.rename(D, old)
        moved = True
        os.rename(new, D)
        bad = folder_problems(D)
        if bad:
            raise RuntimeError("check failed after the swap: " + "; ".join(bad))
    except Exception as e:
        if moved:
            if os.path.lexists(D):
                shutil.rmtree(D, ignore_errors=True)
            os.rename(old, D)
        if new:
            shutil.rmtree(new, ignore_errors=True)
        print("refused: update failed (%s); %s" % (e, "old folder restored" if moved else "nothing changed"), file=sys.stderr)
        return 2
    shutil.rmtree(old, ignore_errors=True)
    print("updated: %d files changed" % changed)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="global_sign_hook.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("report", cmd_report), ("setup", cmd_setup),
                     ("rollback", cmd_rollback), ("check", cmd_check),
                     ("update", cmd_update)):
        p = sub.add_parser(name)
        p.add_argument("--dir", default=DEFAULT_HOOKS_DIR)
        p.set_defaults(fn=fn)
        if name in ("report", "setup"):
            p.add_argument("--root", action="append")
        if name == "report":
            p.add_argument("--json", action="store_true")
        if name == "setup":
            p.add_argument("--apply", action="store_true")
            p.add_argument("--upgrade", action="store_true")
    args = ap.parse_args(argv)
    args.dir = os.path.abspath(os.path.expanduser(args.dir))
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
