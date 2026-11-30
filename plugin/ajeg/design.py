# ajeg — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
"""ajeg design — Story + demo-data + clickable mock.html (create or edit), static & browser checks.

Enforces L6 (every card/column names its data source) and L7 (unresolved data-source gaps
return BACK_TO_PREP before Build). Reuses build-kit-mock-check / build-kit-mock-walk when
available, with a built-in static HTML fallback so checks always run.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Any

from .config import load_repo_settings
from .runner import ModelInvokeFn, ModelRunner, run_bounded_proc
from .transcript import RunTranscript


def _find_tool(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    sibling = Path(__file__).resolve().parents[1] / "bin" / name
    if sibling.is_file() and os.access(sibling, os.X_OK):
        return str(sibling)
    return None


def static_mock_check(out_dir: Path) -> tuple[bool, str]:
    """Built-in static checks on mock.html, demo-story.md, and demo-data.json when build-kit-mock-check is absent."""
    issues: list[str] = []
    mock = out_dir / "mock.html"
    if not mock.is_file() or mock.stat().st_size == 0:
        return False, "mock.html is missing or empty"
    html = mock.read_text(encoding="utf-8", errors="replace")
    if not re.search(r"<meta[^>]+name=['\"]viewport['\"]", html, re.I):
        issues.append("mock.html is missing a viewport meta tag")
    if re.search(r"<script[^>]+src=['\"]https?://", html, re.I):
        issues.append("external script URL is forbidden in self-contained mock.html")
    if re.search(r"\b(lorem ipsum|dummy data|placeholder text)\b", html, re.I):
        issues.append("mock.html contains placeholder/dummy wording")
    demo_data = out_dir / "demo-data.json"
    if not demo_data.is_file():
        issues.append("demo-data.json is missing")
    else:
        try:
            json.loads(demo_data.read_text(encoding="utf-8"))
        except ValueError as exc:
            issues.append(f"demo-data.json is invalid JSON: {exc}")
    story = out_dir / "demo-story.md"
    if not story.is_file():
        issues.append("demo-story.md is missing")
    else:
        st = story.read_text(encoding="utf-8", errors="replace")
        if not re.search(r"^##\s+Screens\b", st, re.M | re.I):
            issues.append("demo-story.md is missing a '## Screens' heading")
        if not re.search(r"^##\s+Data Sources\b", st, re.M | re.I):
            issues.append("demo-story.md is missing a '## Data Sources' section (L6)")
    if issues:
        return False, "; ".join(issues)
    return True, "static mock check passed"


def _run_mock_checks(
    out_dir: Path,
    project_dir: Path,
    coverage_cmd: str,
    transcript: RunTranscript,
    round_num: int,
) -> tuple[bool, bool, list[str]]:
    """Run static mock check, optional browser walk, and optional coverage command.

    Returns (all_passed, browser_walked, failure_reasons).
    """
    failures: list[str] = []
    browser_walked = False

    mock_check_bin = _find_tool("build-kit-mock-check")
    if mock_check_bin and (out_dir / "demo-story.md").is_file():
        log_p = transcript.dir / f"{transcript.next_prefix(f'check-static-r{round_num}')}.log"
        proc = run_bounded_proc(
            [mock_check_bin, str(out_dir / "mock.html"), str(out_dir / "demo-story.md")],
            cwd=project_dir,
            timeout_s=60,
            idle_s=60,
            log_path=log_p,
        )
        transcript.record_step(
            label=f"check:static:r{round_num}",
            provider="shell",
            model="mock-check",
            status="ok" if proc.exit_code == 0 else "fail",
            duration_s=proc.duration_s,
            exit_code=proc.exit_code,
            raw_log=log_p.name,
            note=proc.output.strip()[:200],
        )
        if proc.exit_code != 0:
            failures.append(f"mock-check failed: {proc.output.strip()[:300] or f'exit {proc.exit_code}'}")
        if not (out_dir / "demo-data.json").is_file():
            failures.append("demo-data.json is missing")
        else:
            try:
                json.loads((out_dir / "demo-data.json").read_text(encoding="utf-8"))
            except ValueError as exc:
                failures.append(f"demo-data.json is invalid JSON: {exc}")
        st_txt = (out_dir / "demo-story.md").read_text(encoding="utf-8", errors="replace")
        if not re.search(r"^##\s+Data Sources\b", st_txt, re.M | re.I):
            failures.append("demo-story.md is missing a '## Data Sources' section (L6)")
    else:
        ok, msg = static_mock_check(out_dir)
        transcript.record_step(
            label=f"check:static:r{round_num}",
            provider="python",
            model="builtin-mock-check",
            status="ok" if ok else "fail",
            duration_s=0.0,
            exit_code=0 if ok else 1,
            note=msg,
        )
        if not ok:
            failures.append(msg)

    walk_bin = _find_tool("build-kit-mock-walk")
    if walk_bin:
        log_p = transcript.dir / f"{transcript.next_prefix(f'check-walk-r{round_num}')}.log"
        proc = run_bounded_proc([walk_bin, str(out_dir / "mock.html"), str(project_dir)], cwd=project_dir, timeout_s=120, idle_s=120, log_path=log_p)
        skipped = proc.exit_code == 3 or bool(re.search(r"browser walk skipped", proc.output, re.I))
        if proc.exit_code == 0 and not skipped:
            browser_walked = True
        elif not skipped:
            failures.append(f"mock-walk failed: {proc.output.strip()[:300] or f'exit {proc.exit_code}'}")
        transcript.record_step(
            label=f"check:walk:r{round_num}",
            provider="shell",
            model="mock-walk",
            status="skipped" if skipped else ("ok" if proc.exit_code == 0 else "fail"),
            duration_s=proc.duration_s,
            exit_code=proc.exit_code,
            raw_log=log_p.name,
            note="browser walk skipped" if skipped else proc.output.strip()[:200],
        )

    if coverage_cmd:
        log_p = transcript.dir / f"{transcript.next_prefix(f'check-coverage-r{round_num}')}.log"
        demo_abs = str((out_dir / "demo-data.json").resolve())
        cmd = coverage_cmd.replace("{demoData}", demo_abs)
        proc = run_bounded_proc(["/bin/sh", "-c", cmd], cwd=project_dir, timeout_s=120, idle_s=120, log_path=log_p)
        transcript.record_step(
            label=f"check:coverage:r{round_num}",
            provider="shell",
            model="coverage",
            status="ok" if proc.exit_code == 0 else "fail",
            duration_s=proc.duration_s,
            exit_code=proc.exit_code,
            raw_log=log_p.name,
            note=proc.output.strip()[:200],
        )
        if proc.exit_code != 0:
            failures.append(f"coverageCmd failed: {proc.output.strip()[:300] or f'exit {proc.exit_code}'}")

    return len(failures) == 0, browser_walked, failures


def run_design(
    *,
    out_dir: str,
    ask: str = "",
    edit: str = "",
    repo: str | None = None,
    coverage_cmd: str = "",
    trust_config: bool = False,
    context: str = "",
    look: str = "",
    screens: str = "",
    max_fixes: int = 2,
    model_overrides: dict[str, list[str]] | None = None,
    invoker: ModelInvokeFn | None = None,
    run_dir: Path | None = None,
) -> dict[str, Any]:
    edit_mode = bool(edit.strip())
    if not edit_mode and not ask.strip():
        return {"status": "NO_INPUT", "note": "pass --ask (create) or --edit (edit existing mock)"}

    out_path = Path(out_dir).resolve()
    out_path.mkdir(parents=True, exist_ok=True)
    project_path = Path(repo).resolve() if repo else out_path

    settings = load_repo_settings(str(project_path), model_overrides=model_overrides)
    effective_cov = coverage_cmd.strip()
    if not effective_cov and repo:
        cfg_design = settings.raw_config.get("design") if isinstance(settings.raw_config.get("design"), dict) else {}
        cfg_cov = str(cfg_design.get("coverageCmd", "")).strip()
        if cfg_cov:
            if not trust_config and not settings.trusted:
                return {
                    "status": "CONFIG_UNTRUSTED",
                    "note": f"design.coverageCmd in {project_path}/.build-kit.json is not approved; run build-kit-trust {project_path} or pass --trust-config",
                }
            effective_cov = cfg_cov

    designer_chain = settings.models.get("design") or settings.models.get("coder") or ["claude:sonnet"]
    eff_max_turns = settings.max_step_turns if settings.max_step_turns > 0 else None
    eff_timeout_s = settings.max_step_seconds if settings.max_step_seconds > 0 else 480.0
    transcript = RunTranscript(
        "design",
        project_path.name,
        run_dir=run_dir,
        meta={"out_dir": str(out_path), "repo": str(project_path), "edit_mode": edit_mode},
    )
    runner = ModelRunner(transcript, invoker=invoker)

    def finish(status: str, extra: dict[str, Any], bullets: list[str]) -> dict[str, Any]:
        transcript.finish(status, extra)
        report = transcript.render_report("ajeg design REPORT", bullets)
        if repo:
            transcript.append_devlog_cost(project_path / "DEVLOG.md")
        return {
            "status": status,
            "out_dir": str(out_path),
            "mock": str(out_path / "mock.html"),
            "run_dir": str(transcript.dir),
            "report": str(report),
            "totals": transcript.totals(),
            **extra,
        }

    story_path = out_path / "demo-story.md"
    data_path = out_path / "demo-data.json"
    mock_path = out_path / "mock.html"

    if edit_mode:
        if not mock_path.is_file():
            return finish("MOCK_MISSING", {"note": f"no mock.html found at {mock_path}"}, [f"- Missing `{mock_path}` for edit mode."])
        before = mock_path.read_text(encoding="utf-8", errors="replace")
        edited = False
        for entry in designer_chain:
            prompt = (
                f"Edit the existing self-contained mock at {mock_path} (and {data_path} if needed) per this request:\n{edit}\n"
                + (f"Context: {context}\n" if context else "")
                + "Keep every card/column's data-source tag visible (L6: stored, typed by whom on which screen, calculated, or client-filled). "
                "Keep zero external script URLs and zero placeholder/dummy text. Edit files in place."
            )
            res = runner.invoke(
                label=f"design:edit:{entry}",
                entry=entry,
                prompt=prompt,
                cwd=project_path,
                mode="write",
                timeout_s=eff_timeout_s,
                max_turns=eff_max_turns,
                extra_dirs=[out_path],
            )
            if res.status == "cap_hit":
                return finish("STEP_CAP_HIT", {"step": f"design:edit:{entry}", "note": res.note}, [f"- **Step cap hit** on `design:edit:{entry}`: {res.note}"])
            if res.status == "ok" and mock_path.is_file() and mock_path.read_text(encoding="utf-8", errors="replace") != before:
                edited = True
                break
        if not edited:
            return finish("MOCK_FAILED", {"note": "no editor modified mock.html"}, ["- Edit mode failed: mock.html was not changed."])
    else:
        # Phase 1: Story + Demo data (L6 data sources explicit!)
        story_prompt = (
            f"DESIGN STORY for {settings.owner}. Ask:\n{ask}\n"
            + (f"Context: {context}\n" if context else "")
            + (f"Screens: {screens}\n" if screens else "")
            + (f"Visual look: {look}\n" if look else "")
            + f"Write two files inside {out_path}:\n"
            + f"1. {story_path}: end-to-end user walk covering every role and state, a '## Screens' heading listing every screen with its explicit '#screen-id', plus a '## Data Sources' table naming for EVERY card/column/field where its data comes from (stored field, typed by whom on which screen, calculated from what, or client-filled form). List under '## Data Gaps' ONLY missing data sources, architecture gaps, or scope questions that need a plan change — put small wording/copy notes under '## Copy Notes' instead.\n"
            + f"2. {data_path}: realistic JSON demo data covering every role and state (no lorem ipsum or dummy strings)."
        )
        sres = runner.invoke(
            label="design:story",
            entry=designer_chain[0],
            prompt=story_prompt,
            cwd=project_path,
            mode="write",
            timeout_s=eff_timeout_s,
            max_turns=eff_max_turns,
            extra_dirs=[out_path],
        )
        if sres.status == "cap_hit":
            return finish("STEP_CAP_HIT", {"step": "design:story", "note": sres.note}, [f"- **Step cap hit** on `design:story`: {sres.note}"])
        if sres.status != "ok" or not story_path.is_file():
            return finish("MOCK_FAILED", {"note": f"story step failed: {sres.note}"}, [f"- Story failed: {sres.note}"])

        # Phase 2: Clickable self-contained mock.html
        mock_prompt = (
            f"BUILD a single self-contained clickable HTML mock at {mock_path} from {story_path} and {data_path}.\n"
            + (f"Visual look: {look}\n" if look else "")
            + "Requirements: zero external script URLs, zero lorem/dummy text, every route/tab clickable, "
            "and a visible data-source badge/tag on every card or column (L6). Edit only inside "
            f"{out_path}."
        )
        mres = runner.invoke(
            label="design:mock",
            entry=designer_chain[0],
            prompt=mock_prompt,
            cwd=project_path,
            mode="write",
            timeout_s=eff_timeout_s,
            max_turns=eff_max_turns,
            extra_dirs=[out_path],
        )
        if mres.status == "cap_hit":
            return finish("STEP_CAP_HIT", {"step": "design:mock", "note": mres.note}, [f"- **Step cap hit** on `design:mock`: {mres.note}"])
        if mres.status != "ok" or not mock_path.is_file():
            return finish("MOCK_FAILED", {"note": f"mock step failed: {mres.note}"}, [f"- Mock generation failed: {mres.note}"])

    # Phase 3: Check & bounded fix loop (max_fixes)
    browser_walked = False
    last_failures: list[str] = []
    for rnd in range(0, max_fixes + 1):
        passed, walked, failures = _run_mock_checks(out_path, project_path, effective_cov, transcript, rnd)
        browser_walked = browser_walked or walked
        last_failures = failures
        if passed:
            # L7 check: if demo-story.md flags unresolved Data Gaps, return BACK_TO_PREP.
            data_gaps: list[str] = []
            if story_path.is_file():
                st = story_path.read_text(encoding="utf-8", errors="replace")
                m = re.search(r"^##\s+Data Gaps\s*$([\s\S]*?)(?=^##\s|\Z)", st, re.M | re.I)
                if m:
                    for ln in m.group(1).splitlines():
                        c = re.sub(r"^(?:[-*•]\s+|\d+[.)]\s+)", "", ln.strip()).strip()
                        if c and not re.match(r"^(none|no gaps|n/a)\.?$", c, re.I):
                            data_gaps.append(c)
            if data_gaps:
                return finish(
                    "BACK_TO_PREP",
                    {
                        "browser_walked": browser_walked,
                        "data_gaps": data_gaps,
                        "routing_hint": "Only re-run ajeg prep if a gap changes architecture, data model, or scope. If the owner already answered small/copy gaps in chat, take the Small lane or ajeg build directly.",
                    },
                    [
                        f"- Mock checks passed, but {len(data_gaps)} data-source gap(s) flagged (L6/L7):",
                        *(f"  - {g}" for g in data_gaps[:5]),
                        "- **Routing:** re-run `ajeg prep` only for architecture/data-model/scope changes; owner-settled copy or small gaps go straight to Small lane / `ajeg build`.",
                    ],
                )
            return finish(
                "MOCK_READY",
                {"browser_walked": browser_walked, "file_url": mock_path.as_uri()},
                [
                    f"- **Mock:** {mock_path.as_uri()}",
                    f"- **Browser walked:** {'yes' if browser_walked else 'static checks only'}",
                ],
            )
        if rnd < max_fixes:
            fix_prompt = (
                f"Fix ONLY these check failures in {mock_path} (and {data_path} if needed):\n"
                + "\n".join(f"- {x}" for x in failures)
            )
            fres = runner.invoke(
                label=f"design:fix:r{rnd + 1}",
                entry=designer_chain[0],
                prompt=fix_prompt,
                cwd=project_path,
                mode="write",
                timeout_s=eff_timeout_s,
                max_turns=eff_max_turns,
                extra_dirs=[out_path],
            )
            if fres.status == "cap_hit":
                return finish("STEP_CAP_HIT", {"step": f"design:fix:r{rnd + 1}", "note": fres.note}, [f"- **Step cap hit** on `design:fix:r{rnd + 1}`: {fres.note}"])

    return finish(
        "MOCK_FAILED",
        {"browser_walked": browser_walked, "failures": last_failures},
        [f"- Mock checks still failing after {max_fixes} fix round(s): {'; '.join(last_failures)}"],
    )
