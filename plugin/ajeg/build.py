# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""ajeg build — Plan -> Code -> Quick Tests -> Different-Company Review -> Full Tests -> GREEN.

Deterministic steps (git snapshot, diff, test-file guard, test execution, regression check,
verdict parsing, HEAD/tree integrity check) run directly in Python with zero mini-AI relays.
Every prompt, raw coder transcript, diff, raw reviewer output, and test log is saved verbatim.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .config import company_of, load_repo_settings
from .git_ops import (
    branch_name,
    changed_files,
    diff_stat,
    diff_trees,
    filter_test_files,
    head_sha,
    is_git_repo,
    parse_failing_tests,
    snapshot_tree,
)
from .runner import ModelInvokeFn, ModelRunner, run_bounded_proc
from .transcript import RunTranscript

DIFF_CAP = 60_000
FIXES_CAP = 30_000


def _load_resume_state(prev_dir: Path) -> dict[str, Any]:
    """Load base_tree, base_head, pinned_plan, last_reviewed_tree, and prior blocking findings from a previous build run."""
    run_json = prev_dir / "run.json"
    if not run_json.is_file():
        raise ValueError(f"--resume folder has no run.json: {prev_dir}")
    data = json.loads(run_json.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("workflow") != "build":
        raise ValueError(f"--resume folder is not an ajeg build run: {prev_dir}")
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    summary = data.get("summary") if isinstance(data.get("summary"), dict) else {}

    blocking: list[str] = []
    if isinstance(summary.get("blocking"), list) and summary["blocking"]:
        blocking = [str(x) for x in summary["blocking"] if str(x).strip()]
    else:
        # Recover blocking findings directly from the latest review reply file (e.g., if prior run aborted on truncation).
        replies = sorted(prev_dir.glob("*-review-*-reply.md"))
        for rp in reversed(replies):
            v, blk, _ = parse_review_verdict(rp.read_text(encoding="utf-8", errors="replace"))
            if v is not None and blk:
                blocking = blk
                break

    pinned = None
    pinned_path = prev_dir / "pinned-plan.md"
    if pinned_path.is_file():
        pinned = pinned_path.read_text(encoding="utf-8", errors="replace").strip()

    return {
        "base_tree": meta.get("base_tree") or "",
        "base_head": meta.get("base_head") or "",
        "last_reviewed_tree": summary.get("last_reviewed_tree") or None,
        "blocking": blocking,
        "pinned_plan": pinned,
    }


def parse_review_verdict(text: str) -> tuple[str | None, list[str], list[str]]:
    """Parse structured review output with exactly ONE standalone VERDICT: APPROVE|FIX and ONE ## Blocking heading.

    Rejects conditional approvals (e.g. 'VERDICT: APPROVE ONLY AFTER FIXES'), duplicate/conflicting
    verdicts, or duplicate/missing ## Blocking headings.
    """
    verdicts = re.findall(r"^\s*(?:\*\*)?VERDICT(?:\*\*)?\s*:\s*(APPROVE|FIX)(?:\*\*)?\s*$", text, re.M | re.I)
    if len(verdicts) != 1:
        return None, [], []
    verdict = verdicts[0].upper()

    def extract_section(headings: tuple[str, ...]) -> tuple[int, list[str]]:
        pattern = "|".join(re.escape(h) for h in headings)
        matches = list(re.finditer(rf"^##\s+(?:{pattern})\s*$([\s\S]*?)(?=^##\s|\Z)", text, re.M | re.I))
        if len(matches) != 1:
            return len(matches), []
        items: list[str] = []
        for raw_line in matches[0].group(1).splitlines():
            ln = raw_line.strip()
            if not ln:
                continue
            cleaned = re.sub(r"^(?:[-*•]\s+|\d+[.)]\s+)", "", ln).strip()
            if not cleaned or re.match(r"^(none|no blocking|no issues|n/a)\.?$", cleaned, re.I):
                continue
            items.append(cleaned)
        return 1, items

    blk_count, blocking = extract_section(("Blocking", "Blocking Findings", "Blocking Issues"))
    if blk_count != 1:
        return None, [], []
    _, noted = extract_section(("Noted", "Suggestions", "Notes"))
    if verdict == "APPROVE" and blocking:
        verdict = "FIX"
    return verdict, blocking, noted


def _extract_json_block(text: str) -> dict[str, Any] | None:
    s = text.strip()
    m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", s)
    raw = m.group(1) if m else s
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except ValueError:
        return None


def _truncate(text: str, cap: int, label: str) -> tuple[str, bool]:
    if len(text.encode("utf-8")) <= cap:
        return text, False
    cut = text.encode("utf-8")[:cap].decode("utf-8", errors="ignore")
    return cut + f"\n\n[{label} truncated at {cap} bytes]\n", True


def _diff_file_name(section: str) -> str:
    first = section.splitlines()[0] if section else ""
    m = re.match(r"^diff --git a/(.+?) b/(.+)$", first)
    return m.group(2) if m else "(diff)"


def _split_diff_chunks(diff_text: str, cap: int) -> list[tuple[list[str], str]]:
    """Split a unified diff on file boundaries into chunks <= cap UTF-8 bytes so zero bytes are dropped."""
    if not diff_text or len(diff_text.encode("utf-8")) <= cap:
        files = [_diff_file_name(s) for s in re.split(r"(?m)(?=^diff --git )", diff_text) if s.strip()]
        return [(files, diff_text)]

    raw_sections = [s for s in re.split(r"(?m)(?=^diff --git )", diff_text) if s.strip()]
    if not raw_sections:
        raw_sections = [diff_text]

    parts: list[tuple[str, str]] = []
    for sec in raw_sections:
        fname = _diff_file_name(sec)
        if len(sec.encode("utf-8")) <= cap:
            parts.append((fname, sec))
            continue
        lines = sec.splitlines(keepends=True)
        header = lines[0] if lines else ""
        buf: list[str] = []
        buf_bytes = 0
        part_idx = 0
        for ln in lines:
            ln_bytes = len(ln.encode("utf-8"))
            if buf and buf_bytes + ln_bytes > cap:
                part_idx += 1
                parts.append((f"{fname} (part {part_idx})", "".join(buf)))
                buf = [header] if header and ln != header else []
                buf_bytes = len(buf[0].encode("utf-8")) if buf else 0
            buf.append(ln)
            buf_bytes += ln_bytes
        if buf:
            part_idx += 1
            parts.append((f"{fname} (part {part_idx})", "".join(buf)))

    chunks: list[tuple[list[str], str]] = []
    cur_files: list[str] = []
    cur_parts: list[str] = []
    cur_bytes = 0
    for fname, sec in parts:
        sec_bytes = len(sec.encode("utf-8"))
        if cur_parts and cur_bytes + sec_bytes > cap:
            chunks.append((cur_files, "".join(cur_parts)))
            cur_files = []
            cur_parts = []
            cur_bytes = 0
        cur_files.append(fname)
        cur_parts.append(sec)
        cur_bytes += sec_bytes
    if cur_parts:
        chunks.append((cur_files, "".join(cur_parts)))
    return chunks


def _filter_diff_for_files(diff_text: str, chunk_files: list[str]) -> str:
    if not diff_text:
        return ""
    wanted = {re.sub(r" \(part \d+\)$", "", f) for f in chunk_files}
    kept = [s for s in re.split(r"(?m)(?=^diff --git )", diff_text) if s.strip() and _diff_file_name(s) in wanted]
    return "".join(kept)


def run_build(
    *,
    repo: str,
    task: str,
    pinned_plan: str | None = None,
    test_cmd: str = "",
    quick_test_cmd: str = "",
    allow_test_edits: bool = False,
    max_cycles: int = 2,
    max_plan_rounds: int = 3,
    coder: str | None = None,
    checker: list[str] | None = None,
    owner: str | None = None,
    workspace: str | None = None,
    decisions: str | None = None,
    resume_from: str | None = None,
    max_step_turns: int | None = None,
    max_step_seconds: float | None = None,
    model_overrides: dict[str, list[str]] | None = None,
    invoker: ModelInvokeFn | None = None,
    run_dir: Path | None = None,
) -> dict[str, Any]:
    if not task or not task.strip():
        return {"status": "NO_INPUT", "note": "task is required"}

    settings = load_repo_settings(
        repo,
        owner_arg=owner,
        workspace_arg=workspace,
        decisions_arg=decisions,
        model_overrides=model_overrides,
    )
    repo_path = settings.repo
    if not is_git_repo(repo_path):
        return {"status": "NOT_A_GIT_REPO", "note": f"{repo_path} is not a git repository"}

    step_turns_cap = settings.max_step_turns if max_step_turns is None else int(max_step_turns)
    step_seconds_cap = settings.max_step_seconds if max_step_seconds is None else float(max_step_seconds)
    eff_max_turns = step_turns_cap if step_turns_cap > 0 else None
    eff_timeout_s = step_seconds_cap if step_seconds_cap > 0 else 570.0

    resumed_state: dict[str, Any] | None = None
    if resume_from:
        try:
            resumed_state = _load_resume_state(Path(resume_from).expanduser().resolve())
        except Exception as exc:
            return {"status": "INVALID_RESUME", "note": str(exc)}
        if pinned_plan is None and resumed_state.get("pinned_plan"):
            pinned_plan = resumed_state["pinned_plan"]

    coder_entry = coder or (settings.models.get("coder") or ["claude:sonnet"])[0]
    planner_entry = (settings.models.get("planner") or ["claude:sonnet"])[0]
    raw_checkers = checker or settings.models.get("checker") or ["codex:default", "agy:default"]

    # Enforce different-company reviewer (never same company as coder).
    coder_co = company_of(coder_entry)
    checker_chain = [c for c in raw_checkers if company_of(c) != coder_co]
    if not checker_chain:
        return {
            "status": "NO_DIFFERENT_COMPANY_REVIEWER",
            "note": f"no reviewer in {raw_checkers} is from a different company than coder {coder_entry}",
        }

    # Resolve test commands from args or repo config (only if trusted).
    cfg_verify = settings.raw_config.get("verify") if isinstance(settings.raw_config.get("verify"), dict) else {}
    effective_test_cmd = test_cmd.strip() or (
        str(cfg_verify.get("fullCmd", "")).strip() if settings.trusted else ""
    )
    effective_quick_cmd = quick_test_cmd.strip() or (
        str(cfg_verify.get("quickCmd", "")).strip() if settings.trusted else ""
    )
    if not effective_test_cmd:
        return {
            "status": "NO_TEST_CMD",
            "note": "pass --test-cmd (or configure trusted verify.fullCmd in .build-kit.json)",
        }
    use_quick = bool(effective_quick_cmd and effective_quick_cmd != effective_test_cmd)
    round_test_cmd = effective_quick_cmd if use_quick else effective_test_cmd

    base_head = (resumed_state.get("base_head") if resumed_state else "") or head_sha(repo_path)
    base_branch = branch_name(repo_path)
    base_tree = (resumed_state.get("base_tree") if resumed_state else "") or snapshot_tree(repo_path)

    transcript = RunTranscript(
        "build",
        repo_path.name,
        run_dir=run_dir,
        meta={
            "repo": str(repo_path),
            "branch": base_branch,
            "base_head": base_head,
            "base_tree": base_tree,
            "resumed_from": str(Path(resume_from).expanduser().resolve()) if resume_from else None,
            "coder": coder_entry,
            "checker_chain": checker_chain,
            "quick_test_cmd": effective_quick_cmd or None,
            "test_cmd": effective_test_cmd,
            "allow_test_edits": allow_test_edits,
            "max_step_turns": step_turns_cap,
            "max_step_seconds": step_seconds_cap,
        },
    )
    runner = ModelRunner(transcript, invoker=invoker)

    def finish_and_report(status: str, extra: dict[str, Any], bullets: list[str]) -> dict[str, Any]:
        transcript.finish(status, extra)
        report = transcript.render_report("ajeg build REPORT", bullets)
        transcript.append_devlog_cost(repo_path / "DEVLOG.md")
        return {
            "status": status,
            "run_dir": str(transcript.dir),
            "report": str(report),
            "totals": transcript.totals(),
            **extra,
        }

    rules_block = f"\nOwner rules:\n{settings.coder_rules}\n" if settings.coder_rules else ""

    # ---- Phase 1: Plan ----
    plan_text = ""
    if pinned_plan is not None:
        plan_text = pinned_plan.strip()
        transcript.write_artifact("pinned-plan.md", plan_text + "\n")
        # Check if pinned plan names test files when allow_test_edits is False.
        if not allow_test_edits:
            plan_obj = _extract_json_block(plan_text)
            if plan_obj and isinstance(plan_obj.get("files"), list):
                bad_tests = filter_test_files([str(p) for p in plan_obj["files"]])
                if bad_tests:
                    return finish_and_report(
                        "HALT_PLAN_NAMES_TESTS",
                        {"test_files": bad_tests},
                        [f"- Pinned plan names test files ({', '.join(bad_tests)}) without --allow-test-edits."],
                    )
    else:
        plan_feedback = ""
        plan_approved = False
        planner_co = company_of(planner_entry)
        plan_checkers = [c for c in raw_checkers if company_of(c) != planner_co]
        if not plan_checkers:
            return finish_and_report(
                "NO_DIFFERENT_COMPANY_REVIEWER",
                {"phase": "plan", "note": f"no reviewer in {raw_checkers} is from a different company than planner {planner_entry}"},
                ["- No different-company reviewer available to cross-check the drafted plan."],
            )
        for r in range(1, max_plan_rounds + 1):
            draft_prompt = (
                f"PLANNER for repo {repo_path}.{rules_block}\n"
                + (f"Previous reviewer blocking issues to fold in:\n{plan_feedback}\n\n" if plan_feedback else "")
                + f"Task: {task}\n"
                + "Return ONLY valid JSON with keys: approach (string), files (list of paths), steps (list of strings), testPlan (string)."
            )
            draft = runner.invoke(
                label=f"plan:draft-r{r}",
                entry=planner_entry,
                prompt=draft_prompt,
                cwd=repo_path,
                mode="read",
                timeout_s=eff_timeout_s,
                max_turns=eff_max_turns,
            )
            if draft.status == "cap_hit":
                return finish_and_report(
                    "STEP_CAP_HIT",
                    {"phase": "plan", "step": f"plan:draft-r{r}", "tokens": draft.tokens, "note": draft.note},
                    [f"- **Step cap hit** on `plan:draft-r{r}`: {draft.note}"],
                )
            if draft.status != "ok":
                return finish_and_report("ABORT_PLAN_FAILED", {"note": draft.note}, [f"- Plan draft failed: {draft.note}"])
            plan_text = draft.text.strip()
            plan_file = transcript.write_artifact(f"plan-r{r}.md", plan_text + "\n")

            checked = False
            blocking_issues: list[str] = []
            for chk in plan_checkers:
                chk_prompt = (
                    f"PLAN REVIEWER (different company). Cross-examine the plan in {plan_file} against {repo_path}.\n"
                    "Block ONLY on plan-level flaws: wrong approach, missing requirement, broken rule, or security hole. "
                    "Test-fixture or test-implementation details belong under '## Noted', not '## Blocking'. "
                    "Never block on your own read-only sandbox limits (such as no sockets or unwritable temp).\n"
                    f"PLAN:\n{plan_text}\n\n"
                    "End with exact lines:\nVERDICT: APPROVE  (or VERDICT: FIX)\n## Blocking\n- ... (or none)\n## Noted\n- ..."
                )
                cres = runner.invoke(
                    label=f"plan:check-r{r}:{chk}",
                    entry=chk,
                    prompt=chk_prompt,
                    cwd=repo_path,
                    mode="read",
                    timeout_s=eff_timeout_s,
                    max_turns=eff_max_turns,
                )
                if cres.status == "ok":
                    verdict, blk, _ = parse_review_verdict(cres.text)
                    if verdict is not None:
                        checked = True
                        blocking_issues = blk
                        if verdict == "APPROVE":
                            plan_approved = True
                        break
            if plan_approved:
                break
            if not checked:
                return finish_and_report(
                    "UNAVAILABLE_REVIEWER",
                    {"phase": "plan"},
                    ["- No different-company reviewer produced a valid plan verdict."],
                )
            plan_feedback = "\n".join(f"- {b}" for b in blocking_issues)
        if not plan_approved:
            return finish_and_report(
                "HALT_PLAN_CONTENTION",
                {"blocking": plan_feedback},
                ["- Plan cross-check still had blocking issues after max rounds; split or clarify the plan."],
            )

    # ---- Phase 2: Code <-> Review loop ----
    notes: list[str] = []
    prev_blocking: list[str] = list(resumed_state.get("blocking", [])) if resumed_state else []
    prev_quick_failures: list[str] | None = None
    last_reviewed_tree: str | None = (
        resumed_state.get("last_reviewed_tree") if resumed_state else None
    )
    if resumed_state and last_reviewed_tree is None and prev_blocking:
        # Snapshot the pre-fix resumed tree so the reviewer gets a clean fixes diff after the resumed round.
        last_reviewed_tree = snapshot_tree(repo_path)
    last_reviewer: str | None = None
    reviewed_once = bool(resumed_state and prev_blocking)

    def run_tests(cmd: str, label: str) -> tuple[int, list[str], str, Path]:
        log_path = transcript.dir / f"{transcript.next_prefix(label)}.log"
        transcript.event("tests_start", label=label, cmd=cmd)
        proc = run_bounded_proc(
            ["/bin/sh", "-c", cmd],
            cwd=repo_path,
            timeout_s=600.0,
            idle_s=300.0,
            log_path=log_path,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        )
        failing_ids, kind = parse_failing_tests(proc.output)
        transcript.record_step(
            label=label,
            provider="shell",
            model=kind,
            status="ok" if proc.exit_code == 0 else "fail",
            duration_s=proc.duration_s,
            exit_code=proc.exit_code,
            raw_log=log_path.name,
            note=f"{len(failing_ids)} failing ({kind})" if proc.exit_code != 0 else "all green",
        )
        return proc.exit_code, failing_ids, kind, log_path

    for cycle in range(1, max_cycles + 1):
        # 2a. Code
        test_rule = (
            "You may edit test files only where the task/plan requires it."
            if allow_test_edits
            else "Do NOT edit or weaken any test files."
        )
        agy_guard = (
            "\nHEADLESS CODER RULES (mandatory): Do NOT call invoke_subagent, run_workflow, swarm, or schedule, "
            "and do NOT run shell commands longer than 10 seconds (ajeg runs the test suite immediately after you finish). "
            "Perform all file reads and edits directly in this single turn, and end your final reply with CODER_COMPLETE on its own line "
            "ONLY after all planned edits are saved.\n"
            if coder_entry.startswith("agy:")  # CLI provider check: agy headless runner rules apply regardless of model company
            else ""
        )
        coder_prompt = (
            f"CODER for repo {repo_path}.{rules_block}\n"
            + (
                "Implement the approved plan faithfully.\n"
                if not prev_blocking
                else f"A read-only reviewer reported blocking issues. Fix ONLY those issues:\n"
                + "\n".join(f"- {b}" for b in prev_blocking)
                + "\nDo not re-plan or refactor unrelated code.\n"
            )
            + "Touch only what the task needs; never commit.\n"
            + f"{test_rule}\n"
            + f"Run ONLY `{round_test_cmd}` to check your work.\n"
            + agy_guard
            + f"\nPLAN:\n{plan_text}\n\nTASK:\n{task}\n"
        )
        coded = runner.invoke(
            label=f"code:c{cycle}",
            entry=coder_entry,
            prompt=coder_prompt,
            cwd=repo_path,
            mode="write",
            timeout_s=eff_timeout_s,
            max_turns=eff_max_turns,
        )
        if coded.status == "cap_hit":
            return finish_and_report(
                "STEP_CAP_HIT",
                {
                    "cycle": cycle,
                    "step": f"code:c{cycle}",
                    "tokens": coded.tokens,
                    "last_reviewed_tree": last_reviewed_tree,
                    "blocking": prev_blocking,
                    "note": f"code:c{cycle} stopped: {coded.note}. Resume with --resume {transcript.dir} (or raise --max-step-turns / --max-step-seconds).",
                },
                [f"- **Step cap hit** on `code:c{cycle}`: {coded.note}. Resume with `--resume {transcript.dir}`."],
            )
        if coded.status != "ok":
            return finish_and_report(
                "CODER_FAILED",
                {"cycle": cycle, "last_reviewed_tree": last_reviewed_tree, "blocking": prev_blocking, "note": coded.note},
                [f"- Coder failed on cycle {cycle}: {coded.note}"],
            )
        # CLI provider check: agy headless runner requires CODER_COMPLETE regardless of model company.
        if coder_entry.startswith("agy:") and not re.search(r"^\s*CODER_COMPLETE\s*$", coded.text, re.M):
            return finish_and_report(
                "CODER_INCOMPLETE",
                {"cycle": cycle, "note": "agy coder exited without CODER_COMPLETE sentinel (possible premature turn yield)"},
                [f"- Agy coder exited on cycle {cycle} without CODER_COMPLETE; refusing partial edits."],
            )

        # 2b. Snapshot & deterministic checks (0 tokens)
        current_tree = snapshot_tree(repo_path)
        if current_tree == base_tree:
            return finish_and_report(
                "CODER_NO_CHANGE",
                {"cycle": cycle},
                [f"- Coder exited cleanly on cycle {cycle} with zero changes against base tree."],
            )

        changed = changed_files(repo_path, base_tree, current_tree)
        full_diff = diff_trees(repo_path, base_tree, current_tree)
        diff_file = transcript.write_artifact(f"review-c{cycle}.diff", full_diff)
        transcript.write_artifact(f"changed-c{cycle}.txt", "\n".join(changed) + "\n")

        fixes_diff = ""
        fixes_file: Path | None = None
        if last_reviewed_tree:
            fixes_diff = diff_trees(repo_path, last_reviewed_tree, current_tree)
            fixes_file = transcript.write_artifact(f"fixes-c{cycle}.diff", fixes_diff)

        # Test-edit guard
        edited_tests = filter_test_files(changed)
        if edited_tests and not allow_test_edits:
            return finish_and_report(
                "HALT_TEST_EDIT",
                {"cycle": cycle, "test_edited_files": edited_tests},
                [f"- Disallowed test file edits on cycle {cycle}: {', '.join(edited_tests)}"],
            )

        # Deterministic test run + regression guard
        test_rc, failing_ids, test_kind, _ = run_tests(round_test_cmd, f"tests:c{cycle}")
        if prev_quick_failures is not None and test_rc != 0:
            if failing_ids:
                newly_broken = [fid for fid in failing_ids if fid not in prev_quick_failures]
                if newly_broken:
                    return finish_and_report(
                        "HALT_REGRESSION",
                        {"cycle": cycle, "newly_broken": newly_broken},
                        [f"- Regression on cycle {cycle}: {', '.join(newly_broken)}"],
                    )
        if test_rc != 0 and failing_ids:
            prev_quick_failures = list(failing_ids)

        # 2c. Different-company Review (L10: round 1 checks full diff; round 2+ checks fixes diff only)
        fixes_only = bool(reviewed_once and fixes_diff.strip())
        review_source = fixes_diff if fixes_only else full_diff
        diff_chunks = _split_diff_chunks(review_source, DIFF_CAP)
        total_chunks = len(diff_chunks)
        stat_text = diff_stat(repo_path, base_tree, current_tree)

        later_clause = (
            f"\nTHIS IS ROUND {cycle}. Prior blocking findings were:\n"
            + "\n".join(f"- {b}" for b in prev_blocking)
            + "\nReview ONLY the fixes since the last review below to check whether each prior blocking finding is fixed "
            "and whether the fixes introduced regressions — do NOT re-audit untouched lines from earlier rounds. "
            "Judge against the CURRENT Build Task and Approved Plan "
            "(if the current task or plan narrows scope compared to an earlier round, do not block on out-of-scope items). "
            "A NEW security defect (auth/access, secrets, injection, data exposure) ALWAYS blocks. "
            "Other new issues block ONLY if they break normal use, break the current task/plan, or lose data; "
            "edge cases, extra tests, and polish go under '## Noted'.\n"
            if reviewed_once
            else ""
        )

        blocking: list[str] = []
        noted: list[str] = []
        any_fix = False
        checker_errors: list[str] = []

        for chunk_idx, (chunk_files, chunk_diff) in enumerate(diff_chunks, start=1):
            chunk_note = (
                f"\nREVIEW CHUNK {chunk_idx} OF {total_chunks} (files in this chunk: {', '.join(chunk_files)}). "
                "The diff is split across chunks so every line is reviewed without truncation. "
                "Review the files in this chunk thoroughly; full session diff file is also at "
                f"{diff_file}.\n"
                if total_chunks > 1
                else ""
            )
            diff_heading = (
                f"\n=== THE FIXES SINCE LAST REVIEW (chunk {chunk_idx}/{total_chunks}; fixes file: {fixes_file}; full session diff: {diff_file}) ===\n{chunk_diff}"
                if fixes_only
                else f"\n=== THE CHANGE (chunk {chunk_idx}/{total_chunks}; full diff file: {diff_file}) ===\n{chunk_diff}"
            )
            review_prompt = (
                f"PEER REVIEWER (different company from coder). Review ONLY this session's changes in repo {repo_path}.\n"
                "Blocking defects are ONLY issues that make the change wrong in normal use, break the plan, lose data, or open a security hole. "
                "Edge cases, hardening ideas, extra tests, and style go under '## Noted'.\n"
                + later_clause
                + chunk_note
                + f"\nBuild task (scope for this run):\n{task}\n"
                + f"\nApproved plan:\n{plan_text}\n"
                + f"\nTest run result: exit={test_rc}"
                + (f", failing={failing_ids}" if failing_ids else "")
                + f"\n\n=== DIFF SUMMARY ===\n{stat_text}\n"
                + diff_heading
                + "\nRespond with exact format:\nVERDICT: APPROVE  (or VERDICT: FIX)\n## Blocking\n- ... (or none)\n## Noted\n- ... (or none)\n"
            )

            ran_chunk = False
            for chk in checker_chain:
                step_label = (
                    f"review:c{cycle}:{chk}"
                    if total_chunks == 1
                    else f"review:c{cycle}:p{chunk_idx}of{total_chunks}:{chk}"
                )
                cres = runner.invoke(
                    label=step_label,
                    entry=chk,
                    prompt=review_prompt,
                    cwd=repo_path,
                    mode="read",
                    timeout_s=eff_timeout_s,
                    max_turns=eff_max_turns,
                    extra_dirs=[transcript.dir],
                )
                if cres.status == "ok":
                    v, blk, ntd = parse_review_verdict(cres.text)
                    if v is not None:
                        ran_chunk = True
                        last_reviewer = chk
                        if v == "FIX" or blk:
                            any_fix = True
                        for b in blk:
                            if b not in blocking:
                                blocking.append(b)
                        for n in ntd:
                            if n not in noted:
                                noted.append(n)
                        break
                    checker_errors.append(f"{chk} (chunk {chunk_idx}/{total_chunks}): missing valid VERDICT line")
                else:
                    checker_errors.append(f"{chk} (chunk {chunk_idx}/{total_chunks}): {cres.status} ({cres.note})")

            if not ran_chunk:
                return finish_and_report(
                    "UNAVAILABLE_REVIEWER",
                    {
                        "cycle": cycle,
                        "last_reviewed_tree": last_reviewed_tree,
                        "blocking": blocking or prev_blocking,
                        "checker_errors": checker_errors,
                    },
                    [f"- No different-company reviewer produced a valid review on cycle {cycle} chunk {chunk_idx}/{total_chunks}: {'; '.join(checker_errors)}"],
                )

        verdict = "FIX" if (any_fix or blocking) else "APPROVE"

        reviewed_once = True
        last_reviewed_tree = current_tree
        for n in noted:
            if n not in notes:
                notes.append(n)

        if test_rc == 0 and verdict == "APPROVE" and not blocking:
            # Run full suite once before GREEN if quick tests were used.
            if use_quick:
                full_rc, full_fails, _, _ = run_tests(effective_test_cmd, f"final-tests:c{cycle}")
                if full_rc != 0:
                    prev_blocking = [
                        f"Full test suite failed (exit {full_rc}): {', '.join(full_fails) or 'see final-tests log'}"
                    ]
                    continue

            # Integrity check: HEAD and working tree must still match what was reviewed.
            if head_sha(repo_path) != base_head:
                return finish_and_report(
                    "ABORT_HEAD_MOVED",
                    {"cycle": cycle, "base_head": base_head, "current_head": head_sha(repo_path)},
                    ["- HEAD changed during the build (coder must never commit)."],
                )
            if snapshot_tree(repo_path) != current_tree:
                return finish_and_report(
                    "ABORT_TREE_CHANGED",
                    {"cycle": cycle},
                    ["- Working tree changed after the reviewed snapshot; rerun review before accepting."],
                )

            stat = diff_stat(repo_path, base_tree, current_tree)
            return finish_and_report(
                "GREEN",
                {
                    "cycle": cycle,
                    "reviewer": last_reviewer,
                    "changed_files": changed,
                    "diff_stat": stat,
                    "notes": notes,
                },
                [
                    f"- **Reviewer:** {last_reviewer} (APPROVE on cycle {cycle})",
                    f"- **Changed files ({len(changed)}):** {', '.join(changed)}",
                    f"- **Noted (not built):** {len(notes)}",
                ],
            )

        prev_blocking = list(blocking)
        if test_rc != 0:
            prev_blocking.append(f"Tests failed (exit {test_rc}): {', '.join(failing_ids) or 'see test log'}")

    return finish_and_report(
        "MAX_CYCLES",
        {"cycles": max_cycles, "reviewer": last_reviewer, "last_reviewed_tree": last_reviewed_tree, "blocking": prev_blocking, "notes": notes},
        [
            f"- Reached max cycles ({max_cycles}) with {len(prev_blocking)} blocking item(s) left. Resume with `--resume {transcript.dir}`.",
            *(f"  - {b}" for b in prev_blocking[:5]),
        ],
    )
