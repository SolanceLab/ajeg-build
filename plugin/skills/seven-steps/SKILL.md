---
name: seven-steps
description: >-
  Load this before starting any request to build, add, write, create, fix or implement something people will use: a feature, landing page, README ("write a README"), profile page or bio, CSV export, or a bug fix to get out ("fix the bug and get the fix out", "fix it and ship it", "start to finish"). Sets the order of work: Prep, Design, Build, Verify, Debug, Ship, Learn. Not for questions about code or quick one-off answers.
---

# Seven steps

These steps are for any work that ends up in a repo or in front of people: code, pages, READMEs, documents, designs. Every step is one command, `ajeg <step>`, from this plugin: resolve the plugin root from this skill's location (`../..`) and run `<plugin root>/bin/ajeg` (Python 3, standard library only). Run `ajeg <step> --help` for every flag. Each command prints one JSON object and keeps a full transcript of the run, with its cost, under `~/.local/state/ajeg/runs/`.

For a new or fuzzy ask, start with this plugin's `talk-first` skill (sketch, agree, one yes). Before any publish, release, tag or store change, load this plugin's `ship-rail` skill.

## Pick the lane first (say the lane and why in one line)
- **Small** (≤2 files, ~50 lines, no auth/access/money/secrets/public surface): edit directly, run quick tests, one different-company diff review, full tests once (`ajeg verify --skip-walk`), then `ajeg ship`. Skip Prep and Build.
- **Medium** (clear ask, testable code): write the plan in chat, confirm with the owner, then run `ajeg build --plan-file <file>`. Skip Prep.
- **Big** (fuzzy, crosses systems, or new public work): `talk-first` in chat → `ajeg prep` → owner reviews `handoff.md` → `ajeg design` (if user-facing) → `ajeg build` → `ajeg verify` → `ajeg ship` → `ajeg learn`.

## The 7 commands

### 1. Prep (after `talk-first` in chat gives you the owner's approved goal + sketch)
Never run `ajeg prep` without an approved `--goal`. Keep `--share-ask` OFF for private asks.
```bash
ajeg prep \
  --repo <repo> \
  --ask "<owner's literal ask>" \
  --goal "<approved goal from talk-first>" \
  --goal-source "<owner name>" \
  --sketch-file <path-to-approved-sketch> \
  --out-dir <repo>/plans
```
- **Resuming after a partial run (never redo finished steps!):** pass `--resume` (auto-skips every completed step up to the first missing/unreviewed phase) or `--from <review|judge|handoff>` with the same `--ask` / `--date` / `--slug`.
**After it finishes:** open `handoff` and `report` from the JSON result with the owner in chat. Update `plan.md` with any edits the owner makes before running Build.

### 2. Design (whenever a person looks at or uses the result)
```bash
# Create a clickable mock (L6 data-source tags enforced)
ajeg design --repo <repo> --out-dir <dir> --ask "<design brief>"

# Edit an existing mock
ajeg design --repo <repo> --out-dir <dir> --edit "<requested changes>"
```
- `MOCK_READY` → show the owner the `file_url` and walk it together.
- `BACK_TO_PREP` → show the returned `data_gaps`. Re-run `ajeg prep` **only** when a gap changes architecture, data model, or scope. If the owner answers small/copy gaps directly in chat, take the **Small lane** or `ajeg build` with their answers as `--task` (never re-run full Prep + full Design for settled sentences).

### 3. Build (Plan → Code → Quick Tests → Different-Company Review → Full Tests → GREEN)
Always pass `--quick-test-cmd` (fast subset) alongside `--test-cmd` (full suite) when the repo has both.
```bash
ajeg build \
  --repo <repo> \
  --task "<what to build/fix>" \
  --plan-file <path-to-approved-plan.md> \
  --quick-test-cmd "<fast test command>" \
  --test-cmd "<full test command>" \
  --coder claude:sonnet \
  --checker codex:default,agy:default
```
- **Model mixing (save Claude weekly quota):** you can swap any two different companies (`--coder codex:default --checker agy:default` or `--coder agy:default --checker codex:default` uses **0% Claude weekly quota**; `--coder claude:sonnet --checker codex:default,agy:default` uses Claude to code).
- **`@file` inputs:** `--task @path/to/task.md` reads the brief from disk (same as `--ask @file`).
- **Resuming a stopped build:** pass `--resume <prev-run-dir>` to carry forward the code already in the working tree, the original `base_tree`, `pinned-plan.md`, and the last reviewer's blocking findings (you can also switch `--coder` / `--checker` on resume).
- **Large diffs:** diffs over 60 KB are automatically split by file into bounded review chunks so every line is reviewed and `FIX` findings are never dropped.
- **Per-step caps:** defaults to **15 turns** (stops runaway Claude loops between turns before cache reads blow up weekly quota) and **480 seconds** (8 min) per model step (`limits.max_step_turns` / `limits.max_step_seconds` in `~/.config/build-kit/settings.json`, or `--max-step-turns` / `--max-step-seconds`; pass `0` to disable). Hitting a cap stops cleanly with `status == "STEP_CAP_HIT"` and a `--resume` command.
- Add `--allow-test-edits` only when the approved plan requires adding/updating tests.
- Accept only `status == "GREEN"`. Always show the owner `diff_stat`, `report`, and any returned `notes` (noted, not built).

### 4. Verify (runs full suite once, writes DEVLOG receipt, prepares owner walk)
```bash
# Full tests + receipt + walk prep -> READY_TO_WALK
ajeg verify --repo <repo> --item <item-name> --full-cmd "<full test command>" --log <score-file>

# Tests + receipt only (no walk prep) -> VERIFIED
ajeg verify --repo <repo> --item <item-name> --full-cmd "<full test command>" --skip-walk
```
- Screen check: `ajeg verify --ui` opens the running app's routes (`verify.ui.url` and `verify.ui.routes` in `.build-kit.json`) at 390, 768 and 1280px and reports console and page errors, failed requests, HTTP errors, sideways overflow and small touch targets, with a screenshot per route and size. A redirect away from a route is a finding unless the route expects it. In a repo with a `verify.ui` block, Verify also runs it by itself when the change touches UI files. Exit 1 = findings; exit 2 = it could not run (no Playwright, no browser, no url or routes, app not answering), which is never a pass. Needs Playwright.
- Repo `.build-kit.json` commands are trust-gated (`~/.config/build-kit/trusted.json`); pass `--trust-config` only with owner approval.

### 5. Debug (only when Verify fails and root cause needs investigation)
```bash
ajeg debug \
  --repo <repo> \
  --symptom "<exact failure>" \
  --project <project-name> \
  --topic <area> \
  --test-cmd "<full test command>"
```
- Add `--build` to hand an approved `medium`/`big` fix straight into `ajeg build` → `FIXED_GREEN`.
- On `STOP_DESIGN` or `REOPEN_PLAN`, stop and bring it to the owner.

### 6. Ship (strictly read-only pre-flight — never pushes or publishes)
```bash
ajeg ship --repo <repo> [--tag vX.Y.Z]
```
- Runs `rule-check` (your own rules in `~/.config/build-kit/rules.json`) + `publish_gate.py`.
- Only when `status == "READY_TO_SHIP"`, ask the owner for explicit authorization before running any `git push` or release command.

### 7. Learn (human-checked lessons + walk score + repeats)
Never approve or drop a lesson without the owner's own words.
```bash
ajeg learn --repo <repo> walk --log <score-file> --item <item-name>
ajeg learn --repo <repo> propose --step <step> --lesson "<short lesson>" --evidence "<evidence>"
ajeg learn --repo <repo> list --status proposed
# Show proposed list to owner in plain words, then record their exact words:
ajeg learn --repo <repo> approve L1 --who "<owner>" --words "<owner's exact words>"
ajeg learn --repo <repo> drop L2 --who "<owner>" --words "<owner's exact words>"
ajeg learn --repo <repo> repeats
```

### Clear goal, loose details (before Prep)
When the goal is clear but details are loose, `talk-first` agrees defaults and acceptance criteria with the owner, then records them:
```bash
ajeg clarify --goal "<goal>" --default "<detail: choice>" --accept "<how we will know it works>"   # repeat --default and --accept
ajeg prep --repo <repo> --ask "<ask>" --goal "<goal>" --clarify <path printed by ajeg clarify> --clarify-public <approved generic wording>   # the public wording is needed unless --share-ask is on
```
It writes `clarify.md` in the run folder (no model, a transcript and a cost line). Exit 0: written. Exit 2: the run could not complete (missing goal, default or criterion; or the file or receipt could not be written) and may have left partial files; never treat it as done or use what it left.

### Review a written file (any time)
Plans, essays, critiques and scripts get a reviewer from a different company than their author. Tell it who wrote the file.
```bash
ajeg review <file> --brief "<what it must achieve, for whom>" --author-company <anthropic|openai|google|xai>
```
Exit 0: approved with nothing blocking (noted items are still listed). Exit 1: a blocking finding (all findings listed most serious first). Exit 2: it could not run (unknown author company, no different-company reviewer answered in the required format); never treat exit 2 as a pass.

## Notes for the calling session
- Run long `ajeg prep` / `ajeg build` commands in the background (or with a 10-minute Bash timeout) so they never time out prematurely.
- Never paraphrase or hide `status`, `report`, `notes`, or failures: report the exact `status`, link `report` (`REPORT.md`), and hand `run_dir` if the owner wants to inspect any raw prompt, diff, or reviewer log.
- Your own overrides load automatically from `~/.config/build-kit/` (`settings.json`, `models.json`, `coder-rules.md`, `rules.json`, `trusted.json`).
