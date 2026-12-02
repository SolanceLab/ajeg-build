---
name: talk-first
description: >-
  Load this when someone wants something new and has not decided what it should be or do: "I want a site / an app / a dashboard", "I need a README, not sure what to put in it", "something simple, I haven't thought it through", "it feels off, redesign it", "help me plan a feature", "where do we start?". Draw a rough sketch, redraw it, get one yes. Also for a clear goal with loose details (step 9). Not for fully clear asks (build X start to finish, fix and ship, a typo, a rename).
---

# Talk first

1. **When.** Run this before `work-prep` for a new or fuzzy ask. Skip it for a one-line fix.
2. **First move: a rough sketch, not questions.** Draw what you think the user wants (ASCII, a small diagram or an image). Sketch-first is for every user: for many people a sketch is the easiest brainstorming board, and sometimes it is enough on its own, followed by the detailed build plan.
3. **They point, you redraw.** The user says `this is wrong` or `this is missing`; redraw each time. Then ask one question at a time, each with your recommendation, only for what a sketch cannot show.
4. **Close with one yes.** Write a short summary in words (goal, what is in, what is out, how we will know it works) with the final sketch above it. One yes covers both. Planning starts only after that yes.
5. **Stand-alone messages.** Every sketch, question and summary stands on its own: plain words, why it matters, no internal labels (step numbers, file names, tool names) unless explained in the same breath, plus the name the user already knows for the thing.
6. **Hand to work-prep.** Pass `goal` (one line, the user's own words), `goalSource` (where it came from, e.g. `said in chat on 2026-11-28`), `sketch` (the final approved sketch, exactly as the user agreed it), plus `ask` and `context`.
7. **Hand-off shape.** Run `build-kit-handoff get`. If it prints `UNSET`, ask the user once which shape they want from `build-kit-handoff shapes` (or their own template path or notes) and record it with `build-kit-handoff set --shape <name> [--template <path>] [--notes <text>] --who <name> --words <their words>`. They may change it any time by saying so. When it is unset, work-prep returns `needsOwner` with `HANDOFF_SHAPE_UNSET`.
8. **After their review.** Read `handoff.md` with the user. Update `plan.md` with every change they made before any build starts, and say so in one line.

The bundled shapes live in `handoffs/` beside this file: one-page, slide-deck, sketch-and-plan, chat-summary.

## Clear goal, loose details
9. **When the goal is clear but details are loose** ("a page that lists open invoices", with no word on sorting, paging or empty states), skip the sketch rounds. Name each loose detail in one line with your recommended default, get one yes (or their changes), and agree how you will both know it works.
10. **Record it.** Run `ajeg clarify --goal "<their words>" --goal-source "<where it came from>" --default "<detail: choice>" (once per detail) --accept "<how we will know it works>" (once per criterion)`. It writes `clarify.md` in its run folder and prints the path. Exit 2 means the run could not complete (a missing goal, default or criterion, or a file or receipt that could not be written) and may have left partial files: fix that and run it again; never go on from a run that exited 2.
11. **Hand it to prep.** Run `ajeg prep ... --goal "<same goal>" --clarify <path to clarify.md>` (unless `--share-ask` is on, also `--clarify-public <file with the same details in generic words, which the owner approved>`; outside models see only that). Prep treats the defaults and criteria as decided.
