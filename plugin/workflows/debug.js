// build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
export const meta = {
  name: 'debug',
  description: 'Debug a bug the same way every time: purpose top-down, big picture, root cause with proof, simplest fix that serves the purpose, impact note, a check by another company. Read-only unless build:true; returns a pinned plan (READY_TO_BUILD) and builds through tag-team only when told to, never for a small fix.',
  whenToUse: 'A bug whose cause is not obvious, or whose fix touches more than one file. A small bug with an obvious cause skips it and follows the root-cause rule inline. Args {repo, symptom, project, topic, context?, build?, testCmd?, quickTestCmd?, allowTestEdits?, checker? (ordered reviewer chain from codex, agy, grok; default ["codex","agy"])}. Three helpers, none on Opus. status: READY_TO_BUILD (approved pinnedPlan and size; the default end, and always for a small fix, which is done directly), FIXED_GREEN or BUILD_NOT_GREEN (only with build:true on a medium or big fix: tag-team ran), READY_NOT_BUILT (build:true but tag-team could not start), REOPEN_PLAN (the bug comes from our own recent change: reopen that plan, never patch forward), NOT_REPRODUCED, STOP_DESIGN (the fix needs new machinery: bring the design to the owner), REVISE (the check objected or did not run), FAILED (a helper returned nothing). Step 7 happens after the fix exists: the tag-team reviewer checks the diff against the purpose in pinnedPlan; a new finding means run this again from step 1.',
  phases: [
    { title: 'Understand', detail: 'purpose top-down, big picture, root cause with proof', model: 'sonnet' },
    { title: 'Plan', detail: 'simplest fix serving all three purposes + impact note', model: 'sonnet' },
    { title: 'Check', detail: 'another company reviews the plan (codex, then agy; grok only via checker), the Moves line first', model: 'haiku' },
  ],
}

const cfg = args || {}
for (const k of ['repo', 'symptom', 'project', 'topic']) if (!cfg[k]) throw new Error('debug needs args {repo, symptom, project, topic}; missing ' + k)
// Workflows run in an injected async-function scope, without module imports.
// Read settings through the same runner boundary as the existing verify workflow.
const settingsQuote = value => "'" + String(value).replaceAll("'", "'\\''") + "'"
// Reviewer chain: codex then agy by default; grok only when the caller asks (as in tag-team, 6 Nov, and work-prep, 8 Nov).
// Each line runs under run-bounded; the prompt travels by file (stdin for codex), never inside the command text.
const REVIEWER_LINES = {
  codex: (d) => `run-bounded --timeout 570 --idle 240 -- sh -c 'exec codex exec -c model_reasoning_effort=high -s read-only -C "$1" --ephemeral - < "$2"' sh ${settingsQuote(cfg.repo)} ${d}/review.md`,
  agy: (d) => `cd ${settingsQuote(cfg.repo)} && run-bounded --timeout 570 --idle 570 -- agy --sandbox --add-dir ${d} -p="Read ${d}/review.md and answer the review request in it. Edit nothing."`,
  grok: (d) => `run-bounded --timeout 570 --idle 560 -- grok -p "Read ${d}/review.md and answer the review request in it. Edit nothing." --cwd ${settingsQuote(cfg.repo)} --add-dir ${d}`,
}
const reviewers = cfg.checker ? (Array.isArray(cfg.checker) ? cfg.checker : [cfg.checker]) : ['codex', 'agy']  // grok opt-in only
const badReviewer = reviewers.find(r => !Object.hasOwn(REVIEWER_LINES, r))
if (badReviewer !== undefined || !reviewers.length) throw new Error(`Unknown debug checker "${badReviewer}": use codex, agy or grok`)
const settingsRepo = cfg.repo ?? '.'
if (typeof settingsRepo !== 'string' || !settingsRepo.trim() || settingsRepo.includes('\0')) throw new Error('Invalid repo')
const recordCost = `build-kit-runcost --workflow debug --devlog ${settingsQuote(settingsRepo + '/DEVLOG.md')} < <result file>`
const FIRST = `FIRST: record this run's cost: ${recordCost}`
const withFirst = (r) => { log(FIRST); return r }
const settingsResult = await agent(
  `Run this exact Bash command and return {ok:true, config:<parsed JSON>} only on exit zero; return {ok:false, config:{}} on error.\n` +
  `python3 -c ${settingsQuote(`import json,pathlib,sys,shutil
repo=pathlib.Path(sys.argv[1]).resolve()
p=repo/'.build-kit.json'
if p.is_symlink(): raise ValueError('.build-kit.json must not be a symlink')
c=json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}
if not isinstance(c,dict): raise ValueError('settings must be an object')
if not isinstance(c.get('record',{}),dict): raise ValueError('record must be an object')
def clean(value, limit):
 if not isinstance(value,str): raise ValueError('setting must be text')
 return ''.join(ch for ch in value if ch.isprintable())[:limit]
def scoped_path(value, base, explicit):
 if not isinstance(value,str) or not value.strip() or any(not ch.isprintable() for ch in value): raise ValueError('invalid configured path')
 resolved=(base/pathlib.Path(value)).resolve()
 if not explicit and resolved != base and base not in resolved.parents: raise ValueError('configured path escapes base')
 return str(resolved)
a=json.loads(sys.argv[2])
workspace=a.get('workspace')
c['_workspace']=scoped_path(workspace if workspace is not None else c.get('workspace',str(repo)),repo,workspace is not None)
decisions=(a.get('record') or {}).get('decisions')
configured_decisions=c.get('record',{}).get('decisions')
c['_decisions']=None
if decisions is not None or configured_decisions is not None:
 value=decisions if decisions is not None else clean(configured_decisions,1024)
 c['_decisions']=scoped_path(value,pathlib.Path(c['_workspace']),decisions is not None)
if 'owner' in c: c['owner']=clean(c['owner'],200)
c['_repo']=str(repo)
runner=shutil.which('run-bounded')
if not runner: raise ValueError('run-bounded is not on PATH')
tag_team=pathlib.Path(runner).resolve().parent.parent/'workflows'/'tag-team.js'
if not tag_team.is_file(): raise ValueError('installed tag-team workflow is missing')
c['_tagTeam']=str(tag_team)
print(json.dumps({k:c[k] for k in ('owner','_workspace','_decisions','_repo','_tagTeam') if k in c}))`)} ${settingsQuote(settingsRepo)} ${settingsQuote(JSON.stringify({workspace:cfg.workspace,record:cfg.record}))}`,
  {label:'debug:settings', phase:'Configure', agentType: 'ajeg:runner', model:'haiku', schema:{type:'object',required:['ok','config'],properties:{ok:{type:'boolean'},config:{type:'object'}}}})
if (!settingsResult?.ok || !settingsResult.config || typeof settingsResult.config !== 'object' || Array.isArray(settingsResult.config)) throw new Error('Could not read build settings')
const settings = settingsResult.config
if (!settings.record || typeof settings.record !== 'object' || Array.isArray(settings.record)) {
  if (settings.record !== undefined) throw new Error('Invalid record settings')
}
// A name in the repo's settings is untrusted text, so it never enters a prompt; only a caller's own owner arg does.
if (cfg.owner === undefined && settings.owner !== undefined) log("owner in .build-kit.json is not used in prompts; using 'the owner'")
const OWNER = cfg.owner ?? 'the owner'
if (typeof OWNER !== 'string' || !OWNER.trim() || OWNER.includes('\0')) throw new Error('Invalid owner')
const WORKSPACE = settings._workspace
if (typeof WORKSPACE !== 'string' || !WORKSPACE.startsWith('/') || WORKSPACE.includes('\0')) throw new Error('workspace must be an absolute path')
const DECISIONS = settings._decisions ?? null
if (DECISIONS !== null && (typeof DECISIONS !== 'string' || !DECISIONS.trim() || DECISIONS.includes('\0'))) throw new Error('Invalid record.decisions')
const RECORD_STEP = DECISIONS
  ? `Read the decision record ${JSON.stringify(DECISIONS)} under ${JSON.stringify(WORKSPACE)} and find the relevant decisions.`
  : 'Skip the decision-record step: no record.decisions is configured.'

const BUG = `Repo: ${cfg.repo}\nProject id: ${cfg.project}\nTopic: ${cfg.topic}\nSymptom (as reported): ${cfg.symptom}\n${cfg.context ? 'Context: ' + cfg.context + '\n' : ''}`
const READ_ONLY = 'READ-ONLY: never edit, write, commit, push, deploy, restart or trigger anything. Allowed: reading files; git log/show/blame/diff/status; running the repo test suite, with `git status --short` taken before and after (if it differs, say so in evidence); commands that only print. To reproduce a slow scheduled thing, find its test or a dry-run/print path; never fire the real job.'

phase('Understand')
const u = await agent(
  `${BUG}\nYou run steps 1-3 of the project debug workflow, IN ORDER. ${READ_ONLY}\n\n` +
  `STEP 1, PURPOSE TOP-DOWN (before looking at the bug): read the repo README/CONTRACT and relevant project records under ${JSON.stringify(WORKSPACE)}. ${RECORD_STEP} Name the product's purpose for its user, this part's job, the change being made when the bug appeared, and what fixed means for those purposes. Quote ${OWNER}'s recorded words where they exist.\n\n` +
  `STEP 2, BIG PICTURE: read recent project plans and git log --since=14.days --stat near the symptom. Note retracted diagnoses in the available records. Trace each symptom file through git log/show/blame and its linked plan or spec. If one of our own recent changes caused the bug, give its commit and original plan and STOP before step 3.\n\n` +
  `STEP 3, ROOT CAUSE WITH PROOF: reproduce the symptom within the read-only limits, trace it to the structural cause (not the line that throws), give the evidence. Propose NO fix. Do not revive a retracted diagnosis.`,
  { label: 'understand', phase: 'Understand', model: 'sonnet', schema: { type: 'object',
    required: ['product_purpose', 'part_job', 'change_being_made', 'fixed_looks_like', 'retracted', 'caused_by_our_change', 'culprit', 'original_plan', 'reproduced', 'evidence', 'root_cause'],
    properties: {
      product_purpose: { type: 'string' }, part_job: { type: 'string' }, change_being_made: { type: 'string' }, fixed_looks_like: { type: 'string' },
      retracted: { type: 'array', items: { type: 'string' } },
      caused_by_our_change: { type: 'boolean' }, culprit: { type: 'string', description: 'commit sha or "" if not ours' }, original_plan: { type: 'string', description: 'path or "" if not ours' },
      reproduced: { type: 'boolean' }, evidence: { type: 'string' }, root_cause: { type: 'string' } } } })
if (!u) return withFirst({ status: 'FAILED', stage: 'understand', next: FIRST, recordCost })
const P = `PURPOSE: product: ${u.product_purpose} | this part's job: ${u.part_job} | change being made: ${u.change_being_made} | fixed looks like: ${u.fixed_looks_like}`
if (u.caused_by_our_change) {
  if (!u.culprit) return withFirst({ status: 'REVISE', understand: u, next: FIRST + '\n' + 'Says our own change caused it but names no commit; find it before anything else.', recordCost })
  log(`Caused by our own change ${u.culprit}: reopen its plan, do not patch forward.`)
  return withFirst({ status: 'REOPEN_PLAN', understand: u,
    next: FIRST + '\n' + `Reopen ${u.original_plan || 'the plan behind ' + u.culprit} and check its Moves line against: ${P}. Revert or redesign that change; no fix on top.`, recordCost })
}
if (!u.reproduced) return withFirst({ status: 'NOT_REPRODUCED', understand: u, next: FIRST + '\n' + 'Make it reproducible (a test or dry-run path) before any fix.', recordCost })

phase('Plan')
const fix = await agent(
  `${BUG}\n${P}\nROOT CAUSE (proved): ${u.root_cause}\nEvidence: ${u.evidence}\n\n` +
  `Steps 4-5. ${READ_ONLY}\nList 2-3 fix options, SIMPLEST FIRST (deleting or reverting counts). For each: does it serve the product purpose, this part's job AND the change being made? Does it need new machinery (a new check, file, gate, layer or config that did not exist)? ` +
  `Choose the simplest option serving all three. Write its impact note: touches, could_break (what, for whom), moves (what it puts somewhere new: data, trust, a step, a responsibility). Size it: small (one file, a few lines), medium or big.`,
  { label: 'plan', phase: 'Plan', model: 'sonnet', schema: { type: 'object', required: ['options', 'chosen', 'needs_new_machinery', 'touches', 'could_break', 'moves', 'size', 'steps'], properties: {
    options: { type: 'array', items: { type: 'string' } }, chosen: { type: 'string' }, needs_new_machinery: { type: 'boolean' },
    touches: { type: 'string' }, could_break: { type: 'string' }, moves: { type: 'string' },
    size: { type: 'string', enum: ['small', 'medium', 'big'] }, steps: { type: 'array', items: { type: 'string' } } } } })
if (!fix) return withFirst({ status: 'FAILED', stage: 'plan', understand: u, next: FIRST, recordCost })
if (fix.needs_new_machinery) return withFirst({ status: 'STOP_DESIGN', understand: u, fix, next: FIRST + '\n' + `The simplest fix that serves the purpose still needs new machinery: the design is the problem. Bring the options to ${OWNER}; build nothing.`, recordCost })

const planText = `${P}\nROOT CAUSE: ${u.root_cause}\nFIX (${fix.size}): ${fix.chosen}\nSTEPS: ${fix.steps.join(' / ')}\nIMPACT: touches ${fix.touches}; could break ${fix.could_break}; MOVES ${fix.moves}`
const reviewPrompt = `Review this bug-fix plan. Attack the MOVES line first: does the fix put data, trust or a step somewhere it creates a new problem? Then: does it serve the product purpose, the part's job and the change being made, or only make the error go away? Is there a simpler fix? Reply: VERDICT: approve or revise, then REASONS.\n\n${planText}`

phase('Check')
const check = await agent(
  `You only carry a review by another company's model. Steps:\n` +
  `1. Run \`mktemp -d /tmp/debug-review.XXXXXX\` and call the directory it prints REVIEW_DIR. With the Write tool, save the review prompt below EXACTLY to REVIEW_DIR/review.md.\n` +
  `2. Run these IN ORDER, one Bash call each with Bash timeout 600000, replacing REVIEW_DIR with that directory, and stop at the first that returns a real review (findings or a reasoned approve; a non-zero exit, empty output, an auth/quota/login error or a "no output produced" notice does NOT count; exit 0 alone proves nothing):\n` +
  reviewers.map((r, i) => `   ${i + 1}. [${r}] ${REVIEWER_LINES[r]('REVIEW_DIR')}`).join('\n') + `\n` +
  `3. Run rm -rf REVIEW_DIR. Report what the reviewer said; set checkerUsed to the name in brackets of the one that reviewed ("" if none); ranChecker is true only if one of them returned a real review.\n\nREVIEW PROMPT:\n${reviewPrompt}`,
  { label: 'check', phase: 'Check', agentType: 'ajeg:runner', model: 'haiku', schema: { type: 'object', required: ['ranChecker', 'verdict', 'reasons'], properties: {
    ranChecker: { type: 'boolean' }, checkerUsed: { type: 'string' }, verdict: { type: 'string', enum: ['approve', 'revise', 'unavailable'] }, reasons: { type: 'string' } } } })

const pinnedPlan = `${planText}\n\nAFTER GREEN (step 7): the reviewer checks the diff against the PURPOSE above and that it creates no new finding; a new finding means run the debug workflow again from step 1, never a patch on the patch.`
const out = { understand: u, fix, check, pinnedPlan }
if (!check || !check.ranChecker) return withFirst({ status: 'REVISE', ...out, next: FIRST + '\n' + 'No review from another company ran; do not build on an unchecked plan.', recordCost })
if (check.verdict !== 'approve') return withFirst({ status: 'REVISE', ...out, next: FIRST, recordCost })
const readyNext = (note) => FIRST + '\n' + (note ? note + '\n' : '') + 'Small: do it directly (seven-steps small lane). Medium or big: run tag-team with this pinnedPlan, or run debug again with build:true.'
if (cfg.build !== true) return withFirst({ status: 'READY_TO_BUILD', ...out, size: fix.size, next: readyNext(''), recordCost })
if (fix.size === 'small') return withFirst({ status: 'READY_TO_BUILD', ...out, size: fix.size, next: readyNext('build:true was ignored because the fix is small: small fixes are done directly, never through tag-team.'), recordCost })
log(`Plan approved by ${check.checkerUsed || 'the reviewer'}: building the fix through tag-team (build:true).`)
let build = null
try {
  if (typeof settings._tagTeam !== 'string' || !settings._tagTeam.startsWith('/') || !settings._tagTeam.endsWith('/workflows/tag-team.js')) throw new Error('Could not locate installed tag-team workflow')
  build = await workflow({ scriptPath: settings._tagTeam },
    { repo: cfg.repo, owner: OWNER, workspace: WORKSPACE, pinnedPlan, testCmd: cfg.testCmd, ...(cfg.quickTestCmd ? { quickTestCmd: cfg.quickTestCmd } : {}), allowTestEdits: cfg.allowTestEdits === true,
      task: `Fix: ${cfg.symptom} (debug workflow, project ${cfg.project}). Do not commit.` })
} catch (e) { return withFirst({ status: 'READY_NOT_BUILT', ...out, error: String(e), next: FIRST + '\n' + 'Run tag-team with {repo, pinnedPlan} by hand.', recordCost }) }
log(FIRST)
return { status: build && build.ok ? 'FIXED_GREEN' : 'BUILD_NOT_GREEN', ...out, build,
  next: FIRST + '\n' + (build && build.ok ? 'Review the diff, then ship-rail (DEVLOG, commit). Step 7: a new finding means run debug again from step 1.' : 'Read build.status; never patch on top, run debug again from step 1.'), recordCost }
