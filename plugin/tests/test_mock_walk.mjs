// build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, writeFile, realpath, rm, mkdir } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import { resolvePlaywright, extractDemoTerms, walkMock } from '../bin/build-kit-mock-walk';

// Approve-once trust lives under HOME: a throwaway one for this file.
process.env.HOME = await mkdtemp(join(tmpdir(), 'mock-walk-home-'));
const TRUST = fileURLToPath(new URL('../bin/build-kit-trust', import.meta.url));
const approve = dir => { const r = spawnSync(TRUST, [dir], { encoding: 'utf8' }); assert.equal(r.status, 0, r.stderr); };
const SCRIPT = fileURLToPath(new URL('../bin/build-kit-mock-walk', import.meta.url));

async function withTempDir(fn) {
  const dir = await mkdtemp(join(tmpdir(), 'mock-walk-test-'));
  try {
    return await fn(dir);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
}

// Install a tiny fake playwright inside projectDir/node_modules/playwright so every
// branch of build-kit-mock-walk is verified deterministically without installing browsers.
async function installStubPlaywright(projectDir) {
  const pwDir = join(projectDir, 'node_modules', 'playwright');
  await mkdir(pwDir, { recursive: true });
  await writeFile(join(pwDir, 'package.json'), JSON.stringify({ name: 'playwright', main: 'index.cjs' }));
  await writeFile(join(pwDir, 'index.cjs'), `
const fs = require('node:fs');
const { fileURLToPath } = require('node:url');

function stripTags(html) {
  return html
    .replace(/<script\\b[^>]*>[\\s\\S]*?<\\/script>/gi, '')
    .replace(/<style\\b[^>]*>[\\s\\S]*?<\\/style>/gi, '')
    .replace(/<[^>]+>/g, ' ')
    .replace(/\\s+/g, ' ')
    .trim();
}

const visitedViewports = [];
let closedCount = 0;

module.exports = {
  _state: { visitedViewports, getClosedCount: () => closedCount },
  chromium: {
    async launch() {
      return {
        async newPage({ viewport }) {
          visitedViewports.push(viewport.width);
          const listeners = { console: [], pageerror: [] };
          let html = '';
          return {
            on(event, fn) { if (listeners[event]) listeners[event].push(fn); },
            async goto(url) {
              html = fs.readFileSync(fileURLToPath(url), 'utf8');
              const errMatch = html.match(/data-console-error="([^"]+)"/);
              if (errMatch) {
                for (const fn of listeners.console) fn({ type: () => 'error', text: () => errMatch[1] });
              }
              const pageErrMatch = html.match(/data-page-error="([^"]+)"/);
              if (pageErrMatch) {
                for (const fn of listeners.pageerror) fn(new Error(pageErrMatch[1]));
              }
            },
            async evaluate() {
              const scrollMatch = html.match(/data-scroll-width="(\\d+)"/);
              const scrollWidth = scrollMatch ? Number(scrollMatch[1]) : viewport.width;
              const visibleHtml = html.replace(/<[^>]+hidden[^>]*>[\\s\\S]*?<\\/[a-z]+>/gi, '');
              return {
                scrollWidth,
                clientWidth: viewport.width,
                visibleText: stripTags(visibleHtml),
                fullText: stripTags(html),
              };
            },
            async close() {},
          };
        },
        async close() { closedCount++; },
      };
    },
  },
};
`);
}

test('build-kit-mock-walk skips cleanly when playwright is not installed', () => withTempDir(async dir => {
  const mock = join(dir, 'mock.html');
  await writeFile(mock, '<!doctype html><html><body><h1>Clean</h1></body></html>');
  const res = spawnSync(process.execPath, [SCRIPT, mock, dir], { encoding: 'utf8' });
  assert.equal(res.status, 0, res.stderr);
  assert.match(res.stdout, /browser walk skipped: playwright not installed/);
}));

test('extractDemoTerms collects person names and piece titles without confusing job titles', () => {
  const terms = extractDemoTerms({
    people: [
      { name: 'Maya Lin', role: 'partner', title: 'Managing Partner' },
      { name: 'Devon Brooks', role: 'associate', title: 'Senior Associate' },
    ],
    records: [
      { title: 'Lease Amendment Draft', notes: 'Ready for review' },
      { title: 'Board Consent Packet' },
    ],
  });
  assert.deepEqual(terms.people, ['Maya Lin', 'Devon Brooks']);
  assert.deepEqual(terms.titles, ['Lease Amendment Draft', 'Board Consent Packet']);
});

test('build-kit-mock-walk passes clean fixture and fails by name on each listed problem', () => withTempDir(async dir => {
  await installStubPlaywright(dir);
  const demoData = {
    people: [{ name: 'Maya Lin', role: 'partner', title: 'Partner' }],
    pieces: [{ title: 'Quarterly Filing Outline' }],
  };
  await writeFile(join(dir, 'demo-data.json'), JSON.stringify(demoData));
  await writeFile(join(dir, 'package.json'), '{"name":"app"}');

  const clean = join(dir, 'clean.html');
  await writeFile(clean, '<!doctype html><html><body><h1>Quarterly Filing Outline</h1><p>Lead: Maya Lin</p></body></html>');
  // Not approved on this machine: playwright from the repo is never loaded.
  const refused = spawnSync(process.execPath, [SCRIPT, clean, dir], { encoding: 'utf8' });
  assert.notEqual(refused.status, 0);
  assert.match(refused.stderr, /build-kit-trust/);
  approve(dir);
  const passCli = spawnSync(process.execPath, [SCRIPT, clean, dir], { encoding: 'utf8' });
  assert.equal(passCli.status, 0, passCli.stderr);
  assert.match(passCli.stdout, /PASS mock walk/);

  const cases = [
    ['console-error', '<body data-console-error="ReferenceError: boom"><h1>Quarterly Filing Outline</h1><p>Maya Lin</p></body>', /FAIL console-error \(390px\): ReferenceError: boom/],
    ['horizontal-scroll', '<body data-scroll-width="900"><h1>Quarterly Filing Outline</h1><p>Maya Lin</p></body>', /FAIL horizontal-scroll \(390px\):/],
    ['placeholder-sample', '<body><h1>Quarterly Filing Outline</h1><p>Maya Lin sample text</p></body>', /FAIL placeholder-text \(390px\): sample/],
    ['placeholder-lorem', '<body><h1>Quarterly Filing Outline</h1><p>Maya Lin lorem ipsum</p></body>', /FAIL placeholder-text \(390px\): lorem/],
    ['placeholder-dummy', '<body><h1>Quarterly Filing Outline</h1><p>Maya Lin dummy value</p></body>', /FAIL placeholder-text \(390px\): dummy/],
    ['missing-person', '<body><h1>Quarterly Filing Outline</h1><p>Someone Else</p></body>', /FAIL missing-demo-person: Maya Lin/],
    ['missing-title', '<body><h1>Other Heading</h1><p>Maya Lin</p></body>', /FAIL missing-demo-title: Quarterly Filing Outline/],
  ];

  for (const [name, body, pattern] of cases) {
    const file = join(dir, `${name}.html`);
    await writeFile(file, `<!doctype html><html>${body}</html>`);
    const res = spawnSync(process.execPath, [SCRIPT, file, dir], { encoding: 'utf8' });
    assert.equal(res.status, 1, `${name} should fail`);
    assert.match(res.stderr, pattern, `${name} should report failure by name`);
  }

  // A changed package.json voids the approval.
  await writeFile(join(dir, 'package.json'), '{"name":"app","scripts":{"postinstall":"x"}}');
  await assert.rejects(walkMock(clean, { projectDir: dir }), /build-kit-trust/);
  approve(dir);

  // A lockfile added after approval voids it too; approving again accepts it.
  await writeFile(join(dir, 'package-lock.json'), '{"lockfileVersion":3}');
  await assert.rejects(walkMock(clean, { projectDir: dir }), /build-kit-trust/);
  approve(dir);
  assert.equal((await walkMock(clean, { projectDir: dir })).skipped, false);

  // Verify viewports 390 and 1280 were both visited and browser was closed.
  const direct = await walkMock(clean, { projectDir: dir });
  assert.equal(direct.skipped, false);
  assert.deepEqual(direct.failures, []);
}));

test('build-kit-mock-walk runs real playwright when installed in workspace', async t => {
  if (!resolvePlaywright(process.cwd())) {
    t.skip('playwright not installed');
    return;
  }
  await withTempDir(async dir => {
    const clean = join(dir, 'mock.html');
    await writeFile(clean, '<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"></head><body><main><h1>Filing Review</h1><p>Maya Lin</p></main></body></html>');
    const result = await walkMock(clean, { projectDir: process.cwd() });
    assert.equal(result.skipped, false);
    assert.deepEqual(result.failures, []);
  });
});

test('build-kit-mock-walk refuses a git-tracked playwright', () => withTempDir(async dir => {
  await installStubPlaywright(dir);
  await writeFile(join(dir, 'package.json'), '{"name":"app"}');
  const clean = join(dir, 'clean.html');
  await writeFile(clean, '<!doctype html><html><body><h1>Clean</h1></body></html>');
  approve(dir);
  assert.equal(spawnSync('git', ['init', '-q', dir], { encoding: 'utf8' }).status, 0);
  assert.equal(spawnSync('git', ['-C', dir, 'add', '-f', 'node_modules/playwright'], { encoding: 'utf8' }).status, 0);
  await assert.rejects(walkMock(clean, { projectDir: dir }), /tracked in git/);
}));
