// build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
const AsyncFunction=Object.getPrototypeOf(async function(){}).constructor;
async function run(args,respond) {
  const source=await readFile(new URL('../workflows/tag-team.js',import.meta.url),'utf8');
  const calls=[];
  const result=await new AsyncFunction('args','agent','phase','log',source.replace('export const meta','const meta'))(args,async(prompt,options)=>{calls.push({prompt,...options});return respond(options.label,prompt)},()=>{},()=>{});
  return {result,calls};
}
const plan={approach:'PLAN-PROMISE small fix',files:['src/app.js'],steps:['edit'],testPlan:'npm test'};
const review=(over={})=>({exitCode:0,allGreen:true,failures:[],testEditedFiles:[],ranChecker:true,checkerUsed:'codex',checkerErrors:[],blockingFindings:[],suggestions:[],summary:'clean',...over});
// `reviews` is a list: one reply per cycle; `finals` one reply per final-tests call.
function replies({reviews=[review()],finals=[{exitCode:0,failures:[]}]}={}) {
  let f=0;
  return (label)=>{
    if(label==='tag-team:settings') return {ok:true,config:{_repo:'/repo',_workspace:'/repo',_decisions:null}};
    if(label==='baseline') return {isRepo:true,head:'a'.repeat(40),branch:'main',dirty:false,baseTree:'b'.repeat(40),testCmd:'npm test'};
    if(label.startsWith('code:c')) return {summary:'done',changedFiles:['src/app.js']};
    const m=/^review:c(\d+)$/.exec(label);
    if(m) return reviews[Math.min(Number(m[1]),reviews.length)-1];
    if(label==='final-tests') return finals[Math.min(f++,finals.length-1)];
    if(label==='verify') return {headMoved:false,smuggledCommits:[],diffStat:'src/app.js | 1 +'};
    return null;
  };
}
const base={repo:'/repo',task:'Fix bug',pinnedPlan:plan,testCmd:'npm run full'};
const prompt=(calls,label)=>calls.find(c=>c.label===label).prompt;

test('quickTestCmd runs in the review and the full suite runs once before GREEN',async()=>{
  const {result,calls}=await run({...base,quickTestCmd:'npm run fast'},replies());
  assert.equal(result.status,'GREEN');
  assert.match(prompt(calls,'review:c1'),/Run `npm run fast`/);
  assert.ok(!prompt(calls,'review:c1').includes('Run `npm run full`'));
  const finals=calls.filter(c=>c.label==='final-tests');
  assert.equal(finals.length,1);
  assert.match(finals[0].prompt,/npm run full/);
  assert.equal(finals[0].agentType,'ajeg:runner');
  assert.equal(finals[0].model,'haiku');
  assert.equal(result.fullSuiteRan,true);
  assert.equal(result.fullSuiteExit,0);
  assert.deepEqual(result.rounds,[{cycle:1,testCmd:'npm run fast'}]);
});
test('a full-suite failure feeds the coder and does not end GREEN',async()=>{
  const {result,calls}=await run({...base,quickTestCmd:'npm run fast',maxCycles:2},replies({
    finals:[{exitCode:1,failures:['slow suite t1'],summary:'slow suite broke'},{exitCode:0,failures:[]}]}));
  assert.equal(result.status,'GREEN');
  assert.equal(result.cycles,2);
  assert.match(prompt(calls,'code:c2'),/slow suite t1/);
  assert.equal(calls.filter(c=>c.label==='final-tests').length,2);
  const stuck=await run({...base,quickTestCmd:'npm run fast',maxCycles:1},replies({finals:[{exitCode:1,failures:['slow suite t1'],summary:'broke'}]}));
  assert.equal(stuck.result.status,'MAX_CYCLES');
  assert.deepEqual(stuck.result.report.failures,['slow suite t1']);
  assert.equal(stuck.result.ok,false);
  assert.equal(stuck.result.fullSuiteExit,1);
});
test('round 2 review checks the fixes and holds new findings to the plan; round 1 does not',async()=>{
  const {calls}=await run({...base,maxCycles:3},replies({reviews:[review({allGreen:false,exitCode:1,failures:['t'],blockingFindings:['FIRST-PROBLEM']}),review()]}));
  const r1=prompt(calls,'review:c1');
  const r2=prompt(calls,'review:c2');
  assert.ok(!r1.includes('ROUND'));
  assert.ok(!r1.includes('noted:'));
  assert.ok(r2.includes('ROUND 2'));
  assert.ok(r2.includes('FIRST-PROBLEM'));
  assert.ok(r2.includes('PLAN-PROMISE'));
  assert.ok(r2.includes('breaks what the approved plan promised'));
  assert.ok(r2.includes('noted:'));
});
test('suggestions from every round are collected once into notes',async()=>{
  const {result}=await run({...base,maxCycles:3},replies({reviews:[
    review({allGreen:false,exitCode:1,failures:['t'],blockingFindings:['b'],suggestions:['noted: a']}),
    review({suggestions:['noted: a','noted: b']})]}));
  assert.equal(result.status,'GREEN');
  assert.deepEqual(result.notes,['noted: a','noted: b']);
  assert.match(result.guidance,/noted, not built: show these to the owner/);
  const none=await run(base,replies());
  assert.deepEqual(none.result.notes,[]);
  assert.ok(!none.result.guidance.includes('noted, not built'));
});
test('without quickTestCmd the run is as before: full suite in the review, no final-tests',async()=>{
  const {result,calls}=await run(base,replies());
  assert.equal(result.status,'GREEN');
  assert.match(prompt(calls,'review:c1'),/Run `npm run full`/);
  assert.ok(!calls.some(c=>c.label==='final-tests'));
  assert.equal(result.fullSuiteRan,false);
});
test('round 2 keeps the full first-review scope when no reviewer has completed yet',async()=>{
  const {calls}=await run({...base,maxCycles:3},replies({reviews:[review({allGreen:false,exitCode:1,failures:['t'],ranChecker:false,checkerUsed:'',blockingFindings:[]}),review()]}));
  assert.ok(!prompt(calls,'review:c2').includes('ROUND'));
});
test('a regression in the full-suite retry halts instead of cycling',async()=>{
  const {result}=await run({...base,quickTestCmd:'npm run fast',maxCycles:3},replies({
    finals:[{exitCode:1,failures:['A'],summary:'a'},{exitCode:1,failures:['B'],summary:'b'}]}));
  assert.equal(result.status,'HALT_REGRESSION');
  assert.deepEqual(result.report.failures,['B']);
});
