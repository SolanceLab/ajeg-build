# Ajeg workflows

Run each workflow by its absolute path under the plugin's `workflows/` folder, in Claude Code. Keep the plugin's `bin/` on the Bash PATH. Start from the `seven-steps` skill.

| Step | File | What it does |
|---|---|---|
| Prep | `talk-first` skill, then `work-prep.js` | Starts with a sketch you point at and one yes on the goal; then frames, researches, maps and plans, has another company's model review the plan, and hands it to you in the shape you chose; never builds |
| Design | `design.js` | For anything people will see: a demo story, demo data and a clickable mock for screens; for a page, the page rendered as its readers see it |
| Build | `tag-team.js` | Plans, codes and reviews with a second company's model, until tests pass |
| Verify | `verify.js` | Runs the full check once and writes a receipt line |
| Debug | `debug.js` | Finds the root cause with proof and returns a pinned plan (READY_TO_BUILD); builds through tag-team only with build:true, and never for a small fix |
| Ship | `ship-rail` skill | The release procedure and `publish_gate.py` |
| Learn | `build-kit-lessons`, `build-kit-score-row` | Records lessons and the score |

Two tools come with the steps; they are not steps of their own:

| Tool | File | When |
|---|---|---|
| Rule check | `rule-check.js` | Run by Ship (step 4 of the ship rail): audits the laws in your `rules.json`, one verifier per law |
| Audit and fix | `audit-fix.js` | Whenever you choose, on existing code: audits from several angles, then fixes only what the audit proves, outside your boundaries |

Every run records its cost, and every result opens with the cost line.
