# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# solance-house — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""house_identity.py - is this checkout a House (SolanceLab) repo? Stdlib only.

Shared by the global dispatcher (copied into <hooks dir>/lib/) and the coverage report.

identify(repo) returns a dict:
  enforce   True when the House check must run
  state     house | mixed | other | notice-only | unresolved-no-remote | unresolved-read-error
  reason    one plain line
  unknown   URLs that mention SolanceLab but are in a form the matcher does not know
Four lookup outcomes (DECISIONS one-global-sign-hook, plan 23 Nov):
  remote read, a URL matches   -> enforce (state "mixed" when other URLs do not match)
  remote read, none match      -> pass through
  no remote / unreadable, saved notice   -> enforce (known House checkout)
  no remote / unreadable, no notice      -> pass through, listed as unresolved
"""
import os
import re
import subprocess

_NAME = r"([A-Za-z0-9._-]+?)(?:\.git)?"
NOTICE_FILE = "info/solance-mark-notice"
OWNER = "SolanceLab"
_FORMS = (re.compile(r"https://github\.com/%s/%s" % (re.escape(OWNER), _NAME)),
          re.compile(r"git@github\.com:%s/%s" % (re.escape(OWNER), _NAME)))


def match_url(url):
    """Repo name when url is a SolanceLab GitHub URL (HTTPS or SCP form), else None."""
    for rx in _FORMS:
        m = rx.fullmatch(url.strip())
        if m and m.group(1) not in (".", ".."):
            return m.group(1)
    return None


def redact(url):
    """The URL with any user:password@ part removed, safe to print."""
    return re.sub(r"^([A-Za-z][A-Za-z0-9+.-]*://)(?!git@)[^/@]*@", r"\1", url.strip())


def _git(repo, *args):
    r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True,
                       errors="replace", stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout, r.stderr


def remote_urls(repo):
    """(status, urls): status is ok, none (no remote) or error (git could not read them).

    Reads origin; with no origin, every remote. get-url applies insteadOf rewrites,
    for fetch and for push (same as publish_gate.check_origin)."""
    code, out, _ = _git(repo, "remote")
    if code != 0:
        return "error", []
    names = out.split()
    if not names:
        return "none", []
    if "origin" in names:
        names = ["origin"]
    urls = []
    for n in names:
        for extra in ((), ("--push",)):
            code, out, _ = _git(repo, "remote", "get-url", *extra, "--all", n)
            if code != 0:
                return "error", []
            urls += [u.strip() for u in out.splitlines() if u.strip()]
    return "ok", urls


def notice_path(repo):
    code, out, _ = _git(repo, "rev-parse", "--git-path", NOTICE_FILE)
    if code != 0 or not out.strip():
        return None
    return os.path.join(repo, out.strip())


def has_notice(repo):
    p = notice_path(repo)
    try:
        with open(p, encoding="utf-8") as f:
            return bool(f.read().strip())
    except (OSError, TypeError):
        return False


def identify(repo):
    status, urls = remote_urls(repo)
    notice = has_notice(repo)
    if status == "ok":
        hits = [u for u in urls if match_url(u)]
        unknown = sorted({redact(u) for u in urls if not match_url(u) and OWNER.lower() in u.lower()})
        if hits:
            mixed = len(hits) != len(urls)
            return {"enforce": True, "state": "mixed" if mixed else "house", "unknown": unknown,
                    "reason": "remote matches %s%s" % (OWNER, " (some URLs do not)" if mixed else "")}
        return {"enforce": False, "state": "other", "unknown": unknown,
                "reason": "remote is not %s" % OWNER}
    why = "no remote" if status == "none" else "git could not read the remotes"
    if notice:
        return {"enforce": True, "state": "notice-only", "unknown": [],
                "reason": "%s, but a notice is saved: a known House checkout" % why}
    return {"enforce": False,
            "state": "unresolved-no-remote" if status == "none" else "unresolved-read-error",
            "unknown": [], "reason": "%s and no saved notice: identity unresolved" % why}
