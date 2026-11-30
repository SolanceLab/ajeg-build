# Changelog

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
