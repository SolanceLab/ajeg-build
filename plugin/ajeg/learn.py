# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""ajeg learn — Human-checked lessons loop + walk score + repeat detector.

Preserves DECISIONS learn-step-human-checked:
  - Lessons land as 'proposed' in <repo>/LESSONS.md and count for nothing until approved.
  - Approving or dropping REQUIRES --who and --words (the owner's own words).
  - Only approved lessons are read by future Prep runs.
"""
from __future__ import annotations

import os
import re
from collections import Counter
from datetime import date as _date
from pathlib import Path
from typing import Any

from .verify import _update_score_row

LINE_RE = re.compile(
    r"^- (L\d+)\s+·\s+(\d{4}-\d{2}-\d{2})\s+·\s+(proposed|approved|dropped)\s+·\s+step:\s+([a-z]+)\s+·\s+lesson:\s+(.*?)\s+·\s+evidence:\s+(.*)$"
)
LESSON_HEADER = (
    "# Lessons\n\n"
    "Proposed lessons wait for the owner. Only approved lessons are read by the next Prep.\n\n"
    "<!-- build-kit lessons: one line each, appended below -->\n"
)
VALID_STEPS = ("prep", "design", "build", "verify", "debug", "ship", "learn")


def _clean_field(text: str, limit: int = 500) -> str:
    return re.sub(r"\s+", " ", text.replace("·", "-")).strip()[:limit]


def _lessons_file(repo: Path, explicit: str = "") -> Path:
    p = Path(explicit).resolve() if explicit else (repo / "LESSONS.md")
    if p.is_symlink():
        raise ValueError(f"LESSONS.md must not be a symlink: {p}")
    return p


def parse_lessons(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    out: list[dict[str, str]] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        m = LINE_RE.match(raw.strip())
        if not m:
            continue
        lid, dt, status, step, lesson, rest = m.groups()
        evidence = rest
        decision = ""
        if " · yes: " in rest:
            evidence, decision = rest.split(" · yes: ", 1)
        elif " · dropped: " in rest:
            evidence, decision = rest.split(" · dropped: ", 1)
        out.append({
            "id": lid,
            "date": dt,
            "status": status,
            "step": step,
            "lesson": lesson.strip(),
            "evidence": evidence.strip(),
            "decision": decision.strip(),
            "raw": raw.strip(),
        })
    return out


from .transcript import atomic_write_text


def _write_atomic(path: Path, text: str) -> None:
    atomic_write_text(path, text)


def propose_lesson(repo: Path, *, step: str, lesson: str, evidence: str, lessons_file: str = "") -> dict[str, Any]:
    if step not in VALID_STEPS:
        raise ValueError(f"step must be one of: {', '.join(VALID_STEPS)}")
    clean_l = _clean_field(lesson, 400)
    clean_e = _clean_field(evidence, 400)
    if not clean_l or not clean_e:
        raise ValueError("both --lesson and --evidence are required")
    path = _lessons_file(repo, lessons_file)
    existing = parse_lessons(path)
    max_num = max((int(x["id"][1:]) for x in existing), default=0)
    new_id = f"L{max_num + 1}"
    line = f"- {new_id} · {_date.today().isoformat()} · proposed · step: {step} · lesson: {clean_l} · evidence: {clean_e}"
    content = path.read_text(encoding="utf-8") if path.is_file() else LESSON_HEADER
    updated = content.rstrip("\n") + "\n" + line + "\n"
    _write_atomic(path, updated)
    return {"status": "PROPOSED", "id": new_id, "step": step, "lesson": clean_l, "file": str(path)}


def decide_lesson(
    repo: Path,
    *,
    lesson_id: str,
    decision: str,  # "approved" | "dropped"
    who: str,
    words: str,
    edited_lesson: str = "",
    lessons_file: str = "",
) -> dict[str, Any]:
    clean_who = _clean_field(who, 80)
    clean_words = _clean_field(words, 240)
    if not clean_who or not clean_words:
        raise ValueError("owner decision requires both --who and --words (owner's own words)")
    path = _lessons_file(repo, lessons_file)
    if not path.is_file():
        raise ValueError(f"lessons file not found: {path}")

    lines = path.read_text(encoding="utf-8").splitlines()
    changed = False
    new_lines: list[str] = []
    for raw in lines:
        m = LINE_RE.match(raw.strip())
        if m and m.group(1) == lesson_id:
            lid, dt, _old_st, step, old_lesson, rest = m.groups()
            ev = rest.split(" · yes: ", 1)[0].split(" · dropped: ", 1)[0].strip()
            final_lesson = _clean_field(edited_lesson, 400) if edited_lesson.strip() else old_lesson.strip()
            tag = "yes" if decision == "approved" else "dropped"
            updated_line = f'- {lid} · {dt} · {decision} · step: {step} · lesson: {final_lesson} · evidence: {ev} · {tag}: {clean_who} ("{clean_words}")'
            new_lines.append(updated_line)
            changed = True
        else:
            new_lines.append(raw)
    if not changed:
        raise ValueError(f"lesson {lesson_id} not found in {path}")
    _write_atomic(path, "\n".join(new_lines) + "\n")
    return {"status": decision.upper(), "id": lesson_id, "who": clean_who, "file": str(path)}


def list_lessons(repo: Path, *, status_filter: str = "", lessons_file: str = "") -> dict[str, Any]:
    path = _lessons_file(repo, lessons_file)
    items = parse_lessons(path)
    if status_filter:
        items = [x for x in items if x["status"] == status_filter]
    return {"status": "OK", "file": str(path), "count": len(items), "lessons": items}


def find_repeats(repo: Path, *, lessons_file: str = "") -> dict[str, Any]:
    path = _lessons_file(repo, lessons_file)
    approved = [x for x in parse_lessons(path) if x["status"] == "approved"]
    counts = Counter(x["step"] for x in approved)
    repeated = {step: cnt for step, cnt in sorted(counts.items()) if cnt >= 2}
    return {
        "status": "OK",
        "file": str(path),
        "approved_total": len(approved),
        "repeats": repeated,
        "note": (
            "Steps with >=2 approved lessons deserve a real change to that step (propose to owner)."
            if repeated
            else "No step has repeated approved lessons yet."
        ),
    }


def record_walk(repo: Path, *, score_log: str, item: str, lesson_id: str = "") -> dict[str, Any]:
    score_path = (repo / score_log).resolve()
    _update_score_row(score_path, item, "walked", walkable=False, lesson=lesson_id)
    return {"status": "WALKED", "item": item, "score_log": str(score_path), "lesson": lesson_id or None}
