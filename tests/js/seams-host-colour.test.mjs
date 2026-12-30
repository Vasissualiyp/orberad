/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { createNode, createRhombus } from '../../src/agentctl_core/web/static/graph/node.js';
import { installDom } from './fakedom.mjs';

const card = { word: 'idle', ref: 'box1/a', kind: 'claude', name: 'a' };

/** The custom properties set on an element. */
function spied(el) {
  const set = new Map();
  el.style = { setProperty: (name, value) => set.set(name, value) };
  return set;
}

test('a node and a master say their host colour in --host', () => {
  installDom();
  const node = createNode({ ref: 'box1/a', rad: 14 });
  const style = spied(node.el);
  node.paint({ card, x: 0, y: 0 }, /** @type {any} */ ({ colour: '#123456' }));
  assert.equal(style.get('--host'), '#123456');
  node.paint({ card, x: 0, y: 0 }, /** @type {any} */ ({}));
  assert.equal(style.get('--host'), 'var(--muted)');

  const master = createRhombus({ pid: 'p', master: 'box1/a', rad: 22 });
  const own = spied(master.el);
  master.paint(
    { card, x: 0, y: 0, name: 'p', hidden: 0 },
    /** @type {any} */ ({ colour: '#abcdef' }),
  );
  assert.equal(own.get('--host'), '#abcdef');
  const plain = createRhombus({ pid: 'q', master: null, rad: 22 });
  const none = spied(plain.el);
  plain.paint({ x: 0, y: 0, name: 'q', hidden: 0 }, /** @type {any} */ ({ colour: '#abcdef' }));
  assert.equal(none.has('--host'), false);
});
