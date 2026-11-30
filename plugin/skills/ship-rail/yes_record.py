#!/usr/bin/env python3
# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# solance-house — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""yes_record: where the owner's publish-yes lives for one release, and whether it is there.

One resolver shared by publish_gate.py (step publish-yes) and the printed recording
command, so the gate, the hook and the writer can never read different files
(the yes lives in the DEVLOG of the repo it approves).

Where the yes is read from, for the release repo root R (`git rev-parse --show-toplevel`):
  1. The index is --config, else $WORK_MAP_CONFIG, else work-map.json in the workspace set in ~/.config/build-kit/settings.json (none without one).
     Key "ships", relative paths against the config's folder. No work-map.json inside the release repo is ever read
     (content in the repo must not choose where its own approval is read from), and the caller's working directory
     plays no part, so the same release resolves to the same file from any directory.
     A config named by --config or $WORK_MAP_CONFIG that is missing, unreadable or without a "ships" list refuses.
  2. The ONE "ships" entry that lies inside R, matched by PATH PREFIX (never by folder name: a folder-name match
     sends a yes into another repo's DEVLOG). Exactly one: that file. None (or no index file): R/DEVLOG.md.
     Two or more: refused. A mapped file that cannot be read: refused.
  3. Target mismatch: the full identity (host/owner/repo) of the repo named by `gh --repo` or by the push remote must
     equal the identity R's own origin pushes to; a different owner or host with the same repo name is a different repo.
     When either identity cannot be told, refused.
  4. The resolved file must not be tracked by git and must be ignored (a fresh checkout's own R/DEVLOG.md is the one
     exception: the printed recording command first adds it to .git/info/exclude), else refused.
The whole-line yes match is unchanged: `- <date> · session: <id> · project: <P> · publish-yes <repo> <tag> ·
yes: <owner_name> (<HH:MM> "<words>")[ · note]`, with repo and tag as whole words. Anything else refuses and prints the
recording command for the resolved file (deny by default).

SHIP_RAIL_DECISIONS is a TEST-ONLY override that names the one file to read; ship-rail never sets it, and only
publish_gate.py honours it (the hook does not). Python 3.9+, standard library only.
"""
import glob
import json
import os
import re
import shlex
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kit_settings  # noqa: E402  (the one settings file: ~/.config/build-kit/settings.json)

EXCLUDE_LINE = "DEVLOG.md"


class Refused(Exception):
    """The yes cannot be located safely; the message says why."""


class NeedsExclude(Refused):
    """The resolved file is a fresh checkout's own DEVLOG.md that git would still show: it is not a safe yes file
    until DEVLOG.md is in .git/info/exclude. .path is that file (the recording command fixes it first)."""

    def __init__(self, path):
        super().__init__("%s is not ignored by git yet; add DEVLOG.md to .git/info/exclude first" % path)
        self.path = path


def yes_pattern(name, tag):
    """One whole line in the shape work-map ships.py yes writes (name, (HH:MM "words"), optional note)."""
    return re.compile(r'^\s*-\s+\d{4}-\d{2}-\d{2} · session: [^·\r\n]+ · project: [^·\r\n]+ · publish-yes '
                      + re.escape(name) + ' ' + re.escape(tag)
                      + r' · yes: ' + re.escape(kit_settings.owner_name()) + r' \((?:[01]\d|2[0-3]):[0-5]\d "[^"\r\n]+"\)(?: · [^\r\n]+)?\s*$')


def approved(record, name, tag):
    pat = yes_pattern(name, tag)
    return any(pat.match(l) for l in record.splitlines())


def _git(root, *args):
    return subprocess.run(["git", "-C", root] + list(args), capture_output=True, text=True)


def repo_root(path):
    """The release repo root for a directory, or '' when it is not in a git checkout."""
    r = subprocess.run(["git", "-C", path or ".", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def name_from_url(url):
    m = re.search(r"[/:]([^/:]+?)(?:\.git)?/?$", url.strip())
    return m.group(1) if m else ""


def identity_from_url(url):
    """Normalised host/owner/repo of a git address ('' when it cannot be told). A local path is its real path."""
    u = url.strip()
    if u.startswith("file://"):
        u = u[7:]
    if u.startswith(("/", ".", "~")):
        return os.path.realpath(os.path.expanduser(u))
    m = (re.fullmatch(r"[a-z][a-z0-9+.-]*://(?:[^@/]*@)?([^/:]+)(?::\d+)?/(.+?)(?:\.git)?/?", u, re.I)
         or re.fullmatch(r"(?:[^@/:]+@)?([^/:@]+):(?!//)(.+?)(?:\.git)?/?", u))
    return (m.group(1).lower() + "/" + m.group(2)) if m else ""


def remote_identity(root, remote=None):
    """Identity of where a push to <remote> really goes (pushurl / pushInsteadOf applied; default origin).
    '' when the remote is unknown or its push addresses name different repos."""
    if remote and ("/" in remote or ":" in remote):
        return identity_from_url(remote)
    r = _git(root, "remote", "get-url", "--push", "--all", remote or "origin")
    urls = [u for u in r.stdout.splitlines() if u.strip()] if r.returncode == 0 else []
    ids = {identity_from_url(u) for u in urls}
    return ids.pop() if urls and len(ids) == 1 and "" not in ids else ""


def gh_identity(ghrepo):
    """Identity of a `gh --repo` value: OWNER/REPO (host from GH_HOST, else github.com), HOST/OWNER/REPO or a URL."""
    g = (ghrepo or "").strip()
    if "://" in g or g.startswith("git@"):
        return identity_from_url(g)
    parts = g.strip("/").split("/")
    if len(parts) == 2 and all(parts):
        return (os.environ.get("GH_HOST") or "github.com").lower() + "/" + "/".join(parts)
    if len(parts) == 3 and all(parts):
        return parts[0].lower() + "/" + "/".join(parts[1:])
    return ""


def gh_default_identity(root):
    """Identity gh would use for a `gh release` with no --repo, or '' when it cannot be told for certain.
    gh picks its default repo from its own rules (a `gh repo set-default` choice, else remotes by name), not from
    origin, so it is trusted only when it cannot differ: no gh-resolved setting, and EVERY remote (fetch and push
    address) names one and the same repo."""
    if _git(root, "config", "--get-regexp", r"^remote\..*\.gh-resolved$").stdout.strip():
        return ""
    names = _git(root, "remote").stdout.split()
    ids = set()
    for n in names:
        for flag in ([], ["--push", "--all"]):
            r = _git(root, "remote", "get-url", *flag, n)
            urls = [u for u in r.stdout.splitlines() if u.strip()] if r.returncode == 0 else []
            if not urls:
                return ""
            ids |= {identity_from_url(u) for u in urls}
    return ids.pop() if len(ids) == 1 and "" not in ids else ""


def remote_name(root, remote=None):
    """Repository name behind a remote (default origin), from the address git really PUSHES to
    (pushurl / pushInsteadOf applied). A URL or path given directly is read as is. '' when it cannot be told
    (no such remote, or several push addresses that name different repos)."""
    if remote and ("/" in remote or ":" in remote):
        return name_from_url(remote)
    r = _git(root, "remote", "get-url", "--push", "--all", remote or "origin")
    urls = [u for u in r.stdout.splitlines() if u.strip()] if r.returncode == 0 else []
    names = {name_from_url(u) for u in urls}
    return names.pop() if len(urls) >= 1 and len(names) == 1 else ""


def _config_path(config, root):
    """(path or None, explicit?). Explicit = named by --config or $WORK_MAP_CONFIG."""
    if config:
        return config, True
    env = os.environ.get("WORK_MAP_CONFIG")
    if env:
        return env, True
    # No index is ever read from inside the release repo: a work-map.json committed there could steer the read.
    house = kit_settings.work_map_config()  # set by the workspace key; none without one
    return (house, False) if house and os.path.isfile(house) else (None, False)


def ship_files(config):
    """The "ships" entries of a work-map config as absolute paths (globs expanded, like ships.py)."""
    try:
        with open(config, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, UnicodeError, ValueError) as exc:
        raise Refused("the work-map index %s is unreadable or not valid JSON: %s" % (config, exc))
    vals = cfg.get("ships") if isinstance(cfg, dict) else None
    vals = [vals] if isinstance(vals, str) else vals
    if not isinstance(vals, list) or not all(isinstance(v, str) for v in vals):
        raise Refused("the work-map index %s has no \"ships\" list of paths" % config)
    base = os.path.dirname(os.path.abspath(config))
    out = []
    for v in vals:
        full = v if os.path.isabs(v) else os.path.join(base, v)
        out += sorted(glob.glob(full, recursive=True)) if glob.has_magic(v) else [os.path.normpath(full)]
    return list(dict.fromkeys(out))


def _inside(path, root):
    real, rr = os.path.realpath(path), os.path.realpath(root)
    try:
        return real != rr and os.path.commonpath([real, rr]) == rr
    except ValueError:
        return False


def resolve(root, config=None, target_identity=None, target_name=None, allow_fresh=False,
            allow_tracked=False):
    """The DEVLOG that holds (or will hold) the yes for the release repo at root. Raises Refused.
    target_identity (host/owner/repo of the repo being published) must equal root's own origin push identity;
    target_name alone (no owner known) must equal the repo name root pushes to.
    A fresh DEVLOG.md that git would still show raises NeedsExclude unless allow_fresh (only the writer and the
    migration, which add the exclude line themselves, pass it): a reader never accepts a yes git could stage.
    allow_tracked (publish_gate's test-receipt step only) skips the destination check: a test receipt may live in a
    tracked or fresh DEVLOG, a yes never may."""
    if not root or not os.path.isdir(root):
        raise Refused("no release repo root (not inside a git checkout)")
    if target_identity:
        own = remote_identity(root)
        if not own:
            raise Refused("cannot tell where origin of %s pushes to, so the approval cannot be tied to %s"
                          % (root, target_identity))
        if own != target_identity:
            raise Refused("target mismatch: this command publishes %s but the repo at %s pushes to %s"
                          % (target_identity, root, own))
    elif target_name:
        own = remote_name(root)
        if not own:
            raise Refused("cannot tell where origin of %s pushes to, so the approval cannot be tied to %s"
                          % (root, target_name))
        if own != target_name:
            raise Refused("target mismatch: this command publishes %s but the repo at %s pushes to %s"
                          % (target_name, root, own))
    cfg, explicit = _config_path(config, root)
    if cfg is not None and not os.path.isfile(cfg):
        if explicit:
            raise Refused("the work-map index %s does not exist" % cfg)
        cfg = None
    matches = [f for f in ship_files(cfg) if _inside(f, root)] if cfg else []
    if len(matches) > 1:
        raise Refused("the work-map index lists %d ships files inside %s (%s); keep one"
                      % (len(matches), root, ", ".join(matches)))
    path = matches[0] if matches else os.path.join(root, "DEVLOG.md")
    if allow_tracked:
        if not _inside(path, root):
            raise Refused("%s resolves outside the release repo %s" % (path, root))
        return os.path.realpath(path)
    if check_destination(root, path) and not allow_fresh:
        raise NeedsExclude(path)
    return os.path.realpath(path)


def exclude_file(root):
    r = _git(root, "rev-parse", "--git-path", "info/exclude")
    if r.returncode != 0 or not r.stdout.strip():
        return ""
    p = r.stdout.strip()
    return p if os.path.isabs(p) else os.path.join(root, p)


def check_destination(root, path):
    """Refuse a yes file that git would carry. True when path is root's own fresh DEVLOG.md that still needs its
    exclude line; False when it is already ignored. Raises Refused when tracked, or not ignored anywhere else."""
    real = os.path.realpath(path)                 # ships.py writes to the symlink's target, so judge the target
    realroot = os.path.realpath(root)
    if not _inside(real, realroot):
        raise Refused("%s resolves to %s, outside the release repo %s" % (path, real, realroot))
    parent = os.path.dirname(real)
    top = (repo_root(parent) if os.path.isdir(parent) else "") or root
    rel = os.path.relpath(real, os.path.realpath(top))
    if _git(top, "ls-files", "--error-unmatch", rel).returncode == 0:
        raise Refused("%s is tracked by git in %s, so a yes written there would be published; untrack it first"
                      % (rel, top))
    if _git(top, "check-ignore", "-q", rel).returncode == 0:
        return False
    if os.path.realpath(top) == os.path.realpath(root) and rel == "DEVLOG.md":
        return True
    raise Refused("%s is not ignored by git in %s; add it to .git/info/exclude before a yes goes there" % (rel, top))


def needs_exclude(root, path):
    """True when path is root's own DEVLOG.md and git would show it (not ignored, not tracked): the fresh-checkout case."""
    try:
        return check_destination(root, path)
    except Refused:
        return False


def ensure_excluded(root):
    """Add DEVLOG.md to root's .git/info/exclude (idempotent). Returns the exclude file path."""
    ex = exclude_file(root)
    if not ex:
        raise Refused("cannot find %s/.git/info/exclude" % root)
    os.makedirs(os.path.dirname(ex), exist_ok=True)
    text = open(ex, encoding="utf-8").read() if os.path.exists(ex) else ""
    if EXCLUDE_LINE not in text.splitlines():
        with open(ex, "a", encoding="utf-8") as fh:
            fh.write(("" if text == "" or text.endswith("\n") else "\n") + EXCLUDE_LINE + "\n")
    return ex


def record_cmd(repo, tag, devlog, root=None):
    """The command that records the yes in the resolved file. A fresh checkout's first line makes DEVLOG.md local-only."""
    cmd = ('python3 %s yes --project %s --tag %s --who %s --time HH:MM --words "<their words>" --file %s'
           % (kit_settings.ships_py(), repo, tag, shlex.quote(kit_settings.owner_name()), shlex.quote(devlog)))
    if root and needs_exclude(root, devlog):
        cmd = "python3 %s exclude %s && %s" % (os.path.abspath(__file__), shlex.quote(root), cmd)
    return cmd


def check_yes(root, name, tag, config=None, target_identity=None, target_name=None, override_file=None):
    """(ok, devlog path or None, message). ok only when the whole-line yes for name+tag is in the resolved file."""
    try:
        path = override_file or resolve(root, config=config, target_identity=target_identity, target_name=target_name)
    except NeedsExclude as exc:
        return False, exc.path, "refused: %s" % exc
    except Refused as exc:
        return False, None, "refused: %s" % exc
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            record = fh.read()
    except OSError as exc:
        return False, path, "can't read %s: %s" % (path, exc)
    if approved(record, name, tag):
        return True, path, "publish-yes %s %s found in %s" % (name, tag, path)
    anchor = "<!-- work-map: newest first -->"
    anchors = [line for line in record.splitlines() if line.strip() == anchor]
    hint = ""
    if not anchors:
        hint = " (add `%s` to %s before running ships.py yes)" % (anchor, path)
    elif len(anchors) > 1:
        hint = " (%s has %d `%s` anchor lines; keep exactly one)" % (path, len(anchors), anchor)
    return False, path, "no yes line `publish-yes %s %s` in %s%s" % (name, tag, path, hint)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) >= 2 and argv[0] == "exclude":
        print(ensure_excluded(argv[1]))
        return 0
    if len(argv) >= 1 and argv[0] == "path":
        root = repo_root(argv[1] if len(argv) > 1 else ".")
        try:
            print(resolve(root))
        except Refused as exc:
            print("refused: %s" % exc, file=sys.stderr)
            return 2
        return 0
    print("usage: yes_record.py path [dir] | exclude <repo-root>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
