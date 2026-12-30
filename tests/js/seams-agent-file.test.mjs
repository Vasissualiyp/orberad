/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { grabFile } from '../../src/agentctl_core/web/static/chat/agent-file.js';
import { toolPath } from '../../src/agentctl_core/web/static/chat/tools.js';

test('a reading or editing tool names its file', () => {
  const of = (kind, input) => toolPath(/** @type {any} */ ({ kind, input }));
  assert.equal(of('read', { file_path: '/w/a.md' }), '/w/a.md');
  assert.equal(of('edit', { path: 'a.md', content: 'x' }), 'a.md');
  assert.equal(of('search', { path: 'src' }), null);
  assert.equal(of('read', { file_path: 7 }), null);
  assert.equal(of('read', undefined), null);
});

test('a file is taken by mouse or pen, and only when something accepts it', (t) => {
  t.mock.method(console, 'error', () => {});
  const started = [];
  let targets = [];
  const sdk = {
    points: { items: () => targets },
    dnd: { start: (kind, payload) => started.push([kind, payload]) },
  };
  const press = (more = {}) => /** @type {any} */ ({ pointerType: 'mouse', button: 0, ...more });
  const el = /** @type {any} */ ({});
  grabFile(sdk, press(), 'box1/a', 'x.md', el);
  targets = [
    {
      accepts: () => {
        throw new Error('no');
      },
    },
    { accepts: (kind) => kind === 'agent-file' },
  ];
  grabFile(sdk, press({ pointerType: 'touch' }), 'box1/a', 'x.md', el);
  grabFile(sdk, press({ button: 2 }), 'box1/a', 'x.md', el);
  grabFile(sdk, press(), 'box1/a', undefined, el);
  assert.deepEqual(started, []);
  grabFile(sdk, press({ pointerType: 'pen' }), 'box1/a', 'x.md', el);
  assert.deepEqual(started, [['agent-file', { ref: 'box1/a', path: 'x.md' }]]);
});
