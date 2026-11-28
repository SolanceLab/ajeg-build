// build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
export const meta = {
  name: 'rule-check',
  description: 'Law audit driven by a rules file: the fixed-command laws run through one script by one runner agent, the judgement laws by one verifier agent each; evidence-backed pass/fail per rule.',
  whenToUse: 'Run before a deploy or publish, or after a ship, to audit compliance. Args: {repo?, rules?, trustConfig?}. repo is the absolute path of the repo being shipped (omit for a sweep). The rules come from args.rules (a JSON file path), else ruleCheck.rules (an inline object) in the repo .build-kit.json (needs build-kit-trust, and any script it names must live outside the repo), else ~/.config/build-kit/rules.json. Rules file: {"script"?: path, "scriptLaws": [{key, needsRepo}], "rules": [{key, prompt, needsRepo}]}; prompts may use {repo}. With no rules file the result is NO_RULES, never a pass.',
  phases: [{title: 'Configure'}, {title: 'Verify'}, {title: 'Synthesize'}],
}
const A = typeof args === 'string' ? JSON.parse(args) : (args || {})
const repo = A.repo || null
if (repo !== null && (typeof repo !== 'string' || !repo.trim() || repo.includes('\0'))) throw new Error('rule-check args.repo must be a path')
if (A.rules !== undefined && (typeof A.rules !== 'string' || !A.rules.trim() || A.rules.includes('\0'))) throw new Error('rule-check args.rules must be a non-empty path')
const q = v => "'" + String(v).replaceAll("'", "'\\''") + "'"
const recordCost = `build-kit-runcost --workflow rule-check --devlog ${q((repo || '.') + '/DEVLOG.md')} < <result file>`
const FIRST = `FIRST: record this run's cost: ${recordCost}`
const done = r => { log(FIRST); return r }

// Resolve the rules file. Prints one JSON object: the validated rules, or {_unsafe}, {_untrusted} or {_none}.
const PY = `import hashlib,json,os,re,sys
from pathlib import Path
sweep=not sys.argv[1]
repo=Path(sys.argv[1] or '.').resolve()
explicit=sys.argv[2]
trust=sys.argv[3]=='1'
home=Path(os.environ.get('HOME') or os.path.expanduser('~'))
KEY=re.compile('^[a-z][a-z0-9-]*$')
data=None
base=None
from_repo=False
if explicit:
 src=(repo/explicit).resolve()
 if not src.is_file(): raise ValueError('rules file not found: '+str(src))
 data=json.loads(src.read_text(encoding='utf-8'))
 base=src.parent
else:
 p=repo/'.build-kit.json'
 if not sweep and p.is_symlink():
  print(json.dumps({'_unsafe':True}))
  raise SystemExit(0)
 if not sweep and p.exists():
  c=json.loads(p.read_text(encoding='utf-8'))
  if not isinstance(c,dict): raise ValueError('.build-kit.json must be an object')
  rc=c.get('ruleCheck')
  if rc is not None and not isinstance(rc,dict): raise ValueError('ruleCheck must be an object')
  if isinstance(rc,dict) and rc.get('rules') is not None:
   data=rc['rules']
   base=repo
   from_repo=True
   if not isinstance(data,dict): raise ValueError('ruleCheck.rules in the repo must be an inline object')
   try: entry=json.loads((home/'.config'/'build-kit'/'trusted.json').read_text(encoding='utf-8')).get(str(repo))
   except Exception: entry=None
   if not trust and not (isinstance(entry,dict) and entry.get('config')==hashlib.sha256(p.read_bytes()).hexdigest()):
    print(json.dumps({'_untrusted':'Not approved on this machine (or .build-kit.json changed): run build-kit-trust '+str(repo)}))
    raise SystemExit(0)
 if data is None:
  h=home/'.config'/'build-kit'/'rules.json'
  if h.is_file():
   data=json.loads(h.read_text(encoding='utf-8'))
   base=h.parent
 if data is None:
  print(json.dumps({'_none':True}))
  raise SystemExit(0)
if not isinstance(data,dict): raise ValueError('rules must be an object')
script=data.get('script')
laws=data.get('scriptLaws',[])
rules=data.get('rules',[])
if not isinstance(laws,list) or not isinstance(rules,list): raise ValueError('scriptLaws and rules must be lists')
if script is not None:
 if not isinstance(script,str) or not script.strip(): raise ValueError('script must be a path')
 sp=Path(script)
 if not sp.is_absolute(): sp=base/sp
 sp=sp.resolve()
 if from_repo and (sp==repo or repo in sp.parents): raise ValueError('repo config may only name a script outside the repo')
 script=str(sp)
if (script is None)!=(len(laws)==0): raise ValueError('script and scriptLaws go together')
seen=set()
def need_repo(o):
 v=o.get('needsRepo',False)
 if not isinstance(v,bool): raise ValueError('needsRepo must be true or false')
 return v
def key_of(o):
 if not isinstance(o,dict) or not isinstance(o.get('key'),str) or not KEY.match(o['key']): raise ValueError('every rule needs a key like my-rule')
 if o['key'] in seen: raise ValueError('duplicate key '+o['key'])
 seen.add(o['key'])
 return o['key']
out_laws=[{'key':key_of(o),'needsRepo':need_repo(o)} for o in laws]
out_rules=[]
for o in rules:
 k=key_of(o)
 if not isinstance(o.get('prompt'),str) or not o['prompt'].strip(): raise ValueError('rule '+k+' needs a prompt')
 out_rules.append({'key':k,'prompt':o['prompt'],'needsRepo':need_repo(o)})
if not out_laws and not out_rules: raise ValueError('no rules in the rules file')
print(json.dumps({'script':script,'scriptLaws':out_laws,'rules':out_rules}))`

phase('Configure')
const loaded = await agent(
  `Run this exact Bash command and return {ok:true, config:<parsed JSON>} only on exit zero; return {ok:false, config:{}} on error.\n` +
  `python3 -c ${q(PY)} ${q(repo || '')} ${q(A.rules || '')} ${A.trustConfig === true ? '1' : '0'}`,
  {label: 'rule-check:rules', phase: 'Configure', agentType: 'ajeg:runner', model: 'haiku', schema: {type: 'object', required: ['ok', 'config'], properties: {ok: {type: 'boolean'}, config: {type: 'object'}}}})
if (!loaded || !loaded.ok || !loaded.config || typeof loaded.config !== 'object' || Array.isArray(loaded.config)) throw new Error('Could not read rule-check rules')
const config = loaded.config
if (config._unsafe) return done({status: 'CONFIG_UNSAFE', next: FIRST + '\nReplace the symlinked .build-kit.json with a regular file, or pass args.rules.', recordCost})
if (typeof config._untrusted === 'string') return done({status: 'CONFIG_UNTRUSTED', next: FIRST + '\n' + config._untrusted + ' (or pass trustConfig:true to approve this run)', recordCost})
if (config._none) return done({status: 'NO_RULES', repo: repo || 'workspace-wide', next: FIRST + '\nNo rules file found. Put one at ~/.config/build-kit/rules.json, or at ruleCheck.rules in the repo .build-kit.json, or pass args.rules (JSON: {"script"?, "scriptLaws":[{key,needsRepo}], "rules":[{key,prompt,needsRepo}]}).', recordCost})
if (!Array.isArray(config.scriptLaws) || !Array.isArray(config.rules)) throw new Error('Could not read rule-check rules')

// Read the script's lines into verdicts. A law the script did not report is a FAIL, never dropped.
function parseLightLines(output, laws) {
  const seen = Object.create(null)
  for (const line of String(output || '').split(/\r?\n/)) {
    const m = line.match(/^(PASS|FAIL) ([a-z][a-z0-9-]*)(?::\s*(.*))?$/)
    if (m && !(m[2] in seen)) seen[m[2]] = {pass: m[1] === 'PASS', text: line.trim(), why: m[3] || ''}
  }
  return laws.map((l) => {
    const v = seen[l.key]
    if (!v) return {key: l.key, pass: false, evidence: '', violation: 'the rules script did not report this law (the runner returned no line for it)'}
    return {key: l.key, pass: v.pass, evidence: v.text, violation: v.pass ? '' : (v.why || v.text)}
  })
}

phase('Verify')
const scriptLaws = config.scriptLaws.filter((l) => !l.needsRepo || repo)
const applicable = config.rules.filter((r) => !r.needsRepo || repo)
const total = config.scriptLaws.length + config.rules.length
const AUDIT_SCOPE = repo || 'workspace-wide'
const RUNNER_OUT = {
  type: 'object',
  properties: {output: {type: 'string', description: 'the script stdout, every line, verbatim and unedited'}},
  required: ['output'],
}
const VERDICT = {
  type: 'object',
  properties: {
    pass: {type: 'boolean'},
    evidence: {type: 'string', description: 'the actual command output / file content that proves the verdict, compact'},
    violation: {type: 'string', description: 'if pass=false: what exactly is wrong and where; empty string otherwise'},
  },
  required: ['pass', 'evidence', 'violation'],
}
// Rules-script contract: argument 1 is the repo path (or '.' in a sweep), argument 2 is '-', RULE_SWEEP=1 is set in a sweep,
// and the script prints one "PASS <key>" or "FAIL <key>: <why>" line per law. The repo is in the label so a journal reader can tell which repo was audited.
const runScript = () => scriptLaws.length === 0 ? Promise.resolve([]) : agent(
  `You are a command runner. Run EXACTLY this one command with the Bash tool, then return its complete stdout in "output", every line verbatim, unedited, nothing added:\n  ${repo ? '' : 'RULE_SWEEP=1 '}bash ${q(config.script)} ${q(repo || '.')} -\nThe command may exit non-zero: that is normal, still return the output. Do not interpret, fix or re-run anything.`,
  {label: `rule:script-laws@${AUDIT_SCOPE}`, phase: 'Verify', agentType: 'ajeg:runner', model: 'haiku', effort: 'low', schema: RUNNER_OUT},
).then((v) => parseLightLines(v && v.output, scriptLaws))
  .catch(() => parseLightLines('', scriptLaws))

const all = await parallel([
  () => runScript(),
  ...applicable.map((r) => () =>
    agent(
      `You are a single-rule compliance verifier. Verify EXACTLY ONE rule with real evidence — run the checks described, read the files, quote what you saw. Do not opine on anything outside this rule.\n\n${r.prompt.split('{repo}').join(repo || '')}\n\nReturn pass/evidence/violation.`,
      {label: `rule:${r.key}@${AUDIT_SCOPE}`, phase: 'Verify', agentType: 'ajeg:runner', model: 'sonnet', effort: 'low', schema: VERDICT},
    ).then((v) => v && {key: r.key, ...v})
  ),
])
const scriptResults = all[0] || parseLightLines('', scriptLaws)
const judged = all.slice(1)
// A verifier that returned nothing is a FAIL for its rule, never a silent drop.
const results = [
  ...scriptResults,
  ...applicable.map((r, i) => judged[i] || {key: r.key, pass: false, evidence: '', violation: 'the verifier returned no verdict for this rule'}),
]

phase('Synthesize')
const clean = results.filter(Boolean)
const expected = applicable.length + scriptLaws.length
const violations = clean.filter((r) => !r.pass)
const passes = clean.filter((r) => r.pass).map((r) => r.key)
if (clean.length !== expected) violations.push({key: 'rule-count', violation: `checked ${clean.length} rules, expected ${expected}`, evidence: ''})
log(FIRST)
log(`audit scope: ${AUDIT_SCOPE}`)
if (expected < total) log(`no repo passed — skipped ${total - expected} repo-scoped rule(s)`)
log(`${passes.length}/${clean.length} rules pass, ${violations.length} violation(s)`)
return {
  status: violations.length ? 'VIOLATIONS' : 'PASS',
  repo: repo || 'workspace-wide',
  rulesChecked: clean.length,
  passes,
  violations: violations.map((v) => ({rule: v.key, violation: v.violation, evidence: v.evidence})),
  next: FIRST + '\n' + (violations.length ? 'Fix the violations and run rule-check again.' : 'All rules pass.'),
  recordCost,
}
