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

Verify and Design use values from `.build-kit.json` only after `build-kit-trust <repo>` has approved its current contents on this machine, or for one run with `trustConfig: true`: its commands, and for Verify also where it writes (`log`, `devlog`) and what it opens (`walkUrl`). A value passed as an argument needs no approval. A symlinked `.build-kit.json` always needs `trustConfig: true`.

## Per user: `~/.config/build-kit/`

`BUILD_KIT_SETTINGS` names another path for `settings.json`. A missing file means every key has its default; a file that exists but cannot be read stops the run.

| File | What it holds |
|---|---|
| `settings.json` | `owner_name`, `workspace`, `owner`, `signer` (optional signing script), `private_words` and `private_ids` (your own names the release gate refuses), `house_rules` (true turns on the House release rules: PolyForm licence text, the Required Notice, the House author, the template layout; default false, so other repos get the universal checks only; leak and security checks run either way), `readme_byline` (one README line the private-name check lets through, exactly; default none), `handoff` (the shape you chose once), and path keys for the store and record checks |
| `rules.json` | The laws the rule check inside `ajeg ship` audits: `{"script"?, "scriptLaws": [{key, needsRepo}], "rules": [{key, prompt, needsRepo}]}`. With no file the result is `NO_RULES`, never a pass |
| `boundaries.json` | An array of strings: things fix agents must never touch. No 1.0.0 step reads it yet (the audit-fix workflow was retired); kept for a future fix step |
| `coder-rules.md` | Markdown, kept short (a few hundred words): rules every planner and coder must follow in every project, new ones included. The planner and coder start without your global CLAUDE.md files, so put here what they must never break. With none, they follow only the project's own CLAUDE.md or AGENTS.md |

## Lessons

Learn keeps lessons in the project's `LESSONS.md` through `build-kit-lessons`: each lesson starts as proposed and becomes approved or dropped only with the owner's name and words. Prep reads the approved ones into its plan prompt.

## Security

The release gates are a seatbelt for honest mistakes by your own AI sessions, not a wall against determined bypasses. The signature check runs in git's pre-push hook, so it sees every `git push`, but not `gh release create`, visibility flips or `git push --no-verify`. The real lock is publishing only from GitHub Releases, with branch and tag rules and release approvals on the repo. Signing is optional and needs your own signer script in `settings.json`.
