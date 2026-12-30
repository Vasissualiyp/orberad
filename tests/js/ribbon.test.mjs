import assert from 'node:assert/strict';
import test from 'node:test';

import {
  PHONE_CONTRACT,
  badgeText,
  ribbonSlots,
} from '../../src/agentctl_core/web/static/shell/phone-contract.js';
import { viewOf } from '../../src/agentctl_core/web/static/shell/ribbon.js';

const IDS = ['fleet', 'inbox', 'new', 'filter', 'view', 'fit', 'more'];
const PAGES = { fleet: 'agents', inbox: 'inbox', chat: 'agents', graph: 'agents', page: 'about' };
const base = { needsYou: 0, inboxCount: 0, unread: 0, newActive: false };

test('seven slots in one order, whatever the view', () => {
  assert.deepEqual([...PHONE_CONTRACT.slots], IDS);
  for (const view of Object.keys(PAGES))
    for (const viewMode of ['list', 'graph'])
      for (const filterSet of [false, true])
        for (const graph of [false, true])
          for (const canNew of [false, true])
            for (const viewer of [false, true]) {
              const ctx = /** @type {any} */ ({ ...base, view, page: PAGES[view], viewMode });
              Object.assign(ctx, { filterSet, graph });
              const slots = ribbonSlots({ ...ctx, canNew, viewer });
              assert.deepEqual(
                slots.map((s) => s.id),
                IDS,
              );
              const by = Object.fromEntries(slots.map((s) => [s.id, s]));
              const filtering = ['fleet', 'inbox', 'graph'].includes(view);
              assert.equal(by.fleet.enabled, true);
              assert.equal(by.fleet.active, PAGES[view] === 'agents');
              assert.equal(by.inbox.active, view === 'inbox');
              assert.equal(by.more.enabled, true);
              assert.equal(by.new.enabled, canNew && !viewer);
              assert.equal(by.filter.enabled, filtering);
              assert.equal(by.filter.dot, filtering && filterSet);
              assert.equal(by.view.enabled, graph && (view === 'fleet' || view === 'graph'));
              assert.equal(by.view.label, viewMode === 'graph' ? 'List' : 'Graph');
              assert.equal(by.view.active, false);
              assert.equal(by.fit.enabled, view === 'graph');
              assert.equal(by.fleet.icon, 'grid');
            }
});

test('badges and dots', () => {
  const slot = (ctx, id) =>
    ribbonSlots({ ...base, view: 'fleet', page: 'agents', ...ctx }).find((s) => s.id === id);
  assert.equal(slot({}, 'fleet').badge, '');
  assert.equal(slot({ needsYou: 3 }, 'fleet').badge, '3');
  assert.equal(slot({ inboxCount: 150 }, 'inbox').badge, '99+');
  assert.equal(badgeText(99), '99');
  assert.equal(slot({ unread: 1 }, 'more').dot, true);
  assert.equal(slot({}, 'more').dot, false);
  assert.equal(slot({ moreOpen: true }, 'more').active, true);
  assert.equal(slot({ filterOpen: true }, 'filter').active, true);
});

test('what a route shows', () => {
  assert.equal(viewOf({ page: 'agents', rest: '' }, 'list'), 'fleet');
  assert.equal(viewOf({ page: 'agents', rest: '' }, 'graph'), 'graph');
  assert.equal(viewOf({ page: 'agents', rest: 'box1/x' }, 'graph'), 'chat');
  assert.equal(viewOf({ page: 'inbox', rest: '' }, 'list'), 'inbox');
  assert.equal(viewOf({ page: 'inbox', rest: 'box1/x' }, 'list'), 'chat');
  assert.equal(viewOf({ page: 'hosts', rest: '' }, 'list'), 'page');
});
