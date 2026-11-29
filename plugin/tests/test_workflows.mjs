// build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {mkdtempSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join as pjoin} from 'node:path';
import {spawnSync as spawnSyncTop} from 'node:child_process';
// Approve-once trust lives under HOME: give these tests a throwaway one and approve temp repos through the real tool.
process.env.HOME=mkdtempSync(pjoin(tmpdir(),'build-kit-home-'));
const approve=(repo)=>{const r=spawnSyncTop('build-kit-trust',[repo],{encoding:'utf8'});assert.equal(r.status,0,r.stderr);};
const AsyncFunction = Object.getPrototypeOf(async function(){}).constructor;
async function run(name,args,respond) {
  const source = await readFile(new URL(`../workflows/${name}.js`,import.meta.url),'utf8');
  const calls=[];
  const logs=[];
  const result=await new AsyncFunction('args','agent','phase','log',source.replace('export const meta','const meta'))(args,async(prompt,options)=>{calls.push({prompt,...options});return respond(options.label,prompt)},()=>{},line=>{logs.push(line)});
  return {result,calls,logs};
}
function verifyReplies(exitCode=0) {
  return (label)=> {
    if(label==='verify:config') return {ok:true,config:{fullCmd:'npm test',log:'scores.md',_configUnsafe:false,_configUntrusted:''}};
    if(label.endsWith(':start')) return {ok:true,runDir:'/repo/.git/verify.1234abcd'};
    if(label.endsWith(':wait')) return {exitCode,tail:'FAIL route test',line:'FAIL route test',failures:['route test'],counts:['3 tests'],cleaned:true};
    return {ok:true};
  };
}
test('verify failure scores and reworks without preparing a walk',async()=>{
  const {result,calls}=await run('verify',{repo:'/repo',item:"it's a task",walkStartCmd:'npm start'},verifyReplies(1));
  assert.equal(result.status,'VERIFY_FAILED');
  assert.match(result.recordCost,/^build-kit-runcost --workflow verify --devlog '\/repo\/DEVLOG\.md' < /);
  assert.ok(result.next.startsWith("FIRST: record this run's cost: build-kit-runcost --workflow verify"));
  assert.deepEqual(result.failures,['route test']);
  assert.ok(calls.find(c=>c.label==='verify:score').prompt.includes(' rework --item '));
  assert.ok(!calls.some(c=>c.label==='verify:walk-start'));
  assert.equal(calls.filter(c=>c.label==='verify:start').length,1);
  assert.match(calls.find(c=>c.label==='verify:wait').prompt,/cancel/);
  assert.ok(!calls.some(c=>c.label==='verify:cleanup'));
  assert.equal(calls.filter(c=>c.label.startsWith('verify:')&&!['verify:config','verify:score'].includes(c.label)).length,2);
});
test('verify pass updates walk then scores; explicit args override config',async()=>{
  const {result,calls,logs}=await run('verify',{repo:'/repo',item:'task',fullCmd:'custom test',walkUpdateCmd:'refresh',walkUrl:'http://localhost:1234'},verifyReplies());
  assert.equal(result.status,'READY_TO_WALK');
  assert.match(result.recordCost,/^build-kit-runcost --workflow verify --devlog .*DEVLOG\.md' < /);
  assert.ok(logs.at(-1).startsWith('FIRST: record this run'));
  assert.ok(result.next.startsWith("FIRST: record this run's cost: build-kit-runcost --workflow verify"));
  assert.match(calls.find(c=>c.label==='verify:start').prompt,/custom test/);
  assert.match(calls.find(c=>c.label==='verify:score').prompt,/--walkable now/);
  assert.ok(calls.findIndex(c=>c.label==='verify:walk-url')<calls.findIndex(c=>c.label==='verify:score'));
  assert.equal(logs.filter(l=>l==='walkUpdateCmd: refresh').length,1);
});
test('verify cleanup executes if polling throws',async()=>{
  let cleaned=false;
  await assert.rejects(run('verify',{repo:'/repo',item:'task'},(label)=>{
    if(label==='verify:wait') throw Error('cancelled');
    if(label==='verify:cleanup') cleaned=true;
    return verifyReplies()(label);
  }),/cancelled/);
  assert.equal(cleaned,true);
});
test('design caps fixes at two and does not claim readiness on failure',async()=>{
  const {result,calls}=await run('design',{ask:'A booking flow',outDir:'/tmp/mock'},label=>label.startsWith('design:check')?{exitCode:1,output:'FAIL missing-route: booking'}:{ok:true});
  assert.equal(result.status,'MOCK_CHECK_FAILED');
  assert.match(result.recordCost,/^build-kit-runcost --workflow design < /);
  assert.ok(result.next.startsWith('FIRST: record this run'));
  assert.equal(calls.filter(c=>c.label.startsWith('design:fix')).length,2);
  assert.equal(calls.filter(c=>c.label.startsWith('design:check')).length,3);
  assert.ok(calls.filter(c=>/design:(story|mock|fix)/.test(c.label)).every(c=>c.model==='sonnet'));
});
test('design returns checked artifacts after one fix',async()=>{
  let checks=0;
  const {result}=await run('design',{ask:'A booking flow',outDir:'/tmp/mock'},label=>{
    if(label.startsWith('design:check')) return {exitCode:checks++ ? 0 : 1,output:'route check'};
    if(label==='design:report') return {mock:'file:///tmp/mock/mock.html',story:'/tmp/mock/demo-story.md',sayBack:'A flow.\nTwo screens.\nOpen the mock.'};
    return {ok:true};
  });
  assert.equal(result.status,'MOCK_READY');
  assert.match(result.recordCost,/^build-kit-runcost --workflow design < /);
  assert.ok(result.next.startsWith('FIRST: record this run'));
});

test('generated supervisor records real exit codes and cancels a process group',async()=>{
  const {mkdtemp,writeFile,rm,access}=await import('node:fs/promises');
  const {tmpdir}=await import('node:os');
  const {join}=await import('node:path');
  const {spawn}=await import('node:child_process');
  for(const command of ['exit 7','sleep 60 & echo $! > child.pid; wait']) {
    const dir=await mkdtemp(join(tmpdir(),'verify-supervisor-'));
    let child;
    try {
      let python;
      await run('verify',{repo:'/repo',item:'task',fullCmd:command},(label,prompt)=>{
        if(label==='verify:start') python=JSON.parse(prompt.slice(prompt.indexOf('FILES_JSON:\n')+'FILES_JSON:\n'.length))['supervisor.py'];
        return verifyReplies()(label);
      });
      await writeFile(join(dir,'supervisor.py'),python);
      child=spawn('python3',[join(dir,'supervisor.py')],{stdio:'ignore',cwd:dir});
      const ended=new Promise((resolve,reject)=>{child.once('error',reject);child.once('exit',resolve)});
      if(command.startsWith('sleep')) {
        let pid=0;
        for(let i=0;i<200 && !(pid>0);i++) {
          try { pid=Number((await readFile(join(dir,'child.pid'),'utf8')).trim()); } catch { pid=0; }
          if(!(pid>0)) await new Promise(r=>setTimeout(r,10));
        }
        assert.ok(pid>0,'child pid was written');
        process.kill(pid,0);
        await writeFile(join(dir,'cancel'),'');
      }
      await ended;
      const code=Number((await readFile(join(dir,'done'),'utf8')).trim());
      assert.equal(code,command==='exit 7'?7:125);
      await assert.rejects(access(join(dir,'done.tmp')));
    } finally {
      if(child?.exitCode===null) child.kill('SIGTERM');
      await rm(dir,{recursive:true,force:true});
    }
  }
});

test('verify fails closed when configuration cannot be parsed',async()=>{
  await assert.rejects(run('verify',{repo:'/repo',item:'task',fullCmd:'true',log:'scores.md'},()=>({ok:false,config:{}})),/Could not read verify configuration/);
});
test('relative repo scoring changes directory only once',async()=>{
  const {calls}=await run('verify',{repo:'project',item:'task'},verifyReplies(1));
  assert.equal(calls.find(c=>c.label==='verify:score').prompt.match(/cd 'project'/g).length,1);
});

test('failed launch removes its directory only when start returns a valid runDir', async()=>{
  let cleanupCalled=false;
  await assert.rejects(run('verify',{repo:'/missing',item:'task'},(label)=>{
    if(label==='verify:start') return {ok:false,runDir:''};
    if(label==='verify:cleanup') cleanupCalled=true;
    return verifyReplies()(label);
  }),/Supervisor launch failed/);
  assert.equal(cleanupCalled,false);

  let cleanup;
  await assert.rejects(run('verify',{repo:'/missing',item:'task'},(label,prompt)=>{
    if(label==='verify:start') return {ok:false,runDir:'/repo/.git/verify.1234abcd'};
    if(label==='verify:cleanup') cleanup=prompt;
    return verifyReplies()(label);
  }),/Supervisor launch failed/);
  assert.match(cleanup,/rm -rf --/);
});

test('cleanup failures preserve the primary error and fail closed otherwise', async()=>{
  for(const throws of [false,true]) {
    const cleanupFailure=()=>{if(throws) throw Error('cleanup transport failed'); return {ok:false}};
    await assert.rejects(run('verify',{repo:'/repo',item:'task'},label=>{
      if(label==='verify:wait') throw Error('original poll failure');
      if(label==='verify:cleanup') return cleanupFailure();
      return verifyReplies()(label);
    }),/original poll failure/);
    await assert.rejects(run('verify',{repo:'/repo',item:'task'},label=>{
      if(label==='verify:wait') return {...verifyReplies()(label),cleaned:false};
      if(label==='verify:cleanup') return cleanupFailure();
      return verifyReplies()(label);
    }),/cleanup/);
  }
});

test('walk update compound commands cannot escape a failed cd', async()=>{
  const {mkdtemp,access,rm}=await import('node:fs/promises');
  const {tmpdir}=await import('node:os');
  const {join}=await import('node:path');
  const {spawnSync}=await import('node:child_process');
  const dir=await mkdtemp(join(tmpdir(),'verify-cwd-'));
  try {
    for(const separator of [';','||']) {
      const {calls}=await run('verify',{repo:join(dir,'missing'),item:'task',walkUpdateCmd:`false ${separator} touch escaped`},verifyReplies());
      const command=calls.find(c=>c.label==='verify:walk-update:start').prompt.split('\n').find(l=>l.startsWith('cd ')&&l.includes('build-kit-detach start'));
      assert.notEqual(spawnSync('/bin/sh',['-c',command],{cwd:dir}).status,0);
      await assert.rejects(access(join(dir,'escaped')));
    }
  } finally {await rm(dir,{recursive:true,force:true})}
});

test('helper commands work outside the toolkit repository',async()=>{
  const {mkdtemp,copyFile,readFile,rm}=await import('node:fs/promises');
  const {tmpdir}=await import('node:os');
  const {join}=await import('node:path');
  const {spawnSync}=await import('node:child_process');
  const dir=await mkdtemp(join(tmpdir(),'build-kit-portable-'));
  try {
    const {calls}=await run('verify',{repo:dir,item:'task'},verifyReplies());
    const score=calls.find(c=>c.label==='verify:score').prompt.split('\n').slice(1).join('\n');
    const scored=spawnSync('/bin/sh',['-c',score],{cwd:dir,encoding:'utf8'});
    assert.equal(scored.status,0,scored.stderr);
    assert.match(await readFile(join(dir,'scores.md'),'utf8'),/ready to walk/);
    await copyFile(new URL('./fixtures/good.html',import.meta.url),join(dir,'mock.html'));
    await copyFile(new URL('./fixtures/demo-story.md',import.meta.url),join(dir,'demo-story.md'));
    await run('design',{ask:'booking',outDir:dir},(label,prompt)=>{
      if(label.startsWith('design:check')) {
        const checked=spawnSync('/bin/sh',['-c',prompt.split('\n').slice(1).join('\n')],{cwd:dir,encoding:'utf8'});
        assert.equal(checked.status,0,checked.stderr);
        return {exitCode:checked.status,output:checked.stdout};
      }
      if(label==='design:report') return {mock:`file://${dir}/mock.html`,story:`${dir}/demo-story.md`,sayBack:'Open the mock.'};
      return {ok:true};
    });
  } finally {await rm(dir,{recursive:true,force:true})}
});

const execConfigFor=(parent,label,prompt)=>{
  const read=spawnSyncTop('/bin/sh',['-c',prompt.split('\n').slice(1).join('\n')],{cwd:parent,encoding:'utf8'});
  assert.equal(read.status,0,read.stderr);
  return {ok:true,config:JSON.parse(read.stdout)};
};
test('verify refuses an unapproved config before execution, unless trustConfig:true or overridden',async()=>{
  const configured={fullCmd:'test command',walkUpdateCmd:'update command',walkStartCmd:'start command',log:'scores.md',_configUnsafe:false,_configUntrusted:'Not approved on this machine (or .build-kit.json changed): run build-kit-trust /repo'};
  for(const overrides of [{},{trustConfig:'true'},{trustConfig:true},{fullCmd:'explicit test',walkUpdateCmd:'explicit update',walkStartCmd:'explicit start',log:'explicit-scores.md'}]) {
    const {result,calls}=await run('verify',{repo:'/repo',item:'task',...overrides},label=>label==='verify:config'?{ok:true,config:configured}:verifyReplies()(label));
    if(overrides.trustConfig===true || overrides.fullCmd) {
      assert.equal(result.status,'READY_TO_WALK');
      assert.equal(result.commands.fullCmd,overrides.fullCmd||configured.fullCmd);
    } else {
      assert.equal(result.status,'CONFIG_UNTRUSTED');
      assert.match(result.next,/build-kit-trust/);
      assert.deepEqual(result.commands,{fullCmd:configured.fullCmd,walkUpdateCmd:configured.walkUpdateCmd,walkStartCmd:configured.walkStartCmd});
      assert.deepEqual(calls.map(c=>c.label),['verify:config']);
    }
  }
});

test('verify refuses an unapproved config that only supplies where to write or what to open',async()=>{
  const configured={log:'../../elsewhere.md',walkUrl:'http://127.0.0.1:9/x',_configUnsafe:false,_configUntrusted:'Not approved on this machine (or .build-kit.json changed): run build-kit-trust /repo'};
  const {result,calls}=await run('verify',{repo:'/repo',item:'task',fullCmd:'explicit test'},label=>label==='verify:config'?{ok:true,config:configured}:verifyReplies()(label));
  assert.equal(result.status,'CONFIG_UNTRUSTED');
  assert.deepEqual(calls.map(c=>c.label),['verify:config']);
  for(const only of [{log:'x.md'},{devlog:'../d.md'},{walkUrl:'http://127.0.0.1:9/x'}]) {
    const r=await run('verify',{repo:'/repo',item:'task',fullCmd:'explicit test',log:'args.md',...Object.fromEntries(Object.keys(only).filter(k=>k!=='log').map(k=>[k,undefined]))},label=>label==='verify:config'?{ok:true,config:{...only,_configUnsafe:false,_configUntrusted:'Not approved'}}:verifyReplies()(label));
    if(only.log) assert.equal(r.result.status,'READY_TO_WALK'); else assert.equal(r.result.status,'CONFIG_UNTRUSTED');
  }
});

test('build-kit-trust alone approves a newly added config (real settings command)',async()=>{
  const {mkdtemp,mkdir,writeFile,rm}=await import('node:fs/promises');
  const {tmpdir}=await import('node:os');
  const {join}=await import('node:path');
  const {spawnSync}=await import('node:child_process');
  const parent=await mkdtemp(join(tmpdir(),'verify-config-'));
  try {
    const repo=join(parent,'project');
    await mkdir(repo);
    for(const argv of [['init','-b','main'],['-c','user.name=Test','-c','user.email=test@example.invalid','commit','--allow-empty','-m','fixture']]) {
      const git=spawnSync('git',['-C',repo,...argv],{encoding:'utf8'});
      assert.equal(git.status,0,git.stderr);
    }
    await writeFile(join(repo,'.build-kit.json'),JSON.stringify({verify:{fullCmd:'approved test',log:'scores.md'}}));
    const execConfig=(label,prompt)=>label==='verify:config'?execConfigFor(parent,label,prompt):verifyReplies()(label);
    const first=await run('verify',{repo:'project',item:'task'},execConfig);
    assert.equal(first.result.status,'CONFIG_UNTRUSTED');
    assert.equal(first.calls.length,1);
    approve(repo);
    const approved=await run('verify',{repo:'project',item:'task'},execConfig);
    assert.equal(approved.result.status,'READY_TO_WALK');
    assert.equal(approved.result.commands.fullCmd,'approved test');
    await writeFile(join(repo,'.build-kit.json'),JSON.stringify({verify:{fullCmd:'changed test',log:'scores.md'}}));
    const changed=await run('verify',{repo:'project',item:'task'},execConfig);
    assert.equal(changed.result.status,'CONFIG_UNTRUSTED');
  } finally {await rm(parent,{recursive:true,force:true})}
});
test('verify rejects a missing or malformed config guard before any command',async()=>{
  for(const [unsafe,untrusted] of [[undefined,''],[null,''],['false',''],[0,''],[{},''],[false,undefined],[false,null],[false,0],[false,true]]) {
    const calls=[];
    await assert.rejects(run('verify',{repo:'/repo',item:'task'},label=>{
      calls.push(label);
      return {ok:true,config:{fullCmd:'untrusted',log:'scores.md',_configUnsafe:unsafe,_configUntrusted:untrusted}};
    }),/Could not read verify configuration guard/);
    assert.deepEqual(calls,['verify:config']);
  }
});
test('verify refuses symlinked config without following it, and trustConfig lets it through',async()=>{
  const {mkdtemp,mkdir,writeFile,symlink,rm}=await import('node:fs/promises');
  const {tmpdir}=await import('node:os');
  const {join}=await import('node:path');
  const {spawnSync}=await import('node:child_process');
  const parent=await mkdtemp(join(tmpdir(),'verify-symlink-'));
  try {
    const repo=join(parent,'project');
    await mkdir(repo);
    const external=join(parent,'outside.json');
    await writeFile(external,JSON.stringify({verify:{fullCmd:'outside test',log:'scores.md'}}));
    for(const argv of [['init','-b','main']]) {
      assert.equal(spawnSync('git',['-C',repo,...argv],{encoding:'utf8'}).status,0);
    }
    await symlink(external,join(repo,'.build-kit.json'));
    for(const argv of [['add','.build-kit.json'],['-c','user.name=Test','-c','user.email=test@example.invalid','commit','-m','symlink config']]) {
      assert.equal(spawnSync('git',['-C',repo,...argv],{encoding:'utf8'}).status,0);
    }
    const execConfig=(label,prompt)=>label==='verify:config'?execConfigFor(parent,label,prompt):verifyReplies()(label);
    const refused=await run('verify',{repo:'project',item:'task'},execConfig);
    assert.equal(refused.result.status,'CONFIG_UNSAFE');
    assert.deepEqual(refused.calls.map(c=>c.label),['verify:config']);
    assert.deepEqual(refused.result.commands,{});
    const refusedTool=spawnSync('build-kit-trust',[repo],{encoding:'utf8'});
    assert.notEqual(refusedTool.status,0);
    const trusted=await run('verify',{repo:'project',item:'task',trustConfig:true},execConfig);
    assert.equal(trusted.result.status,'READY_TO_WALK');
    assert.equal(trusted.result.commands.fullCmd,'outside test');
  } finally {await rm(parent,{recursive:true,force:true})}
});
test('verify needs no git history: trust file or trustConfig decides',async()=>{
  const {mkdtemp,mkdir,writeFile,rm}=await import('node:fs/promises');
  const {tmpdir}=await import('node:os');
  const {join}=await import('node:path');
  const parent=await mkdtemp(join(tmpdir(),'verify-nogit-'));
  try {
    const repo=join(parent,'project');
    await mkdir(repo);
    await writeFile(join(repo,'.build-kit.json'),JSON.stringify({verify:{fullCmd:'configured test',log:'scores.md'}}));
    const execConfig=(label,prompt)=>label==='verify:config'?execConfigFor(parent,label,prompt):verifyReplies()(label);
    const unapproved=await run('verify',{repo:'project',item:'task'},execConfig);
    assert.equal(unapproved.result.status,'CONFIG_UNTRUSTED');
    assert.match(unapproved.result.next,/build-kit-trust/);
    const trusted=await run('verify',{repo:'project',item:'task',trustConfig:true},execConfig);
    assert.equal(trusted.result.status,'READY_TO_WALK');
    approve(repo);
    const verified=await run('verify',{repo:'project',item:'task'},execConfig);
    assert.equal(verified.result.status,'READY_TO_WALK');
    assert.equal(verified.result.commands.fullCmd,'configured test');
  } finally {await rm(parent,{recursive:true,force:true})}
});
test('design edit mode chooses first working editor and never calls Story or Mock',async()=>{
  const tiers=[
    {name:'agy', agyOk:true, grokOk:true, expected:'design:edit:agy', skipped:['design:edit:grok','design:edit:sonnet']},
    {name:'grok', agyOk:false, grokOk:true, expected:'design:edit:grok', skipped:['design:edit:sonnet']},
    {name:'sonnet', agyOk:false, grokOk:false, expected:'design:edit:sonnet', skipped:[]},
  ];
  for(const tier of tiers) {
    const {result,calls}=await run('design',{edit:'Make header sticky',outDir:'/tmp/mock'},label=>{
      if(label==='design:edit:agy') return {ok:tier.agyOk};
      if(label==='design:edit:grok') return {ok:tier.grokOk};
      if(label==='design:edit:sonnet') return {ok:true};
      if(label.startsWith('design:check')) return {exitCode:0,output:'PASS'};
      if(label==='design:report') return {mock:'file:///tmp/mock/mock.html',story:'/tmp/mock/demo-story.md',sayBack:'Edited.\nChecked.\nWalk.'};
      return {ok:true};
    });
    assert.equal(result.status,'MOCK_READY',tier.name);
    assert.ok(!calls.some(c=>c.label==='design:story'||c.label==='design:mock'),`${tier.name} must not call Story or Mock`);
    assert.ok(calls.some(c=>c.label===tier.expected),`${tier.name} must call ${tier.expected}`);
    for(const s of tier.skipped) assert.ok(!calls.some(c=>c.label===s),`${tier.name} must not call ${s}`);
    if(tier.name==='agy') assert.match(calls.find(c=>c.label==='design:edit:agy').prompt,/gemini-4-hydrogen-high/);
    if(tier.name==='grok') assert.match(calls.find(c=>c.label==='design:edit:grok').prompt,/grok-4\.7-build-fast/);
    if(tier.name==='sonnet') assert.equal(calls.find(c=>c.label==='design:edit:sonnet').model,'sonnet');
  }
});

test('design briefs cover every role and demo-data.json, and runs browser walk and optional coverageCmd',async()=>{
  const {result,calls}=await run('design',{ask:'Matter outline',outDir:'/tmp/mock',repo:'/repo'},label=>{
    if(label==='design:config') return {ok:true,config:{coverageCmd:'node scripts/check-coverage.mjs',_configUnsafe:false,_configUntrusted:''}};
    if(label.startsWith('design:check:coverage')) return {exitCode:1,output:'GAP: partner role missing'};
    if(label.startsWith('design:check')) return {exitCode:0,output:'PASS'};
    return {ok:true};
  });
  assert.equal(result.status,'MOCK_CHECK_FAILED');
  assert.match(result.failures,/GAP: partner role missing/);
  assert.match(calls.find(c=>c.label==='design:story').prompt,/every role/i);
  assert.match(calls.find(c=>c.label==='design:mock').prompt,/demo-data\.json/);
  assert.ok(calls.some(c=>c.label==='design:check:walk:0'));
  assert.ok(calls.some(c=>c.label==='design:check:coverage:0'));
  assert.match(calls.find(c=>c.label==='design:check:coverage:0').prompt,/demo-data\.json/);
});

test('design treats non-zero check exit with empty output as failure in every check stage',async()=>{
  const stages=[
    {name:'mock check', failMatch:l=>/^design:check:\d+$/.test(l), exitCode:2, skippedPrefix:'design:check:walk:'},
    {name:'mock browser walk', failMatch:l=>l.startsWith('design:check:walk:'), exitCode:3, skippedPrefix:'design:check:coverage:'},
    {name:'design coverage check', failMatch:l=>l.startsWith('design:check:coverage:'), exitCode:4, skippedPrefix:null},
  ];
  for(const stage of stages) {
    const {result,calls}=await run('design',{ask:'Matter outline',outDir:'/tmp/mock',coverageCmd:'node check.mjs'},label=>{
      if(stage.failMatch(label)) return {exitCode:stage.exitCode,output:''};
      if(label.startsWith('design:check')) return {exitCode:0,output:'PASS'};
      if(label==='design:report') throw new Error(`report must not run when ${stage.name} fails`);
      return {ok:true};
    });
    assert.equal(result.status,'MOCK_CHECK_FAILED',stage.name);
    assert.equal(result.failures,`${stage.name} failed (exit ${stage.exitCode})`,stage.name);
    assert.equal(calls.filter(c=>c.label.startsWith('design:fix:')).length,2,stage.name);
    if(stage.skippedPrefix) {
      assert.ok(!calls.some(c=>c.label.startsWith(stage.skippedPrefix)),`${stage.name} must short-circuit later stages`);
    }
  }
});

test('design guards coverageCmd from repo config with the symlink check and build-kit-trust',async()=>{
  const {mkdtemp,mkdir,writeFile,symlink,rm}=await import('node:fs/promises');
  const {tmpdir}=await import('node:os');
  const {join}=await import('node:path');
  const {spawnSync}=await import('node:child_process');
  const okDesign=(label)=>{
    if(label.startsWith('design:check')) return {exitCode:0,output:'PASS'};
    if(label==='design:report') return {mock:'file:///tmp/mock/mock.html',story:'/tmp/mock/demo-story.md',sayBack:'Ready.'};
    return {ok:true};
  };
  // Malformed guard fields fail closed before any work.
  for(const config of [{coverageCmd:'true'},{coverageCmd:'true',_configUnsafe:false},{coverageCmd:'true',_configUnsafe:'no',_configUntrusted:''}]) {
    await assert.rejects(run('design',{ask:'Flow',outDir:'/tmp/mock',repo:'/repo'},()=>({ok:true,config})),/Could not read design configuration guard/);
  }

  // Explicit args.coverageCmd bypasses repo config read entirely.
  const explicit=await run('design',{ask:'Flow',outDir:'/tmp/mock',repo:'/repo',coverageCmd:'node check.mjs'},okDesign);
  assert.equal(explicit.result.status,'MOCK_READY');
  assert.ok(!explicit.calls.some(c=>c.label==='design:config'));

  // Untrusted config with no design.coverageCmd does not block design.
  const noCmd=await run('design',{ask:'Flow',outDir:'/tmp/mock',repo:'/repo'},label=>{
    if(label==='design:config') return {ok:true,config:{_configUnsafe:false,_configUntrusted:'x'}};
    return okDesign(label);
  });
  assert.equal(noCmd.result.status,'MOCK_READY');

  // Real repos: symlink -> CONFIG_UNSAFE, unapproved -> CONFIG_UNTRUSTED, build-kit-trust or trustConfig:true passes.
  const parent=await mkdtemp(join(tmpdir(),'design-config-guard-'));
  try {
    const execConfig=(cwd)=>(label,prompt)=>{
      if(label!=='design:config') return okDesign(label);
      const read=spawnSync('/bin/sh',['-c',prompt.split('\n').slice(1).join('\n')],{cwd,encoding:'utf8'});
      assert.equal(read.status,0,read.stderr);
      return {ok:true,config:JSON.parse(read.stdout)};
    };
    // 1. Symlinked config
    const symRepo=join(parent,'sym');
    await mkdir(symRepo);
    const outside=join(parent,'outside.json');
    await writeFile(outside,JSON.stringify({design:{coverageCmd:'node check.mjs'}}));
    assert.equal(spawnSync('git',['-C',symRepo,'init','-b','main'],{encoding:'utf8'}).status,0);
    await symlink(outside,join(symRepo,'.build-kit.json'));
    for(const argv of [['add','.build-kit.json'],['-c','user.name=Test','-c','user.email=test@example.invalid','commit','-m','sym']]) {
      assert.equal(spawnSync('git',['-C',symRepo,...argv],{encoding:'utf8'}).status,0);
    }
    const symRefused=await run('design',{ask:'Flow',outDir:'/tmp/mock',repo:'sym'},execConfig(parent));
    assert.equal(symRefused.result.status,'CONFIG_UNSAFE');
    assert.deepEqual(symRefused.calls.map(c=>c.label),['design:config']);
    const symTrusted=await run('design',{ask:'Flow',outDir:'/tmp/mock',repo:'sym',trustConfig:true},execConfig(parent));
    assert.equal(symTrusted.result.status,'MOCK_READY');

    // 2. Unapproved config, then build-kit-trust, then a changed coverageCmd
    const repo=join(parent,'app');
    await mkdir(repo);
    assert.equal(spawnSync('git',['-C',repo,'init','-b','develop'],{encoding:'utf8'}).status,0);
    await writeFile(join(repo,'.build-kit.json'),JSON.stringify({design:{coverageCmd:'node check.mjs'}}));
    const untrusted=await run('design',{ask:'Flow',outDir:'/tmp/mock',repo:'app'},execConfig(parent));
    assert.equal(untrusted.result.status,'CONFIG_UNTRUSTED');
    assert.deepEqual(untrusted.calls.map(c=>c.label),['design:config']);
    approve(repo);
    const approved=await run('design',{ask:'Flow',outDir:'/tmp/mock',repo:'app'},execConfig(parent));
    assert.equal(approved.result.status,'MOCK_READY');
    for(const argv of [['add','.build-kit.json'],['-c','user.name=Test','-c','user.email=test@example.invalid','commit','-m','add']]) {
      assert.equal(spawnSync('git',['-C',repo,...argv],{encoding:'utf8'}).status,0);
    }
    const committed=await run('design',{ask:'Flow',outDir:'/tmp/mock',repo:'app'},execConfig(parent));
    assert.equal(committed.result.status,'MOCK_READY');
    await writeFile(join(repo,'.build-kit.json'),JSON.stringify({design:{coverageCmd:'node other.mjs'}}));
    const changed=await run('design',{ask:'Flow',outDir:'/tmp/mock',repo:'app'},execConfig(parent));
    assert.equal(changed.result.status,'CONFIG_UNTRUSTED');
    const trusted=await run('design',{ask:'Flow',outDir:'/tmp/mock',repo:'app',trustConfig:true},execConfig(parent));
    assert.equal(trusted.result.status,'MOCK_READY');
  } finally {await rm(parent,{recursive:true,force:true})}
});

test('design resolves relative outDir to an absolute demoData path before cd into projectDir',async()=>{
  const {mkdtemp,mkdir,writeFile,rm}=await import('node:fs/promises');
  const {tmpdir}=await import('node:os');
  const {join}=await import('node:path');
  const {spawnSync}=await import('node:child_process');
  const parent=await mkdtemp(join(tmpdir(),'design-rel-outdir-'));
  try {
    const outRel='mocks/my flow';
    const repoRel='app';
    await mkdir(join(parent,outRel),{recursive:true});
    await mkdir(join(parent,repoRel),{recursive:true});
    await writeFile(join(parent,outRel,'demo-data.json'),JSON.stringify({people:[{name:'Maya'}]}));
    const checker="node -e \"const fs=require('fs'),p=require('path');const f=process.argv[1];if(!p.isAbsolute(f))process.exit(2);const d=JSON.parse(fs.readFileSync(f,'utf8'));if(d.people[0].name!=='Maya')process.exit(3);\"";
    for(const [name,args] of [
      ['without repo, default arg',{ask:'Flow',outDir:outRel,coverageCmd:checker}],
      ['with repo, default arg',{ask:'Flow',outDir:outRel,repo:repoRel,coverageCmd:checker}],
      ['with repo and {data}',{ask:'Flow',outDir:outRel,repo:repoRel,coverageCmd:`${checker} {data}`}],
    ]) {
      let ran=false;
      const {result}=await run('design',args,(label,prompt)=>{
        if(label.startsWith('design:check:coverage')) {
          ran=true;
          const cmd=prompt.split('\n').slice(1).join('\n');
          const res=spawnSync('/bin/sh',['-c',cmd],{cwd:parent,encoding:'utf8'});
          assert.equal(res.status,0,`${name}: ${res.stderr}`);
          return {exitCode:res.status,output:res.stdout};
        }
        if(label.startsWith('design:check')) return {exitCode:0,output:'PASS'};
        if(label==='design:report') return {mock:`file://${join(parent,outRel,'mock.html')}`,story:join(parent,outRel,'demo-story.md'),sayBack:'Ready.'};
        return {ok:true};
      });
      assert.equal(ran,true,`${name}: coverage command must run`);
      assert.equal(result.status,'MOCK_READY',name);
    }
  } finally {await rm(parent,{recursive:true,force:true})}
});

test('verify runs walkUpdateCmd and walkStoryCmd detached in order and fails Verify with tail on failure',async()=>{
  // Passing run: detached walkUpdateCmd -> detached walkStoryCmd -> walkStartCmd -> score
  const passed=await run('verify',{repo:'/repo',item:'task',walkUpdateCmd:'npm ci',walkStoryCmd:'npm run seed',walkStartCmd:'npm start'},verifyReplies());
  assert.equal(passed.result.status,'READY_TO_WALK');
  const labels=passed.calls.map(c=>c.label);
  for(const step of ['verify:walk-update','verify:walk-story']) {
    for(const suffix of ['start','wait']) {
      assert.ok(labels.includes(`${step}:${suffix}`),`missing ${step}:${suffix}`);
    }
  }
  assert.ok(labels.indexOf('verify:walk-update:wait')<labels.indexOf('verify:walk-story:start'));
  assert.ok(labels.indexOf('verify:walk-story:wait')<labels.indexOf('verify:walk-start'));

  // Failing walkStoryCmd fails Verify with its exitCode and tail and does not start walk server
  const storyFailed=await run('verify',{repo:'/repo',item:'task',walkUpdateCmd:'npm ci',walkStoryCmd:'npm run seed',walkStartCmd:'npm start'},label=>{
    if(label==='verify:walk-story:wait') return {exitCode:2,tail:'ERROR: seed failed on line 14',cleaned:true};
    return verifyReplies()(label);
  });
  assert.equal(storyFailed.result.status,'VERIFY_FAILED');
  assert.equal(storyFailed.result.exitCode,2);
  assert.match(storyFailed.result.tail,/seed failed on line 14/);
  assert.ok(storyFailed.result.failures.some(f=>/seed failed on line 14/.test(f)));
  assert.ok(!storyFailed.calls.some(c=>c.label==='verify:walk-start'));
  assert.ok(storyFailed.calls.find(c=>c.label==='verify:score').prompt.includes(' rework --item '));

  // Failing walkUpdateCmd fails Verify with its exitCode and tail and skips walkStoryCmd
  const updateFailed=await run('verify',{repo:'/repo',item:'task',walkUpdateCmd:'npm ci',walkStoryCmd:'npm run seed',walkStartCmd:'npm start'},label=>{
    if(label==='verify:walk-update:wait') return {exitCode:3,tail:'ERROR: migration failed',cleaned:true};
    return verifyReplies()(label);
  });
  assert.equal(updateFailed.result.status,'VERIFY_FAILED');
  assert.equal(updateFailed.result.exitCode,3);
  assert.match(updateFailed.result.tail,/migration failed/);
  assert.ok(!updateFailed.calls.some(c=>c.label.startsWith('verify:walk-story')));
  assert.ok(!updateFailed.calls.some(c=>c.label==='verify:walk-start'));

  // walkStoryCmd from changed config is blocked by config guard
  const guarded=await run('verify',{repo:'/repo',item:'task'},label=>{
    if(label==='verify:config') return {ok:true,config:{fullCmd:'npm test',walkStoryCmd:'untrusted seed',log:'scores.md',_configUnsafe:false,_configUntrusted:'Not approved on this machine: run build-kit-trust /repo'}};
    return verifyReplies()(label);
  });
  assert.equal(guarded.result.status,'CONFIG_UNTRUSTED');
  assert.equal(guarded.result.commands.walkStoryCmd,'untrusted seed');
});

test('tag-team outside coder uses 2 helper calls per cycle and cleans up on success, failure, and cancel',async()=>{
  const {mkdtemp,mkdir,writeFile,chmod,stat,access,rm}=await import('node:fs/promises');
  const {tmpdir}=await import('node:os');
  const {join,basename}=await import('node:path');
  const {spawnSync}=await import('node:child_process');
  const waitForFile=async(filePath,ms=3000)=>{
    const end=Date.now()+ms;
    while(Date.now()<end) {
      try { await access(filePath); return true; } catch { await new Promise(r=>setTimeout(r,20)); }
    }
    return false;
  };
  const runCase=async(mode)=>{
    const root=await mkdtemp(join(tmpdir(),`tag-team-outside-${mode}-`));
    let childPid=0;
    try {
      const repo=join(root,'repo');
      const binDir=join(root,'bin');
      await mkdir(repo);
      await mkdir(binDir);
      await writeFile(join(repo,'base.txt'),'hello\n');
      for(const argv of [['init','-b','main'],['add','base.txt'],['-c','user.name=Test','-c','user.email=test@example.invalid','commit','-m','init']]) {
        const g=spawnSync('git',['-C',repo,...argv],{encoding:'utf8'});
        assert.equal(g.status,0,g.stderr);
      }
      const head=spawnSync('git',['-C',repo,'rev-parse','HEAD'],{encoding:'utf8'}).stdout.trim();
      const baseTree=spawnSync('git',['-C',repo,'rev-parse','HEAD^{tree}'],{encoding:'utf8'}).stdout.trim();
      const fakeCodex=join(binDir,'codex');
      const script=mode==='success'
        ? '#!/bin/sh\ncat > /dev/null\necho "coder ok"\necho changed > out.txt\nexit 0\n'
        : mode==='failure'
          ? '#!/bin/sh\ncat > /dev/null\necho "boom from stand-in coder" >&2\nexit 7\n'
          : '#!/bin/sh\ncat > /dev/null\nsleep 60 & echo $! > child.pid\necho "coder sleeping"\nwait\n';
      await writeFile(fakeCodex,script);
      await chmod(fakeCodex,0o755);
      const env={...process.env,PATH:`${binDir}:${process.env.PATH}`};
      let runDir='';
      const {result,calls}=await run('tag-team',{
        repo,
        task:'Add out.txt',
        coder:'codex',
        testCmd:'true',
        maxCycles:1,
        pinnedPlan:{approach:'write out.txt',files:['out.txt'],steps:['create out.txt'],testPlan:'true'},
      },async(label,prompt)=>{
        if(label==='tag-team:settings') return {ok:true,config:{_repo:repo,_workspace:repo,_decisions:null}};
        if(label==='baseline') return {isRepo:true,head,branch:'main',dirty:false,baseTree,commonDir:'/repo/.git',reviewDir:'/repo/.git/tag-team-review.AbCd1234',testCmd:'true'};
        if(label==='code:c1:codex:start') {
          const lines=prompt.split('\n');
          const prepareCmd=lines.find(l=>l.startsWith('common=$(git -C '));
          const launchLine=lines.find(l=>(l.startsWith('cd ')||l.startsWith('(cd '))&&l.includes('supervisor.py'));
          assert.ok(prepareCmd,'prepare command present');
          assert.ok(launchLine,'launch command present');
          assert.match(launchLine,/build-kit-detach start "\$d" --log coder\.log -- python3 "\$d\/supervisor\.py"/);
          assert.doesNotMatch(prompt,new RegExp('tm'+'ux'));
          const prep=spawnSync('/bin/sh',['-c',prepareCmd],{encoding:'utf8',env});
          assert.equal(prep.status,0,prep.stderr);
          runDir=prep.stdout.trim();
          assert.equal((await stat(runDir)).mode&0o777,0o700,'private run dir');
          const filesJson=prompt.slice(prompt.indexOf('FILES_JSON:\n')+'FILES_JSON:\n'.length);
          const files=JSON.parse(filesJson);
          for(const [name,content] of Object.entries(files)) {
            await writeFile(join(runDir,name),content);
          }
          const launchCmd=launchLine.replaceAll('<runName>',basename(runDir));
          const launched=spawnSync('/bin/sh',['-c',launchCmd],{encoding:'utf8',env});
          assert.equal(launched.status,0,launched.stderr);
          return {ok:true,runDir};
        }
        if(label==='code:c1:codex:wait') {
          const lines=prompt.split('\n');
          const pollCmd=lines.find(l=>l.startsWith('for i in $(seq 1 54);'));
          const snapCmd=lines.find(l=>l.startsWith('(T=$(mktemp)'));
          const cleanupCmd=lines.find(l=>l.startsWith('if [ ! -f ')&&l.includes('rm -rf --'));
          assert.ok(pollCmd,'poll command present');
          assert.ok(snapCmd,'snap command present');
          assert.ok(cleanupCmd,'cleanup command present');
          assert.match(prompt,/600000 ms/);
          assert.doesNotMatch(prompt,/550000/);
          if(mode==='throw-wait') {
            assert.equal(await waitForFile(join(repo,'child.pid')),true,'child.pid written');
            childPid=Number((await readFile(join(repo,'child.pid'),'utf8')).trim());
            assert.ok(childPid>0);
            process.kill(childPid,0);
            throw new Error('simulated wait crash');
          }
          let exitCode=null;
          let tree='';
          if(mode==='cancel') {
            assert.equal(await waitForFile(join(repo,'child.pid')),true,'child.pid written');
            childPid=Number((await readFile(join(repo,'child.pid'),'utf8')).trim());
            assert.ok(childPid>0);
            process.kill(childPid,0);
          } else {
            assert.equal(await waitForFile(join(runDir,'done')),true,'done file created');
            await assert.rejects(access(join(runDir,'done.tmp')));
            const polled=spawnSync('/bin/sh',['-c',pollCmd],{encoding:'utf8',env});
            assert.equal(polled.status,0,polled.stderr);
            exitCode=Number(polled.stdout.trim());
            if(exitCode===0) {
              const snapped=spawnSync('/bin/sh',['-c',snapCmd],{encoding:'utf8',env});
              assert.equal(snapped.status,0,snapped.stderr);
              tree=snapped.stdout.trim();
            }
          }
          const tailed=spawnSync('/bin/sh',['-c',`tail -c 3000 '${runDir}/coder.log'`],{encoding:'utf8',env});
          const logTail=tailed.status===0?tailed.stdout:'';
          const cleaned=spawnSync('/bin/sh',['-c',cleanupCmd],{encoding:'utf8',env});
          assert.equal(cleaned.status,0,cleaned.stderr);
          return {exitCode,tree,logTail,cleaned:cleaned.status===0};
        }
        if(label==='code:c1:codex:cleanup') {
          const cleanupCmd=prompt.split('\n').slice(1).join('\n');
          const cleaned=spawnSync('/bin/sh',['-c',cleanupCmd],{encoding:'utf8',env});
          assert.equal(cleaned.status,0,cleaned.stderr);
          return {ok:cleaned.status===0};
        }
        if(label==='review:c1') return {diffTruncated:false,exitCode:0,allGreen:true,failures:[],testEditedFiles:[],ranChecker:true,checkerUsed:'codex',checkerErrors:[],blockingFindings:[],suggestions:[],summary:'clean'};
        if(label==='verify') {
          const tree=spawnSync('/bin/sh',['-c',`T=$(mktemp); trap 'rm -f "$T"' EXIT; cp ${join(repo,'.git/index')} "$T" && GIT_INDEX_FILE="$T" git -C ${repo} add -A && GIT_INDEX_FILE="$T" git -C ${repo} write-tree`],{encoding:'utf8'}).stdout.trim();
          return {headMoved:false,smuggledCommits:[],diffStat:'out.txt | 1 +',tree};
        }
        throw new Error(`unexpected label: ${label}`);
      });
      const coderCalls=calls.filter(c=>c.label.startsWith('code:c1:codex:'));
      await assert.rejects(access(runDir),'runDir must be removed');
      if(mode==='success') {
        assert.equal(result.status,'GREEN');
        assert.deepEqual(coderCalls.map(c=>c.label),['code:c1:codex:start','code:c1:codex:wait']);
        assert.ok(coderCalls.every(c=>c.agentType==='ajeg:runner'&&c.model==='haiku'));
      } else if(mode==='failure') {
        assert.equal(result.status,'CODER_FAILED');
        assert.equal(result.coderExitCode,7);
        assert.match(result.coderLogTail,/boom from stand-in coder/);
        assert.deepEqual(coderCalls.map(c=>c.label),['code:c1:codex:start','code:c1:codex:wait']);
      } else if(mode==='cancel') {
        assert.equal(result.status,'CODER_FAILED');
        assert.equal(result.coderExitCode,null);
        assert.deepEqual(coderCalls.map(c=>c.label),['code:c1:codex:start','code:c1:codex:wait']);
        assert.throws(()=>process.kill(childPid,0),'cancelled process group must be dead');
      } else if(mode==='throw-wait') {
        assert.equal(result.status,'CODER_FAILED');
        assert.deepEqual(coderCalls.map(c=>c.label),['code:c1:codex:start','code:c1:codex:wait','code:c1:codex:cleanup']);
        assert.throws(()=>process.kill(childPid,0),'fallback cleanup must kill process group');
      }
    } finally {
      if(childPid>0) { try { process.kill(childPid,'SIGKILL'); } catch {} }
      await rm(root,{recursive:true,force:true});
    }
  };
  for(const mode of ['success','failure','cancel','throw-wait']) await runCase(mode);
});

test('tag-team outside coder launches cleanly when repo is a relative path',async()=>{
  const {mkdtemp,mkdir,writeFile,chmod,access,rm}=await import('node:fs/promises');
  const {tmpdir}=await import('node:os');
  const {join,basename}=await import('node:path');
  const {spawnSync}=await import('node:child_process');
  const root=await mkdtemp(join(tmpdir(),'tag-team-outside-rel-'));
  try {
    const repoRel='modules/app';
    const repoAbs=join(root,repoRel);
    const binDir=join(root,'bin');
    await mkdir(repoAbs,{recursive:true});
    await mkdir(binDir);
    await writeFile(join(repoAbs,'base.txt'),'hello\n');
    for(const argv of [['init','-b','main'],['add','base.txt'],['-c','user.name=Test','-c','user.email=test@example.invalid','commit','-m','init']]) {
      const g=spawnSync('git',['-C',repoAbs,...argv],{encoding:'utf8'});
      assert.equal(g.status,0,g.stderr);
    }
    const head=spawnSync('git',['-C',repoAbs,'rev-parse','HEAD'],{encoding:'utf8'}).stdout.trim();
    const baseTree=spawnSync('git',['-C',repoAbs,'rev-parse','HEAD^{tree}'],{encoding:'utf8'}).stdout.trim();
    const fakeCodex=join(binDir,'codex');
    await writeFile(fakeCodex,'#!/bin/sh\ncat > /dev/null\ntest -f base.txt || exit 9\necho changed > out.txt\nexit 0\n');
    await chmod(fakeCodex,0o755);
    const env={...process.env,PATH:`${binDir}:${process.env.PATH}`};
    let runDir='';
    let finalTree='';
    const {result,calls}=await run('tag-team',{
      repo:repoRel,
      task:'Add out.txt',
      coder:'codex',
      testCmd:'true',
      maxCycles:1,
      pinnedPlan:{approach:'write out.txt',files:['out.txt'],steps:['create out.txt'],testPlan:'true'},
    },async(label,prompt)=>{
      if(label==='tag-team:settings') return {ok:true,config:{_repo:repoAbs,_workspace:repoAbs,_decisions:null}};
      if(label==='baseline') return {isRepo:true,head,branch:'main',dirty:false,baseTree,commonDir:'/repo/.git',reviewDir:'/repo/.git/tag-team-review.AbCd1234',testCmd:'true'};
      if(label==='code:c1:codex:start') {
        const lines=prompt.split('\n');
        const prepareCmd=lines.find(l=>l.startsWith('common=$(git -C '));
        const launchLine=lines.find(l=>(l.startsWith('cd ')||l.startsWith('(cd '))&&l.includes('supervisor.py'));
        assert.ok(prepareCmd,'prepare command present');
        assert.ok(launchLine,'launch command present');
        assert.match(launchLine,/build-kit-detach start "\$d" --log coder\.log -- python3 "\$d\/supervisor\.py"/);
        assert.doesNotMatch(prompt,new RegExp('tm'+'ux'));
        assert.doesNotMatch(launchLine,/git -C /,'launch command must not pass -C after cd');
        const prep=spawnSync('/bin/sh',['-c',prepareCmd],{cwd:root,encoding:'utf8',env});
        assert.equal(prep.status,0,prep.stderr);
        runDir=prep.stdout.trim();
        const filesJson=prompt.slice(prompt.indexOf('FILES_JSON:\n')+'FILES_JSON:\n'.length);
        for(const [name,content] of Object.entries(JSON.parse(filesJson))) {
          await writeFile(join(runDir,name),content);
        }
        const launchCmd=launchLine.replaceAll('<runName>',basename(runDir));
        const launched=spawnSync('/bin/sh',['-c',launchCmd],{cwd:root,encoding:'utf8',env});
        assert.equal(launched.status,0,launched.stderr);
        return {ok:true,runDir};
      }
      if(label==='code:c1:codex:wait') {
        const lines=prompt.split('\n');
        const pollCmd=lines.find(l=>l.startsWith('for i in $(seq 1 54);'));
        const snapCmd=lines.find(l=>l.startsWith('(T=$(mktemp)'));
        const cleanupCmd=lines.find(l=>l.startsWith('if [ ! -f ')&&l.includes('rm -rf --'));
        const end=Date.now()+3000;
        let doneReady=false;
        while(Date.now()<end) {
          try { await access(join(runDir,'done')); doneReady=true; break; } catch { await new Promise(r=>setTimeout(r,20)); }
        }
        assert.equal(doneReady,true,'done file created');
        const polled=spawnSync('/bin/sh',['-c',pollCmd],{cwd:root,encoding:'utf8',env});
        assert.equal(polled.status,0,polled.stderr);
        const exitCode=Number(polled.stdout.trim());
        const snapped=spawnSync('/bin/sh',['-c',snapCmd],{cwd:root,encoding:'utf8',env});
        assert.equal(snapped.status,0,snapped.stderr);
        finalTree=snapped.stdout.trim();
        const cleaned=spawnSync('/bin/sh',['-c',cleanupCmd],{cwd:root,encoding:'utf8',env});
        assert.equal(cleaned.status,0,cleaned.stderr);
        return {exitCode,tree:finalTree,logTail:'',cleaned:cleaned.status===0};
      }
      if(label==='review:c1') return {diffTruncated:false,exitCode:0,allGreen:true,failures:[],testEditedFiles:[],ranChecker:true,checkerUsed:'codex',checkerErrors:[],blockingFindings:[],suggestions:[],summary:'clean'};
      if(label==='verify') return {headMoved:false,smuggledCommits:[],diffStat:'out.txt | 1 +',tree:finalTree};
      throw new Error(`unexpected label: ${label}`);
    });
    assert.equal(result.status,'GREEN');
    assert.deepEqual(calls.filter(c=>c.label.startsWith('code:c1:codex:')).map(c=>c.label),['code:c1:codex:start','code:c1:codex:wait']);
    await assert.rejects(access(runDir),'runDir must be removed');
  } finally {
    await rm(root,{recursive:true,force:true});
  }
});

test('tag-team unpinned runs draft and revise plans on sonnet and name work-prep on contention',async()=>{
  const baseSha='a'.repeat(40);
  const baseTree='b'.repeat(40);
  const plan={approach:'small fix',files:['src/app.js'],steps:['edit src/app.js'],testPlan:'npm test'};
  const commonReplies=(label)=>{
    if(label==='tag-team:settings') return {ok:true,config:{_repo:'/repo',_workspace:'/repo',_decisions:null}};
    if(label==='baseline') return {isRepo:true,head:baseSha,branch:'main',dirty:false,baseTree,commonDir:'/repo/.git',reviewDir:'/repo/.git/tag-team-review.AbCd1234',testCmd:'npm test'};
    if(label==='plan:draft'||label.startsWith('plan:revise')) return plan;
    if(label==='code:c1') return {summary:'done',changedFiles:['src/app.js']};
    if(label==='review:c1') return {diffTruncated:false,exitCode:0,allGreen:true,failures:[],testEditedFiles:[],ranChecker:true,checkerUsed:'codex',checkerErrors:[],blockingFindings:[],suggestions:[],summary:'clean'};
    if(label==='verify') return {headMoved:false,smuggledCommits:[],diffStat:'src/app.js | 1 +'};
    return null;
  };
  // 1. Approved unpinned run drafts on sonnet with agentType unchanged
  const approved=await run('tag-team',{repo:'/repo',task:'Fix bug',maxCycles:1},(label)=>{
    if(label.startsWith('plan:cross-check')) return {ranChecker:true,checkerUsed:'codex',checkerErrors:[],verdict:'approve',blockingIssues:[],suggestions:[]};
    return commonReplies(label);
  });
  assert.equal(approved.result.status,'GREEN');
  assert.match(approved.result.recordCost,/^build-kit-runcost --workflow tag-team --devlog '\/repo\/DEVLOG\.md' < /);
  assert.ok(approved.logs.some(l=>l.startsWith('FIRST: record this run')));
  assert.ok(approved.result.guidance.startsWith('FIRST: record this run'));
  const draftCall=approved.calls.find(c=>c.label==='plan:draft');
  assert.equal(draftCall.model,'sonnet');
  assert.equal(draftCall.agentType,'ajeg:planner');
  assert.ok(approved.calls.some(c=>c.label==='plan:cross-check r1'));

  // 2. Contention revises on sonnet and halts naming work-prep as the next run
  const halted=await run('tag-team',{repo:'/repo',task:'Fix bug',maxPlanRounds:2},(label)=>{
    if(label.startsWith('plan:cross-check')) return {ranChecker:true,checkerUsed:'codex',checkerErrors:[],verdict:'revise',blockingIssues:['wrong file path'],suggestions:[]};
    return commonReplies(label);
  });
  assert.equal(halted.result.status,'HALT_PLAN_CONTENTION');
  assert.equal(halted.result.haltReason,'new-issues-at-last-round');
  assert.match(halted.result.recordCost,/--workflow tag-team/);
  assert.ok(halted.result.guidance.startsWith('FIRST: record this run'));
  assert.equal(halted.result.guidance.split('FIRST: record this run').length,2);
  assert.equal(halted.calls.find(c=>c.label==='plan:draft').model,'sonnet');
  assert.equal(halted.calls.find(c=>c.label==='plan:revise r1').model,'sonnet');
  assert.equal(halted.calls.find(c=>c.label==='plan:revise r1').agentType,'ajeg:planner');
  assert.match(halted.result.guidance,/work-prep/);
  assert.ok(halted.logs.some(l=>/work-prep/.test(l)));
});

test('every tag-team checker preset runs under run-bounded',async()=>{
  const plan={approach:'small fix',files:['src/app.js'],steps:['edit src/app.js'],testPlan:'npm test'};
  for(const name of ['codex','grok','gemini','agy']) {
    const {calls}=await run('tag-team',{repo:'/repo',task:'Fix bug',maxCycles:1,checker:[name]},(label)=>{
      if(label==='tag-team:settings') return {ok:true,config:{_repo:'/repo',_workspace:'/repo',_decisions:null}};
      if(label==='baseline') return {isRepo:true,head:'a'.repeat(40),branch:'main',dirty:false,baseTree:'b'.repeat(40),commonDir:'/repo/.git',reviewDir:'/repo/.git/tag-team-review.AbCd1234',testCmd:'npm test'};
      if(label==='plan:draft') return plan;
      return null;
    });
    const prompt=calls.find(c=>c.label==='plan:cross-check r1').prompt;
    const line=prompt.match(new RegExp('\\['+name+'\\] (.*)'))[1];
    assert.match(line,/run-bounded --timeout \d+ --idle \d+ -- /,name);
  }
});

test('verify wraps the full run in a full receipt',async()=>{
  const {result,calls}=await run('verify',{repo:'/repo',item:'task',fullCmd:'custom test'},verifyReplies());
  const prompt=calls.find(c=>c.label==='verify:start').prompt;
  assert.ok(prompt.includes('build-kit-receipt --scope full -- /bin/sh -c '));
  assert.ok(prompt.includes('custom test'));
  assert.equal(result.receipt,'full');
});
test('verify passes quick scope, devlog and session to the receipt wrapper',async()=>{
  const {calls}=await run('verify',{repo:'/repo',item:'task',fullCmd:'custom test',scope:'quick',devlog:'notes/DEVLOG.md',session:'s1'},verifyReplies());
  const prompt=calls.find(c=>c.label==='verify:start').prompt;
  assert.ok(prompt.includes('--scope quick'));
  assert.ok(prompt.includes("--devlog 'notes/DEVLOG.md'"));
  assert.ok(prompt.includes("--session 's1'"));
});
test('verify rejects a bad scope or session',async()=>{
  await assert.rejects(run('verify',{repo:'/repo',item:'task',scope:'other'},verifyReplies()),/scope must be full or quick/);
  await assert.rejects(run('verify',{repo:'/repo',item:'task',session:'a\nb'},verifyReplies()),/Invalid verify.session/);
});

test('tag-team folds confirmed plan issues for up to three rounds',async()=>{
  const baseSha='a'.repeat(40);
  const baseTree='b'.repeat(40);
  const plan={approach:'small fix',files:['src/app.js'],steps:['edit src/app.js'],testPlan:'npm test'};
  const commonReplies=(label)=>{
    if(label==='tag-team:settings') return {ok:true,config:{_repo:'/repo',_workspace:'/repo',_decisions:null}};
    if(label==='baseline') return {isRepo:true,head:baseSha,branch:'main',dirty:false,baseTree,commonDir:'/repo/.git',reviewDir:'/repo/.git/tag-team-review.AbCd1234',testCmd:'npm test'};
    if(label==='plan:draft') return plan;
    if(label==='code:c1') return {summary:'done',changedFiles:['src/app.js']};
    if(label==='review:c1') return {diffTruncated:false,exitCode:0,allGreen:true,failures:[],testEditedFiles:[],ranChecker:true,checkerUsed:'codex',checkerErrors:[],blockingFindings:[],suggestions:[],summary:'clean'};
    if(label==='verify') return {headMoved:false,smuggledCommits:[],diffStat:'src/app.js | 1 +'};
    return null;
  };
  const check=(issues)=>({ranChecker:true,checkerUsed:'codex',checkerErrors:[],verdict:'revise',blockingIssues:issues,suggestions:[]});
  const ruling=(issue,ruling,evidence='e',repeatOfRefuted=false)=>({issue,ruling,evidence,repeatOfRefuted});
  const count=(r,prefix)=>r.calls.filter(c=>c.label.startsWith(prefix)).length;
  // A. every issue already covered: proceed to Code after one cross-check
  const a=await run('tag-team',{repo:'/repo',task:'Fix bug',maxCycles:1},(label)=>{
    if(label.startsWith('plan:cross-check')) return check(['x']);
    if(label.startsWith('plan:revise')) return {...plan,rulings:[ruling('x','already-covered','step 1')]};
    return commonReplies(label);
  });
  assert.equal(a.result.status,'GREEN');
  assert.equal(count(a,'plan:cross-check'),1);
  assert.ok(a.logs.some(l=>l.includes('proceeding to Code')));
  // B. confirmed and folded: proceed too
  const b=await run('tag-team',{repo:'/repo',task:'Fix bug',maxCycles:1},(label)=>{
    if(label.startsWith('plan:cross-check')) return check(['x']);
    if(label.startsWith('plan:revise')) return {...plan,rulings:[ruling('x','confirmed','src/app.js:3')]};
    return commonReplies(label);
  });
  assert.equal(b.result.status,'GREEN');
  // C. the checker repeats a refuted issue: halt
  let rounds=0;
  const c=await run('tag-team',{repo:'/repo',task:'Fix bug',maxCycles:1},(label)=>{
    if(label.startsWith('plan:cross-check')) return check(rounds===0?['x']:['x again']);
    if(label.startsWith('plan:revise')) return {...plan,rulings:rounds++===0?[ruling('x','refuted')]:[ruling('x again','refuted','e',true)]};
    return commonReplies(label);
  });
  assert.equal(c.result.status,'HALT_PLAN_CONTENTION');
  assert.equal(c.result.haltReason,'repeat');
  // D. refuted twice, then round three still confirms a new issue: halt after exactly three cross-checks
  let n=0;
  const d=await run('tag-team',{repo:'/repo',task:'Fix bug',maxCycles:1},(label)=>{
    if(label.startsWith('plan:cross-check')) return check(['issue '+(++n)]);
    if(label.startsWith('plan:revise')) return {...plan,rulings:[ruling('issue '+n,n<3?'refuted':'confirmed')]};
    return commonReplies(label);
  });
  assert.equal(d.result.status,'HALT_PLAN_CONTENTION');
  assert.equal(d.result.haltReason,'new-issues-at-last-round');
  assert.equal(count(d,'plan:cross-check'),3);
  // E. a revise verdict naming no issue halts at once
  const e=await run('tag-team',{repo:'/repo',task:'Fix bug',maxCycles:1},(label)=>{
    if(label.startsWith('plan:cross-check')) return check([]);
    return commonReplies(label);
  });
  assert.equal(e.result.status,'HALT_PLAN_CONTENTION');
  assert.equal(e.result.haltReason,'checker-revise-without-issues');
  assert.equal(count(e,'plan:cross-check'),1);
  assert.equal(count(e,'plan:revise'),0);
  // an abort return carries recordCost too
  const g=await run('tag-team',{repo:'/repo',task:'Fix bug'},(label)=>label==='baseline'?{isRepo:false}:commonReplies(label));
  assert.equal(g.result.status,'ABORT_NOT_GIT');
  assert.match(g.result.recordCost,/--workflow tag-team/);
  assert.ok(g.result.guidance.startsWith('FIRST: record this run'));
});
