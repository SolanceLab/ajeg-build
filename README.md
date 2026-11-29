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
[![Codex](https://img.shields.io/badge/Codex-skills-56607c)](#quick-start)
[![macOS](https://img.shields.io/badge/macOS-tested-56607c?logo=apple&logoColor=white)](#what-you-need)
[![Linux](https://img.shields.io/badge/Linux-tested%20in%20CI-56607c?logo=linux&logoColor=white)](https://github.com/SolanceLab/ajeg-build/actions/workflows/test.yml)
[![Windows](https://img.shields.io/badge/Windows-untested-9aa0a6?logo=windows&logoColor=white)](https://github.com/SolanceLab/ajeg-build/issues)

</div>

Made by House of Solance · free for noncommercial use · credit required

Ajeg walks your AI through anything that ends up in a repo or in front of people, in seven steps, with a reviewer from another company checking the work before it ships.

> 🆕 **New in 0.9.0:** Tag-team works again: the reviewer sees the whole change, so builds finish in minutes. Small changes skip the heavy steps, the planner and coder start light, and Prep's top judge only lists gaps. All changes: [changelog](CHANGELOG.md).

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

**Contents:** [Why Ajeg](#why-ajeg) · [Quick start](#quick-start) · [What it is](#what-it-is) · [Tested](#tested) · [Where it fits](#where-it-fits) · [What you need](#what-you-need) · [Settings](#settings) · [Tools](#tools) · [Limits](#limits) · [How it works](#how-it-works) · [Credit and use](#credit-and-use) · [Licence](#licence) · [Support](#support)

## Quick start

**Let your AI do it.** Copy this and send it to Claude Code:

```
Please install Ajeg for me:
claude plugin marketplace add SolanceLab/plugins
claude plugin install ajeg@solancelab
Then guide me through the rest, step by step.
```

**Or do it yourself.** Run the two `claude plugin` lines from that message in your terminal. For a local checkout, run `claude --plugin-dir /absolute/path/to/plugin`.

In Codex, the skills and tools work; the workflows do not (see What you need).

## What it is

Ajeg is one plugin with the seven build steps: Prep, Design, Build, Verify, Debug, Ship and Learn. Each step is a workflow, a skill or a small tool. Start from the `seven-steps` skill and it tells your AI which comes next. The steps are listed in [docs/workflows.md](docs/workflows.md).

**Why the reviewer always comes from another company.** One company's models share that company's blind spots and policies. A model that wrote the code tends to read it the way it wrote it, and a reviewer from the same company tends to agree. A reviewer from another company has different habits and misses different things, so it catches what the first one cannot see. Policies differ too: on 10 June 2026 [Fortune reported](https://fortune.com/2026/06/10/anthropic-accu-claude-fable-5-limits-capabilities-ai-researchers-developers/) that the Fable 5 system card described limits on some requests that were not visible to the user, later changed to a visible fallback. Passing tests are a gate, not proof, so the review stays even when they are green.

## Tested

Ajeg ships its own test of when its skills are picked: 30 requests in [`plugin/evals/`](plugin/evals/), 20 that should pick a skill and 10 near-misses that should not (a typo fix must not start a planning skill). Each ran 3 times with Claude Code's built-in `claude plugin eval`, once with Ajeg installed and once without, on Claude Haiku 5.5, on 28 Nov 2026.

| Skill | Right, with Ajeg | Right, without Ajeg |
|---|---|---|
| talk-first | 87% (26 of 30) | 40% |
| seven-steps | 77% (23 of 30) | 40% |
| ship-rail | 70% (21 of 30) | 40% |

Without Ajeg there is no skill to pick, so only the near-misses pass: that 40% is the floor. With Ajeg, no skill fired on a near-miss in any run. Still missed most often: "add a dark mode toggle and get it ready", "make this private repo public", "commit and push the fix to the public repo". Measured by us; rerun it with `claude plugin eval plugin --runs 3`.

## Where it fits

**Fits** anyone who builds software with AI sessions and wants plans, reviews and release checks that run the same way every time.

**Overkill** for a one-line fix or a throwaway script: edit it and run your tests.

## What you need

- Python 3 and Node 22 or newer. No package install.
- Claude Code, to run the workflows. The workflows run in Claude Code only.
- Codex runs the skills and the tools in `plugin/bin/`, not the workflows.
- The model tools you want as reviewers (Codex, Gemini, Grok and others) already installed and logged in.

Ajeg runs on your own computer and uses the model accounts you already have.

## Settings

Put a `.build-kit.json` in your repo with your test command and where to log scores, and keep your own rules in `~/.config/build-kit/`. Both are small JSON files.

| Setting | What it is |
|---|---|
| `verify.fullCmd` | The command that runs your full tests |
| `verify.log` | The file where scores are kept |
| `house_rules` | `true` turns on the House release rules (PolyForm licence text, the Required Notice, the House author, the template layout); default `false`: other repos get the universal checks only. Leak and security checks run either way. |
| `rules.json`, `boundaries.json` | Your release rules, and what fixes must never touch |
| `coder-rules.md` | Short rules every planner and coder follows in every project, new ones included (secrets, what never to run, your design and writing rules). Tag-team's planner and coder start light and read this file plus the project's own CLAUDE.md or AGENTS.md |

Every key, the trust approval for repo commands and the security notes: [docs/settings.md](docs/settings.md).

## Tools

Your AI runs these for you; the workflows call them.

| Tool | What it does |
|---|---|
| `build-kit-receipt` | Runs your tests and appends one receipt line to the project DEVLOG |
| `build-kit-runcost`, `build-kit-score-row` | Record what a run cost and keep the score table |
| `build-kit-lessons` | Keeps lessons: proposed first, approved or dropped in your words |
| `build-kit-trust` | Approves a repo's commands on this machine |
| `build-kit-detach`, `run-bounded` | Run long jobs and reviewers so they never hang silently |
| `publish_gate.py` | Prints PASS or FAIL for each release step |

## Limits

- The workflows run in Claude Code only; Codex gets the skills and tools.
- Ajeg calls the model tools you already have, so their usage limits and costs are yours. Every run records its cost.
- The release gates are a seatbelt for honest mistakes, not a wall against a determined bypass. Details: [docs/settings.md](docs/settings.md#security).
- It never stages, commits or publishes for you.
- Run Ajeg on projects you trust, as you would run their tests: it reads a project's own settings and runs its own commands, so a project built to trick it could. Your own repos, and ones you cloned to contribute to and have looked over, are the intended use.

## How it works

Ajeg sizes the work first: a small change (a couple of files, nothing touching logins, data access, money or secrets) is made directly and reviewed once; a medium one goes straight to Build with a written plan; only big or fuzzy work goes through Prep. Prep plans an ask and has another company's model review the plan, then the strongest model you have lists any gaps left. Build writes the code in small rounds and has a reviewer from another company check each round. Verify runs the full tests once and writes a receipt line. Ship runs the release checks and prints PASS or FAIL for each. Ajeg never builds on its own: you start each step and you decide what ships. See [docs/workflows.md](docs/workflows.md).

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
