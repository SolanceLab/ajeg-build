# Changelog

## 1.3.0

Every model step counts its tokens.

- agy (Gemini and the other models agy runs) and grok are now called with `--output-format json`. Ajeg reads the reply from that JSON and keeps the step's token usage; grok's reported cost in USD is kept too. Output that is not JSON is still read as plain text, as before.
- Codex steps take their token count from the `tokens used` line Codex prints.
- Run totals, the DEVLOG run line (`tokens`, `top:`) and each step in `run.json` now cover every provider, not only Claude. agy and grok steps also keep their raw `usage` object.

## 1.2.2

`ajeg ship` gathers each rule's evidence first.

- A judgment rule in `rules.json` can carry `gather`: a list of read-only commands (git `log`, `show`, `diff`, `status`, `rev-parse`, `ls-files`, `grep`, `blame`, `cat-file`; or `cat`, `head`, `tail`, `ls`, `find`, `wc` without any option that writes). Ajeg runs them itself, caps the output, and puts it in front of the checker, which stays read-only. Before, a rule that asked the checker to run git could not be checked, because the checker has no shell, and ship stopped. Any other command fails the rule without running the checker.
- Rules without `gather` behave as before; their prompt now says the checker cannot run commands.

## 1.2.1

The reviewer's company is read from the model.

- Fix: cross-company reviewer checks now read a model entry's company from the model name, not only the CLI prefix (`agy:claude-…` is Anthropic, `agy:gpt-…` and `agy:o<digit>…` are OpenAI, `agy:grok-…` is xAI, and `agy:gemini-…` or `agy:default` is Google) across `ajeg build`, `ajeg review`, `ajeg prep`, and `ajeg debug`.

## 1.2.0

The release check accepts plugins that run one shared engine.

- A plugin's server may now run the Antechamber engine at a release tag (`git+https://github.com/SolanceLab/antechamber@vX.Y.Z antechamber-mcp`), not only its own room.
- A server may carry a short fixed list of plain settings: which app started it (`ANTECHAMBER_APP`), Scriptorium's bundled folder inside the plugin (`SCRIPTORIUM_EXTENSION_DIR`), the app's own settings folders passed through (`CODEX_HOME`, `CLAUDE_CONFIG_DIR`, `ANTECHAMBER_AGENT`), and one `--route scriptorium`. Anything else is still refused, and keys never belong in a manifest.
- A refused value is no longer printed in the check's message.

## 1.1.1

Prep now plans from what you agreed, and review stops failing on wording notes.

- Fix: `ajeg prep` passed your approved goal (`--goal`) and sketch (`--sketch` / `--sketch-file`) only to the hand-off writer. The frame, plan, review and judge steps never saw them, so a plan could drop what you had agreed. They now reach the frame and every step that may see them. Without `--share-ask`, a model from another company still never receives the raw goal or sketch: it works from the public frame, which carries them in generic words.
- Fix: the step that applies the judge's gaps now gets the approved goal and sketch too, and is told not to apply a gap that contradicts them; such a gap is recorded as not applied. Without `--share-ask` this step runs on Claude, like the frame and hand-off steps.
- The planner's rule for keeping your literal wording out of `plan.md` now names the approved goal and sketch as well.
- Change: `ajeg review` exits 0 when the reviewer approves with nothing blocking. Noted items are still ranked and printed in the report but no longer turn an approval into `FIX` (exit 1). The reviewer is told to block only on a real bug or an unmet requirement of the brief; wording polish and smaller suggestions go under Noted.

## 1.1.0

Three new checks: a cross-company review of any written piece, a screen check of your app, and a clarify step for clear goals with loose details. A check that cannot run now says so with its own exit code instead of passing quietly. (`ajeg audit`, a check of another agent's claims against the actual changes, and Grok as a sandboxed reviewer are coming in 1.2.0.)

- New: `ajeg review <file> --brief ...`. A reviewer from a different company than the author reads the whole file against the brief and returns findings, most serious first. It records the file's SHA-256 and the author's company. The author's company comes only from `--author-company` (nothing is looked up from earlier run records, so a swapped or stale receipt cannot choose it); without it the run exits 2. Any finding, blocking or not, exits 1; only a clean review exits 0. A missing or non-UTF-8 brief, or an input inside `--run-dir` (as given or through a symlink), exits 2 with a transcript and cost line. The reply must hold exactly one Blocking and one Noted section, each saying `none` or listing findings; a reply that does not is asked for once more, then the run exits 2. A clean review is `APPROVE` with both sections explicitly none. The verdict is the first nonblank line, and text outside the two sections counts as a wrong format. A reviewer's reply is only ever read from the call that produced it, also in a reused `--run-dir`. A repeated section (indented or not), a severity label with no text, or `FIX` with both sections none counts as a wrong format. If it is unknown, or if no different-company reviewer is available or answers, the run exits 2; it never falls back to the author's company. A file that changes during the review, or is too large to send whole (200,000 characters), also exits 2.
- New: `ajeg verify --ui`. After the tests pass, it opens each route of your running app in a browser at 390, 768 and 1280px (plus 320px, checked for sideways overflow only) and lists what it finds by route and size: console errors, uncaught page errors, failed requests, HTTP errors (4xx/5xx), horizontal overflow, and touch targets smaller than the threshold (44px by default; `verify.ui.touchTarget: 24` selects the WCAG minimum; touch targets are checked at 390, 768 and 1280px, and links inside running text, with words on the same rendered line, are skipped, while standalone and navigation links are checked). Any finding exits 1. A route is a path only: it is opened on the scheme and host of `verify.ui.url` and can never change them. Ending on another page is a `redirect` finding unless the route expects it (`{"path": "/old", "redirectTo": "/new"}`); an escaped reserved character such as `%2F` or `%26` is not the same as the plain one. With `startCmd`, the run exits 2 if something already answers at the address before the command runs. It keeps one screenshot per route and size, `ui-findings.json` and the threshold used in the run folder. It uses no model. Playwright is an optional dependency (`pip install playwright` then `playwright install chromium`); without it, without a browser, without `verify.ui.url` and `verify.ui.routes`, or if the app does not answer, the run exits 2 and says why. It never passes without looking.
- Automatic screen check, opt-in: a repo with a `verify.ui` block in `.build-kit.json` gets it whenever the change touches UI files (html, css, jsx, tsx, vue, svelte and similar, plus any `verify.ui.files` patterns), measured from the branch point off main or master, `verify.ui.base` or `--ui-base` (before the first commit: everything). With no `verify.ui` block, Verify works as in 1.0.0 (tests, receipt, walk), and `--ui` exits 2 saying what to configure. If a needed check could not happen (the list of changed files cannot be read, including outside a git repository; `verify.ui` is invalid, incomplete or not approved; there is no test command; or `--ui` was asked for with no `verify.ui`), Verify finishes with its receipt and exits 2. This holds when the tests fail too: the receipt keeps the test failure. Nothing inside an unapproved `verify.ui` is read, so such a repo counts as needing the check. A machine that verifies UI changes in an opted-in repo needs Playwright installed.
- New: `ajeg clarify --goal ... --default ... --accept ...` (repeat `--default` and `--accept`). For a clear goal with loose details: it writes the agreed goal, the defaults chosen and the acceptance criteria to `clarify.md` in the run folder, with a transcript and a cost line. It uses no model. A missing goal, default or criterion exits 2, and so does a file or receipt that cannot be written. `ajeg prep --clarify <file>` reads that file as an input and treats it as decided. Without `--share-ask` it also needs `--clarify-public <file>`, your approved generic wording: that wording is the only text from the details that reaches the planner or an outside reviewer, and it is added to the public frame by prep, not rewritten by a model. Resuming is tied to the `--share-ask` setting and the details: switching `--share-ask` on rebuilds from the frame and removes the earlier output, and a folder that has held a shared ask is never reused with it off (below). The `talk-first` skill has a new branch that runs it, and `seven-steps` routes to it.
- Exit codes: the new steps use 0 (ran, no problems), 1 (ran, found problems), 2 (could not run). The CLI mapping is in place; older steps still exit 1 for any non-OK result, except that Verify's screen check exits 2 when it could not run.
- A transcript, run record, cost-line or DEVLOG receipt write that fails no longer passes quietly: the run exits 2 and says what could not be written. This includes a `DEVLOG.md` that is a symlink or a folder (before, it was skipped silently); a missing `DEVLOG.md` is still skipped.
- Run folders and their files never follow symlinks: a `--run-dir`, or default run folder, that is a symlink or sits under one is refused (the system's own links such as macOS `/tmp` aside), and no report, log, screenshot or other artifact is written through an existing link.
- A folder that has ever held a shared ask (`ASK.txt` in it, or a `--share-ask` run in its records, in the folder or any folder under it) is never reused without `--share-ask`: Prep (its prep folder or `--run-dir`) and Verify (`--run-dir`) exit 2 before anything runs; use a new `--slug` or `--run-dir`, or delete the folder by hand. Nothing is moved or removed: files from an earlier shared run stay where they are until you delete them. Prep without `--share-ask` also refuses a run folder (`--run-dir`, or the default one under `AJEG_STATE_DIR`) inside the workspace, the prep folder or a folder the context names.
- Without `--share-ask`, `ajeg prep` exits 2 before any model runs when the `--clarify` file is in a folder outside reviewers can read.
- The screen check counts both names of a renamed file; treats any HTTP reply at the app address as "the app is up", so error statuses on routes are findings; and with failing tests still exits 2 when Playwright or its browser is missing, when there is no `startCmd` and the app does not answer, or when something already answers before `startCmd` runs (no page is opened).
- `ajeg review` exits 2 with a receipt when an input or brief path has a `~user` that cannot be expanded.
- Prep returns `UNREVIEWED` (not `OK`) when no outside model reviewed the plan.

## 1.0.0

Ajeg is now one local command: `ajeg prep`, `design`, `build`, `verify`, `debug`, `ship`, `learn`.

**One engine**
- The seven steps run from `plugin/bin/ajeg` (Python 3, standard library only) on your own computer, with a full transcript of every run and its cost written per run.
- The Claude Code Workflow runner (seven `.js` workflows), its runner, planner and coder agents, and the helpers only they used are retired. The skills, the ship-rail release checks and the small tools the CLI still calls stay.
- Runs from Claude Code, Codex and Antigravity alike, since the steps are a plain command.

**Ship-rail**
- The gate runs the release check that ships beside it (unless `SHIP_RAIL_RELEASE_CHECK` points elsewhere).
- READMEs may open with a centred banner instead of a `# title`.
- A shipped plugin must carry the update notice (`hooks/update_check.py`, its SessionStart hook, and an auto-update note in the README).
- The yes-writer's refusal names the missing `<!-- work-map: newest first -->` line.

**Updates**
- Ajeg itself now tells you when a newer version is out (once a day, version number only; switch it off with `update_check`).

## 0.9.0

Tag-team works again, and every step costs less.

**The fix**
- The outside reviewer now gets the whole change inside its prompt, read from standard input, so it runs nothing. Since 22 Nov it had been told to build the diff itself with a command its read-only sandbox refuses, so it reviewed only part of each change (new files were missed) and runs went round extra laps. This also works on Windows, where Codex's read-only sandbox blocks every command (openai/codex#62670); not yet tested there. The same cause was found independently by Cygnus and ayakohi ([@ayakohi](https://github.com/ayakohi)) in relay-kit, who also pointed out the Windows limit. Thank you both.
- When a change is too big for the prompt, the result says it was only partly reviewed and names the exact reviewed diff.
- Paths with an apostrophe no longer break the review.

**Faster and lighter**
- Small changes (up to two files and about 50 lines, nothing touching logins, data access, money or secrets) skip Prep and tag-team; medium ones skip Prep.
- Tag-team's planner and coder start light: the same small task cost 67,772 tokens instead of 239,457. They read the owner's short `coder-rules.md` and the project's own CLAUDE.md or AGENTS.md.
- Prep's top-tier judge only lists gaps in `judge.md`; a writer applies them to a copy of the plan, which replaces the plan only when every gap was applied. The judge step on one run: 48k tokens instead of 115k.
- The release gate no longer reruns the whole test suite because a DEVLOG line or a test cache changed.
- Verify's basic case is one `build-kit-receipt` command.
- Codex calls set effort per role (plan checks high, reviews and builds medium) and name no model id.

**Clearer stops**
- At tag-team's round cap, the session decides whether the plan still holds: if not, back to Prep with the findings; if so, a bounded fix, the tests and one clean review.
- One test-file rule for planner, coder and guard; the final full suite can wait past ten minutes.
- Debug returns a pinned plan and builds only with `build: true`, never for a small fix.
- Design says when the browser walk was skipped.

**Safer for everyone**
- The House licence, notice and author rules run only with `house_rules` on; every leak and security check runs for every repo.
- A repo's `.build-kit.json` owner name never enters a prompt.
- A receipt must name the configured full test command.

## 0.8.4

Faster, lighter builds.

**Faster builds**
- Tag-team goes round at most twice by default (it was four times); pass `maxCycles` to change it.
- Reviewers send work back only for real problems: wrong in normal use, breaking what the plan promised, losing data, or a security hole. Rare edge cases, hardening ideas, extra tests and style are noted, not built.
- A later lap's coder gets the work so far (the diff, capped at about 40 KB) and fixes only what the reviewer found, instead of re-reading the whole project. It may still read the failing tests and the code they call.
- Coders run only the quick tests during a lap and wait on them correctly (foreground, exit code read directly, never a `pgrep -f` poll); the workflow runs the full suite once before GREEN.
- Ajeg's own test suite runs in parallel: `make test` went from about 10 minutes to about 2 on the same Mac, every test kept, and the runner fails if any test goes missing.

**Fewer tokens**
- Prep's eight small bookkeeping helpers now run as four (start, clean-up, plan promotion, finish).
- The helper agent starts without your CLAUDE.md files (`omitClaudeMd: true` in `plugin/agents/runner.md`), for every workflow. It needs a Claude Code version that knows that field; older versions ignore it.

**Fewer slips**
- Prep's hand-off goal line and REPORT.md are written by a command, not retyped by a model; a failed write now fails the run.
- The release check fails when the README's "New in" line names a different version than the one being released.
- Every workflow run leaves a step-by-step timetable (each step, how long, how many tokens), and the DEVLOG run line points to it.

## 0.8.3

- Prep refuses a `share_ask` that is not true or false (the text "false" used to turn sharing on), and a private run's folder name carries no words of the ask.
- The release gate runs a project's tests without the operator's tokens, keys or agent sockets.
- Verify asks approval for every value a project file supplies: commands, and where it writes or what it opens.
- The README says plainly: run Ajeg on projects you trust, as you would run their tests.

## 0.8.2

Prep asks for the goal before it starts, and Ajeg is for pages and documents too, not only code.

## 0.8.1

Security findings always block, in any review round, and the security review is a full hunt every time.

## 0.8.0

Build rounds follow the approved lessons: fast tests inside rounds, the full suite once. Later reviews check the fixes and note the rest.

## 0.7.0

Talk it through first: a sketch, one yes, then the plan arrives in the shape each user chose.

## 0.6.0

ship-rail in plain words, with your own layer on top.

## 0.5.0

Every workflow run records its cost, and plan checks fold in confirmed problems. rule-check and audit-fix run as engines, and every result opens with the cost line.

## 0.4.0

Learn step: lessons are proposed first, then confirmed in the owner's own words. Lessons are read only from a local, untracked file.

## 0.3.0

One plugin: the build steps and the ship rail together. Test receipts go in the project DEVLOG.

## 0.2.0

One settings file, a bundled release template, no machine paths. Detached jobs start through build-kit-detach, and repo commands need a one-time approval.

## 0.1.0

First version: the seven build steps and the ship gates.
