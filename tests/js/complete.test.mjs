/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  applyCompletion,
  complete,
  completionData,
  tokenAt,
} from '../../src/agentctl_core/web/static/filter/complete.js';

const data = completionData(
  [
    { name: 'host', values: () => ['box1', 'box2'] },
    { name: 'group', values: () => ['Two words', 'docs'] },
    { name: 'kind' },
  ],
  {},
);
const at = (text, caret = text.length) => complete(text, caret, data);

test('after a field its values are offered, the first one active', () => {
  assert.deepEqual(at('host:'), { mode: 'value', rows: ['box1', 'box2'], active: 0 });
  assert.deepEqual(at('-host:box2 x host:bo').rows, ['box1', 'box2']);
  assert.equal(at('host:box1').mode, null);
  assert.equal(at('host:zz').mode, null);
  assert.equal(at('nope:').mode, null);
});

test('two letters or a lone minus offer field names, none active', () => {
  assert.deepEqual(at('ho'), { mode: 'op', rows: ['host:'], active: -1 });
  assert.deepEqual(at('x -').rows, ['host:', 'group:', 'kind:']);
  assert.equal(at('h').mode, null);
  assert.equal(at('zz').mode, null);
  assert.equal(at('"ho').mode, null);
  assert.equal(at('ho ').mode, null);
});

test('accepting a field name goes on to its values; a value is quoted if it must be', () => {
  const op = applyCompletion('ho', 2, 'host:', 'op');
  assert.deepEqual(op, { text: 'host:', caret: 5, reopen: true });
  assert.equal(at(op.text, op.caret).mode, 'value');
  assert.equal(applyCompletion('-', 1, 'kind:', 'op').text, '-kind:');
  assert.equal(applyCompletion('-ho', 3, 'host:', 'op').text, '-host:');
  const value = applyCompletion('a group:tw', 10, 'Two words', 'value');
  assert.deepEqual(value, { text: 'a group:"Two words" ', caret: 20, reopen: false });
});

test('the word under a caret in the middle is the one completed', () => {
  assert.equal(tokenAt('a host:bo z', 9).value, 'bo');
  const next = applyCompletion('a host:bo z', 9, 'box2', 'value');
  assert.equal(next.text, 'a host:box2 z');
  assert.equal(next.caret, 'a host:box2 '.length);
});
