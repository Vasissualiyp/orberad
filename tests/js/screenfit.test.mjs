/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  cellsThatFit,
  fitFont,
  infoLine,
} from '../../src/agentctl_core/web/static/chat/screen-fit.js';
import { matches } from '../../src/agentctl_core/web/static/chat/find.js';
import { modelGroups } from '../../src/agentctl_core/web/static/chat/model.js';

test('the cells that fit stay within the limits', () => {
  assert.equal(cellsThatFit(800, 8, [20, 400]), 100);
  assert.equal(cellsThatFit(50, 8, [20, 400]), 20);
  assert.equal(cellsThatFit(9000, 8, [20, 400]), 400);
  assert.equal(cellsThatFit(800, 0, [20, 400]), 20);
});

test('the font follows the columns of the pane, between a floor and the normal size', () => {
  assert.equal(fitFont({ cols: 120, rows: 40 }, 480, 8, 13), 6.5);
  assert.equal(fitFont({ cols: 40, rows: 40 }, 800, 8, 13), 13);
  assert.equal(fitFont({ cols: 400 }, 320, 8, 13), 6);
  assert.equal(fitFont({ cols: 80 }, 0, 8, 13), 13);
});

test('the info line says size, fit and scale', () => {
  const pane = { cols: 120, rows: 40, fit: false, why: 'attached client' };
  assert.equal(
    infoLine(pane, { scale: 0.5 }, { fitting: true, time: '12:00:00' }),
    '120×40 · not fitted: attached client · scaled 50 % · 12:00:00',
  );
  assert.equal(
    infoLine({ ...pane, fit: true }, { scale: 1 }, { fitting: true, time: '' }),
    '120×40 · fitted',
  );
  assert.equal(infoLine(pane, { scale: 1 }, { fitting: false, time: '' }), '120×40');
});

test('find ignores case and does not overlap', () => {
  assert.deepEqual(matches('Load the loader', 'LOAD'), [0, 9]);
  assert.deepEqual(matches('aaaa', 'aa'), [0, 2]);
  assert.deepEqual(matches('a', ''), []);
});

test('models are grouped by provider with favourites first', () => {
  const models = [
    { id: 'a-1', provider: 'a' },
    { id: 'b-1', provider: 'b', label: 'Bee' },
    { id: 'a-2', provider: 'a' },
  ];
  const shown = (favourites, search) =>
    modelGroups(models, favourites, search).map(([name, found]) => [name, found.map((m) => m.id)]);
  assert.deepEqual(shown([], ''), [
    ['a', ['a-1', 'a-2']],
    ['b', ['b-1']],
  ]);
  assert.deepEqual(shown(['a-2'], ''), [
    ['Favourites', ['a-2']],
    ['a', ['a-1']],
    ['b', ['b-1']],
  ]);
  assert.deepEqual(shown([], 'bee'), [['b', ['b-1']]]);
});
