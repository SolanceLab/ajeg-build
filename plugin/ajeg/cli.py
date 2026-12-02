# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""CLI entry point for the Ajeg steps: prep, design, build, verify, debug, ship, learn, and review."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .build import run_build
from .config import ConfigError
from .debug import run_debug
from .design import run_design
from .learn import decide_lesson, find_repeats, list_lessons, propose_lesson, record_walk
from .prep import run_prep
from .review import run_review
from .clarify import run_clarify
from .ship import run_ship
from .transcript import ReceiptError, receipt_failures, reset_receipt_failures
from .verify import run_verify


def _parse_model_overrides(items: list[str] | None) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for raw in items or []:
        if "=" not in raw:
            raise ConfigError(f"--model must be role=provider:model[,provider:model], got: {raw}")
        role, chain_str = raw.split("=", 1)
        out[role.strip()] = [c.strip() for c in chain_str.split(",") if c.strip()]
    return out


def _read_at_file(value: str) -> str:
    if value.startswith("@") and len(value) > 1:
        return Path(value[1:]).expanduser().read_text(encoding="utf-8")
    return value


EXIT_OK, EXIT_PROBLEMS, EXIT_CANNOT_RUN = 0, 1, 2
OK_STATUSES = {"OK", "GREEN", "MOCK_READY", "VERIFIED", "READY_TO_WALK", "READY_TO_BUILD", "FIXED_GREEN", "READY_TO_SHIP", "PROPOSED", "APPROVED", "DROPPED", "WALKED"}
# A check that could not run is never a pass and never a finding: exit 2.
CANNOT_RUN_STATUSES = {"CANNOT_RUN", "CONFIG_ERROR", "UNREVIEWED", "UNAVAILABLE_REVIEWER", "RECEIPT_ERROR"}
# Steps that use the full 0 / 1 / 2 meaning. Verify uses it for the screen check; the older steps keep exit 1 for every non-OK status; only a receipt failure exits 2 for every step.
THREE_WAY_COMMANDS = {"review", "clarify", "verify"}  # audit joins in 1.2.0


def exit_code_for(command: str, result: dict) -> int:
    """0 = ran, no problems; 1 = ran, found problems; 2 = could not run."""
    status = result.get("status")
    if status in OK_STATUSES:
        return EXIT_OK
    if status in ("ABORT_SHARED_HISTORY", "ABORT_CLARIFY_READABLE"):  # privacy refusals: nothing ran
        return EXIT_CANNOT_RUN
    if command in THREE_WAY_COMMANDS and status in CANNOT_RUN_STATUSES:
        return EXIT_CANNOT_RUN
    return EXIT_PROBLEMS


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ajeg", description="Ajeg CLI — steady, traceable seven-step builds.")
    p.add_argument("--version", action="version", version=f"ajeg {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    # 1. ajeg prep
    pr = sub.add_parser("prep", help="Step 1: Frame, research, map, plan, review, judge, and write hand-off.")
    pr.add_argument("--repo", default=".", help="Target repository path")
    pr.add_argument("--ask", required=True, help="Owner's literal ask (or @path to read from file)")
    pr.add_argument("--goal", default="", help="Approved goal from talk-first")
    pr.add_argument("--goal-source", default="the user", help="Who gave the goal")
    pr.add_argument("--sketch", default="", help="Approved sketch text")
    pr.add_argument("--sketch-file", default="", help="Read approved sketch verbatim from file")
    pr.add_argument("--date", default=None, help="YYYY-MM-DD (default: today)")
    pr.add_argument("--out-dir", default=None, help="Output parent folder (default: <workspace>/specs)")
    pr.add_argument("--slug", default=None, help="Optional folder slug")
    pr.add_argument("--context", default="", help="Optional session context")
    pr.add_argument("--owner", default=None, help="Owner display name")
    pr.add_argument("--workspace", default=None, help="Workspace path override")
    pr.add_argument("--decisions", default=None, help="Decision record path override")
    pr.add_argument("--share-ask", action="store_true", help="Allow outside models to see literal ask and lessons")
    pr.add_argument("--resume", action="store_true", help="Reuse completed phase files in the existing prep folder and continue from the first unfinished step")
    pr.add_argument("--from", dest="from_step", default=None, choices=("frame", "research", "mapping", "plan", "review", "judge", "handoff"), help="Reuse earlier steps and start re-running from this phase")
    pr.add_argument("--model", action="append", help="Override model chain: role=provider:model,...")
    pr.add_argument("--clarify", default=None, help="Agreed details file written by `ajeg clarify` (read as an input)")
    pr.add_argument("--clarify-public", default=None, help="Your approved public wording of the agreed details (generic, no private names or paths). Required with --clarify unless --share-ask is on; outside reviewers see only this")
    pr.add_argument("--run-dir", default=None, help="Explicit transcript folder path")

    # ajeg clarify
    cl = sub.add_parser("clarify", help="Record a clear goal with its chosen defaults and acceptance criteria in clarify.md (exit 0 written, 2 could not run).")
    cl.add_argument("--goal", default="", help="The goal, in the owner's words (required: a missing goal is a recorded exit 2)")
    cl.add_argument("--goal-source", default="the user", help="Who gave the goal")
    cl.add_argument("--default", dest="defaults", action="append", default=[], help="A loose detail and the default chosen for it (repeat per detail)")
    cl.add_argument("--accept", action="append", default=[], help="An acceptance criterion: how we will know it works (repeat per criterion)")
    cl.add_argument("--repo", default=".", help="Project folder (names the run; default: current)")
    cl.add_argument("--run-dir", default=None, help="Explicit run folder; clarify.md is written there")

    # ajeg review
    rv = sub.add_parser("review", help="Review one written file against a brief with a reviewer from a different company (exit 0 clean, 1 findings, 2 could not run).")
    rv.add_argument("file", help="The written file to review (plan, essay, critique, script)")
    rv.add_argument("--brief", default="", help="Required. What the file must achieve and for whom (or @path to read from file); a missing brief is a recorded exit 2")
    rv.add_argument("--author-company", default="", help="Required. Company of the model that wrote the file: anthropic, openai, google or xai (provider names also work)")
    rv.add_argument("--repo", default=".", help="Folder the reviewer runs in (default: current)")
    rv.add_argument("--reviewer", default=None, help="Comma-separated reviewer chain, e.g. codex:default,agy:default")
    rv.add_argument("--model", action="append", help="Override model chain: role=provider:model,...")
    rv.add_argument("--run-dir", default=None, help="Explicit transcript folder path")

    # 2. ajeg design
    ds = sub.add_parser("design", help="Step 2: Create or edit a clickable mock with L6 data-source checks.")
    ds.add_argument("--out-dir", required=True, help="Output folder for demo-story.md, demo-data.json, mock.html")
    ds.add_argument("--ask", default="", help="Design ask (create mode)")
    ds.add_argument("--edit", default="", help="Edit instructions (edit mode)")
    ds.add_argument("--repo", default=None, help="Optional target repository path")
    ds.add_argument("--coverage-cmd", default="", help="Optional coverage command")
    ds.add_argument("--trust-config", action="store_true", help="Approve repo design.coverageCmd for this run")
    ds.add_argument("--context", default="", help="Additional design context")
    ds.add_argument("--look", default="", help="Visual direction")
    ds.add_argument("--screens", default="", help="Screen list")
    ds.add_argument("--max-fixes", type=int, default=2, help="Max automated fix rounds (default: 2)")
    ds.add_argument("--model", action="append", help="Override model chain")
    ds.add_argument("--run-dir", default=None, help="Explicit transcript folder path")

    # 3. ajeg build
    bd = sub.add_parser("build", help="Step 3: Build an approved plan with a different-company reviewer.")
    bd.add_argument("--repo", default=".", help="Target git repository path")
    bd.add_argument("--task", required=True, help="What to build or fix (or @path to read from file)")
    bd.add_argument("--plan-file", default=None, help="Path to pinned plan file")
    bd.add_argument("--pinned-plan", default=None, help="Inline pinned plan text")
    bd.add_argument("--test-cmd", default="", help="Full test command")
    bd.add_argument("--quick-test-cmd", default="", help="Fast test command for build rounds")
    bd.add_argument("--allow-test-edits", action="store_true", help="Allow coder to edit test files")
    bd.add_argument("--max-cycles", type=int, default=2, help="Max code/review cycles (default: 2)")
    bd.add_argument("--max-plan-rounds", type=int, default=3, help="Max unpinned plan cross-check rounds")
    bd.add_argument("--resume", default=None, help="Previous build run folder to resume from (keeps code in working tree + last blocking findings)")
    bd.add_argument("--max-step-turns", type=int, default=None, help="Per-step model turn cap for Claude (default: 15 or settings limits.max_step_turns; 0 disables)")
    bd.add_argument("--max-step-seconds", type=float, default=None, help="Per-step timeout in seconds (default: 480 or settings limits.max_step_seconds; 0 disables)")
    bd.add_argument("--coder", default=None, help="Coder entry, e.g. claude:sonnet")
    bd.add_argument("--checker", default=None, help="Comma-separated reviewer chain, e.g. codex:default,agy:default")
    bd.add_argument("--owner", default=None, help="Owner display name")
    bd.add_argument("--workspace", default=None, help="Workspace path override")
    bd.add_argument("--decisions", default=None, help="Decision record path override")
    bd.add_argument("--model", action="append", help="Override model chain")
    bd.add_argument("--run-dir", default=None, help="Explicit transcript folder path")

    # 4. ajeg verify
    vf = sub.add_parser("verify", help="Step 4: Run full tests once, write DEVLOG receipt, prepare walk.")
    vf.add_argument("--repo", default=".", help="Target repository path")
    vf.add_argument("--item", required=True, help="Work item name for the score log")
    vf.add_argument("--full-cmd", default="", help="Full test command override")
    vf.add_argument("--log", default="", help="Score log path override")
    vf.add_argument("--devlog", default="", help="DEVLOG.md path override")
    vf.add_argument("--scope", default="full", choices=("full", "quick"), help="Receipt scope (default: full)")
    vf.add_argument("--session", default="ajeg", help="Session label for receipt")
    vf.add_argument("--trust-config", action="store_true", help="Approve repo verify commands for this run")
    vf.add_argument("--skip-walk", action="store_true", help="Run full tests + receipt only, skip walk prep")
    vf.add_argument("--ui", action="store_true", help="Also open the running app's routes at 390, 768 and 1280px (320px for overflow) and report page problems. In a repo with a verify.ui block it also runs on its own when the change touches UI files. Needs Playwright and verify.ui in .build-kit.json; exit 2 if it cannot run")
    vf.add_argument("--ui-base", default="", help="Git ref the change is measured from when looking for UI files (default: the branch point from main or master, else HEAD)")
    vf.add_argument("--run-dir", default=None, help="Explicit transcript folder path")

    # 5. ajeg debug
    db = sub.add_parser("debug", help="Step 5: Root-cause investigation + different-company check (+ optional --build).")
    db.add_argument("--repo", default=".", help="Target repository path")
    db.add_argument("--symptom", required=True, help="Observed failure or symptom")
    db.add_argument("--project", required=True, help="Project name")
    db.add_argument("--topic", required=True, help="Area or feature affected")
    db.add_argument("--context", default="", help="Extra context")
    db.add_argument("--test-cmd", default="", help="Full test command (used with --build)")
    db.add_argument("--quick-test-cmd", default="", help="Fast test command (used with --build)")
    db.add_argument("--build", action="store_true", help="Hand approved medium/big fix straight into ajeg build")
    db.add_argument("--allow-test-edits", action="store_true", help="Allow test edits if --build runs")
    db.add_argument("--checker", default=None, help="Comma-separated reviewer chain")
    db.add_argument("--owner", default=None, help="Owner display name")
    db.add_argument("--model", action="append", help="Override model chain")
    db.add_argument("--run-dir", default=None, help="Explicit transcript folder path")

    # 6. ajeg ship
    sh = sub.add_parser("ship", help="Step 6: Read-only rule-check + publish_gate pre-flight (never pushes).")
    sh.add_argument("--repo", default=".", help="Target repository path")
    sh.add_argument("--rules", default="", help="Explicit rules.json path")
    sh.add_argument("--gate-script", default="", help="Explicit publish_gate.py path")
    sh.add_argument("--tag", default="", help="Optional release tag passed to publish_gate.py --tag")
    sh.add_argument("--skip-gate", action="store_true", help="Skip publish_gate.py (run rule-check only)")
    sh.add_argument("--trust-config", action="store_true", help="Approve repo ruleCheck.rules for this run")
    sh.add_argument("--model", action="append", help="Override model chain")
    sh.add_argument("--run-dir", default=None, help="Explicit transcript folder path")

    # 7. ajeg learn
    ln = sub.add_parser("learn", help="Step 7: Human-checked lessons, repeats, and walk score.")
    ln.add_argument("--repo", default=".", help="Target repository path")
    ln.add_argument("--file", dest="lessons_file", default="", help="Explicit LESSONS.md path")
    ln_sub = ln.add_subparsers(dest="learn_cmd", required=True)

    lp = ln_sub.add_parser("propose", help="Propose a new lesson (lands as proposed, never auto-approved).")
    lp.add_argument("--step", required=True, help="Step name (prep|design|build|verify|debug|ship|learn)")
    lp.add_argument("--lesson", required=True, help="Short lesson text (no private content)")
    lp.add_argument("--evidence", required=True, help="Concrete evidence from the run")

    ll = ln_sub.add_parser("list", help="List lessons.")
    ll.add_argument("--status", default="", choices=("", "proposed", "approved", "dropped"))

    la = ln_sub.add_parser("approve", help="Approve a proposed lesson with the owner's own words.")
    la.add_argument("lesson_id", help="Lesson id, e.g. L1")
    la.add_argument("--who", required=True, help="Owner name")
    la.add_argument("--words", required=True, help="Owner's exact words")
    la.add_argument("--lesson", default="", help="Optional owner edit to the lesson text")

    ld = ln_sub.add_parser("drop", help="Drop a proposed lesson with the owner's own words.")
    ld.add_argument("lesson_id", help="Lesson id, e.g. L1")
    ld.add_argument("--who", required=True, help="Owner name")
    ld.add_argument("--words", required=True, help="Owner's exact words")

    ln_sub.add_parser("repeats", help="List steps with >=2 approved lessons.")

    lw = ln_sub.add_parser("walk", help="Mark an item walked in the score log.")
    lw.add_argument("--log", required=True, help="Score log path")
    lw.add_argument("--item", required=True, help="Item name")
    lw.add_argument("--lesson", default="", help="Optional approved lesson id")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    ns = parser.parse_args(argv)
    reset_receipt_failures()
    try:
        overrides = _parse_model_overrides(getattr(ns, "model", None))
        run_dir = Path(ns.run_dir) if getattr(ns, "run_dir", None) else None

        if ns.command == "clarify":
            result = run_clarify(goal=ns.goal, goal_source=ns.goal_source, defaults=ns.defaults, accept=ns.accept, repo=ns.repo, run_dir=run_dir)
        elif ns.command == "prep":
            clarify_text = ""
            if ns.clarify:
                try:
                    clarify_text = Path(ns.clarify).expanduser().read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as exc:
                    raise ConfigError(f"could not read the --clarify file {ns.clarify}: {exc}") from exc
                if not clarify_text.strip():
                    raise ConfigError(f"the --clarify file {ns.clarify} is empty")
            public_text = ""
            if ns.clarify_public:
                try:
                    public_text = Path(ns.clarify_public).expanduser().read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError) as exc:
                    raise ConfigError(f"could not read the --clarify-public file {ns.clarify_public}: {exc}") from exc
            ask_text = _read_at_file(ns.ask)
            sketch_text = ns.sketch
            if ns.sketch_file:
                sketch_text = Path(ns.sketch_file).expanduser().read_text(encoding="utf-8")
            result = run_prep(
                repo=ns.repo,
                ask=ask_text,
                goal=ns.goal,
                goal_source=ns.goal_source,
                sketch=sketch_text,
                date_str=ns.date,
                out_dir=ns.out_dir,
                slug=ns.slug,
                context=ns.context,
                owner=ns.owner,
                workspace=ns.workspace,
                decisions=ns.decisions,
                share_ask=ns.share_ask,
                resume=ns.resume,
                from_step=ns.from_step,
                model_overrides=overrides,
                clarify=clarify_text,
                clarify_file=str(Path(ns.clarify).expanduser().resolve()) if ns.clarify else "",
                clarify_public=public_text,
                run_dir=run_dir,
            )
        elif ns.command == "review":
            reviewer = [c.strip() for c in ns.reviewer.split(",") if c.strip()] if ns.reviewer else None
            brief_text, brief_error = "", ""
            try:
                brief_text = _read_at_file(ns.brief)
            except (OSError, RuntimeError, ValueError) as exc:  # RuntimeError: a ~user that cannot be expanded
                brief_error = f"could not read the brief: {exc}"
            result = run_review(
                file=ns.file,
                brief=brief_text,
                repo=ns.repo,
                author_company=ns.author_company,
                reviewer=reviewer,
                model_overrides=overrides,
                run_dir=run_dir,
                brief_error=brief_error,
                brief_source=ns.brief[1:] if ns.brief.startswith("@") and len(ns.brief) > 1 else "",
            )
        elif ns.command == "design":
            result = run_design(
                out_dir=ns.out_dir,
                ask=_read_at_file(ns.ask),
                edit=_read_at_file(ns.edit),
                repo=ns.repo,
                coverage_cmd=ns.coverage_cmd,
                trust_config=ns.trust_config,
                context=ns.context,
                look=ns.look,
                screens=ns.screens,
                max_fixes=ns.max_fixes,
                model_overrides=overrides,
                run_dir=run_dir,
            )
        elif ns.command == "build":
            pinned = ns.pinned_plan
            if ns.plan_file:
                pinned = Path(ns.plan_file).expanduser().read_text(encoding="utf-8")
            checker = [c.strip() for c in ns.checker.split(",") if c.strip()] if ns.checker else None
            result = run_build(
                repo=ns.repo,
                task=_read_at_file(ns.task),
                pinned_plan=pinned,
                test_cmd=ns.test_cmd,
                quick_test_cmd=ns.quick_test_cmd,
                allow_test_edits=ns.allow_test_edits,
                max_cycles=ns.max_cycles,
                max_plan_rounds=ns.max_plan_rounds,
                coder=ns.coder,
                checker=checker,
                owner=ns.owner,
                workspace=ns.workspace,
                decisions=ns.decisions,
                resume_from=ns.resume,
                max_step_turns=ns.max_step_turns,
                max_step_seconds=ns.max_step_seconds,
                model_overrides=overrides,
                run_dir=run_dir,
            )
        elif ns.command == "verify":
            result = run_verify(
                repo=ns.repo,
                item=ns.item,
                full_cmd=ns.full_cmd,
                score_log=ns.log,
                devlog=ns.devlog,
                scope=ns.scope,
                session=ns.session,
                trust_config=ns.trust_config,
                skip_walk=ns.skip_walk,
                run_dir=run_dir,
                ui=ns.ui,
                ui_base=ns.ui_base,
            )
        elif ns.command == "debug":
            checker = [c.strip() for c in ns.checker.split(",") if c.strip()] if ns.checker else None
            result = run_debug(
                repo=ns.repo,
                symptom=_read_at_file(ns.symptom),
                project=ns.project,
                topic=ns.topic,
                context=ns.context,
                test_cmd=ns.test_cmd,
                quick_test_cmd=ns.quick_test_cmd,
                do_build=ns.build,
                allow_test_edits=ns.allow_test_edits,
                checker=checker,
                owner=ns.owner,
                model_overrides=overrides,
                run_dir=run_dir,
            )
        elif ns.command == "ship":
            result = run_ship(
                repo=ns.repo,
                rules_path=ns.rules,
                gate_script=ns.gate_script,
                tag=ns.tag,
                skip_gate=ns.skip_gate,
                trust_config=ns.trust_config,
                model_overrides=overrides,
                run_dir=run_dir,
            )
        elif ns.command == "learn":
            repo_p = Path(ns.repo).resolve()
            if ns.learn_cmd == "propose":
                result = propose_lesson(repo_p, step=ns.step, lesson=ns.lesson, evidence=ns.evidence, lessons_file=ns.lessons_file)
            elif ns.learn_cmd == "list":
                result = list_lessons(repo_p, status_filter=ns.status, lessons_file=ns.lessons_file)
            elif ns.learn_cmd == "approve":
                result = decide_lesson(repo_p, lesson_id=ns.lesson_id, decision="approved", who=ns.who, words=ns.words, edited_lesson=ns.lesson, lessons_file=ns.lessons_file)
            elif ns.learn_cmd == "drop":
                result = decide_lesson(repo_p, lesson_id=ns.lesson_id, decision="dropped", who=ns.who, words=ns.words, lessons_file=ns.lessons_file)
            elif ns.learn_cmd == "repeats":
                result = find_repeats(repo_p, lessons_file=ns.lessons_file)
            elif ns.learn_cmd == "walk":
                result = record_walk(repo_p, score_log=ns.log, item=ns.item, lesson_id=ns.lesson)
            else:
                parser.error(f"unknown learn subcommand: {ns.learn_cmd}")
                return 2
        else:
            parser.error(f"unknown command: {ns.command}")
            return 2
    except ConfigError as exc:
        print(json.dumps({"status": "CONFIG_ERROR", "note": str(exc)}))
        return EXIT_CANNOT_RUN
    except ReceiptError as exc:
        print(json.dumps({"status": "RECEIPT_ERROR", "note": str(exc)}))
        return EXIT_CANNOT_RUN
    except Exception as exc:
        failures = receipt_failures()
        if failures:
            print(json.dumps({"status": "ERROR", "note": str(exc), "receipt_error": "; ".join(failures)}))
            print(f"ajeg: {'; '.join(failures)}", file=sys.stderr)
            return EXIT_CANNOT_RUN
        print(json.dumps({"status": "ERROR", "note": str(exc)}))
        return 1

    failures = receipt_failures()
    if failures:
        result = {**result, "receipt_error": "; ".join(failures)}
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if failures:
        print(f"ajeg: {'; '.join(failures)}", file=sys.stderr)
        return EXIT_CANNOT_RUN
    return exit_code_for(ns.command, result)


if __name__ == "__main__":
    sys.exit(main())
