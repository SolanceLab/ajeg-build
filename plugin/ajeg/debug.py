# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""ajeg debug — Understand -> Root-Cause Plan -> Different-Company Check -> READY_TO_BUILD (or --build)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .build import parse_review_verdict, run_build
from .config import COMPANY_OF, load_repo_settings
from .runner import ModelInvokeFn, ModelRunner
from .transcript import RunTranscript


def _parse_json_reply(text: str) -> dict[str, Any] | None:
    s = text.strip()
    m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", s)
    raw = m.group(1) if m else s
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except ValueError:
        return None


def run_debug(
    *,
    repo: str,
    symptom: str,
    project: str,
    topic: str,
    context: str = "",
    test_cmd: str = "",
    quick_test_cmd: str = "",
    do_build: bool = False,
    allow_test_edits: bool = False,
    checker: list[str] | None = None,
    owner: str | None = None,
    model_overrides: dict[str, list[str]] | None = None,
    invoker: ModelInvokeFn | None = None,
    run_dir: Path | None = None,
) -> dict[str, Any]:
    for key, val in (("repo", repo), ("symptom", symptom), ("project", project), ("topic", topic)):
        if not val or not str(val).strip():
            return {"status": "NO_INPUT", "note": f"debug missing {key}"}

    settings = load_repo_settings(repo, owner_arg=owner, model_overrides=model_overrides)
    repo_path = settings.repo
    investigator = (settings.models.get("debug") or settings.models.get("planner") or ["claude:sonnet"])[0]
    raw_checkers = checker or settings.models.get("checker") or ["codex:default", "agy:default"]
    inv_co = COMPANY_OF[investigator.split(":", 1)[0]]
    checker_chain = [c for c in raw_checkers if COMPANY_OF[c.split(":", 1)[0]] != inv_co]
    if not checker_chain:
        return {"status": "NO_DIFFERENT_COMPANY_REVIEWER", "note": "no checker from a different company than debugger"}

    transcript = RunTranscript(
        "debug",
        project,
        run_dir=run_dir,
        meta={"repo": str(repo_path), "topic": topic, "symptom": symptom[:200], "do_build": do_build},
    )
    runner = ModelRunner(transcript, invoker=invoker)

    def finish(status: str, extra: dict[str, Any], bullets: list[str]) -> dict[str, Any]:
        transcript.finish(status, extra)
        report = transcript.render_report("ajeg debug REPORT", bullets)
        transcript.append_devlog_cost(repo_path / "DEVLOG.md")
        return {
            "status": status,
            "run_dir": str(transcript.dir),
            "report": str(report),
            "totals": transcript.totals(),
            **extra,
        }

    # 1. Understand
    dec_clause = f" Read {settings.decisions} for {settings.owner}'s recorded words." if settings.decisions else ""
    u_prompt = (
        f"DEBUG INVESTIGATOR for {project} (topic: {topic}) in {repo_path}.{dec_clause}\n"
        f"Symptom: {symptom}\n"
        + (f"Context: {context}\n" if context else "")
        + "Inspect the code and git history (read-only). Return ONLY valid JSON with keys: "
        "reproduced (bool), caused_by_our_change (bool), root_cause (string), evidence (string), "
        "product_purpose (string), part_job (string), fixed_looks_like (string)."
    )
    ures = runner.invoke(label="debug:understand", entry=investigator, prompt=u_prompt, cwd=repo_path, mode="read")
    understanding = _parse_json_reply(ures.text) if ures.status == "ok" else None
    if not understanding or not isinstance(understanding.get("root_cause"), str):
        return finish("DEBUG_INCOMPLETE", {"note": ures.note or "could not parse root-cause JSON"}, ["- Investigation did not return structured root cause."])

    # 2 & 3. Plan minimal fix + Different-company Check (up to 1 auto-revision round on FIX)
    plan: dict[str, Any] | None = None
    plan_file: Path | None = None
    checked_by: str | None = None
    verdict: str | None = None
    blocking: list[str] = []
    errors: list[str] = []
    plan_feedback = ""

    for rnd in range(1, 3):
        p_prompt = (
            f"DEBUG PLANNER for {project} in {repo_path}.\n"
            f"Understanding:\n{json.dumps(understanding, indent=2)}\n"
            + (
                f"Previous checker blocking revisions to fold into this plan:\n{plan_feedback}\n"
                if plan_feedback
                else ""
            )
            + "If moving or renaming files, scripts, or exports, search for and list any callers outside this repo in 'touches' "
            "(e.g. sibling repos, your other modules, or installed skills).\n"
            "Return ONLY valid JSON with keys: needs_new_machinery (bool), reopen_plan (bool), "
            "size ('small'|'medium'|'big'), approach (string), files (list of strings), steps (list of strings), "
            "touches (string), could_break (string), testPlan (string)."
        )
        p_label = "debug:plan" if rnd == 1 else f"debug:plan:r{rnd}"
        pres = runner.invoke(label=p_label, entry=investigator, prompt=p_prompt, cwd=repo_path, mode="read")
        plan = _parse_json_reply(pres.text) if pres.status == "ok" else None
        if (
            not plan
            or plan.get("size") not in ("small", "medium", "big")
            or not isinstance(plan.get("needs_new_machinery"), bool)
            or not isinstance(plan.get("reopen_plan", False), bool)
        ):
            return finish("DEBUG_INCOMPLETE", {"note": pres.note or "could not parse fix plan JSON with boolean flags"}, ["- Fix plan did not return valid JSON."])

        plan_file = transcript.write_artifact(
            "debug-plan.json" if rnd == 1 else f"debug-plan-r{rnd}.json",
            json.dumps(plan, indent=2) + "\n",
        )

        if plan.get("needs_new_machinery") is True:
            return finish("STOP_DESIGN", {"understanding": understanding, "plan": plan, "plan_file": str(plan_file)}, ["- Fix requires new machinery: stop and design with the owner first."])
        if plan.get("reopen_plan") is True:
            return finish("REOPEN_PLAN", {"understanding": understanding, "plan": plan, "plan_file": str(plan_file)}, ["- Root cause contradicts the original plan: reopen the plan first."])

        checked_by = None
        verdict = None
        blocking = []
        errors = []
        chk_prompt = (
            f"DEBUG CHECKER (different company) for {repo_path}.\n"
            f"Symptom: {symptom}\nRoot cause:\n{json.dumps(understanding, indent=2)}\n"
            f"Proposed fix plan:\n{json.dumps(plan, indent=2)}\n"
            "Verify the root cause and minimal fix against the actual files. Respond with exact format:\n"
            "VERDICT: APPROVE  (or VERDICT: FIX)\n## Blocking\n- ... (or none)\n## Noted\n- ..."
        )
        for chk in checker_chain:
            c_label = f"debug:check:{chk}" if rnd == 1 else f"debug:check:r{rnd}:{chk}"
            cres = runner.invoke(label=c_label, entry=chk, prompt=chk_prompt, cwd=repo_path, mode="read")
            if cres.status == "ok":
                v, blk, _ = parse_review_verdict(cres.text)
                if v is not None:
                    checked_by = chk
                    verdict = v
                    blocking = blk
                    break
                errors.append(f"{chk}: missing valid VERDICT/## Blocking")
            else:
                errors.append(f"{chk}: {cres.status} ({cres.note})")

        if checked_by is None:
            return finish("UNAVAILABLE_REVIEWER", {"checker_errors": errors, "plan_file": str(plan_file)}, [f"- No different-company checker produced a verdict: {'; '.join(errors)}"])
        if verdict == "APPROVE":
            break
        plan_feedback = "\n".join(f"- {b}" for b in blocking)

    if verdict != "APPROVE":
        return finish("DEBUG_REVISE", {"reviewer": checked_by, "blocking": blocking, "plan_file": str(plan_file)}, [f"- Checker {checked_by} rejected the fix plan:", *(f"  - {b}" for b in blocking[:5])])

    # 4. Optional hand-off straight into ajeg build for medium/big fixes
    if do_build and plan["size"] in ("medium", "big"):
        build_res = run_build(
            repo=str(repo_path),
            task=f"Debug fix ({topic}): {symptom}",
            pinned_plan=json.dumps(plan, indent=2),
            test_cmd=test_cmd,
            quick_test_cmd=quick_test_cmd,
            allow_test_edits=allow_test_edits,
            checker=raw_checkers,
            owner=owner,
            model_overrides=model_overrides,
            invoker=invoker,
            run_dir=transcript.dir / "build",
        )
        if build_res.get("status") == "GREEN":
            return finish(
                "FIXED_GREEN",
                {"reviewer": checked_by, "plan_file": str(plan_file), "build": build_res},
                [f"- Root cause verified by {checked_by}; build completed GREEN."],
            )
        return finish(
            "BUILD_NOT_GREEN",
            {"reviewer": checked_by, "plan_file": str(plan_file), "build": build_res},
            [f"- Root cause verified by {checked_by}, but build ended with {build_res.get('status')}."],
        )

    return finish(
        "READY_TO_BUILD",
        {"reviewer": checked_by, "size": plan["size"], "understanding": understanding, "plan": plan, "plan_file": str(plan_file)},
        [
            f"- **Root cause:** {understanding['root_cause']}",
            f"- **Size:** {plan['size']} · **Checked by:** {checked_by} (APPROVE)",
            f"- **Plan:** `{plan_file}`",
        ],
    )
