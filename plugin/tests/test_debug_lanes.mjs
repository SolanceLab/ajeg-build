// build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
const AsyncFunction=Object.getPrototypeOf(async function(){}).constructor;
async function run(args,size) {
  const source=await readFile(new URL('../workflows/debug.js',import.meta.url),'utf8');
  const workflows=[];
  const result=await new AsyncFunction('args','agent','phase','log','workflow',source.replace('export const meta','const meta'))(
    args,async(prompt,options)=>{
      const l=options.label;
      if(l==='debug:settings') return {ok:true,config:{_repo:'/repo',_workspace:'/repo',_decisions:null,_tagTeam:'/p/workflows/tag-team.js'}};
      if(l==='understand') return {reproduced:true,caused_by_our_change:false,root_cause:'cause',evidence:'e',product_purpose:'p',part_job:'j',change_being_made:'c',fixed_looks_like:'f'};
      if(l==='plan') return {needs_new_machinery:false,size,chosen:'fix',steps:['s'],touches:'t',could_break:'b',moves:'m'};
      if(l==='check') return {ranChecker:true,checkerUsed:'codex',verdict:'approve',reasons:'ok'};
      return null;
    },()=>{},()=>{},async(ref,a)=>{workflows.push({ref,a});return {ok:true}});
  return {result,workflows};
}
const base={repo:'/repo',symptom:'bug',project:'demo',topic:'route'};
test('an approved plan without build:true is returned, never built',async()=>{
  const {result,workflows}=await run(base,'medium');
  assert.equal(result.status,'READY_TO_BUILD');
  assert.equal(result.size,'medium');
  assert.ok(result.pinnedPlan.includes('FIX (medium)'));
  assert.equal(workflows.length,0);
});
test('build:true on a medium fix runs tag-team with quickTestCmd and no test edits by default',async()=>{
  const {result,workflows}=await run({...base,build:true,testCmd:'make t',quickTestCmd:'make q'},'medium');
  assert.equal(result.status,'FIXED_GREEN');
  assert.equal(workflows.length,1);
  assert.equal(workflows[0].a.quickTestCmd,'make q');
  assert.equal(workflows[0].a.allowTestEdits,false);
  const edits=await run({...base,build:true,allowTestEdits:true},'big');
  assert.equal(edits.workflows[0].a.allowTestEdits,true);
});
test('build:true on a small fix is ignored: ready to build directly',async()=>{
  const {result,workflows}=await run({...base,build:true},'small');
  assert.equal(result.status,'READY_TO_BUILD');
  assert.match(result.next,/build:true was ignored because the fix is small/);
  assert.equal(workflows.length,0);
});
