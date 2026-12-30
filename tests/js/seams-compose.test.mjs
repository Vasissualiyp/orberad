/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { serverChips } from '../../src/agentctl_core/web/static/chat/attach.js';
import { createHooks } from '../../src/agentctl_core/web/static/chat/before-send.js';
import { icon, ownFile } from '../../src/agentctl_core/web/static/kernel/dom.js';
import { installDom } from './fakedom.mjs';

test('hooks before a send run one after another and are taken away again', async () => {
  const hooks = createHooks();
  let told = 0;
  hooks.watch(() => (told += 1));
  const ran = [];
  hooks.add(async () => {
    await Promise.resolve();
    ran.push('first');
  });
  const off = hooks.add(() => ran.push('second'));
  assert.equal(await hooks.run(), true);
  assert.deepEqual(ran, ['first', 'second']);
  off();
  off();
  assert.deepEqual([hooks.size, told], [1, 3]);
  assert.equal(hooks.add(/** @type {any} */ ('not a function'))(), undefined);
  assert.equal(hooks.size, 1);
});

test('a hook that fails or is late stops the send once and is dropped', async (t) => {
  t.mock.method(console, 'warn', () => {});
  for (const bad of [
    () => {
      throw new Error('no');
    },
    () => Promise.reject(new Error('no')),
    () => new Promise(() => {}),
  ]) {
    const hooks = createHooks(5);
    hooks.add(bad);
    hooks.add(() => {});
    assert.equal(await hooks.run(), false);
    assert.equal(hooks.size, 1);
    assert.equal(await hooks.run(), true);
  }
});

test('files a plugin put on the machine become finished chips', (t) => {
  t.mock.method(console, 'warn', () => {});
  const file = { rel: 'up/a.md', bytes: 5, mime: 'text/markdown', name: 'a.md' };
  const [made, ...more] = serverChips([file, { ...file }, null, { ...file, rel: 'b\n[x]' }]);
  assert.equal(more.length, 0);
  assert.deepEqual([made.name, made.size, made.state], ['a.md', 5, 'done']);
  assert.deepEqual(made.result, { rel: 'up/a.md', mime: 'text/markdown', bytes: 5 });
  assert.equal(serverChips([file], [made]).length, 0);
  assert.equal(serverChips([{ ...file, bytes: '5' }]).length, 0);
  assert.equal(serverChips('nothing').length, 0);
});

test('an icon is a symbol, a short text or a file of this server', () => {
  installDom();
  assert.match(icon('plus').getAttribute('class'), /^icon$/);
  const glyph = icon('⌂');
  assert.equal(glyph.textContent, '⌂');
  assert.equal(glyph.getAttribute('aria-hidden'), 'true');
  const drawn = icon(/** @type {any} */ ({ url: '/static/x/demo/house.svg' }));
  assert.match(drawn.getAttribute('class'), /icon-mask/);
  for (const url of ['https://example.com/a.svg', '//example.com/a.svg', '/static/a")', 7]) {
    const refused = icon(/** @type {any} */ ({ url }));
    assert.equal(refused.getAttribute('class'), 'icon', String(url));
  }
});

test('an icon file cannot lead out of the static files', () => {
  const ways = [
    '/static/%2e%2e/api/session',
    '/static/.%2E/api/session',
    '/static/%2E%2E%2Fapi/x.svg',
    '/static/..\\api/x.svg',
    '/static/a\\..\\..\\api',
    '/static/./../api/x.svg',
    '/static/x/../../api',
    '/static//example.com/a.svg',
    "/static/a.svg') , url('/api/x",
    '/static/a.svg"), url("/api/x',
    '/static/a(b).svg',
    '/static/a b.svg',
    '/static/a\nb.svg',
    '/static/',
    '/api/x.svg',
    '/staticx/a.svg',
  ];
  for (const url of ways) assert.equal(ownFile(url), '', url);
  assert.equal(ownFile('/static/b1/x/demo/house.svg'), '/static/b1/x/demo/house.svg');
});

test('a file a plugin attaches has a whole number of bytes', (t) => {
  t.mock.method(console, 'warn', () => {});
  const file = { rel: 'up/a.md', bytes: 5.5, mime: 'text/markdown', name: 'a.md' };
  assert.equal(serverChips([file]).length, 0);
});
