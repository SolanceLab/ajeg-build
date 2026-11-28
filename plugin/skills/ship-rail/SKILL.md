---
name: ship-rail
description: >-
  Use on any publish, release, tag, GitHub Release, store pin change, deploy, or fix commit in a repo you treat as
  public now or later. The ship procedure in order, plus publish_gate.py, one command that runs every
  machine-checkable step and prints PASS or FAIL per step. Load it before the first commit or push, not after.
---

# Ship rail

**Settings.** Everything that is yours lives in one file: `~/.config/build-kit/settings.json` (`BUILD_KIT_SETTINGS` names another path), read by `kit_settings.py` beside this file. Keys: `owner_name` (whose recorded yes ships a release; "the owner" below), `workspace` (your records folder), `template_dir` (default: the bundled `template/`), `signer` (a signing script; none = the signing steps print SKIP), `proof_scripts`, `owner` (GitHub owner), `store_path`, `house_store_file`, `work_map_config`, `ships_py`, `root_pipeline`, `handoff` (`{shape, template?, notes?}`: how the plan is handed back to you; set once with `build-kit-handoff set`). A missing file means every default. Environment variables named in `publish_gate.py` win over the file.

**Your own layer.** Rules that belong to you and not to this kit (your laws for rule-check, the things fixers must never touch, your private publish script, your extra steps) live outside it: `~/.config/build-kit/rules.json`, `~/.config/build-kit/boundaries.json`, and your own skill that says "run ajeg's ship-rail, then these steps". This kit carries the engine; your layer sits on top.

Shipping is where a slip is public and permanent. Run the steps in order; each carries its reason. A step that cannot run is "not done", and the report says so. Done means executed and verified, or labelled "built, not yet verified". Going public always waits for the owner's recorded yes (step 12).

## The steps, in order

0. **Brief and claim, before any code.** Write the brief: goal in one sentence; what you already have and why it is not enough; the public twin (if the file you are about to change also lives in a public repo, change it there and run the released version, never a private copy); done-when (a command that passes); do-not-touch; what is reserved for the owner. Claim the repo so two sessions do not collide, and work on a branch in a worktree when the folder is shared. Why: a build with no brief drifts.
   **Pick the lane by size, in one line:**
   - **A bug** whose cause is not obvious, or whose fix touches more than one file: the `debug` workflow first; its pinned plan then goes into the lane below by size.
   - **Small** (one file, a few lines): no plan; one worker; review by a model from another company; commit.
   - **Medium** (testable code, clear ask): `tag-team`, which plans for itself; then steps 1 to 16.
   - **Big** (fuzzy, crosses systems, or public): `work-prep` first, passing the approved `goal` (one line from the talk-first sketch; if it returns `NEEDS_GOAL`, run talk-first, then call it again), with the plan written into `<project>/plans`; the owner picks the plan; `tag-team` with it as `pinnedPlan`; then steps 1 to 16.
   Anything a person will look at (a page, a README, a profile, a document with a layout) also runs the Design step before Build: for a page the mock is the page rendered as its readers see it (light and dark) plus every new public sentence as text, shown to the owner before the push.
   The reviewer always comes from a different company than the author. A repo with no tests yet runs tag-team with `allowTestEdits: true`; an existing repo that needs new test files does too, and you check that no existing test file changed.
1. **Own diff review.** Read `git diff` and `git log origin/<branch>..HEAD` end to end. Why: reviewers read what you point them at; you know what you meant to change.
2. **Security review** when the change touches auth, row-level access, payment, secrets, tokens or client data. It is a full hunt every time, never narrowed to the last fixes, and a new security finding blocks in any round of any build. Keys only through a keychain or the environment, never printed.
3. **Tag-team review** for code (the `tag-team` workflow: repo, testCmd, and quickTestCmd for the fast tests run in each round; the full suite runs once before GREEN). It plans, cross-checks with a second model, codes, reviews, and never commits. GREEN needs a reviewer that really ran (`TESTS_GREEN_UNREVIEWED` is not green). For changes to logins, who sees which customer's data, or money, also get a top-tier security review from a different company than the change's author, on the exact final candidate.
4. **Rule-check** (the `rule-check` workflow, args `{repo}`): one verifier per rule in your rules file, from evidence. Without a rules file it says NO_RULES, never a pass.
5. **Tests.** The gate runs the project's tests without your tokens, keys or agent sockets in their environment (they still run as you; see the trust note in the README). Every test target the repo has (`make test` and any other `test*` target, plus package.json test scripts), each count recorded, and CI runs each on push. The gate runs `make test` once per commit and reuses that record; run the other targets by hand. After a commit changes in any way, a full run happens before it ships.
6. **`release_check.py`** beside this file (`--launch` for a first release): layout, licence, notice, version.
   - **Repo template.** A public repo copies the bundled `template/` folder (README with its sections, LICENSE.md, NOTICE.md, CHANGELOG.md, CONTRACT.md, release.json, plugin/, tests/, Makefile, `.github/`). The gate lists each template item as its own line.
   - **CI exists, not only passes:** `.github/workflows` runs the tests on push with a gitleaks step, and `.github/dependabot.yml` exists. Copy them from the template.
   - **Skill descriptions tested:** a version that adds or changes a plugin skill checks that the AI picks it at the right moment and not otherwise, and that its YAML parses.
   - **Claude and Codex parity** where you ship both: `plugin/.claude-plugin/plugin.json` and `plugin/.codex-plugin/plugin.json`, listed in both store lists.
7. **Signing (optional, when a signer is set).** Stage everything first (`git add -A`), then sign only the code files this change stages, verify until intact, and fold it into the change's own commit; never sign a whole repo, never commit a signing-only change, and keep the words of the protection out of commit messages and public files. `install_sign_hook.py` (per repo) or `global_sign_hook.py` (one global hooks folder: `setup`, `setup --apply`, `update`, `rollback`, `report`, `check`) runs the check at every commit, and at `git push` verifies the pushed commits of a public target (a private GitHub target may push unsigned; `SIGN_GATE_OVERRIDE=1` with `SIGN_GATE_REASON` lets one push through). The hooks are a convenience; the lock is `publish_gate.py` reading the commits themselves (`history-signed`, `history-messages`).
8. **Whole-history audit** before a repo's first publish: `git log -p --all` and the tree, searched for your username, legal name, keys and private names. A clean tree with a dirty past is still a leak.
9. **Credits kept.** Every credit to a person stays by name.
10. **No open critical or high Dependabot alerts, and the latest CI run on main is green.**
11. **DEVLOG entry, then commit, then the sha back into the entry.** Link the commit to its plan item with a local `git notes --ref=work-map` note (never pushed) in a public repo. Before any push, no AI co-author trailer in the unpushed messages.
12. **Publish-yes line in the released repo's own DEVLOG.** After the owner's yes, record it with the yes-writer (`yes_record.py path <repo>` prints which DEVLOG; the gate's refusal prints the exact command). A public repo keeps that DEVLOG out of git. The gate refuses a version tag or Release without the yes line, and wants a full test receipt for the committed HEAD in the same DEVLOG (the `verify` workflow writes it, or the `build-kit-receipt` command the refusal prints). A bare tag ships nothing; stores trust only a published Release.
13. **The publish script** (yours): dry run first; its first line per repo is `publish_gate.py <repo> --tag <tag>` and it stops on any failure; a second agent reads it and says in one line what it does; push, tag and Release first, the store after. A script that publishes a Release ends with `publish_gate.py <repo> --tag <tag> --after-release`.
14. **Store pins** to `ref` and `sha` of the published Release, in every store list; check with `publish_gate.py <room repo> --tag <tag> --store`. When a release changes what a plugin does, update its store description in the same run. Before renaming or removing a plugin, tool or command, list every session and project that calls it by name and tell them in the same run.
15. **Verify live.** Install the released version where it runs (Claude Code, and Codex if you ship there) and check the version shows; call the thing that shipped and report what came back. Pushed is not working.
16. **Write back the record:** the ship line in the project's own DEVLOG, the plan item marked done, any decision recorded with its reason, and a learning as a change to a workflow step, never a new guard.

## publish_gate.py

`python3 <this skill folder>/publish_gate.py <repo path> [--tag vX.Y.Z] [--store]`

It runs the machine-checkable steps (5's `make test`, 6, 7, 10, 11, 12, 14) and prints one `PASS` or `FAIL` line per check; exit 0 only when every check passes. A check that cannot run is FAIL, never skipped: clean tree · branch · origin owner · tests · `release_check.py` · signature verify (when a signer is set) · licence and notice · no AI co-author trailer ahead of origin · `history-signed` · `history-messages` · Dependabot · CI green · CI exists · gitleaks · `dependabot.yml` · every template item · both manifests · `publish-yes` (with `--tag`) · changelog version (with `--tag`) · `test-receipt` (with `--tag`; quick or dirty receipts never count) · store pins (with `--store`). It commits, pushes and tags nothing. Paths and records can be overridden with the environment variables listed at the top of the script.

Still by hand: steps 1 to 4, 8, 13 (the second-agent read), 15.

## Reports

After any ajeg workflow finishes, run the `recordCost` command its result opens with, so its token and time cost lands in the project DEVLOG; the Learn step reads those run lines and the receipts as evidence. A ship report states, per repo: tests with counts, review results, commit shas, `publish_gate.py` output, the signature result, and what was not done.
