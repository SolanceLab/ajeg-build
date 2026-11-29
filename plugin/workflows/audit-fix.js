// build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
export const meta = {
  name: 'audit-fix',
  description: 'Multi-angle audit fan-out -> synthesis -> plan-gate -> pre-audited fix agents -> cross-verify. Model-tiered: cheap models execute, judgment synthesizes. Never installs, never commits, never touches the owner boundary list.',
  whenToUse: 'Audit any system (a setup, a repo, a config surface) from several angles at once and optionally fix what the audit proves. Args: {targets: [{key, prompt}], fix?: true, repo?, boundaries?, trustConfig?, context?, auditModel?, fixModel?, auditAgentType?}. Each target prompt defines ONE audit angle with explicit scope + report format. boundaries is the list of things fix agents must never touch: args.boundaries, else auditFix.boundaries in the repo .build-kit.json, an array of strings in ~/.config/build-kit/boundaries.json, which is always kept and extended by the repo list; the repo list needs build-kit-trust approval (or trustConfig:true). With no boundaries, fix mode refuses to start (NO_BOUNDARIES) and fix:false (audit-only) still runs. auditAgentType swaps the agent type for every audit-stage dispatch; omit for default behavior. When fix is on, a plan-gate agent has another company\'s model review the synthesized fix plan before any fix agent runs; a BLOCK verdict stops the pipeline and returns {plan, objections, fixesRun: false}. Anything needing installs/spend/keys/publish is routed to a needsOwner list, never acted on.',
  phases: [
    { title: 'Configure', detail: 'read the boundary list (fix mode only)' },
    { title: 'Audit', detail: 'one agent per angle, parallel, read-only', model: 'sonnet' },
    { title: 'Synthesize', detail: 'dedup + verdicts + pre-audited fix batches (judgment tier)' },
    { title: 'Plan-Gate', detail: 'another company\'s model approves or blocks the fix plan before any fix agent runs', model: 'haiku' },
    { title: 'Fix', detail: 'one agent per batch, exact instructions only', model: 'sonnet' },
    { title: 'Verify', detail: 'independent spot-check of claimed fixes', model: 'sonnet' },
  ],
}

// ---- inputs ----
let _a = args
if (typeof _a === 'string') { try { _a = JSON.parse(_a) } catch { _a = null } }
const cfg = (_a && typeof _a === 'object' && !Array.isArray(_a)) ? _a : {}
const targets = Array.isArray(cfg.targets) ? cfg.targets.filter(t => t && t.key && t.prompt) : []
const doFix = cfg.fix !== false
const context = cfg.context ? String(cfg.context) : ''
const auditModel = cfg.auditModel || 'sonnet'
const fixModel = cfg.fixModel || 'sonnet'
const auditAgentType = cfg.auditAgentType ? String(cfg.auditAgentType) : undefined
const repo = typeof cfg.repo === 'string' && cfg.repo.trim() ? cfg.repo : '.'
if (repo.includes('\0')) throw new Error('Invalid audit-fix repo')
const q = v => "'" + String(v).replaceAll("'", "'\\''") + "'"
const recordCost = `build-kit-runcost --workflow audit-fix --devlog ${q(repo + '/DEVLOG.md')} < <result file>`
const FIRST = `FIRST: record this run's cost: ${recordCost}`
const done = r => { log(FIRST); return r }

if (!targets.length) {
  log('Missing input. Pass args: {targets: [{key: "config", prompt: "<full audit-angle prompt>"}, ...], fix?: boolean, boundaries?, context?, auditModel?, fixModel?}')
  return done({ status: 'NO_INPUT', error: 'no-input', next: FIRST + '\nPass args: {targets:[{key, prompt}], fix?, boundaries?}', recordCost })
}

// ---- boundaries: what fix agents must never touch (fix mode only) ----
// They are only ever added to prompts as restrictions and are never executed. Boundaries from the repo config are
// untrusted input, so they need the same approval as other repo config, are added to the owner's own file (never
// replace it), and lose every non-printable character before reaching a prompt.
const cleanB = b => String(b).split('').filter(ch => ch >= ' ' && ch !== '\x7f').join('').trim().slice(0, 500)
let boundaries = []
if (doFix) {
  if (cfg.boundaries !== undefined && !Array.isArray(cfg.boundaries)) throw new Error('Invalid audit-fix boundaries')
  if (Array.isArray(cfg.boundaries)) {
    if (!cfg.boundaries.every(b => typeof b === 'string' && b.trim())) throw new Error('Invalid audit-fix boundaries')
    boundaries = cfg.boundaries.map(cleanB).filter(Boolean)
  } else {
    const PY = `import hashlib,json,os,sys
from pathlib import Path
repo=Path(sys.argv[1]).resolve()
trust=sys.argv[2]=='1'
home=Path(os.environ.get('HOME') or os.path.expanduser('~'))
def clean(x):
 if not isinstance(x,str) or not x.strip(): raise ValueError('boundaries must be non-empty strings')
 return ''.join(ch for ch in x if ch.isprintable()).strip()[:500]
def load(b):
 if not isinstance(b,list): raise ValueError('boundaries must be a list of strings')
 return [clean(x) for x in b]
out=[]
h=home/'.config'/'build-kit'/'boundaries.json'
if h.is_file(): out+=load(json.loads(h.read_text(encoding='utf-8')))
p=repo/'.build-kit.json'
if p.is_symlink(): raise ValueError('.build-kit.json must not be a symlink')
if p.exists():
 c=json.loads(p.read_text(encoding='utf-8'))
 if not isinstance(c,dict): raise ValueError('.build-kit.json must be an object')
 af=c.get('auditFix')
 if af is not None and not isinstance(af,dict): raise ValueError('auditFix must be an object')
 if af and af.get('boundaries') is not None:
  try: entry=json.loads((home/'.config'/'build-kit'/'trusted.json').read_text(encoding='utf-8')).get(str(repo))
  except Exception: entry=None
  if not trust and not (isinstance(entry,dict) and entry.get('config')==hashlib.sha256(p.read_bytes()).hexdigest()):
   print(json.dumps({'_untrusted':'Not approved on this machine (or .build-kit.json changed): run build-kit-trust '+str(repo)}))
   raise SystemExit(0)
  out+=load(af['boundaries'])
res=[]
for x in out:
 if x and x not in res: res.append(x)
print(json.dumps({'boundaries':res[:200]}))`
    phase('Configure')
    const loaded = await agent(
      `Run this exact Bash command and return {ok:true, config:<parsed JSON>} only on exit zero; return {ok:false, config:{}} on error.\n` +
      `python3 -c ${q(PY)} ${q(repo)} ${cfg.trustConfig === true ? '1' : '0'}`,
      { label: 'audit-fix:boundaries', phase: 'Configure', agentType: 'ajeg:runner', model: 'haiku', schema: { type: 'object', required: ['ok', 'config'], properties: { ok: { type: 'boolean' }, config: { type: 'object' } } } })
    if (!loaded || !loaded.ok || !loaded.config) throw new Error('Could not read audit-fix boundaries')
    if (typeof loaded.config._untrusted === 'string') {
      return done({ status: 'CONFIG_UNTRUSTED', fixesRun: false, next: FIRST + '\n' + loaded.config._untrusted + ' (or pass trustConfig:true to approve this run)', recordCost })
    }
    if (!Array.isArray(loaded.config.boundaries)) throw new Error('Could not read audit-fix boundaries')
    boundaries = loaded.config.boundaries.map(cleanB).filter(Boolean)
  }
  if (!boundaries.length) {
    return done({ status: 'NO_BOUNDARIES', fixesRun: false, next: FIRST + '\nFix mode needs the list of things fix agents must never touch. Put an array of strings at ~/.config/build-kit/boundaries.json, or at auditFix.boundaries in the repo .build-kit.json, or pass args.boundaries; or pass fix:false for an audit-only run.', recordCost })
  }
}
const boundaryList = boundaries.map(b => '- ' + b).join('\n')
log(`audit-fix · ${targets.length} angles · fix=${doFix} · audit=${auditModel} · fix-tier=${fixModel}`)

// ---- schemas ----
const FIX_SCHEMA = {
  type: 'object',
  required: ['changes', 'skipped'],
  properties: {
    changes: { type: 'array', items: { type: 'string' }, description: 'file:line one-liners of applied+verified edits' },
    skipped: { type: 'array', items: { type: 'string' }, description: 'instructions skipped because a precondition failed, with evidence' },
  },
}
const PLAN_SCHEMA = {
  type: 'object',
  required: ['batches', 'needsOwner', 'dropped'],
  properties: {
    batches: {
      type: 'array',
      description: 'disjoint fix batches; each independently executable by a cheap model with zero judgment calls',
      items: {
        type: 'object',
        required: ['name', 'files', 'instructions'],
        properties: {
          name: { type: 'string' },
          files: { type: 'array', items: { type: 'string' }, description: 'files this batch may touch — must not overlap other batches' },
          instructions: { type: 'string', description: 'exact pre-audited edit instructions incl. verification steps' },
        },
      },
    },
    needsOwner: { type: 'array', items: { type: 'string' }, description: 'findings needing installs/spend/keys/publish/account actions or touching an owner boundary — report only' },
    dropped: { type: 'array', items: { type: 'string' }, description: 'findings judged not worth fixing, with reason' },
  },
}
const GATE_SCHEMA = {
  type: 'object',
  required: ['verdict', 'reasons'],
  properties: {
    verdict: { type: 'string', enum: ['APPROVE', 'BLOCK'] },
    reasons: { type: 'array', items: { type: 'string' }, description: 'specific reasons backing the verdict, with evidence' },
  },
}
const VERIFY_SCHEMA = {
  type: 'object',
  required: ['confirmed', 'discrepancies'],
  properties: {
    confirmed: { type: 'number', description: 'count of claimed changes verified on disk' },
    discrepancies: { type: 'array', items: { type: 'string' }, description: 'claims that do NOT match reality, with evidence' },
  },
}
const FINDINGS_SCHEMA = {
  type: 'object',
  required: ['findings'],
  properties: {
    findings: {
      type: 'array',
      items: {
        type: 'object',
        required: ['severity', 'summary', 'evidence'],
        properties: {
          severity: { type: 'string', enum: ['CRITICAL', 'WARN', 'INFO'] },
          summary: { type: 'string', description: 'one-sentence defect statement' },
          evidence: { type: 'string', description: 'file:line or command output proving it' },
          suggestedFix: { type: 'string', description: 'one-line concrete fix, empty if none' },
        },
      },
    },
  },
}

// ---- Phase 1: audit fan-out (cheap tier, read-only) ----
phase('Audit')
const guard = 'READ-ONLY: do not edit, install, delete, or send anything. Findings must carry file:line or command-output evidence — no speculation. '
const audits = await parallel(targets.map(t => () =>
  agent(guard + (context ? `Context: ${context}\n\n` : '') + t.prompt,
    { label: `audit:${t.key}`, phase: 'Audit', model: auditModel, schema: FINDINGS_SCHEMA, ...(auditAgentType ? { agentType: auditAgentType } : {}) })
    .then(r => ({ key: t.key, failed: !r, findings: (r && r.findings) || [] }))
))
const all = audits.filter(Boolean)
const flat = all.flatMap(a => a.findings.map(f => ({ ...f, angle: a.key })))
log(`audit complete: ${flat.length} findings (${flat.filter(f => f.severity === 'CRITICAL').length} critical, ${flat.filter(f => f.severity === 'WARN').length} warn)`)
const failedAngles = audits.filter(a => !a || a.failed).length + (targets.length - audits.length)
if (failedAngles) log(`${failedAngles} audit angle(s) returned nothing`)
if (!flat.length && failedAngles) return done({ status: 'AUDIT_FAILED', error: 'audit-angles-failed', findings: [], next: FIRST + '\n' + failedAngles + ' of ' + targets.length + ' audit angles returned nothing; rerun before trusting a clean result.', recordCost })
if (!flat.length) return done({ findings: [], fixes: [], needsOwner: [], note: 'clean audit', status: 'CLEAN', next: FIRST, recordCost })
if (!doFix) return done({ status: 'AUDIT_ONLY', findings: flat, note: 'audit-only run (fix=false)', next: FIRST, recordCost })

// ---- Phase 2: synthesis (judgment tier — inherits session model) ----
phase('Synthesize')
const plan = await agent(
  `You are the synthesis/judgment step of an audit-fix pipeline. Below are deduplicated-candidate findings from ${all.length} parallel audit angles (JSON). Your job:
1. Dedup findings that describe the same defect from different angles.
2. Keep only CRITICAL and WARN findings whose evidence is concrete (file:line or command output). Drop INFO and anything speculative (list under dropped, with reason).
3. Route to needsOwner (report-only, NEVER a fix batch): anything requiring an install, spend, publishing, account/UI actions outside the filesystem, or destructive/schema-level data changes, and anything touching these owner boundaries:
${boundaryList}
Production deploys are also NEVER a fix batch; they route to the session's ship rail, not to needsOwner.
4. Group the remainder into DISJOINT fix batches — no two batches may touch the same file. Each batch's instructions must be exact and pre-audited (file, line, before->after, and a verification step) so a cheaper model can execute them with zero judgment calls. If a fix needs judgment mid-edit, it does not belong in a batch — put it in needsOwner or dropped with the reason.
Verify each finding's evidence yourself (read the file/run the read-only command) before turning it into an instruction — do not trust the audit blindly.

FINDINGS:
${JSON.stringify(flat, null, 1)}`,
  { label: 'synthesize', phase: 'Synthesize', schema: PLAN_SCHEMA }
)
if (!plan) return done({ status: 'SYNTHESIS_FAILED', error: 'synthesis-failed', findings: flat, next: FIRST, recordCost })
if (!plan.batches.length) return done({ status: 'NO_BATCHES', findings: flat, plan, fixesRun: false, needsOwner: plan.needsOwner, dropped: plan.dropped, next: FIRST + '\nThe plan has no fix batches; nothing to fix automatically.', recordCost })
log(`plan: ${plan.batches.length} fix batches · ${plan.needsOwner.length} needs-owner · ${plan.dropped.length} dropped`)

// ---- Phase 2b: plan-gate (adversarial review — BEFORE any fix agent runs) ----
phase('Plan-Gate')
// The plan is written by the session model, so its reviewer comes from another company. The runner only carries
// the plan to the CLI and transcribes its verdict; it never judges. No substantive review = BLOCK (fail closed).
const REVIEW_PROMPT = 'You are a skeptical reviewer. Read the fix plan in REVIEW_DIR/plan.json, and open the files it names at the absolute paths given to check its claims against the real code. Find why it would break production or miss root cause. End with one line: VERDICT: APPROVE or VERDICT: BLOCK, then the reasons.'
const gate = await agent(
  `Run a second-model review of a fix plan and transcribe its verdict. Do not judge the plan yourself. Use Bash timeout 600000 for each command.

1. Run: mktemp -d /tmp/audit-fix.XXXXXX and call the directory it prints REVIEW_DIR (a fixed path under /tmp, so the sandboxed reviewers can read it). With the Write tool, save the FIX PLAN below to REVIEW_DIR/plan.json. In every command below, replace REVIEW_DIR with that exact path: shell variables do not survive between separate Bash calls.
2. Run: run-bounded --timeout 570 --idle 240 -- codex exec -c model_reasoning_effort=high --skip-git-repo-check --ephemeral -s read-only -C ${q(repo)} "${REVIEW_PROMPT}"
3. If that produced no substantive review (non-zero exit, empty output, an auth/quota/model error, or narration with no assessment), run the same prompt once via: cd ${q(repo)} && run-bounded --timeout 570 --idle 570 -- agy --sandbox --add-dir REVIEW_DIR -p="${REVIEW_PROMPT}"
4. Run rm -rf REVIEW_DIR. Report the reviewer's verdict and reasons exactly as it gave them, and which reviewer ran. If neither produced a substantive review, report verdict BLOCK with the reason "no second-model review ran".

FIX PLAN (JSON):
${JSON.stringify(plan, null, 1)}`,
  { label: 'plan-gate', phase: 'Plan-Gate', agentType: 'ajeg:runner', model: 'haiku', schema: GATE_SCHEMA }
)
if (!gate) return done({ status: 'PLAN_GATE_FAILED', error: 'plan-gate-failed', findings: flat, plan, fixesRun: false, next: FIRST, recordCost })
log(`plan-gate verdict: ${gate.verdict}`)
if (gate.verdict !== 'APPROVE') {
  return done({ status: 'PLAN_BLOCKED', plan, objections: gate.reasons, fixesRun: false, next: FIRST + '\nThe reviewer blocked the plan; read objections before any fix.', recordCost })
}

// ---- Phase 3: fix agents (cheap tier, pre-audited instructions) ----
phase('Fix')
const fixes = await parallel(plan.batches.map(b => () =>
  agent(
    `You are executing PRE-AUDITED fixes. Make ONLY the changes specified below, exactly as written. If a precondition fails (file/line/content doesn't match the instruction), SKIP that change and record why — never improvise a substitute. After each edit, verify by re-reading the changed lines. Do not install anything, do not touch files outside this list: ${b.files.join(', ')}

Never touch, in any way, anything covered by these owner boundaries (skip the instruction and say why instead):
${boundaryList}

${b.instructions}`,
    { label: `fix:${b.name}`, phase: 'Fix', model: fixModel, schema: FIX_SCHEMA }
  ).then(r => ({ batch: b.name, ...(r || { changes: [], skipped: ['agent failed'] }) }))
))
const applied = fixes.filter(Boolean)
const changeList = applied.flatMap(f => f.changes.map(c => `[${f.batch}] ${c}`))
log(`fixes applied: ${changeList.length} changes, ${applied.flatMap(f => f.skipped).length} skipped`)

// ---- Phase 4: independent verification (cheap tier) ----
phase('Verify')
const verdict = changeList.length
  ? await agent(
      `Independently verify these claimed edits actually exist on disk as described. Read each file at the cited location; do not trust the claim. READ-ONLY.\nAlso report as a discrepancy any claimed change that touches these owner boundaries:\n${boundaryList}\n\nCLAIMS:\n${changeList.join('\n')}`,
      { label: 'verify', phase: 'Verify', model: 'sonnet', schema: VERIFY_SCHEMA }
    )
  : { confirmed: 0, discrepancies: [] }

return done({
  status: 'FIXED',
  findings: flat,
  batches: plan.batches.map(b => b.name),
  fixes: applied,
  verified: verdict ? verdict.confirmed : 0,
  discrepancies: verdict ? verdict.discrepancies : ['verify agent failed'],
  needsOwner: plan.needsOwner,
  dropped: plan.dropped,
  next: FIRST + '\nReview the diff yourself, then run the ship rail.',
  recordCost,
})
