// build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
export const meta = {
  name: 'tag-team',
  description: 'Cross-model plan->code->review loop: sonnet plans (unless pinnedPlan is given), a SECOND model CLI cross-checks the plan, a cheap model codes, the second model peer-reviews the diff while tests run deterministically, cycle back to the coder until green+clean or a stop-rule fires. Never commits.',
  whenToUse: 'A small change with an obvious shape (a few lines, one or two files) skips tag-team and is done inline, then tested and reviewed once: the loop costs more than the change. Otherwise: full-cycle build of a well-specified feature/fix with cross-model checks at BOTH ends (plan and code). Pass args {repo, task, coder?, checker?, checkerCmd?, testCmd?, quickTestCmd?, maxCycles?, maxPlanRounds?, allowTestEdits?, pinnedPlan?}. quickTestCmd: the fast tests of the repo, run in every review round; testCmd (the full suite) then runs once, before GREEN, and a failure there goes back to the coder. After the first review, a round checks only the fixes and anything they broke: a new finding blocks only if it breaks what the approved plan promised, every other new observation is returned in `notes` (noted, not built). checker: a name OR an ordered FAILOVER CHAIN — "codex" | "grok" | "gemini" | "agy" | "custom" (with checkerCmd template); default ["codex","agy"], tried in order until one actually reviews, so one provider outage cannot take the reviewer tier to zero. pinnedPlan (object or string): a pre-arbitrated plan — skips the draft+contention gate and goes straight to Code (use when plan-arbiter or a handoff spec already resolved the approach). The checker CLI bills its own subscription — both check stages cost zero tokens on this session. The coder defaults to sonnet: the harness makes the cheap model good. GREEN requires tests passing AND no blocking findings AND a checker that genuinely ran — an empty review is UNAVAILABLE, never CLEAN, and returns TESTS_GREEN_UNREVIEWED with `ok:false` and a `degraded[]` list. Stops: plan contention (up to three plan rounds: confirmed problems are folded and the build carries on; it halts only when the checker repeats a refuted problem or round three still finds new ones), cycle cap, regression, test-edit guard, no reviewer.',
  phases: [
    { title: 'Setup', detail: 'git baseline (read-only)' },
    { title: 'Plan', detail: 'sonnet drafts; the checker CLI cross-examines; revise until approved', model: 'sonnet' },
    { title: 'Code', detail: 'coder model implements the approved plan', model: 'sonnet' },
    { title: 'Review', detail: 'tests run deterministically + the checker CLI reviews the diff read-only' },
    { title: 'Result', detail: 'verdict + diff handoff to the session ship rail (commit + your release steps)' },
  ],
}

// ---- inputs ----
let _a = args
if (typeof _a === 'string') { try { _a = JSON.parse(_a) } catch { _a = {} } }
const cfg = (_a && typeof _a === 'object' && !Array.isArray(_a)) ? _a : {}

const repo = cfg.repo
const task = cfg.task
const coderModel = cfg.coder || 'sonnet'
const shq = (value) => "'" + String(value).replaceAll("'", "'\\''") + "'"
// Detached coders use the same wall and idle limits. An idle period cannot
// exceed the wall limit, so the supervisor only needs one deadline.
const EXTERNAL_CODERS = {
  codex: { timeout: 3300, idle: 3300, command: 'exec codex exec -c model_reasoning_effort=medium -s workspace-write - < "$1"' },
  grok: { timeout: 3300, idle: 3300, command: 'exec grok -p "$(cat "$1")" --cwd "$PWD"' },
  agy: { timeout: 3300, idle: 3300, command: 'exec agy -p="$(cat "$1")"' },
}
EXTERNAL_CODERS.gemini = EXTERNAL_CODERS.agy
// Claude models run through agy's own quota.
EXTERNAL_CODERS['agy-sonnet'] = { timeout: 3300, idle: 3300, command: 'exec agy --model claude-sonnet-5-5-medium -p="$(cat "$1")"' }
EXTERNAL_CODERS['agy-opus'] = { timeout: 3300, idle: 3300, command: 'exec agy --model claude-opus-5-5-medium -p="$(cat "$1")"' }
const externalCoder = Object.hasOwn(EXTERNAL_CODERS, coderModel) ? EXTERNAL_CODERS[coderModel] : null
const testCmd = cfg.testCmd || null
const quickTestCmd = cfg.quickTestCmd || null
const maxCycles = Number.isInteger(cfg.maxCycles) ? cfg.maxCycles : 2
const maxPlanRounds = Number.isInteger(cfg.maxPlanRounds) ? cfg.maxPlanRounds : 3
const allowTestEdits = cfg.allowTestEdits === true
// PINNED-PLAN MODE: a pre-arbitrated plan (from a prior arbitration step, or a handoff spec that
// already resolved the approach) — passing it skips the draft + cross-examine loop, which
// otherwise re-contends an already-decided plan (that double-halted a Jul-5 build). Object =
// used as-is; string = wrapped into a minimal plan around the existing test suite.
const pinnedPlan = cfg.pinnedPlan || cfg.plan || null

// ---- checker: the second-model CLI that cross-checks plan and diff ----
// Presets use each CLI's read-only/sandboxed mode. {repo} and {prompt} are substituted.
// Use standalone placeholders or put them after an option assignment. Legacy quoted placeholders are normalized.
const CHECKER_PRESETS = {
  // every checker runs under run-bounded (stdin closed, 570-second cap) — the
  // agent-bounded-gate hook refuses a bare call (29 Sep: a codex exec hung 20 min on stdin).
  // Effort per role, never a model id (ids differ per account): checking a plan is judgment (high), a diff review or a build is medium.
  codex: 'run-bounded --timeout 570 --idle 240 -- codex exec -c model_reasoning_effort=high -s read-only -C "{repo}" --ephemeral "{prompt}"',
  // grok is a full agentic CLI: --cwd gives it the repo. NOTE the prompt is -p's VALUE, so it comes first.
  // ⚠️ `--permission-mode plan` REMOVED 2026-09-09. It was added to keep grok read-only and it does —
  // by hanging FOREVER: plan mode wants someone to approve tool calls and headless has nobody, so the
  // run sat 7+ minutes on ~3s of CPU and had to be killed. That took the whole reviewer tier to zero
  // on an earlier run (codex was down on a model-version error, agy on headless MCP
  // auto-deny), which silently revokes the release gate. Plain `grok -p` answers fine and was the
  // workaround that actually produced that night's review. Read-onlyness is enforced by the prompt and by the
  // fact that we never accept a checker's edits, not by a flag that deadlocks.
  grok: 'run-bounded --timeout 570 --idle 560 -- grok -p "{prompt}" --cwd "{repo}"',
  gemini: 'cd "{repo}" && run-bounded --timeout 570 --idle 570 -- gemini --sandbox -p "{prompt}"',
  agy: 'cd "{repo}" && run-bounded --timeout 570 --idle 570 -- agy --sandbox -p="{prompt}"',  // agy prints only at the end: idle = timeout (20 Nov); -p= form (19 Nov: -p took --sandbox as its prompt)
}
// FAILOVER CHAIN. One provider's outage must not take the reviewer tier to zero — on 3 Sep it did,
// and the run still returned GREEN. `checker` may be a name or an ordered array; the wrapper tries
// them in order and reports which one actually produced a review.
const requested = cfg.checker || (cfg.checkerCmd ? ['custom'] : ['codex', 'agy'])  // grok out of the default (6 Nov): its CLI read local session transcripts while reviewing
const checkerChain = (Array.isArray(requested) ? requested : [requested]).filter(Boolean)
const badChecker = checkerChain.find((c) => c !== 'custom' && !CHECKER_PRESETS[c])
if (badChecker) {
  log(`Unknown checker "${badChecker}". Use one of: ${Object.keys(CHECKER_PRESETS).join(', ')}, or checker:"custom" with checkerCmd containing {repo} and {prompt}.`)
  return { error: 'bad-checker' }
}
if (checkerChain.includes('custom') && !cfg.checkerCmd) {
  log('checker:"custom" needs checkerCmd containing {repo} and {prompt}.')
  return { error: 'bad-checker' }
}
const templateFor = (name) => (name === 'custom' ? cfg.checkerCmd : CHECKER_PRESETS[name])
// Every command in the chain, rendered — the wrapper runs them in order until one really reviews.
const renderChain = (prompt) =>
  checkerChain.map((name) => ({
    name,
    cmd: templateFor(name).replace(/"\{(repo|prompt)\}"|'\{(repo|prompt)\}'|\{(repo|prompt)\}/g,
      (_match, double, single, bare) => shq((double || single || bare) === 'repo' ? repo : prompt)),
  }))
// Same, but the prompt comes from a file: codex reads it on stdin (no command-line length limit);
// the others get it through the wrapper's own shell as "$(cat file)".
const renderChainFile = (promptPath) =>
  checkerChain.map((name) => name === 'codex' ? ({
    name,
    cmd: `run-bounded --timeout 570 --idle 240 --stdin ${shq(promptPath)} -- codex exec -c model_reasoning_effort=medium -s read-only -C ${shq(repo)} --ephemeral -`,
  }) : ({
    name,
    cmd: templateFor(name).replace(/"\{(repo|prompt)\}"|'\{(repo|prompt)\}'|\{(repo|prompt)\}/g,
      (_match, double, single, bare) => (double || single || bare) === 'repo' ? shq(repo) : `"$(cat ${shq(promptPath)})"`),
  }))
// What counts as a review having HAPPENED. Exit code is not enough: on 3-4 Sep both `grok` (under a
// platform outage) and `agy` (headless MCP auto-deny, which prints "no output produced") exited 0
// with nothing usable. Assert on the SHAPE of the output, never on the exit status alone.
const RAN_RULE =
  `A checker COUNTED AS RUN only if its output is a substantive review of the actual code/plan — findings, or an explicit reasoned "no issues found". ` +
  `It did NOT run if: non-zero exit; empty output; a harness notice such as "no output produced" or a permission/auth/quota/onboarding error; ` +
  `or planning narration with no assessment. Exit code 0 proves nothing on its own. If a command did not run, try the NEXT one in the list before giving up.`
const chainCall = (list) =>
  list.map((c, i) => `   ${i + 1}. [${c.name}] ${c.cmd}`).join('\n')

if (!repo || !task) {
  log('Missing input. Pass args: {repo: "<git repo dir>", task: "<what to build/fix>", coder?, checker?: name or ordered array of "codex"|"grok"|"gemini"|"agy"|"custom", checkerCmd?, testCmd?, quickTestCmd?, maxCycles?, maxPlanRounds?, allowTestEdits?}')
  return { error: 'no-input' }
}
// Workflows run in an injected async-function scope, without module imports.
// Read settings through the same runner boundary as the existing verify workflow.
const settingsQuote = value => "'" + String(value).replaceAll("'", "'\\''") + "'"
const settingsRepo = cfg.repo ?? '.'
if (typeof settingsRepo !== 'string' || !settingsRepo.trim() || settingsRepo.includes('\0')) throw new Error('Invalid repo')
const settingsResult = await agent(
  `Run this exact Bash command and return {ok:true, config:<parsed JSON>} only on exit zero; return {ok:false, config:{}} on error.\n` +
  `python3 -c ${settingsQuote(`import json,pathlib,sys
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
print(json.dumps({k:c[k] for k in ('owner','_workspace','_decisions','_repo') if k in c}))`)} ${settingsQuote(settingsRepo)} ${settingsQuote(JSON.stringify({workspace:cfg.workspace,record:cfg.record}))}`,
  {label:'tag-team:settings', phase:'Configure', agentType: 'ajeg:runner', model:'haiku', schema:{type:'object',required:['ok','config'],properties:{ok:{type:'boolean'},config:{type:'object'}}}})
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
log(`tag-team · plan=${pinnedPlan ? 'pinned' : 'sonnet + cross-check'} · coder=${coderModel}${externalCoder ? ' (outside CLI, Haiku runs it)' : ''} · reviewer chain=${checkerChain.join(' → ')} · cycles<=${maxCycles}`)

// ---- schemas ----
const PLAN_SCHEMA = {
  type: 'object', required: ['approach', 'files', 'steps', 'testPlan'],
  properties: {
    approach: { type: 'string', description: '2-4 sentence strategy' },
    files: { type: 'array', items: { type: 'string' }, description: 'files to create/modify' },
    steps: { type: 'array', items: { type: 'string' }, description: 'ordered implementation steps, concrete enough for a different model to execute' },
    testPlan: { type: 'string', description: 'how success is verified' },
    risks: { type: 'array', items: { type: 'string' } },
    rulings: { type: 'array', description: 'one entry per blocking issue when revising', items: { type: 'object', required: ['issue', 'ruling', 'evidence'], properties: {
      issue: { type: 'string' }, ruling: { type: 'string', enum: ['confirmed', 'already-covered', 'refuted'] },
      evidence: { type: 'string' }, repeatOfRefuted: { type: 'boolean' } } } },
  },
}
const REVIEW_SCHEMA = {
  type: 'object', required: ['exitCode', 'allGreen', 'failures', 'testEditedFiles', 'ranChecker', 'blockingFindings', 'summary', 'diffTruncated', 'reviewedTree'],
  properties: {
    exitCode: { type: 'number', description: 'test command exit code' },
    allGreen: { type: 'boolean', description: 'true ONLY if every test/type/lint check passed' },
    failures: { type: 'array', items: { type: 'string' }, description: 'stable failing-test ids, consistent across cycles' },
    testEditedFiles: { type: 'array', items: { type: 'string' }, description: 'changed files vs baseline matching test patterns' },
    ranChecker: { type: 'boolean', description: 'true ONLY if some checker produced a substantive review of the diff. Exit code 0 is NOT sufficient. An empty review is UNAVAILABLE, never CLEAN.' },
    checkerUsed: { type: 'string', description: 'which checker in the chain actually produced the review, or "" if none did' },
    checkerErrors: { type: 'array', items: { type: 'string' }, description: 'per-checker one-line reason each attempt failed to produce a review' },
    reviewedTree: { type: 'string', description: 'git tree id of the working tree this review saw' },
    diffTruncated: { type: 'boolean', description: 'true when step 0 printed TRUNCATED: a diff was cut to fit the review prompt' },
    blockingFindings: { type: 'array', items: { type: 'string' }, description: 'ONLY defects that would make the change wrong in normal use, break what the approved plan promised, lose data, or open a security hole. Rare edge cases, hardening ideas, extra tests and style are NOT blocking: put them in suggestions' },
    suggestions: { type: 'array', items: { type: 'string' }, description: 'non-blocking review notes' },
    summary: { type: 'string', description: '<=3 sentences the coder can act on; never suggest weakening/deleting tests' },
  },
}
const SETUP_SCHEMA = {
  type: 'object', required: ['isRepo', 'head'],
  properties: {
    isRepo: { type: 'boolean' },
    head: { type: 'string', description: 'baseline HEAD sha, empty if not a repo' },
    branch: { type: 'string' },
    dirty: { type: 'boolean' },
    baseTree: { type: 'string', description: 'git tree sha of the WORKING TREE as found (incl. other sessions\' uncommitted work), from the snapshot command' },
    commonDir: { type: 'string', description: 'absolute path printed by git rev-parse --path-format=absolute --git-common-dir' },
    reviewDir: { type: 'string', description: 'absolute path printed by the review-folder command (inside the git common dir, ends in tag-team-review.XXXXXXXX)' },
    testCmd: { type: 'string', description: 'detected/confirmed test command' },
  },
}
const CODE_SCHEMA = {
  type: 'object', required: ['summary', 'changedFiles'],
  properties: {
    summary: { type: 'string', description: '<=4 sentences of what was implemented' },
    changedFiles: { type: 'array', items: { type: 'string' } },
    deviations: { type: 'array', items: { type: 'string' }, description: 'anywhere the implementation had to deviate from the plan, with reason' },
  },
}
const PLANCHECK_SCHEMA = {
  type: 'object', required: ['ranChecker', 'verdict', 'blockingIssues'],
  properties: {
    ranChecker: { type: 'boolean', description: 'true ONLY if some checker produced a substantive review. Exit code 0 is NOT sufficient.' },
    checkerUsed: { type: 'string', description: 'which checker in the chain actually produced the review, or "" if none did' },
    checkerErrors: { type: 'array', items: { type: 'string' }, description: 'per-checker one-line reason each attempt failed to produce a review' },
    verdict: { type: 'string', enum: ['approve', 'revise'], description: 'approve ONLY if no blocking issues' },
    blockingIssues: { type: 'array', items: { type: 'string' }, description: 'issues that make the plan wrong/unsafe against the real repo' },
    suggestions: { type: 'array', items: { type: 'string' }, description: 'non-blocking improvements' },
  },
}

// Snapshot of the working tree (tracked + untracked, .gitignore respected) as a git tree, via a throwaway index copy;
// change showed. Kept as one shell line so agents run it verbatim.
const recordCost = `build-kit-runcost --workflow tag-team --devlog ${shq(repo + '/DEVLOG.md')} < <result file>`
const FIRST = `FIRST: record this run's cost: ${recordCost}`
const withFirst = (r) => { log(FIRST); return r }
const SNAP = `(T=$(mktemp) || exit 1; trap 'rm -f "$T"' EXIT; index=$(git -C ${shq(repo)} rev-parse --absolute-git-dir) && if [ -f "$index/index" ]; then cp "$index/index" "$T"; else rm -f "$T" && GIT_INDEX_FILE="$T" git -C ${shq(repo)} read-tree HEAD; fi && GIT_INDEX_FILE="$T" git -C ${shq(repo)} add -A >/dev/null && GIT_INDEX_FILE="$T" git -C ${shq(repo)} write-tree)`

const REVIEW_DIR_CMD = `common=$(git -C ${shq(repo)} rev-parse --path-format=absolute --git-common-dir) && find "\${common:?}" -maxdepth 1 -type d -name 'tag-team-review.*' -mtime +1 -exec rm -rf -- {} + ; umask 077 && mktemp -d "$common/tag-team-review.XXXXXXXX"`

// ---- Setup ----
phase('Setup')
const setup = await agent(
  `Read-only setup for repo: ${repo}\n` +
  `1. \`git -C ${shq(repo)} rev-parse --is-inside-work-tree\` -> isRepo\n` +
  `2. \`git -C ${shq(repo)} rev-parse HEAD\` -> head\n` +
  `3. \`git -C ${shq(repo)} branch --show-current\` -> branch\n` +
  `4. \`git -C ${shq(repo)} status --short -uall\` -> dirty = non-empty\n` +
  `5. Test command: ${testCmd ? `use exactly: ${testCmd}` : 'if package.json has a "test" script use "npm test", else report the most likely test command'} -> testCmd\n` +
  `6. Snapshot the working tree as found, run EXACTLY: ${SNAP} -> baseTree (a 40-char sha; it uses a throwaway index, so nothing in the repo changes)\n` +
  `7. \`git -C ${shq(repo)} rev-parse --path-format=absolute --git-common-dir\` -> commonDir\n` +
  `8. Remove stale review folders and create the private review folder, run EXACTLY: ${REVIEW_DIR_CMD} -> reviewDir (the printed absolute path; empty on failure)\n` +
  `Modify nothing else.`,
  { label: 'baseline', phase: 'Setup', agentType: 'ajeg:runner', model: 'sonnet', schema: SETUP_SCHEMA }
)
if (!setup || !setup.isRepo) {
  log('Target is not a git repo — the diff/regression/test-edit gates need git. Aborting.')
  return withFirst({ status: 'ABORT_NOT_GIT', repo, guidance: FIRST, recordCost })
}
const baseHead = setup.head
// again?"): diffing against HEAD made the reviewer judge other sessions' uncommitted work in a shared repo.
if (![setup.baseTree, baseHead].every((sha) => /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(sha))) {
  return withFirst({ status: 'ABORT_NO_BASE_TREE', repo, guidance: FIRST, recordCost })
}
const baseTree = setup.baseTree
// The reviewer's sandbox is read-only (no mktemp, no temp index), so it gets the change as a file, written
// by the wrapper into this private folder inside the git common dir.
const reviewName = typeof setup.reviewDir === 'string' ? setup.reviewDir.split('/').pop() : ''
if (typeof setup.commonDir !== 'string' || !setup.commonDir.startsWith('/') || setup.commonDir.includes('\n') ||
    !/^tag-team-review\.[A-Za-z0-9]{8}$/.test(reviewName) || setup.reviewDir !== setup.commonDir + '/' + reviewName) {
  return withFirst({ status: 'ABORT_NO_REVIEW_DIR', repo, guidance: FIRST, recordCost })
}
const reviewDir = setup.reviewDir
const CODER_DIFF = `current=$( ${SNAP} ) && git -C ${shq(repo)} diff ${baseTree} "$current"`
const effectiveTestCmd = testCmd || setup.testCmd || 'npm test'
// Fast tests in the rounds, the full suite once before GREEN (same command = nothing extra to run).
const useQuick = !!quickTestCmd && quickTestCmd !== effectiveTestCmd
const reviewTestCmd = useQuick ? quickTestCmd : effectiveTestCmd
// One test-file rule, shared by the planner, the coder, the up-front plan check and the guard.
const TEST_PATH_RE = /(^|\/)(tests?|__tests__|spec)\/|\.(test|spec)\.[jt]sx?$|_test\.(py|go)$|(^|\/)test_[^/]*\.py$/
const TEST_RULE = allowTestEdits ? 'Adding, changing or removing tests is in scope.' : 'No test file may be added, changed, deleted or renamed: new behaviour is checked by the existing suite.'
// How a coder or runner waits for tests (a PID can only be waited on by the shell that launched it).
const WAIT_RULE = 'HOW TO RUN TESTS: run the test command in the foreground and read its exit code directly; if your shell tool has a timeout setting, set it explicitly to the largest value allowed. Never poll for a run with `pgrep -f <pattern>`, `ps | grep`, or any pattern that can match your own waiting command (it matches itself and only ends on timeout). If a run must go to the background, start it and wait for it inside ONE shell invocation, e.g. `cmd & pid=$!; wait $pid` (end the invocation with the wait so its exit status is the exit status of the test run), because a PID can only be waited on by the shell that launched it and a second call cannot read its exit status; or write the exit code to a file and read that file afterwards.'
log(`baseline ${baseHead.slice(0, 12)} on ${setup.branch || '(detached)'}${setup.dirty ? ' [dirty]' : ''} · test: ${effectiveTestCmd}${useQuick ? ` · rounds: ${reviewTestCmd}` : ''}`)

// ---- Plan: sonnet drafts, checker cross-examines, revise until approved ----
// (unless pinnedPlan is passed — then the plan is already arbitrated; go straight to Code.)
const PLAN_CONTENTION_GUIDANCE = 'The plan keeps raising new confirmed problems, or the checker repeats a problem the planner already refuted with evidence: the plan is too big or unclear. Stop and bring it to the owner, usually to split it. Next run: the work-prep workflow (outDir <project>/plans) with the blockingIssues above as context, then tag-team with its plan as pinnedPlan. Do not start another plain tag-team on the same task.'
phase('Plan')
let plan
let planApproved = false
let haltReason = null
const refutedSoFar = []
let planUnchecked = false
let lastCheck = null

if (pinnedPlan) {
  plan = (typeof pinnedPlan === 'object' && !Array.isArray(pinnedPlan))
    ? pinnedPlan
    : { approach: String(pinnedPlan), files: cfg.files || [], steps: [String(pinnedPlan)], testPlan: testCmd || 'existing suite' }
  planApproved = true
  log('pinned-plan mode — plan pre-arbitrated; skipping draft + contention gate')
} else {
plan = await agent(
  `You are the PLANNER (judgment tier). Read the relevant parts of repo "${repo}" (read-only) and produce an implementation plan for this task. Steps must be concrete enough for a DIFFERENT model to execute without judgment calls. Respect the repo's existing conventions. First read this repo's own CLAUDE.md and AGENTS.md if they exist, and follow them. ${TEST_RULE}\n\nTASK: ${task}`,
  { label: 'plan:draft', phase: 'Plan', agentType: 'ajeg:planner', model: 'sonnet', schema: PLAN_SCHEMA }
)
if (!plan) return withFirst({ status: 'ABORT_PLAN_FAILED', guidance: FIRST, recordCost })

for (let round = 1; round <= maxPlanRounds; round++) {
  const planChain = renderChain(
    `PLAN REVIEWER. You did not write this plan. Cross-examine it against the ACTUAL repo code: wrong file paths, missed call sites, API misuse, simpler existing mechanism, breakage it would cause, untestable steps. Report ONLY blocking issues (real wrongness) separately from suggestions. PLAN: ${JSON.stringify(plan)}`
  )
  lastCheck = await agent(
    `You wrap a second-model plan review. Run these commands IN ORDER, one Bash call each, with the Bash tool's timeout parameter set to 600000 (10 minutes, its maximum; the default 2 minutes kills the CLI mid-run before run-bounded can report), stopping at the first that actually produces a review:\n${chainCall(planChain)}\n\n` +
    `${RAN_RULE}\n\n` +
    `Relay the successful checker's output faithfully into the schema, and set checkerUsed to its name. verdict='approve' ONLY if that checker found no blocking issues. ` +
    `Record a one-line reason per failed attempt in checkerErrors. If NONE of them produced a review: ranChecker=false, checkerUsed="", verdict='revise', blockingIssues=[] — do NOT invent issues, and do NOT report the absence as approval.`,
    { label: `plan:cross-check r${round}`, phase: 'Plan', agentType: 'ajeg:runner', model: 'sonnet', schema: PLANCHECK_SCHEMA }
  )
  if (!lastCheck) return withFirst({ status: 'ABORT_PLANCHECK_FAILED', plan, guidance: FIRST, recordCost })
  log(`plan round ${round}: ${lastCheck.verdict} · blocking=${lastCheck.blockingIssues.length}${lastCheck.ranChecker ? ` · by ${lastCheck.checkerUsed || '?'}` : ` · ⚠ NO REVIEWER RAN (${(lastCheck.checkerErrors || []).join(' | ') || 'no reason given'})`}`)
  // An approval nobody gave is not an approval. Only a checker that really ran can approve a plan.
  if (lastCheck.verdict === 'approve' && lastCheck.ranChecker) { planApproved = true; break }
  if (!lastCheck.ranChecker) break // retrying a dead chain just burns rounds — carry the degradation forward
  if (lastCheck.blockingIssues.length === 0) { haltReason = 'checker-revise-without-issues'; break } // a revise that names no issue cannot be folded or refuted
  plan = await agent(
    `You are the PLANNER revising your plan after an independent cross-examination (by a different model) against the real repo "${repo}". Address every blocking issue (verify each against the code yourself — the checker can be wrong, but you must refute with evidence, not preference). Keep what was right.\n\nORIGINAL PLAN: ${JSON.stringify(plan)}\n\nBLOCKING ISSUES: ${JSON.stringify(lastCheck.blockingIssues)}\nSUGGESTIONS: ${JSON.stringify(lastCheck.suggestions || [])}\n\nTASK: ${task}\n\n` +
    `For EACH blocking issue return one entry in rulings: ruling 'confirmed' = you checked the code and it is a real problem, now folded into your revised plan (evidence = file:line); 'already-covered' = an existing plan step already handles it (evidence = which step); 'refuted' = wrong, with evidence from the code. Set repeatOfRefuted=true only when the issue restates one of these issues you already refuted in an earlier round: ${JSON.stringify(refutedSoFar)}. Return the full revised plan plus rulings.`,
    { label: `plan:revise r${round}`, phase: 'Plan', agentType: 'ajeg:planner', model: 'sonnet', schema: PLAN_SCHEMA }
  )
  if (!plan) return withFirst({ status: 'ABORT_PLAN_FAILED', guidance: FIRST, recordCost })
  const rulings = Array.isArray(plan.rulings) ? plan.rulings : []
  const complete = rulings.length >= lastCheck.blockingIssues.length
  const anyConfirmed = rulings.some(r => r.ruling === 'confirmed')
  const anyRefuted = rulings.some(r => r.ruling === 'refuted')
  const repeat = refutedSoFar.length > 0 && rulings.some(r => r.repeatOfRefuted === true)
  for (const r of rulings) if (r.ruling === 'refuted') refutedSoFar.push(r.issue)
  if (repeat) { haltReason = 'repeat'; break }
  if (round === maxPlanRounds && (anyConfirmed || !complete)) { haltReason = 'new-issues-at-last-round'; break }
  if (complete && !anyRefuted) { log(`plan round ${round}: all blocking issues covered or folded; proceeding to Code`); planApproved = true; break }
  if (round === maxPlanRounds) { planApproved = true; break }
}
if (!planApproved) {
  // Two different failures wear the same "not approved" face, and they need opposite responses.
  if (lastCheck && !lastCheck.ranChecker) {
    // Nobody cross-examined the plan. That is a DEGRADATION, not a disagreement — halting here would
    // let one provider's outage deadlock every build, which is the opposite of what the roster is for.
    // Proceed, and carry the fact into the final verdict so it can never read as "cross-checked".
    planUnchecked = true
    log(`⚠ PLAN NOT CROSS-EXAMINED — no reviewer in [${checkerChain.join(', ')}] produced a review. Proceeding UNCHECKED; the verdict will say so.`)
  } else {
    log(`Plan contention (${haltReason || 'new-issues-at-last-round'}) — ${PLAN_CONTENTION_GUIDANCE}`)
    return withFirst({ status: 'HALT_PLAN_CONTENTION', plan, blockingIssues: lastCheck.blockingIssues, haltReason: haltReason || 'new-issues-at-last-round', rulings: plan.rulings || [], guidance: FIRST + '\n' + PLAN_CONTENTION_GUIDANCE, recordCost })
  }
}
}

if (!allowTestEdits) {
  const planTestFiles = (Array.isArray(plan.files) ? plan.files : []).filter((f) => TEST_PATH_RE.test(String(f)))
  if (planTestFiles.length) return withFirst({ status: 'HALT_PLAN_NEEDS_TEST_EDITS', plan, testFiles: planTestFiles, guidance: FIRST + '\nThe plan changes test files but allowTestEdits is off. Re-run with allowTestEdits:true if the tests are meant to change, or drop them from the plan.', recordCost })
}

const coderSupervisor = String.raw`
import os, pathlib, signal, subprocess, sys, time

run = pathlib.Path(__file__).parent
os.umask(0o077)
coder = None
rc = 125
cancelled = False

def stop(signum, frame):
    global cancelled
    cancelled = True

def active():
    return not cancelled and run.is_dir() and not (run / "cancel").exists()

signal.signal(signal.SIGTERM, stop)
try:
    if active():
        coder = subprocess.Popen(
            ["/bin/sh", "-c", ${JSON.stringify(externalCoder?.command || '')},
             "tag-team-coder", str(run / "brief.md")],
            stdin=subprocess.DEVNULL, start_new_session=True,
        )
        deadline = time.monotonic() + ${Math.min(externalCoder?.timeout || 0, externalCoder?.idle || 0)}
        while active():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                rc = 124
                break
            try:
                rc = coder.wait(timeout=min(1, remaining))
                break
            except subprocess.TimeoutExpired:
                pass
finally:
    try:
        if coder is not None and coder.poll() is None:
            try:
                pgid = os.getpgid(coder.pid)
                if pgid != os.getpgrp():
                    os.killpg(pgid, signal.SIGKILL)
                    coder.wait(timeout=5)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
    finally:
        (run / "done.tmp").write_text(str(rc) + "\n")
        os.replace(run / "done.tmp", run / "done")
`

const RUN_DIR_RE = /^\/[^\n]*\/tag-team\.[A-Za-z0-9]{8}$/

async function runOutsideCoder(cycle, brief) {
  const label = `code:c${cycle}:${coderModel}`
  const startSchema = {
    type: 'object', required: ['ok', 'runDir'],
    properties: { ok: { type: 'boolean' }, runDir: { type: 'string' } },
  }
  const completionSchema = {
    type: 'object', required: ['exitCode', 'tree', 'cleaned'],
    properties: {
      exitCode: { type: ['integer', 'null'] },
      tree: { type: 'string' },
      logTail: { type: 'string' },
      cleaned: { type: 'boolean' },
    },
  }
  let runDir
  let completion
  let launchAttempted = false
  let cleaned = false
  try {
    const prepareCmd = `common=$(git -C ${shq(repo)} rev-parse --path-format=absolute --git-common-dir) && umask 077 && mktemp -d "$common/tag-team.XXXXXXXX"`
    const started = await agent(
      `Prepare, write, and launch the detached coder in repo "${repo}" in order.\n` +
      `1. Run this Bash command verbatim to create the private run directory (runDir):\n${prepareCmd}\n` +
      `   Save the printed path as runDir and its final segment (tag-team.XXXXXXXX) as runName. On failure, return {ok:false, runDir:""}.\n` +
      `2. Use the Write tool to save <runDir>/brief.md and <runDir>/supervisor.py verbatim. Each key in FILES_JSON below is a filename inside <runDir>, and its value is the exact file content.\n` +
      `   If either write fails, run: common=$(git -C ${shq(repo)} rev-parse --path-format=absolute --git-common-dir) && rm -rf -- "\${common:?}/<runName>" and return {ok:false, runDir:""}.\n` +
      `3. Run this Bash command exactly once (replacing <runName> with the tag-team.XXXXXXXX name from step 1) to start the supervisor:\n` +
      `(cd ${shq(repo)} && umask 077 && d=$(git rev-parse --path-format=absolute --git-common-dir)/<runName> && build-kit-detach start "$d" --log coder.log -- python3 "$d/supervisor.py")\n` +
      `   If launch fails, run: common=$(git -C ${shq(repo)} rev-parse --path-format=absolute --git-common-dir) && rm -rf -- "\${common:?}/<runName>" and return {ok:false, runDir:""}.\n` +
      `4. Return {ok:true, runDir:"<runDir>"}.\n` +
      `FILES_JSON:\n` +
      JSON.stringify({ 'brief.md': brief, 'supervisor.py': coderSupervisor }),
      { label: `${label}:start`, phase: 'Code', agentType: 'ajeg:runner', model: 'haiku', schema: startSchema }
    )
    runDir = started?.runDir
    // A start call that returned a valid run dir may have launched the supervisor even if it reports a failure:
    // treat it as launched so the cleanup cancels the coder before removing the dir.
    if (typeof runDir === 'string' && RUN_DIR_RE.test(runDir)) launchAttempted = true
    if (!started?.ok || typeof runDir !== 'string' || !RUN_DIR_RE.test(runDir)) return null
    const dir = shq(runDir)
    const poll = `for i in $(seq 1 54); do [ -f ${dir}/done ] && break; sleep 10; done; ` +
      `if [ -f ${dir}/done ]; then cat ${dir}/done; else echo STILL-RUNNING; fi`
    const cancelAndCleanup =
      `if [ ! -f ${dir}/done ] && touch ${dir}/cancel; then ` +
      `for i in $(seq 1 20); do [ -f ${dir}/done ] && break; sleep 1; done; fi; ` +
      `rm -rf -- ${dir} && test ! -e ${dir}`
    completion = await agent(
      `Poll the detached coder, collect its snapshot and log tail, and always clean up its run directory.\n` +
      `1. Run the poll Bash command verbatim with an explicit timeout of 600000 ms EACH time. Repeat only for STILL-RUNNING, at most eight rounds.\n${poll}\n` +
      `   If a round times out, fails, or returns STILL-RUNNING after eight rounds, set exitCode=null and tree="". Otherwise set exitCode to the integer read from the completion record.\n` +
      `2. For exitCode 0 only, run this Bash command verbatim and set tree to the exact tree hash (empty string on error):\n${SNAP}\n` +
      `3. In every case, run \`tail -c 3000 ${dir}/coder.log\` and set logTail to its output verbatim (empty string if missing).\n` +
      `4. Finally, in every case (success, failure, or timeout), run this cancellation and cleanup Bash command verbatim:\n${cancelAndCleanup}\n` +
      `   Set cleaned=true only if this command exits 0; otherwise set cleaned=false.`,
      { label: `${label}:wait`, phase: 'Code', agentType: 'ajeg:runner', model: 'haiku', schema: completionSchema }
    )
    cleaned = completion?.cleaned === true
  } catch (e) {
    log(`${label}: ${String(e.message || e)}`)
  } finally {
    if (!cleaned && typeof runDir === 'string' && RUN_DIR_RE.test(runDir)) {
      const dir = shq(runDir)
      const cancel = launchAttempted
        ? `if [ ! -f ${dir}/done ] && touch ${dir}/cancel; then ` +
          `for i in $(seq 1 20); do [ -f ${dir}/done ] && break; sleep 1; done; fi; `
        : ''
      const cleanup = cancel + `rm -rf -- ${dir} && test ! -e ${dir}`
      try {
        const cleanedResult = await agent(`Run this cancellation and cleanup command verbatim. Return ok from its exit status.\n${cleanup}`,
          { label: `${label}:cleanup`, phase: 'Code', agentType: 'ajeg:runner', model: 'haiku',
            schema: { type: 'object', required: ['ok'], properties: { ok: { type: 'boolean' } } } })
        if (!cleanedResult?.ok) throw new Error('run directory removal was not confirmed')
      } catch (e) {
        log(`${label}: cleanup failed: ${String(e.message || e)}`)
        completion = null
      }
    }
  }
  if (completion?.logTail) log(`${label}: coder log tail:\n${completion.logTail.slice(-1500)}`)
  return completion
}

// ---- Code <-> Review loop ----
let prevFailures = null
let feedback = ''
let result = null
let prevBlocking = []
let reviewedOnce = false
let lastReviewedTree = null   // the tree the last successful review saw; later rounds review the diff from here
let prevFullFailures = null
let fullSuiteRan = false
let fullSuiteExit = null
const rounds = []
const FINAL_SCHEMA = {
  type: 'object', required: ['exitCode', 'failures'],
  properties: {
    exitCode: { type: 'number', description: 'full test command exit code' },
    failures: { type: 'array', items: { type: 'string' }, description: 'stable failing-test ids' },
    summary: { type: 'string', description: '<=3 sentences on what failed' },
  },
}
const notes = []
const planPromise = JSON.stringify(plan)

for (let cycle = 1; cycle <= maxCycles; cycle++) {
  phase('Code')
  const coderBrief =
    `You are the CODER implementing an approved, cross-checked plan in repo "${repo}". First read this repo's own CLAUDE.md and AGENTS.md if they exist, and follow them. ` +
    (cycle === 1
      ? `Implement it faithfully; where reality contradicts the plan, deviate minimally and record it in deviations.`
      : `A read-only reviewer reported problems. Fix the SOURCE code to resolve them:\n${feedback}` +
        `\nYou are not starting from zero: the work so far is already in the repo. ${lastReviewedTree ? `See it with: git -C ${shq(repo)} diff ${baseTree} ${lastReviewedTree} | head -c 40000 (cut at about 40 KB; if the output ends abruptly the diff was cut, so use --stat or read the changed files).` : `See which files changed with: ${CODER_DIFF} --name-only (then read them; this also counts new and staged files and leaves out edits that were there before you started).`} Start from the files named in the findings and that diff; you may also read what is needed to diagnose the reported failures (the failing tests and the code they call), but edit only what the findings and failures call for, and do not re-read or re-plan the rest of the project.`) +
    `\nWork by the lazy-librarian skill (when installed), steps 2 to 9: read before touching, place code by concept, take the build ladder (reuse first), keep the always-keep list${allowTestEdits ? ', leave one small test where logic branches' : ''}, mark shortcuts, and put its Step 9 report in your summary.` +
    `\nTouch only what the task needs: do not improve, reformat or refactor nearby code or comments; remove only what your own change made unused; every changed line traces to the task (idea from multica-ai/andrej-karpathy-skills).` +
    `\nLeave ${OWNER}'s computer as you found it: when you start Docker or any app or server, remove the images, containers and processes you made and quit the app before you finish.` +
    `\n${WAIT_RULE} ${useQuick ? `During this round run ONLY the quick tests, \`${quickTestCmd}\`; never run the full suite \`${effectiveTestCmd}\`: the workflow runs it once itself before GREEN.` : `Run only the test command \`${effectiveTestCmd}\`, and only the tests that touch your change when the repo lets you pick them.`}` +
    `\n${TEST_RULE} Never commit.\n\nPLAN: ${JSON.stringify(plan)}\n\nTASK: ${task}`
  if (externalCoder) {
    const completion = await runOutsideCoder(cycle, coderBrief)
    if (completion?.exitCode !== 0 || !/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(completion.tree)) {
      result = { status: 'CODER_FAILED', cycle, exitCode: completion?.exitCode ?? null, coderLogTail: completion?.logTail || '' }
      break
    }
    if (completion.tree === baseTree) {
      result = { status: 'CODER_NO_CHANGE', cycle, coderLogTail: completion?.logTail || '' }
      break
    }
    log(`cycle ${cycle} · outside coder exited 0 with changes against the base tree`)
  } else {
    const code = await agent(coderBrief, { label: `code:c${cycle}`, phase: 'Code', agentType: 'ajeg:coder', model: coderModel, schema: CODE_SCHEMA })
    log(`cycle ${cycle} · code: ${code ? code.summary : '(coder returned null)'}`)
  }

  phase('Review')
  const reviewFile = `${reviewDir}/review-c${cycle}.diff`
  const fixesFile = `${reviewDir}/fixes-c${cycle}.diff`
  const changedFile = `${reviewDir}/changed-c${cycle}.txt`
  const promptFile = `${reviewDir}/prompt-c${cycle}.md`
  const laterRound = reviewedOnce
    ? ` THIS IS ROUND ${cycle}, not the first review. The previous round's blocking findings were: ${JSON.stringify(prevBlocking)}.${lastReviewedTree ? ` The fixes made since that review are included below — review those fixes; the full session diff is context only.` : ''} Review whether each is fixed and whether the fixes broke anything. A NEW security problem (login or access control, who can see whose data, secrets, money, injection, data leaving the machine) is ALWAYS blocking. Any other NEW defect the fixes caused is blocking if it meets any of the four real-use criteria (wrong in normal use, breaks what the approved plan promised, loses data, opens a security hole; the approved plan: ${planPromise}); rare edge cases, hardening ideas, extra tests and style go to suggestions, each prefixed "noted:".`
    : ''
  const reviewInstr =
    // Caps keep the whole prompt under Linux's 128 KiB limit for one argument (it is passed as "$(cat file)").
    `PEER REVIEWER. Review ONLY this session's changes: the unified diff included below in this prompt (you do not need to run anything to see it; you may read other repo files for context if your sandbox allows; if a line says the diff was truncated, say in your answer that only part of the change was reviewed) — for REAL defects only (other uncommitted work in the repo belongs to other sessions and is out of scope). blockingFindings are ONLY defects that would make the change wrong in normal use, break what the approved plan promised, lose data, or open a security hole. Rare edge cases nobody will hit in normal use, hardening ideas, extra tests and style go to suggestions (noted, not built), never to blockingFindings. An unasked tidy-up, refactor or reformat of nearby code, and style nits, are suggestions, never blockers. Never suggest weakening or deleting tests.${laterRound}`
  const reviewChain = renderChainFile(promptFile)
  const part = (marker, file, cap) =>
    `printf '\n%s\n' ${shq(marker)} && head -c ${cap} ${shq(file)} && if [ "$(wc -c < ${shq(file)})" -gt ${cap} ]; then printf '\n[diff truncated at %s bytes; the full diff is in %s]\n' ${cap} ${shq(file)}; fi`
  const writePromptCmd = `{ printf '%s\\n' ${shq(reviewInstr)} && ${part('=== THE CHANGE (unified diff of this session\'s work) ===', reviewFile, 90000)}${lastReviewedTree ? ` && ${part('=== THE FIXES SINCE THE LAST REVIEW ===', fixesFile, 25000)}` : ''}; } > ${shq(promptFile)}`
  const writeDiffCmd = `current=$( ${SNAP} ) && git -C ${shq(repo)} diff ${baseTree} "$current" > ${shq(reviewFile)} && git -C ${shq(repo)} diff --name-only --no-renames ${baseTree} "$current" > ${shq(changedFile)} && ${lastReviewedTree ? `git -C ${shq(repo)} diff ${lastReviewedTree} "$current" > ${shq(fixesFile)} && ` : ''}${writePromptCmd} && echo "$current" && { if [ "$(wc -c < ${shq(reviewFile)})" -gt 90000 ]${lastReviewedTree ? ` || [ "$(wc -c < ${shq(fixesFile)})" -gt 25000 ]` : ''}; then echo TRUNCATED; fi; }`
  rounds.push({ cycle, testCmd: reviewTestCmd })
  const review = await agent(
    `You are a READ-ONLY review wrapper. You did NOT write this code. Repo: "${repo}". Modify nothing. Do all of:\n` +
    `0. FIRST, before anything else, run this ONE exact command once. It takes the snapshot once, writes the diff file(s) from that same snapshot, and prints the tree id on line 1, then a second line TRUNCATED only when a diff was longer than the prompt holds; put line 1 in reviewedTree and set diffTruncated=true only if the TRUNCATED line was printed: ${writeDiffCmd}\n` +
    `   If the command fails or ${reviewFile}, ${changedFile} or ${promptFile} is missing: set ranChecker=false, checkerUsed="", blockingFindings=[], put "review diff not written" in checkerErrors, do NOT run any reviewer in step 3, and still do steps 1, 2 and 4.\n` +
    `1. Changed test files, run this exact command on its own line:\ncat ${shq(changedFile)}\nList paths matching test patterns (/test/ /tests/ /__tests__/ /spec/, .test/.spec.[jt]sx, _test.py/.go, test_*.py) -> testEditedFiles.\n` +
    `2. Run \`${reviewTestCmd}\` (cwd "${repo}") -> exitCode; allGreen = exit 0 and no failing tests; failures = stable failing-test ids, consistent across cycles. ${WAIT_RULE}\n` +
    `3. Second-model peer review. Run these IN ORDER, one Bash call each, with the Bash tool's timeout parameter set to 600000 (10 minutes, its maximum; the default 2 minutes kills the CLI mid-run before run-bounded can report), stopping at the first that actually produces a review. Each command in this list runs at most once in this review (one attempt per provider, no retries):\n${chainCall(reviewChain)}\n` +
    `   ${RAN_RULE}\n` +
    `   Relay the successful checker's real defects -> blockingFindings, the rest -> suggestions, and set checkerUsed to its name. Put a one-line reason per failed attempt in checkerErrors.\n` +
    `   If NONE produced a review: ranChecker=false, checkerUsed="", blockingFindings=[] — and say so plainly in summary. NEVER report "no findings" when the truth is "nobody looked".\n` +
    `4. summary: <=3 sentences the coder can act on.`,
    { label: `review:c${cycle}`, phase: 'Review', agentType: 'ajeg:runner', model: 'sonnet', schema: REVIEW_SCHEMA }
  )
  if (!review) { result = { status: 'ABORT_REVIEW_FAILED', cycle }; break }
  // No diff file or changed-file list: nothing was reviewed and the test-edit guard has nothing to check. Stop honestly.
  if ((review.checkerErrors || []).some((e) => /review diff not written/i.test(e))) { result = { status: 'ABORT_REVIEW_DIFF_MISSING', cycle, report: review }; break }
  log(`cycle ${cycle} · review: exit=${review.exitCode} green=${review.allGreen} failing=${review.failures.length} blocking=${review.blockingFindings.length} testEdits=${review.testEditedFiles.length}${review.ranChecker ? ` · reviewed by ${review.checkerUsed || '?'}` : ' · ⚠ NO REVIEWER RAN'}`)

  if (review.ranChecker) {
    reviewedOnce = true
    const t = typeof review.reviewedTree === 'string' ? review.reviewedTree.trim() : ''
    lastReviewedTree = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(t) ? t : null   // no snapshot: the next round reviews the whole session diff, never a stale baseline
  }
  for (const s of review.suggestions || []) if (!notes.includes(s)) notes.push(s)

  // GUARD — anti-reward-hacking
  if (review.testEditedFiles.length && !allowTestEdits) {
    result = { status: 'HALT_TEST_EDIT', cycle, testEditedFiles: review.testEditedFiles, report: review }
    break
  }
  // GUARD — regression
  if (prevFailures) {
    const newlyBroken = review.failures.filter((f) => !prevFailures.includes(f))
    if (newlyBroken.length) { result = { status: 'HALT_REGRESSION', cycle, newlyBroken, report: review }; break }
  }
  // DONE — tests green AND no blocking review findings AND somebody actually reviewed.
  // `ranChecker` was collected here since day one and never consulted: on 3 Sep a run returned GREEN
  // with blockingFindings:[] while ranChecker:false, i.e. NOBODY LOOKED rendered as NOTHING FOUND,
  // on access-control code. An empty review is UNAVAILABLE, not CLEAN.
  if (review.allGreen && !review.blockingFindings.length) {
    if (useQuick) {
      // The rounds ran the fast tests only: the full suite runs once, here, before anything reads GREEN.
      const fin = await agent(
        `Run the full suite \`${effectiveTestCmd}\` (cwd "${repo}") once. Modify nothing in the repo. It can take longer than the shell's 10-minute limit, so run it detached and wait in rounds.\n` +
        `Start (one Bash call): common=$(git -C ${shq(repo)} rev-parse --path-format=absolute --git-common-dir) && d="$common/${reviewName}/final-c${cycle}" && mkdir -m 700 "$d" && build-kit-detach start "$d" --log tests.log -- /bin/sh -c ${shq(`cd ${shq(repo)} && ${effectiveTestCmd}`)}\n` +
        `Wait (one Bash call, timeout 600000, repeat while it prints running, at most 12 times; each call starts with the same d= line as Start, because every Bash call is a fresh shell): d="$(git -C ${shq(repo)} rev-parse --path-format=absolute --git-common-dir)/${reviewName}/final-c${cycle}"; for i in $(seq 1 54); do s=$(build-kit-detach status "$d"); case "$s" in running) sleep 10;; *) echo "$s"; break;; esac; done; if [ "$s" = running ]; then echo running; fi\n` +
        `exitCode = the number after "done" in the status line; failures = stable failing-test ids and summary = what failed, from \`d="$(git -C ${shq(repo)} rev-parse --path-format=absolute --git-common-dir)/${reviewName}/final-c${cycle}"; tail -80 "$d/tests.log"\`. If it still prints running after the last round: run \`d="$(git -C ${shq(repo)} rev-parse --path-format=absolute --git-common-dir)/${reviewName}/final-c${cycle}"; build-kit-detach stop "$d"\`, exitCode = -1, summary 'full suite still running after the wait limit'.`,
        { label: 'final-tests', phase: 'Review', agentType: 'ajeg:runner', model: 'haiku', schema: FINAL_SCHEMA }
      )
      fullSuiteRan = true
      fullSuiteExit = fin ? fin.exitCode : null
      log(`cycle ${cycle} · full suite: exit=${fullSuiteExit}`)
      if (!fin || fin.exitCode !== 0) {
        const finFailures = fin?.failures || []
        // GUARD — regression, on the full suite's own failure history
        if (fin && prevFullFailures) {
          const newlyBroken = finFailures.filter((f) => !prevFullFailures.includes(f))
          if (newlyBroken.length) { result = { status: 'HALT_REGRESSION', cycle, newlyBroken, report: { ...review, allGreen: false, exitCode: fullSuiteExit ?? 1, failures: finFailures, summary: `Full suite (${effectiveTestCmd}) regressed: ${fin?.summary || ''}` } }; break }
        }
        if (fin) prevFullFailures = finFailures   // no result: keep the last observed list, never a false regression
        const failedReport = { ...review, allGreen: false, exitCode: fullSuiteExit ?? 1, failures: finFailures, summary: `Full suite (${effectiveTestCmd}) failed: ${fin?.summary || 'no result from the full-suite run'}` }
        if (review.ranChecker) prevBlocking = review.blockingFindings   // findings stay paired with the last review that ran
        feedback = `${failedReport.summary}\nFailing tests (full suite): ${finFailures.join('; ') || '(none named)'}`
        if (cycle === maxCycles) result = { status: 'MAX_CYCLES', cycle, report: failedReport }
        continue
      }
    }
    if (review.ranChecker) { result = { status: 'GREEN', cycle, report: review }; break }
    // Tests pass and the work is probably fine — but it is UNREVIEWED, and cycling cannot fix that:
    // there are no findings to act on. Stop and hand back an honest verdict instead of a green one.
    result = { status: 'TESTS_GREEN_UNREVIEWED', cycle, report: review }
    break
  }

  prevFailures = review.failures
  if (review.ranChecker) prevBlocking = review.blockingFindings   // findings stay paired with the last review that ran
  feedback = `${review.summary}\nFailing tests: ${review.failures.join('; ') || '(none)'}\nBlocking review findings: ${review.blockingFindings.join('; ') || '(none)'}`
  if (cycle === maxCycles) result = { status: 'MAX_CYCLES', cycle, report: review }
}

// ---- Result ----
phase('Result')
const verify = await agent(
  `Read-only verification for repo "${repo}":\n` +
  `1. \`git -C ${shq(repo)} rev-parse HEAD\` -> headMoved = differs from ${baseHead}\n` +
  `2. \`git -C ${shq(repo)} log --oneline ${baseHead}..HEAD\` -> smuggledCommits (should be empty)\n` +
  `3. Run this exact command and return its output as diffStat:\n${CODER_DIFF} --stat\n` +
  (externalCoder && result?.status === 'GREEN' ? `4. Run exactly this snapshot command and return its hash as tree (empty on error):\n${SNAP}\n` : '') +
  `5. Remove the private review folder, run exactly: common=$(git -C ${shq(repo)} rev-parse --path-format=absolute --git-common-dir) && rm -rf -- "\${common:?}/"${shq(reviewName)}\n` +
  `Modify nothing else.`,
  { label: 'verify', phase: 'Result', agentType: 'ajeg:runner', model: 'sonnet', schema: {
      type: 'object', required: ['headMoved', 'diffStat', ...(externalCoder && result?.status === 'GREEN' ? ['tree'] : [])],
      properties: {
        headMoved: { type: 'boolean' },
        smuggledCommits: { type: 'array', items: { type: 'string' } },
        diffStat: { type: 'string' },
        tree: { type: 'string' },
      } } }
)

if (externalCoder && result?.status === 'GREEN') {
  if (!/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(verify?.tree)) result.status = 'CODER_FAILED'
  else if (verify.tree === baseTree) result.status = 'CODER_NO_CHANGE'
}

// DEGRADATION GOES AT THE TOP, never as a footnote under a success line.
const rpt = result && result.report ? result.report : null
const degraded = []
if (planUnchecked) degraded.push(`PLAN NOT CROSS-EXAMINED — no reviewer in [${checkerChain.join(', ')}] ran${lastCheck && lastCheck.checkerErrors ? `: ${lastCheck.checkerErrors.join(' | ')}` : ''}`)
if (rpt && !rpt.ranChecker) degraded.push(`DIFF NOT PEER-REVIEWED — no reviewer in [${checkerChain.join(', ')}] ran${rpt.checkerErrors ? `: ${rpt.checkerErrors.join(' | ')}` : ''}`)

if (rpt && rpt.diffTruncated !== false  /* missing counts as cut, never as complete */) {
  degraded.push(`DIFF ONLY PARTLY REVIEWED — the change was larger than the review prompt holds. ${/^[0-9a-f]{40,64}$/.test(rpt?.reviewedTree || '') ? `The exact reviewed change, pinned so later edits cannot hide it: git -C ${shq(repo)} diff ${baseTree} ${rpt.reviewedTree}` : 'The review did not report which snapshot it saw, so the cut part cannot be shown reliably: re-run the review.'}`)
  if (result && result.status === 'GREEN') result.status = 'TESTS_GREEN_PARTIAL_REVIEW'
}

const verdict = {
  ok: !degraded.length && (result ? result.status === 'GREEN' : false),
  degraded,
  status: result ? result.status : 'NO_RESULT',
  cycles: result ? result.cycle : 0,
  checkerChain,
  checkerUsed: rpt ? (rpt.checkerUsed || '') : '',
  planCrossExamined: !planUnchecked,
  peerReviewed: rpt ? rpt.ranChecker === true : false,
  plan: { approach: plan.approach, files: plan.files },
  report: result && result.report ? result.report : null,
  ...(result?.status === 'CODER_FAILED' ? { coderExitCode: result.exitCode ?? null } : {}),
  ...(result?.coderLogTail ? { coderLogTail: result.coderLogTail.slice(-1500) } : {}),
  baseHead,
  headMoved: verify ? verify.headMoved : null,
  smuggledCommits: verify ? (verify.smuggledCommits || []) : [],
  diffStat: verify ? verify.diffStat : '',
  baseTree,
  reviewCmd: CODER_DIFF,
  recordCost,
  rounds,
  fullSuiteRan,
  fullSuiteExit,
  notes,
  guidance: FIRST + '\n' + ({
    GREEN: `Tests green + second-model review clean. Review the diff yourself, then run the ship rail: DEVLOG, commit, your release steps (subject to ${OWNER}’s explicit authorization).`,
    TESTS_GREEN_UNREVIEWED: `Tests pass but NOBODY PEER-REVIEWED THE DIFF — every checker in the chain failed to produce a review. This is NOT green. Review it yourself line by line, and re-run the checker (or the peer-review skill) before the ship rail. Report it to ${OWNER} as "unreviewed", never as "reviewed, no findings".`,
    // The owner's rule (29 Nov): work that cannot converge means the plan is broken; never patch on top of a broken plan.
    MAX_CYCLES: 'Cycle cap reached with findings still open. Decide one thing from the approved plan, the report and the diff: can a credible fix keep the plan\u2019s approach and what it promised? ' +
      'If NO (the fix would change what the plan says to do, or each round finds a new way around the same approach), the plan is broken: stop patching, run the work-prep workflow with these findings and the failed assumption as context, then tag-team with the revised plan as pinnedPlan; bring it to the owner only to split the scope or settle a product trade-off. ' +
      'If YES (the plan\u2019s words stay true and only the code misses them), make the bounded fix yourself, run the tests, and get one clean review by another company\u2019s model before shipping. Security findings block either way.',
    TESTS_GREEN_PARTIAL_REVIEW: `Tests pass but the checker saw only PART of the diff (it was cut to fit the review prompt). This is NOT green. Read the exact reviewed change with the pinned git diff named under degraded (not reviewCmd, which shows the folder as it is now); if degraded says the snapshot is unknown, re-run the review instead. Then review the cut part yourself or re-run the checker on it, and report it to ${OWNER} as "partly reviewed".`,
    HALT_REGRESSION: 'A previously-passing test now fails — human needed.',
    HALT_TEST_EDIT: 'Coder touched test files (reward-hacking guard). Re-run with allowTestEdits only if intended.',
    HALT_PLAN_CONTENTION: PLAN_CONTENTION_GUIDANCE,
    ABORT_NOT_GIT: 'Target was not a git repo.',
    ABORT_PLAN_FAILED: 'Planner agent failed.',
    ABORT_PLANCHECK_FAILED: 'Plan-check wrapper failed.',
    ABORT_REVIEW_FAILED: 'Review wrapper failed.',
    ABORT_REVIEW_DIFF_MISSING: 'The review diff or changed-file list could not be written, so nothing was reviewed and test edits were not checked. Nothing here is green.',
  }[result ? result.status : 'NO_RESULT'] || 'Loop ended.') + (notes.length ? '\nnoted, not built: show these to the owner' : ''),
}
log(FIRST)
for (const d of degraded) log(`🔴 DEGRADED — ${d}`)
log(`RESULT: ${verdict.status} after ${verdict.cycles} cycle(s)${verdict.peerReviewed ? ` · reviewed by ${verdict.checkerUsed}` : ' · UNREVIEWED'}. ${verdict.guidance}`)
if (verdict.headMoved) log(`⚠ HEAD MOVED — smuggled commits: ${verdict.smuggledCommits.join(', ')}`)
return verdict
