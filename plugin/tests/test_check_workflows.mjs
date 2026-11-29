// build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, writeFile, rm, mkdir } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const scriptPath = fileURLToPath(new URL('../bin/build-kit-check-workflows', import.meta.url));

async function withTempProject(workflowSource, agentFiles = []) {
  const root = await mkdtemp(path.join(tmpdir(), 'check-workflows-'));
  const workflowsDir = path.join(root, 'workflows');
  const agentsDir = path.join(root, 'agents');
  try {
    await mkdir(workflowsDir, { recursive: true });
    await writeFile(path.join(workflowsDir, 'sample.js'), workflowSource, 'utf8');
    if (agentFiles.length) {
      await mkdir(agentsDir, { recursive: true });
      for (const name of agentFiles) {
        await writeFile(path.join(agentsDir, `${name}.md`), `# ${name}\n`, 'utf8');
      }
    }
    return spawnSync(process.execPath, [scriptPath, workflowsDir], { encoding: 'utf8' });
  } finally {
    await rm(root, { recursive: true, force: true });
  }
}

test('unknown agentType fails', async () => {
  const res = await withTempProject(
    `export const meta = { name: 'sample' };\nawait agent('go', { agentType: 'ghost-agent' });\n`
  );
  assert.equal(res.status, 1);
  assert.match(res.stderr, /FAIL sample\.js: unknown agentType ghost-agent/);
});

test('agentType with matching agents/<name>.md passes', async () => {
  const res = await withTempProject(
    `export const meta = { name: 'sample' };\nawait agent('go', { agentType: "custom-runner" });\n`,
    ['custom-runner']
  );
  assert.equal(res.status, 0);
  assert.match(res.stdout, /PASS sample\.js/);
  assert.equal(res.stderr, '');
});

test('built-in agentType passes', async () => {
  const res = await withTempProject(
    `export const meta = { name: 'sample' };\nawait agent('go', { agentType: 'Explore' });\nawait agent('go', { agentType: "web-fetch" });\n`
  );
  assert.equal(res.status, 0);
  assert.match(res.stdout, /PASS sample\.js/);
  assert.equal(res.stderr, '');
});

test('plugin-style agentType containing colon passes', async () => {
  const res = await withTempProject(
    `export const meta = { name: 'sample' };\nawait agent('go', { agentType: 'my-plugin:specialist' });\n`
  );
  assert.equal(res.status, 0);
  assert.match(res.stdout, /PASS sample\.js/);
  assert.equal(res.stderr, '');
});

test('wrong-case local agentType fails', async () => {
  const res = await withTempProject(
    `export const meta = { name: 'sample' };\nawait agent('go', { agentType: 'Runner' });\n`,
    ['runner']
  );
  assert.equal(res.status, 1);
  assert.match(res.stderr, /FAIL sample\.js: unknown agentType Runner/);
});

test('malformed colon agentTypes fail', async () => {
  const badTypes = [':', 'plugin:', ':agent', 'a:b c', 'a:b:c'];
  const calls = badTypes.map(t => `await agent('go', { agentType: '${t}' });`).join('\n');
  const res = await withTempProject(`export const meta = { name: 'sample' };\n${calls}\n`);
  assert.equal(res.status, 1);
  for (const bad of badTypes) {
    assert.ok(
      res.stderr.includes(`FAIL sample.js: unknown agentType ${bad}`),
      `expected stderr to report ${bad}, got: ${res.stderr}`
    );
  }
});

test('ajeg:<name> must match a plugin agent file', async () => {
  const wf = n => `export const meta = { name: 'sample' };\nawait agent('go', { agentType: 'ajeg:${n}' });\n`;
  const bad = await withTempProject(wf('runer'), ['runner']);
  assert.equal(bad.status, 1);
  assert.match(bad.stderr, /unknown agentType ajeg:runer/);
  for (const n of ['runner', 'coder', 'planner']) {
    const ok = await withTempProject(wf(n), [n]);
    assert.equal(ok.status, 0, ok.stderr);
  }
});
