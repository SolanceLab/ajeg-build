# build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
# solance-house — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""ship_rail_sigcheck - shared checks for the sign hooks and publish_gate.py.

Stdlib only and self-contained: install_sign_hook.py copies this file's text into the
generated hooks, so a hook has no import dependency on the folder it runs from.
"""
import re

DEFAULT_MARKERS = ("House of Solance", "Copyright (c)")

JS_EXT = (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx")

# Words a commit message must not carry. Word boundaries keep design, assign, resign and
# landmark clear; "mark" counts only as part of "solance mark" (space, hyphen or underscore).
FORBIDDEN_RE = re.compile(
    r"\b(?:un)?sign(?:s|ed|ing|er|ers|ature|atures)?\b|watermark|solance[\s_-]*mark",
    re.I)

# One git trailer line of the exact shape "Signed-off-by: Name <email>".
_BRACES = re.compile(r"\{([^{}]*)\}")
SIGNED_OFF_RE = re.compile(r"signed-off-by:[ \t]+[^<>\n]+<[^<>\s]+@[^<>\s]+>[ \t]*", re.I)


def notice_markers(notice=""):
    """Markers that identify the notice line: the saved notice's first 20 chars plus the defaults."""
    out = list(DEFAULT_MARKERS)
    head = (notice or "").strip()[:20]
    if head:
        out.insert(0, head)
    return out


def strip(text, markers=DEFAULT_MARKERS):
    """Drop the first line within the first 3 that carries a notice marker (line 1, or line 2
    after a #! shebang: the window solance-mark verify reads), then sort the remaining lines."""
    lines = text.splitlines()
    for i, ln in enumerate(lines[:3]):
        if any(m and m in ln for m in markers):
            del lines[i]
            break
    return sorted(lines)


def sort_brace_lists(text):
    """JS/TS: sort the names inside { ... } of single-line import/export statements."""
    out = []
    for ln in text.splitlines():
        if re.match(r"\s*(?:import|export)\b", ln) and "{" in ln:
            head = ln.split("{", 1)[0]
            if "=" not in head and "(" not in head:
                ln = _BRACES.sub(lambda m: "{ " + ", ".join(
                    sorted(n.strip() for n in m.group(1).split(",") if n.strip())) + " }", ln)
        out.append(ln)
    return "\n".join(out)


def signature_only(new, old, markers=DEFAULT_MARKERS, name=""):
    """True when the only difference is a notice line and/or whole lines moved (in JS/TS also
    names reordered inside import/export braces). name is the file name, to pick the language."""
    if new == old:
        return False
    if name.lower().endswith(JS_EXT):
        new, old = sort_brace_lists(new), sort_brace_lists(old)
    return strip(new, markers) == strip(old, markers)


def load_skips(path):
    """Skip list as the real tool reads it: one file name or path per line, # comments."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            raw = f.read().splitlines()
    except OSError:
        return set()
    return {ln.split("#")[0].strip() for ln in raw if ln.split("#")[0].strip()}


def is_skipped(rel, skips):
    return rel in skips or rel.rsplit("/", 1)[-1] in skips


def forbidden_message(msg, committed=False, comment_char="#"):
    """True when the message is off limits.

    committed=False (a message being written, the hook): lines starting with the git comment
    character are dropped, as git will drop them. committed=True (history already made): no line
    is a comment, every line is real content. Either way only a well-formed
    "Signed-off-by: Name <email>" line is skipped."""
    keep = []
    for ln in msg.splitlines():
        if not committed and comment_char and ln.startswith(comment_char):
            continue
        if SIGNED_OFF_RE.fullmatch(ln.strip()):
            continue
        keep.append(ln)
    return bool(FORBIDDEN_RE.search("\n".join(keep)))
