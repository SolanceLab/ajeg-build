# Ajeg settings

## Per repository: `.build-kit.json`

Place it in the target repository:

```json
{
  "owner": "Riley",
  "workspace": "/absolute/path/to/project",
  "record": {"decisions": "notes/decisions.md"},
  "verify": {
    "fullCmd": "npm test",
    "log": "build-scores.md",
    "walkUrl": "http://localhost:3000"
  }
}
```

Prep, Debug and Build read settings from `args.repo` (the current directory when omitted). Explicit `owner` and `workspace` arguments override settings. A malformed settings file fails before work begins.

Verify takes `fullCmd`, `log`, `walkUpdateCmd`, `walkStartCmd` and `walkUrl` from `verify`; explicit arguments win. `fullCmd` and `log` are required. `ajeg verify` runs `fullCmd` once and appends one receipt line (commit, command, exit code, duration) to the project DEVLOG itself; `build-kit-receipt` does the same by hand. The line reads `- <date> · session: <id> · project: <name> · receipt <scope> <HEAD sha>[+dirty] · cmd: <command> · exit <n> · <last output line> · <seconds>s`.

### Screen check: `verify.ui`

`ajeg verify --ui` opens your running app in a browser. Once a repo has a `verify.ui` block, Verify also runs this check on its own when the change touches UI files; without the block, Verify runs tests, receipt and walk only, and `--ui` exits 2. A screen check that is needed but cannot run (also when Ajeg cannot tell whether UI files changed, as outside a git repository) exits 2, even when the tests fail; the receipt keeps the test failure. It needs Playwright (`pip install playwright`, then `playwright install chromium`), which is optional and used only here.

```json
{
  "verify": {
    "ui": {
      "url": "http://localhost:3000",
      "routes": ["/", "/settings", {"path": "/old", "redirectTo": "/new"}],
      "startCmd": "npm run dev",
      "touchTarget": 44,
      "files": ["templates/*.php"],
      "base": "main"
    }
  }
}
```

- `url` and `routes` are required; without them the check exits 2. Routes start with one `/` and are paths only: each is opened on the scheme and host of `url` (a path inside `url` is not prefixed to routes, so write it in the route).
- A page that ends somewhere else (another path, query, fragment or host; a trailing slash does not count) is a `redirect` finding. To expect one, write the route as `{"path": "/old", "redirectTo": "/new"}` (`redirectTo` may be a list; without a query or fragment it accepts any). Escaped reserved characters are compared as written: `%2F` is not `/`, and `%26` is not `&`.
- `startCmd` is optional: if set, Verify starts the app, waits up to 30 seconds for `url` (any HTTP reply counts, error statuses included), and stops it afterwards. If something already accepts connections at `url`, the check exits 2 instead of looking at the wrong app. If not set, the app must already be running. The screen check runs before the walk steps, so a walk server is not up yet: to check that same app, give `startCmd` as well (it is stopped before the walk server starts).
- `touchTarget` is `44` (default) or `24` (the WCAG 2.2 minimum). The value used is recorded in the run folder.
- `files` adds path patterns that count as UI files (beyond html, css, scss, jsx, tsx, vue, svelte and similar); `base` is the git ref the change is measured from (default, also for `null`: the branch point off main or master, else HEAD; before the first commit, everything).
- Sizes: 390, 768 and 1280px, plus 320px for sideways overflow only. Touch targets are checked at 390, 768 and 1280px; only links inside running text (words on the same rendered line) are skipped, not standalone or navigation links. Two routes never share a screenshot file (a repeat gets `-2`).
- Output: `ui-findings.json` and one `ui-<route>-<width>.png` per route and size, next to the run's transcript.

Verify and Design use values from `.build-kit.json` only after `build-kit-trust <repo>` has approved its current contents on this machine, or for one run with `trustConfig: true`: its commands, and for Verify also where it writes (`log`, `devlog`) and what it opens (`walkUrl`, `ui.url`). A value passed as an argument needs no approval. A symlinked `.build-kit.json` always needs `trustConfig: true`.

## Per user: `~/.config/build-kit/`

`BUILD_KIT_SETTINGS` names another path for `settings.json`. A missing file means every key has its default; a file that exists but cannot be read stops the run.

| File | What it holds |
|---|---|
| `settings.json` | `owner_name`, `workspace`, `owner`, `signer` (optional signing script), `private_words` and `private_ids` (your own names the release gate refuses), `house_rules` (true turns on the House release rules: PolyForm licence text, the Required Notice, the House author, the template layout; default false, so other repos get the universal checks only; leak and security checks run either way), `readme_byline` (one README line the private-name check lets through, exactly; default none), `handoff` (the shape you chose once), and path keys for the store and record checks |
| `rules.json` | The laws the rule check inside `ajeg ship` audits: `{"script"?, "scriptLaws": [{key, needsRepo}], "rules": [{key, prompt, needsRepo, gather?}]}`. With no file the result is `NO_RULES`, never a pass |
| `boundaries.json` | An array of strings: things fix agents must never touch. No 1.0.0 step reads it yet (the audit-fix workflow was retired); kept for a future fix step |
| `coder-rules.md` | Markdown, kept short (a few hundred words): rules every planner and coder must follow in every project, new ones included. The planner and coder start without your global CLAUDE.md files, so put here what they must never break. With none, they follow only the project's own CLAUDE.md or AGENTS.md |

### Evidence for judgment rules

A judgment rule can use `gather` to give its read-only checker command output. For example, a secret scan can ask the checker to judge the diff from the latest commit.

```json
{
  "rules": [
    {
      "key": "no-secrets",
      "gather": [["git", "-C", "{repo}", "show", "HEAD"]],
      "prompt": "Check the shown diff for accidentally committed secrets. Report the affected location without quoting the secret."
    }
  ]
}
```

Each command is a list of argument strings. Ajeg replaces `{repo}` with the repository path and runs each command there with the inherited environment, closed stdin and a 30-second timeout. It uses no shell or pipes. The checker receives the command, combined stdout and stderr, and exit code before the rule text. Evidence is capped at 20,000 characters per command and 60,000 per rule, with `[truncated]` marking cut output. Gather only evidence the configured checker is authorized to receive.

- Git allows `log`, `show`, `diff`, `status`, `rev-parse`, `ls-files`, `grep`, `blame` and `cat-file`. Use `-C <directory>` before the subcommand if needed. Output-file options such as `-o` and `--output` and options that enable external helpers are blocked.
- File commands allow `cat`, `head`, `tail`, `ls`, `find` and `wc`. For `find`, actions that execute programs, delete files or write results to a file are blocked.

Ajeg rejects malformed lists as configuration errors. A disallowed command or timeout blocks its rule before the checker runs. Without `gather`, the checker judges from files it can read.

## Lessons

Learn keeps lessons in the project's `LESSONS.md` through `build-kit-lessons`: each lesson starts as proposed and becomes approved or dropped only with the owner's name and words. Prep reads the approved ones into its plan prompt.

## Security

The release gates are a seatbelt for honest mistakes by your own AI sessions, not a wall against determined bypasses. The signature check runs in git's pre-push hook, so it sees every `git push`, but not `gh release create`, visibility flips or `git push --no-verify`. The real lock is publishing only from GitHub Releases, with branch and tag rules and release approvals on the repo. Signing is optional and needs your own signer script in `settings.json`.

## `ajeg clarify`

`ajeg clarify --goal "<goal>" --default "<detail: choice>" --accept "<how we will know it works>"` records a clear goal whose details were loose. Repeat `--default` and `--accept` once per item; `--goal-source` says who gave the goal. It writes `clarify.md` (the goal, the defaults, the acceptance criteria) in the run folder and prints its path, with a transcript and a cost line like every other step. It uses no model. Pass the path to `ajeg prep --clarify <file>` and prep treats the contents as decided. Without `--share-ask`, the file stays local and no model reads it: write the same details in generic words (no private names, paths or wording), approve them, and pass that file as `--clarify-public <file>`. Prep adds only that wording to the public frame under `## Agreed details (generic)`, and the planner and outside reviewers see nothing else; without it prep stops (`NEEDS_PUBLIC_CLARIFY`). Without `--share-ask`, the `--clarify` file must also sit outside the project, the workspace, the prep folder and any folder the context names; otherwise prep exits 2 before any model runs (`ABORT_CLARIFY_READABLE`). With `--share-ask` the details go to the models as written. Resuming is tied to this setting: `--resume` or `--from frame` after switching `--share-ask` on throws away the earlier output and rebuilds from the frame (a run without `--share-ask` never reuses a folder that has held a shared ask; see Exit codes and receipts); `--from <later step>` after switching `--share-ask` on, or after the details change, stops with `ABORT_CLARIFY_MISMATCH`. Exit 0: the file was written. Exit 2: it could not run: no goal, no default or no acceptance criterion, or the file, transcript or cost line could not be written.

## `ajeg review`

`ajeg review <file> --brief "<what it must achieve, for whom>"` sends the whole file to a reviewer from a different company than its author and prints ranked findings (HIGH, MEDIUM, LOW; blocking ones are never below MEDIUM). Exit 0: approved with nothing blocking (noted items are still listed). Exit 1: a blocking finding (each finding keeps its blocking label). The reviewer blocks only on a real bug or an unmet requirement of the brief; wording polish goes under Noted. Exit 2: it could not run.

- Author's company (required): `--author-company anthropic|openai|google|xai` (provider names `claude|codex|agy|grok` also work). It is never looked up from earlier run records. Without it, or with an unknown value, exit 2.
- The reply must hold exactly one `## Blocking` and one `## Noted` section, each `- none` or a list. Otherwise the reviewer is asked once more, then exit 2. A severity label needs text after it, and `FIX` needs at least one finding. Exit 0 needs `APPROVE` and both sections `none`.
- Input problems (missing file or brief, a brief that is not UTF-8, an input inside `--run-dir`) still leave a transcript and cost line, in a fresh folder if `--run-dir` would overwrite the input, and exit 2. So does a receipt that cannot be written.
- Reviewers come from the `review` chain in `models.json` (default `codex:default`, `agy:default`), or `--reviewer codex:default,agy:default`. Entries from the author's company are dropped. With none left, or none answering in the expected format, exit 2.
- The run record keeps the file's path and SHA-256, the author's company and the reviewer.

## Exit codes and receipts

The new review, clarify and UI-check steps use three exit codes: 0 means the check ran and found no problems, 1 means it ran and found problems, 2 means it could not run. The older steps keep exit 1 for every non-OK result.

Every step exits 2 if its transcript, run record, cost line or DEVLOG receipt cannot be written, and the output says which write failed. A `DEVLOG.md` that is a symlink or a folder counts as a failed write; a missing one is skipped. Run folders and their files never follow symlinks. A `--run-dir`, or default run folder under `AJEG_STATE_DIR`, that is a symlink or sits under one is refused (the system's own links such as macOS `/tmp` aside), so that run leaves no transcript. `ajeg prep` without `--share-ask` also refuses a run folder (`--run-dir` or the default one) inside the workspace, the prep folder or a folder the context names. A folder that has ever held a shared ask (`ASK.txt` in it, or a `--share-ask` run in its records, in the folder or any folder under it) is never reused without `--share-ask`: Prep (its prep folder or `--run-dir`) and Verify (`--run-dir`) exit 2 before anything runs. Use a new `--slug` or `--run-dir`, or delete the folder by hand. Nothing is moved or removed, so files from an earlier shared run stay where they are, readable by anyone who can read that folder, until you delete them. `ajeg prep` returns `UNREVIEWED`, not `OK`, when no outside model reviewed the plan.
