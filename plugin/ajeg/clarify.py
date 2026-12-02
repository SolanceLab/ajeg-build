# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""ajeg clarify — write down a clear goal whose details are still loose.

The caller has already talked it through with the owner. This step records the agreed goal, the defaults
chosen for the loose details and the acceptance criteria in `clarify.md` in the run folder, with a
transcript and a cost line like every other step. `ajeg prep --clarify <file>` reads that file as an input.
It uses no model. If the input is incomplete, or the receipt or the file cannot be written, the run exits 2;
it never reports success without a file on disk.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .transcript import ReceiptError, RunTranscript

CLARIFY_HEADING = "# Agreed details"
CLARIFY_FILE = "clarify.md"


def _clean(items: list[str] | None) -> list[str]:
    out = []
    for item in items or []:
        text = re.sub(r"\s+", " ", item or "").strip()
        if text:
            out.append(text)
    return out


def render_clarify(goal: str, goal_source: str, defaults: list[str], accept: list[str]) -> str:
    lines = [
        CLARIFY_HEADING,
        "",
        f"Goal: {goal} (from: {goal_source})",
        "",
        "## Defaults chosen for the loose details",
        *[f"- {d}" for d in defaults],
        "",
        "## Acceptance criteria",
        *[f"- {a}" for a in accept],
        "",
    ]
    return "\n".join(lines)


def run_clarify(
    *,
    goal: str,
    goal_source: str = "the user",
    defaults: list[str] | None = None,
    accept: list[str] | None = None,
    repo: str = ".",
    run_dir: Path | None = None,
) -> dict[str, Any]:
    repo_path = Path(repo).expanduser().resolve()
    clean_goal = re.sub(r"\s+", " ", goal or "").strip()[:300]
    source = re.sub(r"\s+", " ", goal_source or "").strip()[:120] or "the user"
    defs = _clean(defaults)
    crit = _clean(accept)

    transcript = RunTranscript("clarify", repo_path.name, run_dir=run_dir, meta={"repo": str(repo_path)})

    def finish(status: str, extra: dict[str, Any], bullets: list[str]) -> dict[str, Any]:
        transcript.finish(status, extra)
        report = transcript.render_report("ajeg clarify REPORT", bullets)
        return {"status": status, "run_dir": str(transcript.dir), "report": str(report), "totals": transcript.totals(), **extra}

    def cannot(note: str) -> dict[str, Any]:
        return finish("CANNOT_RUN", {"note": note}, [f"- Could not run: {note}"])

    if not clean_goal:
        return cannot("a goal is required: pass --goal with the goal in the owner's words")
    if not defs:
        return cannot("at least one default is required: pass --default for each loose detail and the choice made")
    if not crit:
        return cannot("at least one acceptance criterion is required: pass --accept for each way we will know it works")

    try:
        path = transcript.write_artifact(CLARIFY_FILE, render_clarify(clean_goal, source, defs, crit))
    except ReceiptError as exc:
        return cannot(f"could not write {CLARIFY_FILE}: {exc}")
    return finish(
        "OK",
        {"clarify_file": str(path), "goal": clean_goal, "defaults": defs, "acceptance": crit},
        [f"- **Goal:** {clean_goal} (from: {source})", f"- **Defaults:** {len(defs)} · **Acceptance criteria:** {len(crit)}", f"- **File for prep:** `{path}`"],
    )
