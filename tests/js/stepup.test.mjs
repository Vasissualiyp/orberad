// sdk.stepUp on a surface without the shell's dialogs: nothing is asked and nothing repeated.

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { stepUp } from '../../src/agentctl_core/web/static/sdk/index.js';

test('without core.ui the first refusal comes back', async () => {
  const refused = Object.assign(new Error('confirm it is you'), { code: 'step_up' });
  let calls = 0;
  const fn = async () => {
    calls += 1;
    throw refused;
  };
  await assert.rejects(stepUp(fn), (error) => error === refused);
  assert.equal(calls, 1);
});

test('a success and another error pass through', async () => {
  assert.equal(await stepUp(async () => 7), 7);
  const other = Object.assign(new Error('no'), { code: 'denied' });
  await assert.rejects(
    stepUp(() => Promise.reject(other)),
    (error) => error === other,
  );
});
