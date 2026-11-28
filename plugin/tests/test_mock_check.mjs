// build-kit — Copyright (c) 2026 House of Solance. PolyForm Noncommercial 1.0.0. Required Notice: Copyright (c) 2026 House of Solance (https://github.com/SolanceLab)
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, symlinkSync, rmSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import { checkMock } from '../bin/build-kit-mock-check';
const fixture = name => readFileSync(new URL(`./fixtures/${name}`, import.meta.url), 'utf8');
const story = fixture('demo-story.md');
const good = fixture('good.html');
test('good mock passes', () => assert.deepEqual(checkMock(good, story), []));
for (const [file, reason] of [['missing-route', 'missing-route'], ['unlinked-route', 'unlinked-route'], ['external-script', 'external-resource'], ['lorem', 'placeholder-text']]) {
  test(`${file} fails with named reason`, () => {
    assert.ok(checkMock(fixture(`${file}.html`), story).some(line => line.startsWith(`${reason}:`)));
  });
}
test('viewport and screen list are required', () => {
  assert.ok(checkMock(good.replace(/<meta[^>]*>/, ''), story).some(line => line.startsWith('missing-viewport:')));
  assert.ok(checkMock(good, 'No screens').some(line => line.startsWith('missing-screen-list:')));
});
test('relative and protocol-relative dependencies fail', () => {
  for (const src of ['app.js', '//example.invalid/app.js']) {
    assert.ok(checkMock(good + `<script src="${src}"></script>`, story).some(line => line.startsWith('external-resource:')));
  }
});
test('comments cannot supply missing routes or links', () => {
  assert.ok(checkMock(fixture('missing-route.html') + '<!-- <section id="review"><a href="#home">Back</a></section> -->', story).some(line => line === 'missing-route: review'));
});
test('CLI success and failure', () => {
  const script = new URL('../bin/build-kit-mock-check', import.meta.url);
  const file = name => new URL(`./fixtures/${name}`, import.meta.url).pathname;
  assert.equal(spawnSync(process.execPath, [script.pathname, file('good.html'), file('demo-story.md')]).status, 0);
  assert.equal(spawnSync(process.execPath, [script.pathname, file('lorem.html'), file('demo-story.md')]).status, 1);
  assert.equal(spawnSync(process.execPath, [script.pathname]).status, 2);
});

test('inline data URLs pass and remote CSS URLs fail', () => {
  assert.deepEqual(checkMock(good.replace('margin:0', 'background:url("data:image/png;base64,AAAA")'), story), []);
  assert.ok(checkMock(good.replace('margin:0', 'background:url("https://example.invalid/a.png")'), story).some(line => line.startsWith('external-resource:')));
});
test('orphan screen outside story is unlinked', () => {
  assert.ok(checkMock(good + '<section id="forgotten">Forgotten</section>', story).includes('unlinked-route: forgotten'));
});

test('shared navigation supplies incoming non-self links', () => {
  assert.deepEqual(checkMock(fixture('shared-nav.html'), story), []);
  const selfOnly = good.replace('href="#review"', 'href="#home"').replace('href="#home">Home', 'href="#review">Home');
  assert.ok(checkMock(selfOnly, story).includes('unlinked-route: home'));
  assert.ok(checkMock(selfOnly, story).includes('unlinked-route: review'));
});
test('CSS resource scan excludes scripts and text and respects url word boundary', () => {
  assert.deepEqual(checkMock(fixture('script-url.html'), story), []);
  assert.deepEqual(checkMock(good.replace('margin:0', 'customurl(https://example.invalid/a)'), story), []);
  assert.ok(checkMock(good.replace('<body>', '<body style="background:url(https://example.invalid/a)">'), story).some(line => line.startsWith('external-resource:')));
  assert.ok(checkMock(good.replace('margin:0', '@import "remote.css";'), story).some(line => line.startsWith('external-resource:')));
});
test('srcset checks later candidates after inline data and trims attributes', () => {
  assert.ok(checkMock(fixture('srcset-external.html'), story).some(line => line.startsWith('external-resource:')));
  assert.deepEqual(checkMock(good + '<img src=" data:image/png;base64,AAAA " srcset="data:image/png;base64,AAAA 1x, data:image/png;base64,BBBB 2x">', story), []);
  for (const srcset of ['data:image/png;base64,AAAA, https://example.invalid/a 2x', 'data:image/png;base64,AAAA 1x, local.png 2x']) {
    assert.ok(checkMock(good + `<img srcset="${srcset}">`, story).some(line => line.startsWith('external-resource:')));
  }
  assert.deepEqual(checkMock(good.replace('href="#home"', 'href=" #home "'), story), []);
});
test('Screens includes lower headings and ends at same or higher headings', () => {
  assert.deepEqual(checkMock(good, fixture('nested-screens.md')), []);
  assert.deepEqual(checkMock(good, fixture('nested-screens.md').replace('## Other', '# Other')), []);
});

test('symlinked CLI runs checks and reports failures', () => {
  const dir=mkdtempSync(join(tmpdir(),'mock-check-link-'));
  try {
    const link=join(dir,'mock-check');
    symlinkSync(fileURLToPath(new URL('../bin/build-kit-mock-check',import.meta.url)),link);
    const file=name=>fileURLToPath(new URL(`./fixtures/${name}`,import.meta.url));
    for(const [html,status,output] of [['good.html',0,/PASS mock checks/],['lorem.html',1,/FAIL placeholder-text/]]) {
      const result=spawnSync(process.execPath,[link,file(html),file('demo-story.md')],{encoding:'utf8'});
      assert.equal(result.status,status,result.stderr);
      assert.match(result.stdout+result.stderr,output);
    }
    assert.equal(spawnSync(process.execPath,[link]).status,2);
  } finally {rmSync(dir,{recursive:true,force:true})}
});

test('dummy visible text fails', () => {
  assert.ok(checkMock(good + '<p>Dummy entry</p>', story).some(line => line.startsWith('placeholder-text:')));
});
test('placeholder words in scripts, styles, comments and attributes do not fail', () => {
  assert.deepEqual(checkMock(good + '<style>:root{--sample-bg:#fff}</style><script>// lorem helper\nconst dummyValue = 1</script><div data-note="sample" style="--sample-bg:red"></div><!-- dummy -->', story), []);
});
