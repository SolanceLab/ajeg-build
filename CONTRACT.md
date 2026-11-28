# Ajeg contract

## Doors it offers

| Door | What it answers |
|---|---|
| Workflows in `plugin/workflows/` (`work-prep`, `design`, `tag-team`, `verify`, `debug`, `rule-check`, `audit-fix`), run in Claude Code by absolute path | Prep a plan, draw a mock, build with a reviewer from another company, verify once, debug, check your rules, audit and fix |
| Skills `seven-steps`, `talk-first`, `ship-rail` | The order of the steps, a sketch-first talk before planning, the release procedure and its gate |
| `plugin/skills/ship-rail/publish_gate.py <repo>` | PASS or FAIL per release step for a repo; exit 0 only when none fails |
| Tools in `plugin/bin/`: `build-kit-receipt`, `build-kit-runcost`, `build-kit-score-row`, `build-kit-lessons`, `build-kit-handoff`, `build-kit-trust`, `build-kit-detach`, `build-kit-mock-check`, `build-kit-mock-walk`, `build-kit-check-workflows`, `run-bounded` | Receipt, cost and score lines, lessons, hand-off shape, repo approval, detached jobs, mock checks, workflow checks, bounded agent runs |

Exit codes: 0 success; non-zero means the tool refused or failed, and says why on stderr. The tools never stage or commit.

## Data it owns

| Table / bucket / file | What is in it |
|---|---|
| `~/.config/build-kit/settings.json` | Your settings (owner name, workspace, signer, private words, hand-off shape); read by the kit, written only by `build-kit-handoff` |
| `~/.config/build-kit/rules.json` | Your rule list for `rule-check` |
| `~/.config/build-kit/boundaries.json` | Things `audit-fix` must never touch (a JSON array of strings) |
| `<repo>/.build-kit.json` | Per-repo settings; its commands run only after `build-kit-trust <repo>` |
| `<project>/DEVLOG.md` | One receipt or cost line appended under the `<!-- work-map: newest first -->` anchor |
| `<project>/LESSONS.md` | Lessons, each proposed, then approved or dropped with the owner's words |
| Trust records, outside the repo | A hash of each approved `.build-kit.json`, `package.json` and lockfile |

## Settings and secrets it needs

Named here, never valued. Ajeg holds no keys. The model tools it calls must already be installed and logged in.

| Name | What it is |
|---|---|
| `BUILD_KIT_SETTINGS` | Optional. Path of the settings file, instead of `~/.config/build-kit/settings.json` |
