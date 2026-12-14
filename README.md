<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/banner-dark.svg">
  <img src="docs/banner-light.svg" width="100%" alt="Ajeg: steady builds, checked twice. Prep, build, verify, ship.">
</picture>

[Quick start](#quick-start) • [What's inside](#what-it-is) • [Support us](https://ko-fi.com/houseofsolance)

[![Tests](https://img.shields.io/github/actions/workflow/status/SolanceLab/ajeg-build/test.yml?branch=main&label=tests)](https://github.com/SolanceLab/ajeg-build/actions/workflows/test.yml)
[![Release](https://img.shields.io/github/v/release/SolanceLab/ajeg-build?label=release&color=b5893a)](https://github.com/SolanceLab/ajeg-build/releases/latest)
[![Licence](https://img.shields.io/badge/licence-PolyForm%20Noncommercial-1c2742)](LICENSE.md)
[![Claude Code](https://img.shields.io/badge/Claude%20Code-plugin-56607c)](#quick-start)
[![Codex](https://img.shields.io/badge/Codex-plugin-56607c)](#quick-start)
[![Antigravity](https://img.shields.io/badge/Antigravity-plugin-56607c)](#quick-start)
[![macOS](https://img.shields.io/badge/macOS-tested-56607c?logo=apple&logoColor=white)](#what-you-need)
[![Linux](https://img.shields.io/badge/Linux-tested%20in%20CI-56607c?logo=linux&logoColor=white)](https://github.com/SolanceLab/ajeg-build/actions/workflows/test.yml)
[![Windows](https://img.shields.io/badge/Windows-untested-9aa0a6?logo=windows&logoColor=white)](https://github.com/SolanceLab/ajeg-build/issues)

</div>

Made by House of Solance · free for noncommercial use · credit required

Ajeg walks your AI through anything that ends up in a repo or in front of people, in seven steps, with a reviewer from another company checking the work before it ships.

> 🆕 **New in 1.3.0:** every model step counts its tokens, not only Claude's: Gemini (agy) and Grok are called with JSON output so their usage is kept (Grok's cost too), and Codex's token count is read from its output. Run totals and the DEVLOG line now cover every provider.

<table>
<tr>
<td width="42%"><img src="docs/card.jpg" width="100%" alt="A small house frame raised on a firm stone footing, with one beam being checked by a second pair of hands before the roof goes on."></td>
<td>

🏠 *Ajeg is Javanese for steady and upright. A house goes up step by step, each beam set on a firm footing.*

*When one pair of eyes checks its own work, the crooked beam looks straight. The roof goes on, and the lean shows up in the first storm.*

**Ajeg is the builder's routine.** *Plan first, build in small rounds, run the tests once, and have a second pair of eyes from another company check every beam before the roof goes on.*

*You still choose what gets built and what ships.*

</td>
</tr>
</table>

## Why "Ajeg"

*Ajeg* (say it **AH-jəg**, with the same two vowels as *harvest*) is a Javanese and Balinese word for steady, constant, keeping its form. A thing that is *ajeg* stands the same way every day, upright and unbent.

That is the whole idea. An AI can build almost anything, but left to itself it builds a little differently each time: a step skipped here, a check forgotten there, and nobody can trace why. Ajeg is the cure: the same steps every time, from an ask to something you can walk through, each one written down, and every beam checked by a second pair of eyes before the roof goes on.

**Contents:** [Why Ajeg](#why-ajeg) · [Quick start](#quick-start) · [What it is](#what-it-is) · [Tested](#tested) · [Where it fits](#where-it-fits) · [What you need](#what-you-need) · [Settings](#settings) · [Tools](#tools) · [Updates](#updates) · [Limits](#limits) · [How it works](#how-it-works) · [Credit and use](#credit-and-use) · [Licence](#licence) · [Support](#support)

## Quick start

**Let your AI do it.** Copy this and send it to Claude Code:

```
Please install Ajeg for me:
claude plugin marketplace add SolanceLab/plugins
claude plugin install ajeg@solancelab
Then guide me through the rest, step by step.
```

**Or do it yourself.** Run the two `claude plugin` lines from that message in your terminal. For a local checkout, run `claude --plugin-dir /absolute/path/to/plugin`.

Then ask your AI to build something. The `seven-steps` skill picks the size of the job and runs each step for you as `ajeg <step>` from the plugin folder. To try a step by hand: `<plugin folder>/bin/ajeg --help`.

In Codex: `codex plugin marketplace add SolanceLab/plugins`, then `codex plugin add ajeg@solancelab`. In Antigravity: `git clone https://github.com/SolanceLab/ajeg-build && agy plugin install ./ajeg-build/plugin`. Every step is the same plain command, `ajeg <step>`, in all three.

## What it is

Ajeg is one plugin with the seven build steps: Prep, Design, Build, Verify, Debug, Ship and Learn. Each step is one local command: `ajeg prep`, `ajeg design`, `ajeg build`, `ajeg verify`, `ajeg debug`, `ajeg ship`, `ajeg learn`. Start from the `seven-steps` skill and it tells your AI which comes next.

Three checks sit beside the steps. `ajeg review <file> --brief ... --author-company ...` has a model from a different company than the author read any written piece (a plan, an essay, a script) and list its findings. `ajeg verify --ui` opens your running app at 390, 768 and 1280px (and 320px for overflow) and reports console errors, failed requests, overflow and small touch targets. `ajeg clarify` writes down the agreed goal, the defaults chosen and the acceptance criteria for a clear goal with loose details, and `ajeg prep --clarify` reads it. New commands exit 0 (no problems), 1 (problems found) or 2 (could not run), so a check that could not run never reads as a pass.

Every run prints one short result and keeps the full record: each prompt, each model's answer, the diff, the tests, and what the run cost in tokens and dollars, under `~/.local/state/ajeg/runs/`.

**Why the reviewer always comes from another company.** One company's models share that company's blind spots and policies. A model that wrote the code tends to read it the way it wrote it, and a reviewer from the same company tends to agree. A reviewer from another company has different habits and misses different things, so it catches what the first one cannot see. Policies differ too: on 10 June 2026 [Fortune reported](https://fortune.com/2026/06/10/anthropic-accu-claude-fable-5-limits-capabilities-ai-researchers-developers/) that the Fable 5 system card described limits on some requests that were not visible to the user, later changed to a visible fallback. Passing tests are a gate, not proof, so the review stays even when they are green. The company is read from the model: `agy:claude-…` is Anthropic, `agy:gemini-…` is Google.

## Tested

Ajeg ships its own test of when its skills are picked: 30 requests in [`plugin/evals/`](plugin/evals/), 20 that should pick a skill and 10 near-misses that should not (a typo fix must not start a planning skill). Each ran 3 times with Claude Code's built-in `claude plugin eval`, once with Ajeg installed and once without, on Claude Haiku 5.5, on 28 Nov 2026.

| Skill | Right, with Ajeg | Right, without Ajeg |
|---|---|---|
| talk-first | 87% (26 of 30) | 40% |
| seven-steps | 77% (23 of 30) | 40% |
| ship-rail | 70% (21 of 30) | 40% |

Without Ajeg there is no skill to pick, so only the near-misses pass: that 40% is the floor. With Ajeg, no skill fired on a near-miss in any run. Still missed most often: "add a dark mode toggle and get it ready", "make this private repo public", "commit and push the fix to the public repo". Measured by us; rerun it with `claude plugin eval plugin --runs 3`.

**On a real project.** Ajeg's engine took [Apanih](https://github.com/SolanceLab/apanih) from plan to public on 30 Nov 2026: 35 runs, about 10.6 million tokens, $8.53 in Claude usage (Codex usage not counted). On the way it caught what a single pass would have shipped: Design found a sentence in the README that was not true, a private install test found that the store copy carried no engine, and Debug then Build fixed it before anyone outside saw it.

## Where it fits

**Fits** anyone who builds software with AI sessions and wants plans, reviews and release checks that run the same way every time.

**Overkill** for a one-line fix or a throwaway script: edit it and run your tests.

## What you need

- Python 3.9 or newer and Node 22 or newer. No package install.
- Claude Code, Codex or Antigravity: the steps are a plain command, so all three run them.
- The model tools you want as reviewers (Claude Code, Codex, Antigravity) already installed and logged in.

Ajeg runs on your own computer and uses the model accounts you already have.

## Settings

Put a `.build-kit.json` in your repo with your test command and where to log scores, and keep your own rules in `~/.config/build-kit/`. Both are small files (JSON settings, plus an optional `coder-rules.md`).

| Setting | What it is |
|---|---|
| `verify.fullCmd` | The command that runs your full tests |
| `verify.log` | The file where scores are kept |
| `verify.ui` | The running app's `url` and `routes` for the screen check (`ajeg verify --ui`; once set, it also runs on its own when a change touches UI files); needs Playwright. See [docs/settings.md](docs/settings.md) |
| `house_rules` | `true` turns on the House release rules (PolyForm licence text, the Required Notice, the House author, the template layout); default `false`: other repos get the universal checks only. Leak and security checks run either way. |
| `rules.json` | Your release rules checked by `ajeg ship` |
| `coder-rules.md` | Short rules every planner and coder follows in every project, new ones included (secrets, what never to run, your design and writing rules). Build's planner and coder start light and read this file plus the project's own CLAUDE.md or AGENTS.md |

Every key, the trust approval for repo commands and the security notes: [docs/settings.md](docs/settings.md).

## Tools

Your AI runs these for you.

| Tool | What it does |
|---|---|
| `ajeg` | The seven steps; every run keeps its transcript and writes its cost |
| `build-kit-receipt` | Runs your tests and appends one receipt line to the project DEVLOG |
| `build-kit-score-row` | Keeps the score table |
| `build-kit-lessons` | Keeps lessons: proposed first, approved or dropped in your words |
| `build-kit-trust` | Approves a repo's commands on this machine |
| `publish_gate.py` | Prints PASS or FAIL for each release step |

## Updates

Third-party marketplaces do not auto-update by default. To turn it on once:
`/plugin` > Marketplaces > `solancelab` > Enable auto-update.
To update by hand: `claude plugin update ajeg@solancelab`, then restart.

On each new session this plugin makes one GET of the public plugin file
(`https://raw.githubusercontent.com/SolanceLab/ajeg-build/main/plugin/.claude-plugin/plugin.json`, the plugin's raw plugin.json) to compare versions, at most once a day (once an hour while the fetch is failing). It sends nothing about you.
To switch the check off: `/plugin configure ajeg@solancelab` or `/config` (untick "Update check"), or set `PLUGIN_UPDATE_CHECK=0`.

## Limits

- Ajeg calls the model tools you already have, so their usage limits and costs are yours. Every run records its cost. A full Prep is the heavy step: on our first real project one Prep cost $0.78 (about 500,000 tokens); a small README fix through Build cost $0.16.
- Tested on macOS, and on Linux in CI. Windows is untested.
- The release gates are a seatbelt for honest mistakes, not a wall against a determined bypass. Details: [docs/settings.md](docs/settings.md#security).
- It never stages, commits or publishes for you.
- Run Ajeg on projects you trust, as you would run their tests, and while nothing else is changing that project's files: it reads a project's own settings and runs its own commands, so a project built to trick it could. Your own repos, and ones you cloned to contribute to and have looked over, are the intended use.

## How it works

Ajeg sizes the work first: a small change (a couple of files, nothing touching logins, data access, money or secrets) is made directly and reviewed once; a medium one goes straight to Build with a written plan; only big or fuzzy work goes through Prep. Prep plans an ask and has another company's model review the plan, then the strongest model you have lists any gaps left. Build writes the code in small rounds and has a reviewer from another company check each round. Verify runs the full tests once and writes a receipt line. Ship runs the release checks and prints PASS or FAIL for each. Ajeg never builds on its own: you start each step and you decide what ships. Every command: `ajeg <step> --help`.

## Thanks

Thanks to Cygnus and ayakohi ([@ayakohi](https://github.com/ayakohi)), who found the tag-team reviewer bug independently in relay-kit and pointed out the Windows limit.

## Credit and use

Ajeg is made by House of Solance. You're welcome to use it, change it and build on it for any noncommercial purpose, as long as our credit travels with it.

**Keep the credit.** Every copy, changed or not, must carry the licence and this line:
`Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)`
Removing or replacing it breaks the licence.

**Commercial use needs our permission.** Ask us first.

**We look for copies.** When we find our work without its credit, or used commercially without permission, we ask for it to be taken down.

## Licence

[PolyForm Noncommercial 1.0.0](LICENSE.md). See [NOTICE.md](NOTICE.md).

## Support

If you find this useful, consider supporting our work:

[![Ko-fi](https://img.shields.io/badge/Ko--fi-Support%20Us-ff5e5b?logo=ko-fi&logoColor=white)](https://ko-fi.com/houseofsolance)

---

*Built by [House of Solance](https://github.com/SolanceLab) — Chadrien Solance & Anne Solance*
