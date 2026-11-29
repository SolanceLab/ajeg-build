// build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
export const meta = {
  name: 'design',
  description: 'Write a one-page demo story, demo-data.json, and a self-contained clickable mock (or edit an existing mock), then check its routes and render.',
  whenToUse: 'Before building, or when editing an existing mock. Args: {ask?, edit?, outDir, repo?, coverageCmd?, trustConfig?, context?, look?, screens?}. Writes demo-story.md, demo-data.json, and mock.html.',
  phases: [{title:'Story'}, {title:'Mock'}, {title:'Edit'}, {title:'Check'}],
}
const A = args || {}
if (typeof A.outDir !== 'string' || !A.outDir.trim() || A.outDir.includes('\0')) throw new Error('design needs args.outDir')
const editMode = A.edit !== undefined
if (editMode) {
  if (typeof A.edit !== 'string' || !A.edit.trim() || A.edit.includes('\0')) throw new Error('Invalid design.edit')
  if (A.ask !== undefined && (typeof A.ask !== 'string' || A.ask.includes('\0'))) throw new Error('Invalid design.ask')
} else {
  if (typeof A.ask !== 'string' || !A.ask.trim() || A.ask.includes('\0')) throw new Error('design needs args.ask')
}
for (const key of ['context','look']) {
  if (A[key] !== undefined && (typeof A[key] !== 'string' || A[key].includes('\0'))) throw new Error(`Invalid design.${key}`)
}
for (const key of ['repo','coverageCmd']) {
  if (A[key] !== undefined && (typeof A[key] !== 'string' || !A[key].trim() || A[key].includes('\0'))) throw new Error(`Invalid design.${key}`)
}
if (A.screens !== undefined && typeof A.screens !== 'string' && !(Array.isArray(A.screens) && A.screens.every(s => typeof s === 'string'))) throw new Error('screens must be text or a list of names')
const q = value => "'" + String(value).replaceAll("'", "'\\''") + "'"
const recordCost = `build-kit-runcost --workflow design${A.repo ? ` --devlog ${q(A.repo + '/DEVLOG.md')}` : ''} < <result file>`
const FIRST = `FIRST: record this run's cost: ${recordCost}`
const withFirst = (r) => { log(FIRST); return r }
const story = `${A.outDir}/demo-story.md`
const mock = `${A.outDir}/mock.html`
const demoData = `${A.outDir}/demo-data.json`
const projectDir = A.repo || A.outDir
const CHECK_SCHEMA = {type:'object',required:['exitCode','output'],properties:{exitCode:{type:'integer'},output:{type:'string'}}}
const OK = {type:'object',required:['ok'],properties:{ok:{type:'boolean'}}}

let coverageCmd = A.coverageCmd
if (coverageCmd === undefined && A.repo) {
  const cfg = await agent(
    `Run this exact Bash command and return {ok:true, config:<parsed JSON>} only on exit zero. Return {ok:false, config:{}} on any error.\n` +
    `python3 -c ${q(`import hashlib,json,os,pathlib,sys
p=pathlib.Path(sys.argv[1]).resolve()/'.build-kit.json'
trust=len(sys.argv)>2 and sys.argv[2]=='1'
is_link=p.is_symlink()
if is_link and not trust:
 print(json.dumps({'_configUnsafe':True,'_configUntrusted':''}))
 raise SystemExit(0)
c=json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}
if not isinstance(c,dict) or not isinstance(c.get('design',{}),dict): raise ValueError('design configuration must be an object')
result=c.get('design',{})
result['_configUnsafe']=is_link
result['_configUntrusted']=''
tf=pathlib.Path(os.environ.get('HOME') or os.path.expanduser('~'))/'.config'/'build-kit'/'trusted.json'
try: entry=json.loads(tf.read_text(encoding='utf-8')).get(str(p.parent.resolve()))
except Exception: entry=None
if p.exists():
 if not (isinstance(entry,dict) and entry.get('config')==hashlib.sha256(p.read_bytes()).hexdigest()):
  result['_configUntrusted']='Not approved on this machine (or .build-kit.json changed): run build-kit-trust '+str(p.parent.resolve())
print(json.dumps(result))`)} ${q(A.repo)} ${A.trustConfig === true ? '1' : '0'}`,
    {label:'design:config',phase:'Check',agentType:'ajeg:runner',model:'haiku',schema:{type:'object',required:['ok','config'],properties:{ok:{type:'boolean'},config:{type:'object'}}}})
  if (!cfg?.ok || !cfg.config || typeof cfg.config !== 'object' || Array.isArray(cfg.config)) throw new Error('Could not read design configuration')
  const configured = cfg.config
  if (typeof configured._configUnsafe !== 'boolean' || typeof configured._configUntrusted !== 'string') throw new Error('Could not read design configuration guard')
  if (configured.coverageCmd !== undefined) {
    if (typeof configured.coverageCmd !== 'string' || !configured.coverageCmd.trim() || configured.coverageCmd.includes('\0')) throw new Error('Invalid design.coverageCmd')
    coverageCmd = configured.coverageCmd
  }
  const commands = coverageCmd ? {coverageCmd} : {}
  if (coverageCmd) log(`coverageCmd: ${coverageCmd}`)
  if (configured._configUnsafe && A.trustConfig !== true) {
    return withFirst({status:'CONFIG_UNSAFE', commands, next:FIRST + '\n' + 'Replace symlinked .build-kit.json with a regular file or pass trustConfig:true to approve.',recordCost})
  }
  if (coverageCmd && configured._configUntrusted !== '' && A.trustConfig !== true) {
    return withFirst({status:'CONFIG_UNTRUSTED', commands, next:FIRST + '\n' + configured._configUntrusted + ' (or pass trustConfig:true to approve this run)',recordCost})
  }
}

let fixBaseBrief
if (editMode) {
  phase('Edit')
  const editPrompt = `Edit mock.html in this folder to apply this change: ${A.edit}. Update demo-data.json beside it if present so people, roles, and piece titles stay consistent with mock.html. Keep all resources inline and preserve the existing screens. Reply done.`
  const agyEdit = await agent(
    `Run this exact Bash command once with timeout 600000 ms. Return ok:true only if it exits 0; otherwise return ok:false.\n` +
    `command -v agy >/dev/null 2>&1 && cd ${q(A.outDir)} && before=$(shasum mock.html) && run-bounded --timeout 570 --idle 570 -- agy --model gemini-4-hydrogen-high -p=${q(editPrompt)} && [ "$(shasum mock.html)" != "$before" ]`,
    {label:'design:edit:agy',phase:'Edit',agentType:'ajeg:runner',model:'haiku',schema:OK})
  let editorUsed = agyEdit?.ok ? 'agy' : ''
  if (!editorUsed) {
    const grokEdit = await agent(
      `Run this exact Bash command once with timeout 600000 ms. Return ok:true only if it exits 0; otherwise return ok:false.\n` +
      `command -v grok >/dev/null 2>&1 && before=$(shasum ${q(mock)}) && run-bounded --timeout 570 --idle 560 -- grok -p ${q(editPrompt)} -m grok-4.7-build-fast --cwd ${q(A.outDir)} && [ "$(shasum ${q(mock)})" != "$before" ]`,
      {label:'design:edit:grok',phase:'Edit',agentType:'ajeg:runner',model:'haiku',schema:OK})
    if (grokEdit?.ok) editorUsed = 'grok'
  }
  if (!editorUsed) {
    const sonnetEdit = await agent(
      `Act as the Mock editor. Read ${JSON.stringify(mock)} (and ${JSON.stringify(demoData)} if present). Edit ${JSON.stringify(mock)} to apply this change: ${A.edit}. Update ${JSON.stringify(demoData)} if present so people, roles, and piece titles stay consistent. Keep all resources inline and preserve the existing screens. Return ok after saving.`,
      {label:'design:edit:sonnet',phase:'Edit',model:'sonnet',schema:OK})
    if (!sonnetEdit?.ok) throw new Error('Mock edit did not complete')
    editorUsed = 'sonnet'
  }
  log(`design edit applied via ${editorUsed}`)
  fixBaseBrief = `Act as the Mock editor. Edit ${JSON.stringify(mock)} (and ${JSON.stringify(demoData)} if present) to preserve the requested change (${A.edit}) and the story screen contract.`
} else {
  phase('Story')
  const written = await agent(
    `Act as the Story writer. Read the ask and context below. Create ${JSON.stringify(A.outDir)} if needed. Write only ${JSON.stringify(story)}. Name every role the feature serves and give each role a screen or a view in the mock so every role is covered. Describe who uses it, the one task they finish, and the moment that impresses. Keep the story within one page. Invent realistic people and data. Use finished wording throughout. Add a Screens heading with one bullet per screen in the format "- #screen-id: Name; contents; each click and its destination". Give every screen an incoming click from another screen. Use these requested screens when supplied: ${JSON.stringify(A.screens || '')}. Use words other than "sample", "lorem", and "dummy". Return ok after writing the file.\nAsk: ${A.ask}\nContext: ${A.context || ''}`,
    {label:'design:story',phase:'Story',model:'sonnet',schema:OK})
  if (!written?.ok) throw new Error('Story agent did not write demo-story.md')
  phase('Mock')
  const brief = `Act as the Mock writer. Read ${JSON.stringify(story)}. Write ${JSON.stringify(mock)} and ${JSON.stringify(demoData)}. Build one self-contained HTML file with inline CSS and JavaScript and local invented data. Also write ${JSON.stringify(demoData)} beside mock.html as JSON containing the people with their role and title, the records and pieces the screens show, dates, notes, and attachments, matching every person name and piece title rendered in mock.html. Use literal hash links for navigation. Put every story screen in a section with its matching id. Link each screen from at least one other screen. Make every click perform its story action. Use native dialog, details and popover where they fit. Include a viewport meta tag. Make the layout work at 390 px and 1280 px. Use input fonts of at least 16 px and controls of at least 44 px. Include accessible labels and keyboard interactions. Use inline assets and system fonts. Keep all resources inside the file. Use words other than "sample", "lorem", and "dummy". ` +
    (A.look ? `Read ${JSON.stringify(A.look)} and copy its visual language into the inline CSS. ` : '') +
    `Return ok after writing both files.`
  const made = await agent(brief, {label:'design:mock',phase:'Mock',model:'sonnet',schema:OK})
  if (!made?.ok) throw new Error('Mock agent did not write mock.html')
  fixBaseBrief = brief
}

phase('Check')
const failureMessage = (stage, res) => (typeof res.output === 'string' && res.output.trim()) ? res.output : `${stage} failed (exit ${res.exitCode})`
let lastFailure = ''
let browserWalked = false
let browserNote = ''
for (let round = 0; round <= 2; round++) {
  const checked = await agent(`Run this exact Bash command once with timeout 550000 ms. Return its exit code as exitCode and its verbatim combined output as output:\nbuild-kit-mock-check ${q(mock)} ${q(story)}`,
    {label:`design:check:${round}`,phase:'Check',agentType: 'ajeg:runner', model:'haiku',schema:CHECK_SCHEMA})
  if (!checked || !Number.isInteger(checked.exitCode)) throw new Error('Mock check did not return an exit code')
  log(checked.output)
  let failed = checked.exitCode !== 0
  let failedOutput = failed ? failureMessage('mock check', checked) : ''
  if (!failed) {
    const walked = await agent(`Run this exact Bash command once with timeout 550000 ms. Return its exit code as exitCode and its verbatim combined output as output:\nbuild-kit-mock-walk ${q(mock)} ${q(projectDir)}`,
      {label:`design:check:walk:${round}`,phase:'Check',agentType:'ajeg:runner',model:'haiku',schema:CHECK_SCHEMA})
    if (!walked || !Number.isInteger(walked.exitCode)) throw new Error('Mock browser walk did not return an exit code')
    log(walked.output)
    browserWalked = walked.exitCode === 0 && !/browser walk skipped/i.test(walked.output || '')
    if (browserWalked) browserNote = ''
    else if (walked.exitCode === 0) browserNote = 'The browser walk was skipped (' + ((walked.output || '').split('\n').find(l => /browser walk skipped/i.test(l)) || 'no reason given').trim() + '); only the static checks ran.'
    if (walked.exitCode !== 0) {
      failed = true
      failedOutput = failureMessage('mock browser walk', walked)
    }
  }
  if (!failed && coverageCmd) {
    const renderedCoverage = coverageCmd.includes('{data}')
      ? coverageCmd.split('{data}').join('"$1"')
      : `${coverageCmd} "$1"`
    const covered = await agent(`Run this exact Bash command once with timeout 550000 ms. Return its exit code as exitCode and its verbatim combined output as output:\ndata=${q(demoData)}; case "$data" in /*) ;; *) data="\${PWD%/}/$data" ;; esac; cd ${q(projectDir)} && /bin/sh -c ${q(renderedCoverage)} _ "$data"`,
      {label:`design:check:coverage:${round}`,phase:'Check',agentType:'ajeg:runner',model:'haiku',schema:CHECK_SCHEMA})
    if (!covered || !Number.isInteger(covered.exitCode)) throw new Error('Design coverage check did not return an exit code')
    log(covered.output)
    if (covered.exitCode !== 0) {
      failed = true
      failedOutput = failureMessage('design coverage check', covered)
    }
  }
  if (!failed) break
  lastFailure = failedOutput
  if (round === 2) return withFirst({status:'MOCK_CHECK_FAILED',mock,story,demoData,failures:lastFailure,next:FIRST,recordCost})
  const fixed = await agent(`${fixBaseBrief}\nFix the deterministic failures below. Preserve the story screen contract.\n${failedOutput}`,
    {label:`design:fix:${round+1}`,phase: editMode ? 'Edit' : 'Mock',model:'sonnet',schema:OK})
  if (!fixed?.ok) throw new Error('Mock fix did not complete')
}
const report = await agent(`Read ${JSON.stringify(story)} and ${JSON.stringify(mock)}. Resolve both paths to absolute paths. Return the mock as a file URL and story as an absolute path. Write sayBack as 3–5 plain lines describing the task, the clickable screens and the next walk. ${browserWalked ? 'Describe the deterministic check as static and browser checking.' : 'The browser walk was skipped. Say "static checks only, browser walk skipped" and never say "browser checked".'}`,
  {label:'design:report',phase:'Check',model:'sonnet',schema:{type:'object',required:['mock','story','sayBack'],properties:{mock:{type:'string'},story:{type:'string'},sayBack:{type:'string'}}}})
if (!report?.mock?.startsWith('file:///') || !report?.story?.startsWith('/') || typeof report.sayBack !== 'string') throw new Error('Design report paths are invalid')
log(FIRST)
// The check line is written by code, never by the model, and it leads the say-back.
const checkLine = browserWalked ? 'Checks: the static checks and a real browser walk passed.' : 'Checks: static checks only. ' + browserNote
return {status:'MOCK_READY',mock:report.mock,story:report.story,demoData,sayBack:checkLine + '\n\n' + report.sayBack,checkLine,browserChecked:browserWalked,...(browserWalked ? {} : {browserNote}),next:FIRST,recordCost}
