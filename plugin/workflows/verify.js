// build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
export const meta = {
  name: 'verify',
  description: 'Run full verification once, prepare a walk, and update the build score.',
  whenToUse: 'After building. Args: {repo, item, fullCmd?, walkUpdateCmd?, walkStoryCmd?, walkStartCmd?, walkUrl?, log?, scope?, devlog?, session?}; defaults come from repo/.build-kit.json verify. The full run appends one receipt line to the project DEVLOG.',
  phases: [{title: 'Configure'}, {title: 'Verify'}, {title: 'Walk'}, {title: 'Score'}],
}
const A = args || {}
const q = value => "'" + String(value).replaceAll("'", "'\\''") + "'"
for (const key of ['repo', 'item']) {
  if (typeof A[key] !== 'string' || !A[key].trim() || A[key].includes('\0')) throw new Error(`verify needs args.${key}`)
}
const repo = A.repo
const OK = {type: 'object', required: ['ok'], properties: {ok: {type: 'boolean'}}}
async function shell(command, label, phaseName = 'Walk') {
  const result = await agent(`Run this exact Bash command once with timeout 550000 ms. Return ok from its exit status.\n${command}`,
    {label, phase: phaseName, agentType: 'ajeg:runner', model: 'haiku', schema: OK})
  if (!result?.ok) throw new Error(`${label} failed`)
}
phase('Configure')
const configResult = await agent(`Run this exact Bash command and return {ok:true, config:<parsed JSON>} only on exit zero. Return {ok:false, config:{}} on any error.\n` +
  `python3 -c ${q(`import hashlib,json,os,pathlib,sys
p=pathlib.Path(sys.argv[1]).resolve()/'.build-kit.json'
trust=len(sys.argv)>2 and sys.argv[2]=='1'
is_link=p.is_symlink()
if is_link and not trust:
 print(json.dumps({'_configUnsafe':True,'_configUntrusted':''}))
 raise SystemExit(0)
c=json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}
if not isinstance(c,dict) or not isinstance(c.get('verify',{}),dict): raise ValueError('verify configuration must be an object')
result=c.get('verify',{})
result['_configUnsafe']=is_link
result['_configUntrusted']=''
tf=pathlib.Path(os.environ.get('HOME') or os.path.expanduser('~'))/'.config'/'build-kit'/'trusted.json'
try: entry=json.loads(tf.read_text(encoding='utf-8')).get(str(p.parent.resolve()))
except Exception: entry=None
if p.exists():
 if not (isinstance(entry,dict) and entry.get('config')==hashlib.sha256(p.read_bytes()).hexdigest()):
  result['_configUntrusted']='Not approved on this machine (or .build-kit.json changed): run build-kit-trust '+str(p.parent.resolve())
print(json.dumps(result))`)} ${q(repo)} ${A.trustConfig === true ? '1' : '0'}`,
  {label: 'verify:config', phase: 'Configure', agentType: 'ajeg:runner', model: 'haiku', schema: {type:'object',required:['ok','config'],properties:{ok:{type:'boolean'},config:{type:'object'}}}})
if (!configResult?.ok || !configResult.config || typeof configResult.config !== 'object' || Array.isArray(configResult.config)) throw new Error('Could not read verify configuration')
const configured = configResult.config
if (typeof configured._configUnsafe !== 'boolean' || typeof configured._configUntrusted !== 'string') throw new Error('Could not read verify configuration guard')
const C = Object.assign({}, configured)
for (const key of ['fullCmd','walkUpdateCmd','walkStoryCmd','walkStartCmd','walkUrl','log','devlog']) {
  if (A[key] !== undefined) C[key] = A[key]
  if (C[key] !== undefined && (typeof C[key] !== 'string' || !C[key].trim() || C[key].includes('\0'))) throw new Error(`Invalid verify.${key}`)
}
const scope = A.scope === undefined ? 'full' : A.scope
if (scope !== 'full' && scope !== 'quick') throw new Error('verify scope must be full or quick')
if (A.session !== undefined && (typeof A.session !== 'string' || !A.session.trim() || /[\0\r\n]/.test(A.session))) throw new Error('Invalid verify.session')
const costDevlog = A.devlog ?? ((A.trustConfig === true || (!configured._configUnsafe && configured._configUntrusted === '')) ? configured.devlog : undefined)
const recordCost = `build-kit-runcost --workflow verify --devlog ${q(costDevlog ? (costDevlog.startsWith('/') ? costDevlog : repo + '/' + costDevlog) : repo + '/DEVLOG.md')} < <result file>`
const FIRST = `FIRST: record this run's cost: ${recordCost}`
const withFirst = (r) => { log(FIRST); return r }
const commands = Object.fromEntries(['fullCmd','walkUpdateCmd','walkStoryCmd','walkStartCmd'].filter(key => C[key]).map(key => [key,C[key]]))
for (const [key,command] of Object.entries(commands)) log(`${key}: ${command}`)
// every value the project file supplies needs the same approval: commands, and where it writes (log, devlog) or what it opens (walkUrl)
const usesConfigCommands = [...Object.keys(commands), ...['log','devlog','walkUrl'].filter(key => C[key])].some(key => A[key] === undefined)
if (configured._configUnsafe && A.trustConfig !== true) {
  return withFirst({status:'CONFIG_UNSAFE', commands, next:FIRST + '\n' + 'Replace symlinked .build-kit.json with a regular file or pass trustConfig:true to approve.',recordCost})
}
if (usesConfigCommands && configured._configUntrusted !== '' && A.trustConfig !== true) {
  return withFirst({status:'CONFIG_UNTRUSTED', commands, next:FIRST + '\n' + configured._configUntrusted + ' (or pass trustConfig:true to approve this run)',recordCost})
}
if (!C.fullCmd || !C.log) throw new Error('verify requires fullCmd and log in args or .build-kit.json')
if (C.walkUrl && !/^https?:\/\//i.test(C.walkUrl)) throw new Error('walkUrl must be HTTP(S)')
// shortcut: match tag-team's eight polling rounds (72 minutes); extend the deadline and rounds together for longer suites.
function buildSupervisor(cmd, argv0) {
  return String.raw`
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
            ["/bin/sh", "-c", ${JSON.stringify(cmd)},
             ${JSON.stringify(argv0)}],
            stdin=subprocess.DEVNULL, start_new_session=True,
        )
        deadline = time.monotonic() + 4320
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
}

async function runDetached(cmd, {prefix, phaseName, logName, argv0, parseTestOutput = false}) {
  const supervisor = buildSupervisor(cmd, argv0)
  const VERIFY_RUN_DIR_RE = /^\/[^\n]*\/verify\.[A-Za-z0-9]{8}$/
  let runDir, completion, primaryError, launchAttempted = false, cleaned = false
  try {
    const prepareCmd = `common=$(git -C ${q(repo)} rev-parse --path-format=absolute --git-common-dir) && umask 077 && mktemp -d "$common/verify.XXXXXXXX"`
    const removeCmd = `common=$(git -C ${q(repo)} rev-parse --path-format=absolute --git-common-dir) && rm -rf -- "\${common:?}/<runName>"`
    const started = await agent(
      `Prepare, write, and launch the detached command in repo "${repo}" in order.\n` +
      `1. Run this Bash command verbatim to create the private run directory (runDir):\n${prepareCmd}\n` +
      `   Save the printed path as runDir and its final segment (verify.XXXXXXXX) as runName. On failure, return {ok:false, runDir:""}.\n` +
      `2. Use the Write tool to save <runDir>/supervisor.py verbatim. Each key in FILES_JSON below is a filename inside <runDir>, and its value is the exact file content.\n` +
      `   If the write fails, run: ${removeCmd} and return {ok:false, runDir:""}.\n` +
      `3. Run this Bash command exactly once (replacing <runName> with the verify.XXXXXXXX name from step 1) to start the supervisor:\n` +
      `cd ${q(repo)} && umask 077 && d=$(git rev-parse --path-format=absolute --git-common-dir)/<runName> && build-kit-detach start "$d" --log ${logName} -- python3 "$d/supervisor.py"\n` +
      `   If launch fails, run: ${removeCmd} and return {ok:false, runDir:""}.\n` +
      `4. Return {ok:true, runDir:"<runDir>"}.\n` +
      `FILES_JSON:\n` + JSON.stringify({'supervisor.py': supervisor}),
      {label:`${prefix}:start`, phase:phaseName, agentType:'ajeg:runner', model:'haiku', schema:{type:'object',required:['ok','runDir'],properties:{ok:{type:'boolean'},runDir:{type:'string'}}}})
    runDir = started?.runDir
    if (typeof runDir === 'string' && VERIFY_RUN_DIR_RE.test(runDir)) launchAttempted = true
    if (!started?.ok || typeof runDir !== 'string' || !VERIFY_RUN_DIR_RE.test(runDir)) throw new Error('Supervisor launch failed')
    const d = q(runDir), done = q(runDir+'/done'), logFile = q(runDir+'/'+logName)
    const poll = `for i in $(seq 1 54); do [ -f ${done} ] && break; sleep 10; done; if [ -f ${done} ]; then cat ${done}; else echo STILL-RUNNING; fi`
    const cancelAndCleanup = `if [ ! -f ${d}/done ] && touch ${d}/cancel; then for i in $(seq 1 20); do [ -f ${d}/done ] && break; sleep 1; done; fi; rm -rf -- ${d} && test ! -e ${d}`
    const waitSchema = parseTestOutput
      ? {type:'object',required:['exitCode','tail','line','failures','counts','cleaned'],properties:{exitCode:{type:['integer','null']},tail:{type:'string'},line:{type:'string'},failures:{type:'array',items:{type:'string'}},counts:{type:'array',items:{type:'string'}},cleaned:{type:'boolean'}}}
      : {type:'object',required:['exitCode','tail','cleaned'],properties:{exitCode:{type:['integer','null']},tail:{type:'string'},cleaned:{type:'boolean'}}}
    completion = await agent(
      `Poll the detached command, read its log tail, and always clean up its run directory.\n` +
      `1. Run the poll Bash command verbatim with an explicit timeout of 600000 ms EACH time. Repeat only for STILL-RUNNING, at most eight rounds.\n${poll}\n` +
      `   If a round times out, fails, or returns STILL-RUNNING after eight rounds, set exitCode=null. Otherwise set exitCode to the integer read from the done record.\n` +
      `2. In every case, run \`tail -c 6000 ${logFile}\` and set tail to its output verbatim (empty string if missing).` + (parseTestOutput ? ` Copy failure names and count lines from that tail into failures and counts, and the exact pass/fail line into line.` : '') + `\n` +
      `3. Finally, in every case (success, failure, or timeout), run this cancellation and cleanup Bash command verbatim:\n${cancelAndCleanup}\n` +
      `   Set cleaned=true only if this command exits 0; otherwise set cleaned=false.`,
      {label:`${prefix}:wait`, phase:phaseName, agentType:'ajeg:runner', model:'haiku', schema:waitSchema})
    cleaned = completion?.cleaned === true
  } catch (error) {
    primaryError = error
    throw error
  } finally {
    if (!cleaned && typeof runDir === 'string' && VERIFY_RUN_DIR_RE.test(runDir)) {
      const d = q(runDir)
      const cancel = launchAttempted ? `if [ ! -f ${d}/done ] && touch ${d}/cancel; then for i in $(seq 1 20); do [ -f ${d}/done ] && break; sleep 1; done; fi; ` : ''
      try {
        const c = await agent(`Run this exact cancellation and cleanup command; return ok from exit status:\n${cancel}rm -rf -- ${d} && test ! -e ${d}`,
        {label:`${prefix}:cleanup`,phase:phaseName,agentType: 'ajeg:runner', model:'haiku',schema:OK})
        if (!c?.ok) throw new Error('Verify cancellation/cleanup was not confirmed')
      } catch (error) {
        if (!primaryError) throw error
        log(`Verify cleanup failed: ${String(error?.message || error)}`)
      }
    }
  }
  return completion
}

const command = C.fullCmd
phase('Verify')
const receiptCmd = 'build-kit-receipt --scope ' + scope + (C.devlog ? ' --devlog ' + q(C.devlog) : '') + (A.session ? ' --session ' + q(A.session) : '') + ' -- /bin/sh -c ' + q(command)
const completion = await runDetached(receiptCmd, {prefix:'verify', phaseName:'Verify', logName:'full.log', argv0:'verify-full', parseTestOutput:true})
log(`Receipt: ${scope} (build-kit-receipt appends it to the project DEVLOG)`)
log(`Ran: ${command}\n${completion?.tail || '(no output tail)'}\nRead: ${completion?.line || '(no pass/fail line)'} `)
const score = `build-kit-score-row --log ${q(C.log)}`
async function mark(status, ready = false) {
  phase('Score')
  await shell(`cd ${q(repo)} && ${score} init && ${score} set --item ${q(A.item)} --status ${q(status)}${ready ? ' --walkable now' : ''}${ready ? '' : ` && ${score} rework --item ${q(A.item)}`}`, 'verify:score', 'Score')
}
if (!completion || completion.exitCode !== 0) {
  await mark('verify failed')
  return withFirst({status:'VERIFY_FAILED', commands, failures:completion?.failures?.length ? completion.failures : [completion?.line || 'fullCmd did not complete successfully'], receipt:scope, next:FIRST + '\n' + 'debug',recordCost})
}
phase('Walk')
// The walkthrough must show the code just verified, not what is on the remote (Verify runs before Ship pushes).
// A walkUpdateCmd containing {ref} gets a snapshot commit of the working tree (tracked + untracked, HEAD as parent),
// kept alive by refs/build-kit/verify-snapshot so a linked worktree can check it out.
let walkUpdate = C.walkUpdateCmd
if (walkUpdate && walkUpdate.includes('{ref}')) {
  const snapCmd = `cd ${q(repo)} && D=$(mktemp -d) && trap 'rm -rf "\${D:?}"' EXIT && ` +
    `idx=$(git rev-parse --absolute-git-dir)/index && { [ -f "$idx" ] && cp "$idx" "$D/index" || GIT_INDEX_FILE="$D/index" git read-tree HEAD; } && ` +
    `GIT_INDEX_FILE="$D/index" git add -A >/dev/null && tree=$(GIT_INDEX_FILE="$D/index" git write-tree) && ` +
    `sha=$(git commit-tree "$tree" -p HEAD -m 'build-kit verify snapshot') && git update-ref refs/build-kit/verify-snapshot "$sha" && echo "$sha"`
  const snap = await agent(`Run this exact Bash command once with timeout 120000 ms. Return the 40- or 64-hex hash it prints as sha (empty on error).\n${snapCmd}`,
    {label: 'verify:snapshot', phase: 'Walk', agentType: 'ajeg:runner', model: 'haiku', schema: {type: 'object', required: ['sha'], properties: {sha: {type: 'string'}}}})
  if (!/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(snap?.sha || '')) throw new Error('verify could not snapshot the verified code for the walkthrough')
  walkUpdate = walkUpdate.split('{ref}').join(snap.sha)
  log(`walkthrough will show snapshot ${snap.sha} (the verified working tree)`)
}
if (walkUpdate && walkUpdate !== C.walkUpdateCmd) { commands.walkUpdateCmd = walkUpdate; log(`walkUpdateCmd: ${walkUpdate}`) }
if (walkUpdate) {
  const walkUpdateResult = await runDetached(walkUpdate, {prefix:'verify:walk-update', phaseName:'Walk', logName:'walk-update.log', argv0:'verify-walk-update'})
  log(`Ran walkUpdateCmd (exit ${walkUpdateResult?.exitCode ?? 'null'}):\n${walkUpdateResult?.tail || '(no output tail)'}`)
  if (!walkUpdateResult || walkUpdateResult.exitCode !== 0) {
    await mark('verify failed')
    const tail = walkUpdateResult?.tail || ''
    return withFirst({status:'VERIFY_FAILED', commands, exitCode:walkUpdateResult?.exitCode ?? null, tail, failures:[`walkUpdateCmd failed (exit ${walkUpdateResult?.exitCode ?? 'unknown'})`, ...(tail ? [tail] : [])], next:FIRST + '\n' + 'debug',recordCost})
  }
}
if (C.walkStoryCmd) {
  const walkStoryResult = await runDetached(C.walkStoryCmd, {prefix:'verify:walk-story', phaseName:'Walk', logName:'walk-story.log', argv0:'verify-walk-story'})
  log(`Ran walkStoryCmd (exit ${walkStoryResult?.exitCode ?? 'null'}):\n${walkStoryResult?.tail || '(no output tail)'}`)
  if (!walkStoryResult || walkStoryResult.exitCode !== 0) {
    await mark('verify failed')
    const tail = walkStoryResult?.tail || ''
    return withFirst({status:'VERIFY_FAILED', commands, exitCode:walkStoryResult?.exitCode ?? null, tail, failures:[`walkStoryCmd failed (exit ${walkStoryResult?.exitCode ?? 'unknown'})`, ...(tail ? [tail] : [])], next:FIRST + '\n' + 'debug',recordCost})
  }
}
// The walk server is intentionally handed to the caller; it is not the fullCmd supervisor.
if (C.walkStartCmd) await shell(`cd ${q(repo)} && { nohup /bin/sh -c ${q(C.walkStartCmd)} < /dev/null > /dev/null 2>&1 & }`, 'verify:walk-start')
if (C.walkUrl) await shell(`python3 -c ${q(`import sys,time,urllib.request
end=time.monotonic()+180
while True:
 try:
  with urllib.request.urlopen(sys.argv[1],timeout=min(5,max(.1,end-time.monotonic()))) as r:
   if r.status==200: break
 except Exception: pass
 if time.monotonic()>=end: raise SystemExit('walkUrl did not return HTTP 200 within 180 seconds')
 time.sleep(min(1,max(0,end-time.monotonic())))`)} ${q(C.walkUrl)}`, 'verify:walk-url')
await mark('ready to walk', true)
log(FIRST)
return {status:'READY_TO_WALK',commands,url:C.walkUrl || null,counts:completion.counts,receipt:scope,next:FIRST,recordCost}
