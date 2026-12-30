/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { conflicts, pageScope } from '../../src/agentctl_core/web/static/shell/keys-logic.js';

const PAGES = [
  { id: 'agents', route: '/app/agents' },
  { id: 'docs', route: '/app/x/docs' },
  { id: 'docs-sub', route: '/app/x/docs/sub' },
];

test('the page of an address names a scope', () => {
  assert.equal(pageScope(PAGES, '/app/x/docs'), 'page:docs');
  assert.equal(pageScope(PAGES, '/app/x/docs/loc/1'), 'page:docs');
  assert.equal(pageScope(PAGES, '/app/x/docs/sub/2'), 'page:docs-sub');
  assert.equal(pageScope(PAGES, '/app/x/docsother'), null);
});

test('two pages may use one key; a page and a global command may not', () => {
  const command = (id, scope) => ({ id, scope, keys: ['n'] });
  assert.deepEqual(conflicts([command('a', 'page:docs'), command('b', 'page:agents')]), []);
  assert.equal(conflicts([command('a', 'page:docs'), command('b', 'global')]).length, 1);
});
