# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""ajeg verify --ui — open each route of the running app at set screen sizes and report what a person would trip over.

No model is used. Playwright is an optional dependency: without it (or without a browser, or an app to open) the
check cannot run, which is never a pass. This module holds the settings, the findings rules and the browser driver;
verify.py decides when it runs and turns the result into an exit code.
"""
from __future__ import annotations

import fnmatch
import os
import re
import socket
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlsplit, urlunsplit

from .config import ConfigError
from .git_ops import is_git_repo
from .transcript import ReceiptError, atomic_write_bytes

# (width, height, label). 320 is the narrow reference: it is checked for horizontal overflow only.
OVERFLOW_TOLERANCE_PX = 1
MAX_ITEMS_PER_KIND = 20
NARROW_WIDTH = 320
ALLOWED_TOUCH_TARGETS = (24, 44)
VIEWPORTS: list[tuple[int, int, str]] = [
    (390, 844, "mobile"),
    (768, 1024, "tablet"),
    (1280, 800, "desktop"),
    (320, 640, "narrow"),
]
DEFAULT_TOUCH_TARGET = 44
TOUCH_WIDTHS = (390, 768, 1280)  # every primary size; the 320 reference is overflow-only

UI_EXTENSIONS = {
    ".html", ".htm", ".css", ".scss", ".sass", ".less", ".jsx", ".tsx", ".vue", ".svelte", ".astro",
    ".ejs", ".hbs", ".erb", ".njk", ".twig",
}

FINDING_KINDS = ("console_error", "page_error", "failed_request", "http_error", "redirect", "overflow", "small_touch_target")

# Runs inside the page. Returns scroll/viewport widths and the touch targets below the threshold.
_PAGE_SCRIPT = """
(threshold) => {
  const doc = document.documentElement;
  const out = {scrollWidth: Math.max(doc.scrollWidth, document.body ? document.body.scrollWidth : 0),
               viewportWidth: window.innerWidth, small: []};
  if (!threshold) return out;
  // A link is "inside running text" when words of its block, outside any link, are drawn on the same line.
  const onLinkLine = (a, node) => {
    const range = document.createRange();
    for (const m of node.nodeValue.matchAll(/[\\p{L}\\p{N}]+/gu)) {
      range.setStart(node, m.index);
      range.setEnd(node, m.index + m[0].length);
      for (const w of range.getClientRects())
        for (const l of a.getClientRects())
          if (Math.min(w.bottom, l.bottom) - Math.max(w.top, l.top) > Math.min(w.height, l.height) / 2) return true;
    }
    return false;
  };
  const inRunningText = (a) => {
    if (a.closest('nav, [role=navigation]')) return false;
    const blockOf = (node) => {
      while (node && getComputedStyle(node).display === 'inline') node = node.parentElement;
      return node;
    };
    const block = blockOf(a.parentElement);
    if (!block) return false;
    const walker = document.createTreeWalker(block, 4 /* NodeFilter.SHOW_TEXT */);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const parent = n.parentElement;
      if (parent.closest('a, button, script, style') || blockOf(parent) !== block) continue;
      if (getComputedStyle(parent).visibility !== 'hidden' && onLinkLine(a, n)) return true;
    }
    return false;
  };
  const sel = 'a[href], button, input:not([type=hidden]), select, textarea, summary, [role=button], [role=link], [role=tab], [role=menuitem], [tabindex]:not([tabindex="-1"])';
  for (const el of document.querySelectorAll(sel)) {
    if (el.disabled) continue;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') continue;
    if (el.tagName === 'A' && cs.display === 'inline' && inRunningText(el)) continue;  // links inside running text are exempt
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (Math.min(r.width, r.height) < threshold) {
      const label = (el.getAttribute('aria-label') || el.textContent || el.getAttribute('name') || '').trim().replace(/\\s+/g, ' ').slice(0, 40);
      out.small.push(el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (label ? ' "' + label + '"' : '') + ' ' + Math.round(r.width) + 'x' + Math.round(r.height));
    }
  }
  return out;
}
"""


class UiCannotRun(Exception):
    """The screen check could not be run (no Playwright, no browser, no app to open). Never a pass."""


@dataclass
class UiSettings:
    url: str
    routes: list[str]
    start_cmd: str = ""
    touch_target: int = DEFAULT_TOUCH_TARGET
    redirects: dict[str, list[str]] = field(default_factory=dict)  # route -> paths it is expected to end up on


@dataclass
class PageReport:
    console_errors: list[str] = field(default_factory=list)
    page_errors: list[str] = field(default_factory=list)
    failed_requests: list[str] = field(default_factory=list)
    http_errors: list[str] = field(default_factory=list)
    scroll_width: int = 0
    viewport_width: int = 0
    small_targets: list[str] = field(default_factory=list)
    screenshot: bytes = b""
    final_url: str = ""  # the address the page ended on


def _is_route_path(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    v = value.strip()
    return v.startswith("/") and not v.startswith("//") and "://" not in v


def parse_ui_config(raw: Any) -> tuple[UiSettings | None, str]:
    """Read verify.ui from the project config. Returns (settings, problem); a problem means the check cannot run."""
    if raw is None:
        return None, "verify.ui is not set in .build-kit.json: add the app url and the routes to open"
    if not isinstance(raw, dict):
        raise ConfigError("verify.ui must be an object")
    url = raw.get("url")
    if not isinstance(url, str) or not url.strip():
        return None, "verify.ui.url is missing: the screen check needs the address of the running app"
    url = url.strip()
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - raises ValueError for a bad port
    except ValueError:
        raise ConfigError("verify.ui.url must be an http(s) address, e.g. http://localhost:3000") from None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ConfigError("verify.ui.url must be an http(s) address, e.g. http://localhost:3000")
    routes_raw = raw.get("routes")
    if routes_raw is None or routes_raw == []:
        return None, "verify.ui.routes is empty: list the routes to open, e.g. [\"/\", \"/settings\"]"
    if not isinstance(routes_raw, list) or not all(isinstance(r, (str, dict)) for r in routes_raw):
        raise ConfigError("verify.ui.routes must be a list of route strings or {\"path\", \"redirectTo\"} objects")
    routes: list[str] = []
    redirects: dict[str, list[str]] = {}
    for entry in routes_raw:
        targets: list[Any] = []
        r = entry
        if isinstance(entry, dict):
            if set(entry) - {"path", "redirectTo"}:
                raise ConfigError(f"verify.ui.routes objects take only 'path' and 'redirectTo', got: {sorted(entry)}")
            r = entry.get("path")
            expected = entry.get("redirectTo", [])
            targets = expected if isinstance(expected, list) else [expected]
        for value in (r, *targets):
            if not _is_route_path(value):
                raise ConfigError(f"verify.ui.routes entries must start with a single '/', got: {value!r}")
        r = r.strip()
        if r not in routes:
            routes.append(r)
        if targets:
            redirects.setdefault(r, []).extend(t.strip() for t in targets)
    base = raw.get("base")
    if base is not None and not isinstance(base, str):
        raise ConfigError("verify.ui.base must be a string")
    tt = raw.get("touchTarget", DEFAULT_TOUCH_TARGET)
    if isinstance(tt, bool) or tt not in ALLOWED_TOUCH_TARGETS:
        raise ConfigError(f"verify.ui.touchTarget must be one of {ALLOWED_TOUCH_TARGETS} (px), got: {tt!r}")
    start = raw.get("startCmd", "")
    if not isinstance(start, str):
        raise ConfigError("verify.ui.startCmd must be a string")
    return UiSettings(url=url, routes=routes, start_cmd=start.strip(), touch_target=int(tt), redirects=redirects), ""


def _origin(url: str) -> tuple[str, str, int | None]:
    p = urlsplit(url)
    host = (p.hostname or "").lower()
    try:
        host = host.encode("idna").decode("ascii")  # a browser reports non-ASCII host names this way
    except UnicodeError:
        pass
    return p.scheme.lower(), host, p.port or {"http": 80, "https": 443}.get(p.scheme.lower())


def route_url(base_url: str, route: str) -> str:
    """The address of a route: scheme and host from the app url; path, query and fragment from the route.

    A route can never change where the browser goes, whatever it looks like.
    """
    base = urlsplit(base_url)
    r = urlsplit(route)
    full = urlunsplit((base.scheme, base.netloc, r.path, r.query, r.fragment))
    joined = urlsplit(full)
    if r.scheme or r.netloc or (joined.scheme, joined.netloc) != (base.scheme, base.netloc):
        raise UiCannotRun(f"route {route!r} would leave the app address {base_url}")
    return full


_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


def _canonical(part: str) -> str:
    """One spelling for the same address text, without changing what it means.

    Characters a browser escapes (spaces, non-ASCII) are escaped, and escapes of ordinary characters are undone.
    An escaped reserved character such as %2F or %26 stays escaped: it is not the same as "/" or "&".
    """
    def one(m: re.Match[str]) -> str:
        ch = chr(int(m.group(1), 16))
        return ch if ch in _UNRESERVED else "%" + m.group(1).upper()

    return re.sub(r"%([0-9A-Fa-f]{2})", one, quote(part, safe="!#$%&'()*+,/:;=?@[]"))


def _page_parts(url: str) -> tuple[str, str, str]:
    p = urlsplit(url)
    # A browser writes an apostrophe in a query as %27.
    return _canonical(p.path).rstrip("/"), _canonical(p.query).replace("'", "%27"), _canonical(p.fragment)


def unexpected_redirect(final_url: str, requested_url: str, expected: list[str]) -> bool:
    """True when the page ended somewhere other than the route or one of its expected redirects.

    A trailing slash makes no difference. An expected redirect that names no query (or fragment) accepts any.
    """
    if _origin(final_url) != _origin(requested_url):
        return True
    final = _page_parts(final_url)
    if final == _page_parts(requested_url):
        return False
    for target in expected:
        want = _page_parts(route_url(requested_url, target))
        if final[0] == want[0] and (not want[1] or final[1] == want[1]) and (not want[2] or final[2] == want[2]):
            return False
    return True


def app_already_listening(url: str) -> bool:
    """True when something already accepts connections at the app address."""
    p = urlsplit(url)
    try:
        with socket.create_connection((p.hostname or "", p.port or (443 if p.scheme == "https" else 80)), timeout=2):
            return True
    except OSError:
        return False


def _git_lines(repo: Path, args: list[str]) -> list[str] | None:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        return None
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def _git_paths(repo: Path, args: list[str]) -> list[str] | None:
    """File names from a `-z` git command: NUL-separated and unquoted, so non-ASCII names are seen as they are."""
    r = subprocess.run(["git", "-C", str(repo), "-c", "core.quotePath=false", *args], capture_output=True, timeout=60)
    if r.returncode != 0:
        return None
    return [os.fsdecode(p) for p in r.stdout.split(b"\0") if p]


def _empty_tree(repo: Path) -> str:
    r = subprocess.run(["git", "-C", str(repo), "hash-object", "-t", "tree", "--stdin"], input="", capture_output=True, text=True, timeout=60)
    return r.stdout.strip()


def default_diff_base(repo: Path) -> str:
    """The branch point from main or master when this branch has moved off it; otherwise HEAD (uncommitted work only)."""
    for name in ("main", "master"):
        if _git_lines(repo, ["rev-parse", "--verify", "-q", name]) is None:
            continue
        mb = _git_lines(repo, ["merge-base", name, "HEAD"])
        head = _git_lines(repo, ["rev-parse", "HEAD"])
        if mb and head and mb[0] != head[0]:
            return mb[0]
    return "HEAD"


def changed_files(repo: Path, base: str = "") -> list[str] | None:
    """Files changed in the working tree since the base, plus new untracked files. None when it cannot be read."""
    if not is_git_repo(repo):
        return None
    base = base.strip()
    if base:
        # The base can come from the repo's own config: it must be a real commit, never an option for git.
        if base.startswith("-"):
            return None
        resolved = _git_lines(repo, ["rev-parse", "--verify", "-q", "--end-of-options", base + "^{commit}"])
        if not resolved:
            return None
        base = resolved[0]
    elif _git_lines(repo, ["rev-parse", "--verify", "-q", "HEAD"]) is None:
        base = _empty_tree(repo)  # no commit yet: everything staged is new
    else:
        base = default_diff_base(repo)
    # --no-renames lists both names of a renamed file, so a UI file renamed to something else still counts.
    tracked = _git_paths(repo, ["diff", "--name-only", "--no-renames", "-z", base, "--"])
    untracked = _git_paths(repo, ["ls-files", "--others", "--exclude-standard", "-z"])
    if tracked is None or untracked is None:
        return None
    return sorted(set(tracked) | set(untracked))


def touches_ui(files: list[str], extra_globs: list[str] | None = None) -> bool:
    for f in files:
        if Path(f).suffix.lower() in UI_EXTENSIONS:
            return True
        if any(fnmatch.fnmatch(f, g) for g in (extra_globs or [])):
            return True
    return False


def route_slug(route: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", route.strip("/")).strip("-")
    return (s or "home")[:60]


def findings_for(report: PageReport, *, width: int, threshold: int) -> list[dict[str, str]]:
    """Turn one page report into findings. The narrow reference (320) is checked for overflow only."""
    out: list[dict[str, str]] = []

    def add(kind: str, items: list[str]) -> None:
        for item in items[:MAX_ITEMS_PER_KIND]:
            out.append({"kind": kind, "detail": item})
        if len(items) > MAX_ITEMS_PER_KIND:
            out.append({"kind": kind, "detail": f"... and {len(items) - MAX_ITEMS_PER_KIND} more"})

    if width != NARROW_WIDTH:
        add("console_error", report.console_errors)
        add("page_error", report.page_errors)
        add("failed_request", report.failed_requests)
        add("http_error", report.http_errors)
    if report.scroll_width > (report.viewport_width or width) + OVERFLOW_TOLERANCE_PX:
        out.append({"kind": "overflow", "detail": f"page is {report.scroll_width}px wide in a {report.viewport_width or width}px window"})
    if width in TOUCH_WIDTHS:
        add("small_touch_target", [f"{t} (smaller than {threshold}px)" for t in report.small_targets])
    return out


class PlaywrightBrowser:
    """The real driver. Opens one browser for the whole check; every failure to start it is UiCannotRun."""

    def __init__(self) -> None:
        try:
            from playwright.sync_api import sync_playwright  # optional dependency
        except ImportError as exc:
            raise UiCannotRun("Playwright is not installed: run `pip install playwright` and `playwright install chromium`") from exc
        self._pw = None
        try:
            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch()
        except Exception as exc:
            try:
                if self._pw is not None:
                    self._pw.stop()
            except Exception:
                pass
            raise UiCannotRun(f"could not start a browser: {str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__}; run `playwright install chromium`") from exc

    def inspect(self, url: str, width: int, height: int, touch_threshold: int | None) -> PageReport:
        rep = PageReport()
        ctx = self._browser.new_context(viewport={"width": width, "height": height})
        try:
            page = ctx.new_page()
            page.on("console", lambda m: rep.console_errors.append(m.text[:300]) if m.type == "error" else None)
            page.on("pageerror", lambda e: rep.page_errors.append(str(e)[:300]))
            page.on("requestfailed", lambda r: rep.failed_requests.append(f"{r.method} {r.url[:200]} ({(r.failure or 'failed')})"))
            page.on("response", lambda r: rep.http_errors.append(f"{r.status} {r.request.method} {r.url[:200]}") if r.status >= 400 else None)
            try:
                page.goto(url, wait_until="load", timeout=30000)
            except Exception as exc:
                # Chromium refuses to show an error status with an empty body: the app answered, so report it.
                if "ERR_HTTP_RESPONSE_CODE_FAILURE" in str(exc) and rep.http_errors:
                    rep.final_url, rep.viewport_width = url, width
                    return rep
                raise UiCannotRun(f"could not open {url}: {str(exc).splitlines()[0] if str(exc) else exc.__class__.__name__}") from exc
            try:
                page.wait_for_load_state("networkidle", timeout=5000)
            except Exception:
                pass  # a page that never goes quiet is still inspected
            info = page.evaluate(_PAGE_SCRIPT, touch_threshold)
            rep.scroll_width = int(info.get("scrollWidth", 0))
            rep.viewport_width = int(info.get("viewportWidth", width))
            rep.small_targets = list(info.get("small", []))
            rep.final_url = page.url
            rep.screenshot = page.screenshot(full_page=True)
        finally:
            ctx.close()
        return rep

    def close(self) -> None:
        for fn in (self._browser.close, self._pw.stop):
            try:
                fn()
            except Exception:
                pass


def run_ui_check(
    settings: UiSettings,
    shots_dir: Path,
    browser_factory: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Open every route at every size. Raises UiCannotRun when it could not look; otherwise returns findings by route and size."""
    browser = (browser_factory or PlaywrightBrowser)()
    results: list[dict[str, Any]] = []
    findings_total = 0
    try:
        used_slugs: set[str] = set()
        for route in settings.routes:
            slug = base_slug = route_slug(route)
            n = 2
            while slug.lower() in used_slugs:  # two routes can share a slug (/ and /home): never share a file
                slug = f"{base_slug}-{n}"
                n += 1
            used_slugs.add(slug.lower())
            full = route_url(settings.url, route)
            for width, height, label in VIEWPORTS:
                try:
                    rep = browser.inspect(full, width, height, settings.touch_target if width in TOUCH_WIDTHS else None)
                except UiCannotRun:
                    raise
                except Exception as exc:
                    raise UiCannotRun(f"could not check {route} at {width}px: {exc}") from exc
                found = findings_for(rep, width=width, threshold=settings.touch_target)
                if not rep.final_url:
                    raise UiCannotRun(f"could not tell which page {route} ended on at {width}px")
                if unexpected_redirect(rep.final_url, full, settings.redirects.get(route, [])):
                    found.insert(0, {"kind": "redirect", "detail": f"ended on {rep.final_url[:200]} instead of {route}"})
                shot_name = f"ui-{slug}-{width}.png"
                if rep.screenshot:
                    try:
                        shots_dir.mkdir(parents=True, exist_ok=True)
                        atomic_write_bytes(shots_dir / shot_name, rep.screenshot)
                    except (OSError, ValueError) as exc:
                        raise ReceiptError(f"could not write the screenshot {shots_dir / shot_name}: {exc}") from exc
                findings_total += len(found)
                results.append({"route": route, "width": width, "size": label, "screenshot": shot_name if rep.screenshot else "", "findings": found})
    finally:
        try:
            browser.close()
        except Exception:
            pass
    return {"results": results, "findings_total": findings_total}
