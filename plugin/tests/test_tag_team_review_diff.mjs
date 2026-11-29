// build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
const AsyncFunction=Object.getPrototypeOf(async function(){}).constructor;
async function run(args,respond) {
  const source=await readFile(new URL('../workflows/tag-team.js',import.meta.url),'utf8');
  const calls=[];
  const logs=[];
  const result=await new AsyncFunction('args','agent','phase','log',source.replace('export const meta','const meta'))(args,async(prompt,options)=>{calls.push({prompt,...options});return respond(options.label,prompt)},()=>{},(m)=>logs.push(m));
  return {result,calls,logs};
}
const plan={approach:'PLAN-PROMISE small fix',files:['src/app.js'],steps:['edit'],testPlan:'npm test'};
const DIR='/repo/.git/tag-team-review.AbCd1234';
const review=(over={})=>({diffTruncated:false,exitCode:0,allGreen:true,failures:[],testEditedFiles:[],ranChecker:true,checkerUsed:'codex',checkerErrors:[],blockingFindings:[],suggestions:[],summary:'clean',...over});
function replies({reviews=[review()],reviewDir=DIR,commonDir='/repo/.git'}={}) {
  return (label)=>{
    if(label==='tag-team:settings') return {ok:true,config:{_repo:'/repo',_workspace:'/repo',_decisions:null}};
    if(label==='baseline') return {isRepo:true,head:'a'.repeat(40),branch:'main',dirty:false,baseTree:'b'.repeat(40),commonDir,reviewDir,testCmd:'npm test'};
    if(label.startsWith('code:c')) return {summary:'done',changedFiles:['src/app.js']};
    const m=/^review:c(\d+)$/.exec(label);
    if(m) return reviews[Math.min(Number(m[1]),reviews.length)-1];
    if(label==='verify') return {headMoved:false,smuggledCommits:[],diffStat:'src/app.js | 1 +'};
    return null;
  };
}
const base={repo:'/repo',task:'Fix bug',pinnedPlan:plan,testCmd:'npm test'};
const prompt=(calls,label)=>calls.find(c=>c.label===label).prompt;

test('the reviewer gets the diff inside its prompt file and its prompt has no mktemp',async()=>{
  const {calls}=await run(base,replies());
  const p=prompt(calls,'review:c1');
  const chainPart=p.slice(p.indexOf('3. Second-model'));
  const cmds=chainPart.slice(0,chainPart.indexOf('A checker COUNTED'));
  assert.ok(cmds.includes('"$(cat '));
  assert.ok(cmds.includes('prompt-c1.md'));
  assert.ok(!cmds.includes('{prompt}'));
  assert.ok(!cmds.includes('mktemp'));
  assert.ok(!p.includes('read that file; do not rebuild it with git'));
  assert.ok(p.includes('included below in this prompt'));
  // step 0 writes the diffs, then the prompt file (instructions as ONE quoted argument, never a heredoc), from one snapshot
  assert.ok(p.includes(`diff ${'b'.repeat(40)} "$current" > '${DIR}/review-c1.diff' && git -C '/repo' diff --name-only --no-renames ${'b'.repeat(40)} "$current" > '${DIR}/changed-c1.txt' && { printf '%s\\n' '`));
  assert.ok(!p.includes("<<'"));
  assert.ok(p.includes("=== THE CHANGE (unified diff of this session'\\''s work) ==="));
  assert.ok(!p.includes('THE FIXES SINCE THE LAST REVIEW'));
  assert.ok(p.includes(`head -c 90000 '${DIR}/review-c1.diff'`));
  assert.ok(p.includes(`} > '${DIR}/prompt-c1.md' && echo "$current"`));
  assert.ok(p.includes('review diff not written'));
  assert.ok(p.includes(`${DIR}/changed-c1.txt`));
  assert.ok(p.includes(`cat '${DIR}/changed-c1.txt'`));
  assert.ok(!p.includes('<reviewedTree>'));
});
test('round 2 adds the fixes section to the prompt file, from the same snapshot',async()=>{
  const tree='c'.repeat(40);
  const {calls}=await run({...base,maxCycles:3},replies({reviews:[review({allGreen:false,exitCode:1,failures:['t'],blockingFindings:['X'],reviewedTree:tree}),review()]}));
  const p=prompt(calls,'review:c2');
  assert.ok(p.includes(`${DIR}/fixes-c2.diff`));
  assert.ok(p.includes(`${DIR}/review-c2.diff`));
  assert.ok(p.includes(`diff ${tree} "$current" > `));
  assert.ok(p.includes('=== THE FIXES SINCE THE LAST REVIEW ==='));
  assert.ok(p.includes(`head -c 25000 '${DIR}/fixes-c2.diff'`));
  assert.ok(p.includes('ROUND 2'));
  assert.ok(p.includes('ALWAYS blocking'));
});
test('the plan cross-check still embeds its prompt text in the command',async()=>{
  const {calls}=await run({repo:'/repo',task:'Fix bug',testCmd:'npm test'},(l,p)=>l==='plan:draft'?plan:l.startsWith('plan:cross-check')?{verdict:'approve',ranChecker:true,checkerUsed:'codex',checkerErrors:[],blockingIssues:[]}:replies()(l,p));
  const p=calls.find(c=>c.label.startsWith('plan:cross-check')).prompt;
  assert.ok(p.includes('codex exec -c model_reasoning_effort=high -s read-only'));  // checking a plan is judgment
  assert.ok(!p.includes('"$(cat '));
});
test('the review gives codex its prompt on stdin and the others keep $(cat)',async()=>{
  const {calls}=await run({...base,checker:['codex','agy']},replies());
  const p=prompt(calls,'review:c1');
  const codex=p.split('\n').find(l=>l.includes('codex exec'));
  assert.ok(codex.includes('--stdin'));
  assert.ok(codex.trimEnd().endsWith('--ephemeral -')||/--ephemeral -['"]?\s*$/.test(codex)||codex.includes('--ephemeral -'));
  assert.ok(!codex.includes('$(cat'));
  const agy=p.split('\n').find(l=>l.includes('agy --sandbox'));
  assert.ok(agy.includes('$(cat'));
});
test('an invalid reviewDir aborts before any coder call',async()=>{
  for(const bad of ['','/tmp/x','/repo/.git/tag-team.AbCd1234','/repo/.git/tag-team-review.short',null]){
    const {result,calls}=await run(base,replies({reviewDir:bad}));
    assert.equal(result.status,'ABORT_NO_REVIEW_DIR');
    assert.ok(!calls.some(c=>c.label==='code:c1'));
  }
});
test('the wrapper says each reviewer runs at most once',async()=>{
  const {calls}=await run(base,replies());
  assert.match(prompt(calls,'review:c1'),/runs at most once in this review/);
});
test('checkerCmd without checker makes the chain custom; with checker the presets stay',async()=>{
  const cmd='myrev --repo {repo} --prompt {prompt}';
  const a=await run({...base,checkerCmd:cmd},replies());
  assert.deepEqual(a.result.checkerChain,['custom']);
  assert.match(prompt(a.calls,'review:c1'),/myrev --repo/);
  const b=await run({...base,checker:['codex','agy'],checkerCmd:cmd},replies());
  assert.deepEqual(b.result.checkerChain,['codex','agy']);
  const p=prompt(b.calls,'review:c1');
  assert.ok(p.includes('codex exec -c model_reasoning_effort=medium -s read-only'));  // a diff review is medium
  assert.ok(p.includes('agy --sandbox'));
  assert.ok(!p.includes('myrev'));
});
test('a reviewDir outside commonDir aborts',async()=>{
  for(const o of [{commonDir:'/other/.git'},{commonDir:'relative/.git'},{commonDir:''},{commonDir:'/repo/.git\n'},{commonDir:'/repo',reviewDir:'/repo/x/tag-team-review.AbCd1234'}]){
    const {result,calls}=await run(base,replies(o));
    assert.equal(result.status,'ABORT_NO_REVIEW_DIR');
    assert.ok(!calls.some(c=>c.label==='code:c1'));
  }
});
test('the setup prompt removes stale review folders before making a new one',async()=>{
  const {calls}=await run(base,replies());
  const p=prompt(calls,'baseline');
  assert.ok(p.includes("find \"${common:?}\" -maxdepth 1 -type d -name 'tag-team-review.*' -mtime +1 -exec rm -rf -- {} +"));
  assert.ok(p.indexOf('-mtime +1')<p.indexOf('mktemp -d'));
  assert.ok(p.includes('--git-common-dir` -> commonDir'));
});
test('the verify step removes the review folder by rev-parse and name, never the reported path',async()=>{
  const {calls}=await run(base,replies());
  const p=prompt(calls,'verify');
  assert.ok(p.includes(`--git-common-dir) && rm -rf -- "\${common:?}/"'tag-team-review.AbCd1234'`)||p.includes(`rm -rf -- "\${common:?}/"tag-team-review.AbCd1234`));
  assert.ok(!p.includes(DIR));
});

test('a review whose diff file was not written stops as ABORT_REVIEW_DIFF_MISSING, never green',async()=>{
  const {result}=await run(base,replies({reviews:[review({ranChecker:false,checkerUsed:'',checkerErrors:['review diff not written']})]}));
  assert.equal(result.status,'ABORT_REVIEW_DIFF_MISSING');
  assert.equal(result.ok,false);
});

test('planner prompt and coder brief share one test-file rule',async()=>{
  for(const allow of [false,true]){
    const rule=allow?'Adding, changing or removing tests is in scope.':'No test file may be added, changed, deleted or renamed: new behaviour is checked by the existing suite.';
    const {calls}=await run({repo:'/repo',task:'Fix bug',testCmd:'npm test',allowTestEdits:allow},(l,p)=>l==='plan:draft'?plan:l.startsWith('plan:cross-check')?{verdict:'approve',ranChecker:true,checkerUsed:'codex',checkerErrors:[],blockingIssues:[]}:replies()(l,p));
    assert.ok(prompt(calls,'plan:draft').includes(rule));
    assert.ok(prompt(calls,'code:c1').includes(rule));
  }
});
test('a pinned plan naming test files halts up front unless allowTestEdits',async()=>{
  const p={...plan,files:['src/a.js','tests/test_a.py']};
  const a=await run({...base,pinnedPlan:p},replies());
  assert.equal(a.result.status,'HALT_PLAN_NEEDS_TEST_EDITS');
  assert.deepEqual(a.result.testFiles,['tests/test_a.py']);
  assert.ok(!a.calls.some(c=>c.label==='code:c1'));
  const b=await run({...base,pinnedPlan:p,allowTestEdits:true},replies());
  assert.ok(b.calls.some(c=>c.label==='code:c1'));
});
test('the final full-suite run is detached and waited in rounds',async()=>{
  const {calls}=await run({...base,quickTestCmd:'npm run quick'},(l,p)=>l==='final-tests'?{exitCode:0,failures:[],summary:'ok'}:replies()(l,p));
  const p=prompt(calls,'final-tests');
  assert.ok(p.includes('build-kit-detach start'));
  assert.ok(p.includes('build-kit-detach status'));
  assert.ok(p.includes('build-kit-detach stop'));
  assert.ok(p.includes('npm test'));
});
test('planner and Claude coder run as lean ajeg agents, outside coder path unchanged',async()=>{
  const rep=replies();
  const {calls}=await run({...base,pinnedPlan:undefined},(label)=>label==='plan:draft'?plan:label.startsWith('plan:cross-check')?{verdict:'approve',ranChecker:true,checkerUsed:'codex',checkerErrors:[],blockingIssues:[],suggestions:[]}:rep(label));
  assert.equal(calls.find(c=>c.label==='plan:draft').agentType,'ajeg:planner');
  assert.ok(calls.find(c=>c.label==='plan:draft').prompt.includes('CLAUDE.md and AGENTS.md'));
  const c=calls.find(c=>c.label==='code:c1');
  assert.equal(c.agentType,'ajeg:coder');
  assert.equal(c.model,'sonnet');
  assert.ok(c.prompt.includes("First read this repo's own CLAUDE.md and AGENTS.md"));
  const ext=await run({...base,coder:'codex'},replies());
  assert.ok(!ext.calls.some(x=>/^code:c\d+$/.test(x.label)));
});
test('new agent files carry omitClaudeMd and frontmatter',async()=>{
  for(const n of ['coder','planner']){
    const t=await readFile(new URL(`../agents/${n}.md`,import.meta.url),'utf8');
    const m=/^---\n([\s\S]*?)\n---\n/.exec(t);
    assert.ok(m);
    assert.ok(m[1].includes(`name: ${n}`));
    assert.ok(/^omitClaudeMd: true$/m.test(m[1]));
  }
});

test('MAX_CYCLES guidance routes a broken plan back to work-prep and a sound plan to a bounded fix', async () => {
  const src = (await import('node:fs')).readFileSync(new URL('../workflows/tag-team.js', import.meta.url), 'utf8');
  const g = src.slice(src.indexOf('    MAX_CYCLES:'), src.indexOf('HALT_REGRESSION:'));
  assert.match(g, /plan is broken/);
  assert.match(g, /work-prep/);
  assert.match(g, /pinnedPlan/);
  assert.match(g, /bounded fix/);
  assert.match(g, /Security findings block either way/);
  assert.ok(!/ESCALATE TO HUMAN/.test(g));
});

test('no Codex call in the workflows names a model id; each sets an effort', async () => {
  const fs = await import('node:fs');
  for (const f of ['tag-team.js', 'debug.js', 'audit-fix.js']) {
    const src = fs.readFileSync(new URL('../workflows/' + f, import.meta.url), 'utf8');
    for (const line of src.split('\n').filter((l) => /codex exec/.test(l) && !/^\s*\/\//.test(l))) {
      assert.ok(!/-m gpt-/.test(line), f + ': ' + line.trim().slice(0, 80));
      assert.match(line, /model_reasoning_effort=(medium|high)/, f + ': ' + line.trim().slice(0, 80));
    }
  }
});

test('the lean planner and coder read the owner rules file before the project rules', async () => {
  const fs = await import('node:fs');
  for (const a of ['coder', 'planner']) {
    const body = fs.readFileSync(new URL('../agents/' + a + '.md', import.meta.url), 'utf8');
    assert.match(body, /coder-rules\.md/, a);
    assert.ok(body.indexOf('coder-rules.md') < body.indexOf('CLAUDE.md and AGENTS.md'), a + ': owner rules first');
    assert.match(body, /omitClaudeMd: true/, a);
  }
});
test('step 0 survives an apostrophe in the repo path',async()=>{
  const {calls}=await run({...base,repo:"/tmp/it's here/repo"},replies());
  const p=prompt(calls,'review:c1');
  const cmd=p.slice(p.indexOf('TRUNCATED line was printed: ')+'TRUNCATED line was printed: '.length,p.indexOf('\n   If the command fails'));
  const {spawnSync}=await import('node:child_process');
  const r=spawnSync('bash',['-n','-c',cmd]);
  assert.equal(r.status,0,String(r.stderr));
});
test('a truncated diff is flagged and the verdict is not ok',async()=>{
  const {result,calls}=await run(base,replies({reviews:[review({diffTruncated:true,reviewedTree:'c'.repeat(40)})]}));
  assert.equal(result.ok,false);
  assert.ok(result.degraded.some(d=>d.includes(`git -C '/repo' diff ${'b'.repeat(40)} ${'c'.repeat(40)}`)&&!/reviewCmd/.test(d)&&!d.includes(DIR)),JSON.stringify(result.degraded));
  const none=await run(base,replies({reviews:[review({diffTruncated:true,reviewedTree:''})]}));
  assert.ok(none.result.degraded.some(d=>/re-run the review/.test(d)&&!/<reviewedTree>/.test(d)));
  assert.match(none.result.guidance,/re-run the review/);
  assert.equal(result.status,'TESTS_GREEN_PARTIAL_REVIEW');
  assert.ok(result.reviewCmd);
  assert.ok(prompt(calls,'review:c1').includes('echo TRUNCATED'));
});
test('the coder brief mentions a test only when test edits are allowed',async()=>{
  const off=await run(base,replies());
  assert.ok(!prompt(off.calls,'code:c1').includes('leave one small test'));
  const on=await run({...base,allowTestEdits:true},replies());
  assert.ok(prompt(on.calls,'code:c1').includes('leave one small test'));
});

test('a truncated review names a diff pinned to the reviewed tree', async () => {
  const src = (await import('node:fs')).readFileSync(new URL('../workflows/tag-team.js', import.meta.url), 'utf8');
  const line = src.split('\n').find((l) => l.includes('DIFF ONLY PARTLY REVIEWED'));
  assert.match(line, /rpt\.reviewedTree/);
  assert.ok(!/reviewCmd/.test(line));
});

test('a hostile reviewer finding is written into the prompt file as text and runs nothing', async () => {
  const { execFileSync } = await import('node:child_process');
  const fs = await import('node:fs'); const os = await import('node:os'); const path = await import('node:path');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'ajeg-inj-'));
  const marker = path.join(dir, 'pwned');
  const evilText = "x'\n$(touch " + marker + ")\n`touch " + marker + "`\n'; touch " + marker + "; '\nAJEG_PROMPT_" + 'b'.repeat(24);
  const evil = review({ allGreen: false, failures: ['t'], blockingFindings: [evilText], reviewedTree: 'c'.repeat(40) });
  const { calls } = await run(base, replies({ reviews: [evil, review({ reviewedTree: 'd'.repeat(40) })] }));
  const p = prompt(calls, 'review:c2');
  // take just the prompt-file part of step 0 and run it for real, writing into the scratch folder
  const start = p.indexOf("{ printf '%s\\n' "); const end = p.indexOf(`} > '${DIR}/prompt-c2.md'`, start);
  assert.ok(start > 0 && end > start);
  const instr = p.slice(start, p.indexOf(' && printf', start + 10)) + '; } > ' + JSON.stringify(path.join(dir, 'out.md'));
  execFileSync('bash', ['-c', instr]);
  assert.ok(!fs.existsSync(marker), 'nothing in the finding ran');
  assert.ok(fs.readFileSync(path.join(dir, 'out.md'), 'utf8').includes('touch ' + marker), 'the finding is kept as text');
});
