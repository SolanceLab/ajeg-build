// build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,readFile,writeFile,realpath,chmod,rm,mkdir} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {delimiter,join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {spawnSync} from 'node:child_process';
const AsyncFunction=Object.getPrototypeOf(async function(){}).constructor;
const bin=fileURLToPath(new URL('../bin/',import.meta.url));
const env=()=>({...process.env,PATH:bin+delimiter+process.env.PATH});
const shellOf=prompt=>prompt.split('\n').slice(1).join('\n');
// The start call is one real command; the lessons and hand-off setting it reads come from the test's reply (labels `lessons` and `handoff:setting`), so no test depends on this machine's settings.
async function run(args,reply,calls=[]) {
  const source=await readFile(new URL('../workflows/work-prep.js',import.meta.url),'utf8');
  const result=await new AsyncFunction('args','agent','phase','log','workflow',source.replace('export const meta','const meta'))(
    args,async(prompt,options)=>{
      calls.push({prompt,...options});
      if(options.label==='work-prep:settings') {
        const output=spawnSync('/bin/sh',['-c',shellOf(prompt)],{encoding:'utf8',env:env()});
        if(output.status!==0) return {ok:false,config:{}};
        const out=JSON.parse(output.stdout);
        const h=reply('handoff:setting',prompt), l=reply('lessons',prompt);
        out.handoff=h&&typeof h.ok==='boolean'?h:{ok:false,text:'',reason:''};
        out.lessons=l&&typeof l.ok==='boolean'?l:{ok:false,text:''};
        return out;
      }
      return reply(options.label,prompt);
    },()=>{},()=>{},()=>{});
  return {result,calls};
}
async function temporary(fn) {
  const repo=await realpath(await mkdtemp(join(tmpdir(),'steps-handoff-')));
  try {await fn(repo)} finally {await chmod(repo,0o700).catch(()=>{});await rm(repo,{recursive:true,force:true})}
}
// Runs the finish call's real command against the run folder, after putting `files` there.
async function finishFor(prompt,files) {
  const dir=prompt.match(/"dir":"([^"]+)"/)[1];
  await mkdir(dir,{recursive:true});
  for(const [n,t] of Object.entries(files)) await writeFile(join(dir,n),t);
  const out=spawnSync('/bin/sh',['-c',shellOf(prompt)],{encoding:'utf8',env:env()});
  assert.equal(out.status,0,out.stderr);
  return JSON.parse(out.stdout);
}
const PLAN_FILES={'plan.md':'# Plan\n','review.md':'# Review\n'};
// Every agent reply is stubbed; `over` maps a label (or label prefix) to a reply; `files` is what the run folder holds when the finish command runs.
function prepReply(over={},files={}) {
  return (label,prompt)=>{
    for(const [k,v] of Object.entries(over)) if(label===k||label.startsWith(k)) return typeof v==='function'?v(label,prompt):v;
    if(label==='clear-stale') return {owner_mismatch:false,remaining:[]};
    if(label==='work-prep:finish') return finishFor(prompt,{...PLAN_FILES,...files});
    if(label==='lessons') return {ok:true,text:''};
    if(label==='judge:verdict') return {ok:true,text:'# Judge\n\n## Verdict\nGAPS\n\n## Gaps\n1. Plan: add a default.\n\n## Refuted\n'};
    if(label==='judge:apply') return {ok:true,applied:1};
    if(label==='judge:swap'||label==='judge:note') return {ok:true};
    return {status:'ok',note:'',bytes:1};
  };
}
const base=(repo,extra={})=>({repo,ask:'Make it',date:'2026-11-28',goal:'Test goal',...extra});
const OP=JSON.stringify({shape:'one-page',templatePath:'/opt/real/handoffs/one-page.md'});
const SP=JSON.stringify({shape:'sketch-and-plan',templatePath:'/opt/real/handoffs/sketch-and-plan.md'});
const UNSET={'handoff:setting':{ok:true,text:'UNSET'}};
const labels=calls=>calls.map(c=>c.label);

test('no goal: NEEDS_GOAL returned with zero agent calls',()=>temporary(async repo=>{
  for(const goal of [undefined,'   ']) {
    const {result,calls}=await run({repo,ask:'Make it',date:'2026-11-28',goal},prepReply());
    assert.equal(result.status,'NEEDS_GOAL');
    assert.match(result.note,/talk-first/);
    assert.equal(calls.length,0);
  }
}));
test('shape unset: HANDOFF_SHAPE_UNSET, no writer, plan returned',()=>temporary(async repo=>{
  const {result,calls}=await run(base(repo,{goal:'ship it',goalSource:'chat'}),prepReply({'handoff:setting':{ok:true,text:'UNSET'}}));
  assert.match(result.needsOwner,/HANDOFF_SHAPE_UNSET/);
  assert.ok(!labels(calls).some(l=>l.startsWith('handoff:claude')));
  assert.equal(result.status,'OK');
  assert.equal(result.files.length,6);
}));
test('setting check fails: HANDOFF_SHAPE_CHECK_FAILED',()=>temporary(async repo=>{
  const {result}=await run(base(repo,{goal:'g'}),prepReply({'handoff:setting':{ok:false,text:''}}));
  assert.match(result.needsOwner,/HANDOFF_SHAPE_CHECK_FAILED/);
  assert.equal(result.status,'INCOMPLETE');
}));
test('shape set: handoff written, ordered before report, first line exact',()=>temporary(async repo=>{
  const {result,calls}=await run(base(repo,{goal:'ship it',goalSource:'chat'}),prepReply({
    'handoff:setting':{ok:true,text:OP}},{'handoff.md':'Goal: ship it (from: chat)\nbody\n'}));
  assert.equal(result.status,'OK');
  assert.ok(result.files.at(-1).endsWith('/handoff.md'));
  assert.ok(result.handoff.endsWith('/handoff.md'));
  const writer=calls.find(c=>c.label==='handoff:claude/sonnet').prompt;
  assert.ok(writer.includes('Goal: ship it (from: chat)'));
  assert.ok(writer.includes('one-page'));
  assert.ok(writer.includes(repo+'/specs/'));
  const ls=labels(calls);
  const lastPlan=ls.map((l,i)=>l.startsWith('plan:')?i:-1).reduce((a,b)=>Math.max(a,b));
  assert.ok(ls.indexOf('handoff:claude/sonnet')>lastPlan);
  assert.ok(ls.indexOf('handoff:claude/sonnet')<ls.indexOf('work-prep:finish'));
  assert.match(await readFile(join(result.dir,'REPORT.md'),'utf8'),/## Hand-off\n- written \(one-page\)/);
}));
test('a goal cut at 300 units never splits an emoji, so the finish call still runs',()=>temporary(async repo=>{
  const {result,calls}=await run(base(repo,{goal:'a'.repeat(299)+'\u{1F600}'}),prepReply({}));
  assert.ok(calls.some(c=>c.label==='work-prep:finish'));
  assert.notEqual(result.status,'NEEDS_GOAL');
}));
test('goalSource omitted defaults to the user',()=>temporary(async repo=>{
  const {calls}=await run(base(repo,{goal:'ship it'}),prepReply({'handoff:setting':{ok:true,text:OP}}));
  assert.ok(calls.find(c=>c.label==='handoff:claude/sonnet').prompt.includes('(from: the user)'));
}));
test('the goal line is written by a command carrying EXPECTED_FIRST base64-encoded',()=>temporary(async repo=>{
  const goal='ship it\'s "quoted" and ünï';
  const first=`Goal: ${goal} (from: chat)`;
  const {result,calls}=await run(base(repo,{goal,goalSource:'chat'}),prepReply({'handoff:setting':{ok:true,text:OP}},{'handoff.md':'Goal: ship it, plus extra words\nbody\n'}));
  const fin=calls.find(c=>c.label==='work-prep:finish').prompt;
  assert.ok(fin.includes(Buffer.from(first,'utf8').toString('base64')));
  assert.ok(!fin.includes(first), 'the goal line must not travel as plain text');
  assert.ok(!fin.includes('"expectedFirst"'));
  assert.equal(result.status,'OK');
  assert.equal((await readFile(result.handoff,'utf8')).split('\n')[0],first);
  assert.ok(!calls.some(c=>c.label.startsWith('handoff:')&&/must be exactly/.test(c.prompt)),'the writer is no longer told its line 1 is checked verbatim');
}));
test('a writer that adds words to line 1 is reset by the command; an empty or missing file is INCOMPLETE',()=>temporary(async repo=>{
  const set={'handoff:setting':{ok:true,text:OP}};
  const fixed=await run(base(repo,{goal:'ship it',goalSource:'chat'}),prepReply(set,{'handoff.md':'Summary\nbody\n'}));
  assert.equal(fixed.result.status,'OK');
  assert.equal((await readFile(fixed.result.handoff,'utf8')).split('\n')[0],'Goal: ship it (from: chat)');
  for(const files of [{'handoff.md':''},{}]) {
    const {result}=await run(base(repo,{goal:'ship it',goalSource:'chat'}),prepReply(set,files));
    assert.equal(result.status,'INCOMPLETE');
    assert.match(result.note,/first line must be exactly/);
    assert.equal(result.files.length,6);
    assert.equal(result.handoff,null);
  }
}));
test('header without body and sketch kept verbatim',()=>temporary(async repo=>{
  const set={'handoff:setting':{ok:true,text:OP}};
  const {result}=await run(base(repo,{goal:'ship it',goalSource:'chat'}),prepReply(set,{'handoff.md':'Goal: ship it (from: chat)\n\n  \n'}));
  assert.equal(result.status,'INCOMPLETE');
  assert.match(result.note,/no body/);
  assert.equal(result.handoff,null);
  const sk='   +--+\n   |  |\n'+'x'.repeat(5000)+'\n  ';
  const {calls}=await run(base(repo,{goal:'ship it',goalSource:'chat',sketch:sk}),prepReply(set,{'handoff.md':'Goal: ship it (from: chat)\nb\n'}));
  assert.ok(calls.find(c=>c.label==='handoff:claude/sonnet').prompt.includes('<<<SKETCH\n'+sk+'\nSKETCH>>>'));
}));
test('writer failing everywhere is INCOMPLETE and reaches REPORT.md',()=>temporary(async repo=>{
  const {result}=await run(base(repo,{goal:'g',goalSource:'chat'}),prepReply({
    'handoff:setting':{ok:true,text:OP},
    'handoff:claude':{status:'error',note:'boom',bytes:0}}));
  assert.equal(result.status,'INCOMPLETE');
  assert.match(result.note,/not written/);
  assert.match(await readFile(join(result.dir,'REPORT.md'),'utf8'),/Hand-off\n- failed[^\n]*not written/);
}));
test('user template and notes reach the writer',()=>temporary(async repo=>{
  const {calls}=await run(base(repo,{goal:'g'}),prepReply({'handoff:setting':{ok:true,text:JSON.stringify({shape:'mine',template:'/tmp/mine.md',templatePath:'/tmp/mine.md',notes:'short please'})}}));
  const p=calls.find(c=>c.label==='handoff:claude/sonnet').prompt;
  assert.ok(p.includes('/tmp/mine.md'));
  assert.ok(p.includes('short please'));
}));
test('template path comes from the setting (symlink-safe), not from the command location',()=>temporary(async repo=>{
  const {calls}=await run(base(repo,{goal:'g'}),prepReply({'handoff:setting':{ok:true,text:OP}}));
  const p=calls.find(c=>c.label==='handoff:claude/sonnet').prompt;
  assert.ok(p.includes('/opt/real/handoffs/one-page.md'));
  assert.ok(!p.includes('command -v build-kit-handoff'));
}));
test('only exactly UNSET means unset; junk, empty or unusable shape is CHECK_FAILED',()=>temporary(async repo=>{
  for(const text of ['','not json','{"shape":"nope"}','[1]','{"shape":"x y","templatePath":"/a"}']) {
    const {result,calls}=await run(base(repo,{goal:'g'}),prepReply({'handoff:setting':{ok:true,text}}));
    assert.equal(result.status,'INCOMPLETE',text);
    assert.match(result.needsOwner,/HANDOFF_SHAPE_CHECK_FAILED/);
    assert.ok(!labels(calls).some(l=>l.startsWith('handoff:claude')));
  }
}));
test('the finish call schema requires reportOk and reportFirst, and no separate handoff or report calls remain',()=>temporary(async repo=>{
  const {calls}=await run(base(repo,{goal:'g'}),prepReply({'handoff:setting':{ok:true,text:OP}},{'handoff.md':'Goal: g (from: the user)\nb\n'}));
  const fin=calls.find(c=>c.label==='work-prep:finish');
  for(const k of ['firstLine','reviewNonempty','reportBytes','reportOk','reportFirst']) assert.ok(fin.schema.required.includes(k),k);
  for(const gone of ['handoff:setting','handoff:verify','verify-report','report','lessons']) assert.ok(!labels(calls).includes(gone),gone);
}));
test('approved sketch reaches the writer verbatim',()=>temporary(async repo=>{
  const sketch='[A]--->[B]\n  |\n [C]';
  const {calls}=await run(base(repo,{goal:'g',sketch}),prepReply({'handoff:setting':{ok:true,text:SP}}));
  assert.ok(calls.find(c=>c.label==='handoff:claude/sonnet').prompt.includes(sketch));
  const none=await run(base(repo,{goal:'g'}),prepReply({'handoff:setting':{ok:true,text:SP}}));
  assert.ok(!none.calls.find(c=>c.label==='handoff:claude/sonnet').prompt.includes('SKETCH>>>'));
  await assert.rejects(run(base(repo,{goal:'g',sketch:5}),prepReply()),/sketch/);
}));
test('sketch tokens are not rewritten by the substitution',()=>temporary(async repo=>{
  const sketch='Diagram node: {FRAME} and {ASKRULE}';
  const {calls}=await run(base(repo,{goal:'g',sketch}),prepReply({'handoff:setting':{ok:true,text:SP}}));
  const p=calls.find(c=>c.label==='handoff:claude/sonnet').prompt;
  assert.ok(p.includes('<<<SKETCH\n'+sketch+'\nSKETCH>>>'));
}));
test('sketch-and-plan must contain the approved sketch verbatim',()=>temporary(async repo=>{
  const sketch='[A]--->[B]\n  |\n [C]';
  const set={'handoff:setting':{ok:true,text:SP}};
  const bad=await run(base(repo,{goal:'g',sketch}),prepReply(set,{'handoff.md':'Goal: g (from: the user)\n[A]-->[B]\nplan\n'}));
  assert.equal(bad.result.status,'INCOMPLETE');
  assert.match(bad.result.note,/approved sketch/);
  assert.equal(bad.result.handoff,null);
  const ok=await run(base(repo,{goal:'g',sketch}),prepReply(set,{'handoff.md':'Goal: g (from: the user)\n'+sketch+'\nplan\n'}));
  assert.equal(ok.result.status,'OK');
  assert.ok(ok.result.handoff);
}));
test('failed shape check makes the run INCOMPLETE',()=>temporary(async repo=>{
  const {result}=await run(base(repo,{goal:'g'}),prepReply({'handoff:setting':{ok:false,text:''}}));
  assert.equal(result.status,'INCOMPLETE');
  assert.match(result.needsOwner,/HANDOFF_SHAPE_CHECK_FAILED/);
  assert.match(result.note,/shape check failed/);
}));
test('goal and goalSource must be text',()=>temporary(async repo=>{
  await assert.rejects(run(base(repo,{goal:5}),prepReply()),/goal/);
  await assert.rejects(run(base(repo,{goal:'g',goalSource:5}),prepReply()),/goalSource/);
}));
test('privacy: handoff chain stays on Claude without share_ask',()=>temporary(async repo=>{
  const set={'handoff:setting':{ok:true,text:OP}};
  const chains={handoff:['codex:gpt-6.1-terra']};
  const a=await run(base(repo,{goal:'secret goal',chains}),prepReply(set));
  const hl=labels(a.calls).filter(l=>l.startsWith('handoff:'));
  assert.deepEqual(hl,['handoff:claude/sonnet']);
  assert.ok(!a.calls.some(c=>c.label.includes('codex')&&c.prompt.includes('secret goal')&&c.label.startsWith('handoff')));
  const b=await run(base(repo,{goal:'secret goal',chains,share_ask:true}),prepReply(set));
  assert.ok(labels(b.calls).includes('handoff:codex/gpt-6.1-terra'));
}));
test('rerun cleanup covers handoff.md',()=>temporary(async repo=>{
  const a=await run(base(repo,{goal:'g'}),prepReply());
  const prompt=a.calls.find(c=>c.label==='clear-stale').prompt;
  assert.ok(prompt.includes('"plan.md"') && prompt.includes('"handoff.md"'));
  const stale=await run(base(repo,{goal:'g'}),prepReply({'clear-stale':{owner_mismatch:false,remaining:[repo+'/handoff.md']}}));
  assert.equal(stale.result.status,'ABORT_CLEANUP_FAILED');
  assert.deepEqual(stale.result.remaining,['handoff.md']);
  const empty=await run(base(repo,{goal:'g'}),prepReply({'clear-stale':{owner_mismatch:false,remaining:[]}}));
  assert.notEqual(empty.result.status,'ABORT_CLEANUP_FAILED');
}));

test('work-prep keeps at most 3 bookkeeping runner calls outside the model and CLI step chains',async()=>{
  const source=await readFile(new URL('../workflows/work-prep.js',import.meta.url),'utf8');
  // the step chain runner (label is the chain entry), the judge verdict and note and the unreviewed marking only run on those branches
  const ALLOWED_EXTRA=['label,','judge:verdict','judge:note','judge:swap','plan:mark-unreviewed','review:verdict'];
  const sites=source.split('\n').filter(l=>l.includes("agentType: 'ajeg:runner'")||l.includes("agentType:'ajeg:runner'"));
  const bookkeeping=sites.filter(l=>!ALLOWED_EXTRA.some(a=>l.includes(`label: '${a}`)||l.includes(`{ ${a}`)));
  assert.ok(bookkeeping.length<=3,bookkeeping.join('\n'));
});
test('a normal run makes exactly three bookkeeping runner calls',()=>temporary(async repo=>{
  const {calls}=await run(base(repo,{goal:'g'}),prepReply({'handoff:setting':{ok:true,text:OP}},{'handoff.md':'Goal: g (from: the user)\nb\n'}));
  const book=calls.filter(c=>c.agentType==='ajeg:runner'&&['work-prep:settings','clear-stale','work-prep:finish'].includes(c.label));
  assert.deepEqual(book.map(c=>c.label),['work-prep:settings','clear-stale','work-prep:finish']);
}));
test('REPORT.md is written and checked in one call with one retry',()=>temporary(async repo=>{
  const {result,calls}=await run(base(repo,{goal:'g'}),prepReply(UNSET));
  assert.equal(calls.filter(c=>c.label==='report'||c.label==='verify-report').length,0);
  const fin=calls.filter(c=>c.label==='work-prep:finish');
  assert.equal(fin.length,1);
  const cmd=fin[0].prompt.replaceAll("'\\''","'");
  assert.match(cmd,/for attempt in range\(2\)/);
  assert.ok(cmd.includes("path('REPORT.md')")&&cmd.includes("res['reportOk']=ok"));
  const text=await readFile(join(result.dir,'REPORT.md'),'utf8');
  assert.ok(text.startsWith('# work-prep REPORT'));
  assert.equal(result.status,'OK');
}));
test('a failed REPORT.md write makes the run INCOMPLETE even when an older REPORT.md has content',()=>temporary(async repo=>{
  // stubbed check result: the command says the write failed while the file still has old bytes
  const bad=await run(base(repo,{goal:'g'}),prepReply({...UNSET,'work-prep:finish':{firstLine:'# Plan',reviewNonempty:true,reportBytes:900,reportOk:false,reportFirst:'# work-prep REPORT'}}));
  assert.equal(bad.result.status,'INCOMPLETE');
  assert.match(bad.result.note,/REPORT\.md/);
  const control=await run(base(repo,{goal:'g'}),prepReply({...UNSET,'work-prep:finish':{firstLine:'# Plan',reviewNonempty:true,reportBytes:9,reportOk:true,reportFirst:'# work-prep REPORT'}}));
  assert.equal(control.result.status,'OK');
  for(const miss of [{reportOk:undefined},{reportFirst:'old text'},{reportBytes:0}]) {
    const r=await run(base(repo,{goal:'g'}),prepReply({...UNSET,'work-prep:finish':{firstLine:'# Plan',reviewNonempty:true,reportBytes:9,reportOk:true,reportFirst:'# work-prep REPORT',...miss}}));
    assert.equal(r.result.status,'INCOMPLETE',JSON.stringify(miss));
  }
  // the real command: an old report is removed first, so a directory that refuses the new write leaves no stale file to pass
  if(process.getuid&&process.getuid()===0) return;
  const real=await run(base(repo,{goal:'g'}),prepReply({...UNSET,'work-prep:finish':async(label,prompt)=>{
    const dir=prompt.match(/"dir":"([^"]+)"/)[1];
    await mkdir(dir,{recursive:true});
    await writeFile(join(dir,'plan.md'),'# Plan\n');await writeFile(join(dir,'review.md'),'# Review\n');
    await writeFile(join(dir,'REPORT.md'),'# work-prep REPORT\nold content from an earlier run\n');
    await chmod(dir,0o500);
    try {
      const out=spawnSync('/bin/sh',['-c',shellOf(prompt)],{encoding:'utf8',env:env()});
      return JSON.parse(out.stdout);
    } finally {await chmod(dir,0o700)}
  }}));
  assert.equal(real.result.status,'INCOMPLETE');
  assert.match(real.result.note,/REPORT\.md/);
}));
test('a stale REPORT.md is replaced, never kept: the command writes a fresh file and reads it back',()=>temporary(async repo=>{
  const {result}=await run(base(repo,{goal:'g'}),prepReply(UNSET,{'REPORT.md':'# work-prep REPORT\nstale\n'}));
  const text=await readFile(join(result.dir,'REPORT.md'),'utf8');
  assert.ok(!text.includes('stale'));
  assert.equal(result.status,'OK');
}));
