// build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,readFile,realpath,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {delimiter,join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {spawnSync} from 'node:child_process';
const AsyncFunction=Object.getPrototypeOf(async function(){}).constructor;
const bin=fileURLToPath(new URL('../bin/',import.meta.url));
async function run(args,reply,calls=[]) {
  const source=await readFile(new URL('../workflows/work-prep.js',import.meta.url),'utf8');
  const result=await new AsyncFunction('args','agent','phase','log','workflow',source.replace('export const meta','const meta'))(
    args,async(prompt,options)=>{
      calls.push({prompt,...options});
      if(options.label.endsWith(':settings')) {
        const output=spawnSync('/bin/sh',['-c',prompt.split('\n').slice(1).join('\n')],{encoding:'utf8',env:{...process.env,PATH:bin+delimiter+process.env.PATH}});
        return output.status===0?{ok:true,config:JSON.parse(output.stdout)}:{ok:false,config:{}};
      }
      return reply(options.label,prompt);
    },()=>{},()=>{},()=>{});
  return {result,calls};
}
async function temporary(fn) {
  const repo=await realpath(await mkdtemp(join(tmpdir(),'steps-handoff-')));
  try {await fn(repo)} finally {await rm(repo,{recursive:true,force:true})}
}
// Every agent reply is stubbed; `over` maps a label (or label prefix) to a reply.
function prepReply(over={}) {
  return (label)=>{
    for(const [k,v] of Object.entries(over)) if(label===k||label.startsWith(k)) return typeof v==='function'?v(label):v;
    if(label==='clear-stale') return {owner_mismatch:false,remaining:[]};
    if(label==='verify-report') return {firstLine:'# Plan',reviewNonempty:true,reportBytes:10};
    if(label==='report') return {};
    if(label==='lessons') return {ok:true,text:''};
    if(label==='judge:promote') return {ok:true};
    return {status:'ok',note:'',bytes:1};
  };
}
const base=(repo,extra={})=>({repo,ask:'Make it',date:'2026-11-28',goal:'Test goal',...extra});
const OP=JSON.stringify({shape:'one-page',templatePath:'/opt/real/handoffs/one-page.md'});
const SP=JSON.stringify({shape:'sketch-and-plan',templatePath:'/opt/real/handoffs/sketch-and-plan.md'});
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
    'handoff:setting':{ok:true,text:OP},
    'handoff:verify':{firstLine:'Goal: ship it (from: chat)',bodyLines:3}}));
  assert.equal(result.status,'OK');
  assert.ok(result.files.at(-1).endsWith('/handoff.md'));
  assert.ok(result.handoff.endsWith('/handoff.md'));
  const writer=calls.find(c=>c.label==='handoff:claude/sonnet').prompt;
  assert.ok(writer.includes('Goal: ship it (from: chat)'));
  assert.ok(writer.includes('one-page'));
  assert.ok(writer.includes(repo+'/specs/'));
  const ls=labels(calls);
  const lastPlan=ls.map((l,i)=>l.startsWith('plan:')?i:-1).reduce((a,b)=>Math.max(a,b));
  assert.ok(ls.indexOf('handoff:setting')>lastPlan);
  assert.ok(ls.indexOf('handoff:setting')<ls.indexOf('report'));
}));
test('goalSource omitted defaults to the user',()=>temporary(async repo=>{
  const {calls}=await run(base(repo,{goal:'ship it'}),prepReply({'handoff:setting':{ok:true,text:OP},'handoff:verify':{firstLine:'Goal: ship it (from: the user)',bodyLines:3}}));
  assert.ok(calls.find(c=>c.label==='handoff:claude/sonnet').prompt.includes('(from: the user)'));
}));
test('wrong first line makes the run INCOMPLETE',()=>temporary(async repo=>{
  const set={'handoff:setting':{ok:true,text:OP}};
  for(const firstLine of ['Summary','Goal: other (from: chat)']) {
    const {result}=await run(base(repo,{goal:'ship it',goalSource:'chat'}),prepReply({...set,'handoff:verify':{firstLine}}));
    assert.equal(result.status,'INCOMPLETE');
    assert.match(result.note,/first line must be exactly/);
    assert.equal(result.files.length,6);
    assert.equal(result.handoff,null);
  }
}));
test('header without body and sketch kept verbatim',()=>temporary(async repo=>{
  const set={'handoff:setting':{ok:true,text:OP}};
  const {result}=await run(base(repo,{goal:'ship it',goalSource:'chat'}),prepReply({...set,'handoff:verify':{firstLine:'Goal: ship it (from: chat)',bodyLines:0}}));
  assert.equal(result.status,'INCOMPLETE');
  assert.match(result.note,/no body/);
  assert.equal(result.handoff,null);
  const sk='   +--+\n   |  |\n'+'x'.repeat(5000)+'\n  ';
  const {calls}=await run(base(repo,{goal:'ship it',goalSource:'chat',sketch:sk}),prepReply({...set,'handoff:verify':{firstLine:'Goal: ship it (from: chat)',bodyLines:2}}));
  assert.ok(calls.find(c=>c.label==='handoff:claude/sonnet').prompt.includes('<<<SKETCH\n'+sk+'\nSKETCH>>>'));
}));
test('writer failing everywhere is INCOMPLETE and reaches REPORT.md',()=>temporary(async repo=>{
  const {result,calls}=await run(base(repo,{goal:'g',goalSource:'chat'}),prepReply({
    'handoff:setting':{ok:true,text:OP},
    'handoff:claude':{status:'error',note:'boom',bytes:0}}));
  assert.equal(result.status,'INCOMPLETE');
  assert.match(result.note,/not written/);
  assert.match(calls.find(c=>c.label==='report').prompt,/Hand-off[\s\S]*failed/);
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
test('handoff verify schema requires bodyLines and text',()=>temporary(async repo=>{
  const {calls}=await run(base(repo,{goal:'g'}),prepReply({'handoff:setting':{ok:true,text:OP},'handoff:verify':{firstLine:'Goal: g (from: the user)',bodyLines:2,text:'x'}}));
  assert.deepEqual(calls.find(c=>c.label==='handoff:verify').schema.required,['firstLine','bodyLines','text']);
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
  const v=(text)=>({'handoff:verify':{firstLine:'Goal: g (from: the user)',bodyLines:3,text}});
  const bad=await run(base(repo,{goal:'g',sketch}),prepReply({...set,...v('Goal: g (from: the user)\n[A]-->[B]\nplan')}));
  assert.equal(bad.result.status,'INCOMPLETE');
  assert.match(bad.result.note,/approved sketch/);
  assert.equal(bad.result.handoff,null);
  const ok=await run(base(repo,{goal:'g',sketch}),prepReply({...set,...v('Goal: g (from: the user)\n'+sketch+'\nplan')}));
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
  const hl=labels(a.calls).filter(l=>l.startsWith('handoff:')&&!['handoff:setting','handoff:verify'].includes(l));
  assert.deepEqual(hl,['handoff:claude/sonnet']);
  assert.ok(!a.calls.some(c=>c.label.includes('codex')&&c.prompt.includes('secret goal')&&c.label.startsWith('handoff')));
  const b=await run(base(repo,{goal:'secret goal',chains,share_ask:true}),prepReply(set));
  assert.ok(labels(b.calls).includes('handoff:codex/gpt-6.1-terra'));
}));
test('rerun cleanup covers handoff.md',()=>temporary(async repo=>{
  const a=await run(base(repo,{goal:'g'}),prepReply());
  const prompt=a.calls.find(c=>c.label==='clear-stale').prompt;
  const rm=prompt.match(/rm -f ([^\n]*?) and find/)[1];
  assert.ok(rm.includes('/plan.md') && rm.includes('/handoff.md'));
  const stale=await run(base(repo,{goal:'g'}),prepReply({'clear-stale':{owner_mismatch:false,remaining:[repo+'/handoff.md']}}));
  assert.equal(stale.result.status,'ABORT_CLEANUP_FAILED');
  assert.deepEqual(stale.result.remaining,['handoff.md']);
  const empty=await run(base(repo,{goal:'g'}),prepReply({'clear-stale':{owner_mismatch:false,remaining:[]}}));
  assert.notEqual(empty.result.status,'ABORT_CLEANUP_FAILED');
}));
