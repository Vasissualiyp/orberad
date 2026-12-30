/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  bodyFor,
  formValid,
  partValid,
  rangeText,
  shapeOf,
  sinceOf,
} from '../../src/agentctl_core/web/static/actions/answer/logic.js';

const options = (...labels) => labels.map((label, i) => ({ n: i + 1, label }));
const PERMISSION = {
  state_since: 's',
  permission: { text: 'Run it?', expect_since: 'p', options: options('Yes', 'No') },
};
const asked = (...parts) => ({ state_since: 's', question: { parts } });
const single = { key: 'q0', options: options('JSON', 'CSV'), required: true };
const multi = { key: 'q0', options: options('lint', 'types', 'tests'), multi: true };
const FORM = asked(
  { key: 'q0', options: options('stable', 'beta') },
  { key: 'q1', kind: 'text' },
  { key: 'q2', kind: 'number', required: false },
);

test('the shape of a prompt decides its controls', () => {
  assert.equal(shapeOf(PERMISSION), 'permission');
  assert.equal(shapeOf(asked(single)), 'single');
  assert.equal(shapeOf(asked(multi)), 'multi');
  assert.equal(shapeOf(FORM), 'parts');
  assert.equal(shapeOf(asked({ key: 'q', kind: 'text' })), 'parts');
  assert.equal(shapeOf({ permission: { text: 'x' } }), null);
  assert.equal(shapeOf({}), null);
});

test('a part with several choices takes one to all of them', () => {
  assert.ok(!partValid(multi, { values: [] }));
  assert.ok(partValid(multi, { values: ['lint', 'types', 'tests'] }));
  assert.ok(partValid({ ...multi, required: false }));
  assert.ok(partValid({ ...multi, custom: true }, { values: [], text: 'docs' }));
  assert.equal(rangeText(multi, 2), 'choose 1–3 · 2 selected');
  assert.equal(rangeText({ ...multi, options: options('a') }, 0), 'choose 1 · 0 selected');
  assert.ok(!partValid(single, { values: ['JSON'], text: 'both' }));
});

test('a form is complete with its required parts; an optional number must be a number', () => {
  const values = { q0: { values: ['beta'] } };
  assert.ok(!formValid(FORM.question, values));
  values.q1 = { text: '  ' };
  assert.ok(!formValid(FORM.question, values));
  values.q1 = { text: 'spring' };
  assert.ok(formValid(FORM.question, values));
  values.q2 = { text: 'many' };
  assert.ok(!formValid(FORM.question, values));
  values.q2 = { text: '3' };
  assert.ok(formValid(FORM.question, values));
});

test('a permission sends the number and label, a question its labels or the typed text', () => {
  assert.deepEqual(bodyFor(PERMISSION, 2), { choice: '2', label: 'No' });
  assert.equal(sinceOf(PERMISSION), 'p');
  assert.equal(sinceOf(FORM), 's');
  const values = { q0: { values: ['beta'], text: '' }, q1: { values: [], text: ' spring ' } };
  assert.deepEqual(bodyFor(FORM, values), {
    parts: [
      { key: 'q0', values: ['beta'] },
      { key: 'q1', text: 'spring' },
    ],
  });
});
