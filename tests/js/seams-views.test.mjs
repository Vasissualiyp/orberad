import assert from 'node:assert/strict';
import test from 'node:test';

import { agentViews, nextView } from '../../src/agentctl_core/web/static/kernel/views.js';
import { ribbonSlots } from '../../src/agentctl_core/web/static/shell/phone-contract.js';
import { viewOf } from '../../src/agentctl_core/web/static/shell/ribbon.js';

const PANELS = [
  { type: 'list' },
  { type: 'chat' },
  { type: 'late', icon: 'grid', fleetView: { label: 'Late' } },
  { type: 'graph' },
  { type: 'plain' },
  { type: 'nameless', fleetView: { label: 7 } },
  { type: 'city', fleetView: { label: 'City', order: 1 } },
];

const values = (panels) => agentViews(panels).map((view) => view.value);

test('the views are the list, the graph, then the plugin ones in their order', () => {
  assert.deepEqual(values(PANELS), ['list', 'graph', 'city', 'late']);
  assert.deepEqual(values([{ type: 'list' }]), ['list']);
});

test('the ribbon goes round them and names the one that comes next', () => {
  const views = agentViews(PANELS);
  const walk = ['list', 'graph', 'city', 'late'].map((at) => nextView(views, at).value);
  assert.deepEqual(walk, ['graph', 'city', 'late', 'list']);
  assert.equal(nextView(views, 'gone').value, 'list');
  const ctx = /** @type {any} */ ({ view: 'fleet', viewMode: 'graph', graph: true });
  const slot = ribbonSlots({ ...ctx, nextView: 'City' }).find((one) => one.id === 'view');
  assert.deepEqual([slot.label, slot.enabled], ['City', true]);
  assert.equal(viewOf({ page: 'agents', rest: '' }, 'city'), 'fleet');
});
