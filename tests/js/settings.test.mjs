/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import * as logic from '../../src/agentctl_core/web/static/settings/logic.js';

const SCHEMA = {
  properties: {
    on: { type: 'boolean' },
    few: { type: 'string', enum: ['a', 'b'] },
    many: { type: 'string', enum: ['a', 'b', 'c', 'd', 'e', 'f'] },
    text: { type: 'string', maxLength: 3, title: 'Text', 'x-restart': true },
    count: { type: 'integer', minimum: 1, maximum: 9, default: 5 },
    step: { type: 'number', multipleOf: 0.5 },
    lines: { type: 'array', items: { type: 'string' } },
    box: {
      type: 'object',
      properties: { inner: { type: 'string' }, key: { type: 'string', 'x-secret': true } },
    },
    odd: { type: 'array', items: { type: 'integer' } },
    token: { type: 'string', 'x-secret': true },
  },
};
const fields = logic.fieldsOf(SCHEMA);
const byName = Object.fromEntries(fields.map((f) => [f.name, f]));

test('each kind of rule gets its field, in the order declared', () => {
  assert.deepEqual(
    fields.map((f) => f.kind),
    [
      'switch',
      'segmented',
      'select',
      'text',
      'number',
      'number',
      'lines',
      'object',
      'json',
      'secret',
    ],
  );
  assert.equal(byName.text.label, 'Text');
  assert.ok(byName.text.restart);
});

test('a control shows the held value or the default, never a secret', () => {
  assert.equal(logic.toRaw(byName.count, undefined), '5');
  assert.equal(logic.toRaw(byName.token, 'hidden'), '');
  assert.equal(logic.toRaw(byName.lines, ['a', 'b']), 'a\nb');
});

test('what is typed is checked', () => {
  const read = (name, raw) => logic.fromRaw(byName[name], raw);
  assert.deepEqual(read('count', '3'), { value: 3 });
  for (const raw of ['', 'x', '1.5', '0', '10']) assert.ok(read('count', raw).error, raw);
  assert.ok(read('step', '0.3').error);
  assert.deepEqual(read('step', '1.5'), { value: 1.5 });
  assert.ok(read('text', 'long').error);
  assert.ok(read('odd', '[').error);
  assert.deepEqual(read('lines', ' a \n\nb'), { value: ['a', 'b'] });
});

test('only changed keys are sent', () => {
  const held = { on: true, count: 2, box: { inner: 'x', key: 'k' }, token: 'old' };
  const raw = { on: true, count: '2', box: { inner: 'x', key: '' }, token: '', text: '' };
  assert.deepEqual(logic.changedValues(fields, raw, held), { values: {}, errors: {} });
  const changed = { ...raw, on: false, count: '12', box: { inner: 'y', key: '' } };
  const found = logic.changedValues(fields, changed, held);
  assert.deepEqual(found.values, { on: false, box: { inner: 'y' } });
  assert.deepEqual(Object.keys(found.errors), ['count']);
});

test('a secret is sent only when typed, or emptied on request', () => {
  const of = (raw, cleared) => logic.changedValues(fields, raw, { token: 'old' }, cleared).values;
  assert.deepEqual(of({ token: '' }), {});
  assert.deepEqual(of({ token: 'new' }), { token: 'new' });
  assert.deepEqual(of({ token: '' }, new Set(['token'])), { token: '' });
});

test('a refusal names its field, and a failure says what happened', () => {
  assert.equal(logic.blamed('count must be at least 1', ['count', 'on']), 'count');
  assert.equal(logic.blamed('unknown setting on', ['count', 'on']), 'on');
  assert.equal(logic.blamed('something else', ['count']), null);
  assert.equal(logic.failure({ status: 0 }, 'Save'), 'You are offline: nothing was sent.');
  assert.equal(logic.failure({ status: 500, message: 'boom' }, 'Save'), 'Save failed: boom');
});

test('a setting only the config file changes is shown read-only, and says why', async () => {
  const { installDom } = await import('./fakedom.mjs');
  const { buildFields } = await import('../../src/agentctl_core/web/static/settings/form.js');
  installDom();
  const fields = logic.fieldsOf({
    properties: {
      port: { type: 'integer', 'x-file-only': true },
      threads: { type: 'integer' },
    },
  });
  assert.deepEqual(
    fields.map((f) => f.fileOnly),
    [true, false],
  );
  const form = buildFields(fields, { port: 8080, threads: 4 });
  const control = (row) => row.all((el) => el.tagName === 'INPUT')[0];
  assert.notEqual(control(form.nodes[0]).getAttribute('disabled'), null);
  assert.equal(control(form.nodes[1]).getAttribute('disabled'), null);
  assert.match(form.nodes[0].textContent, /only be changed in the config file/);
});
