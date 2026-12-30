/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { createGroupSections } from '../../src/agentctl_core/web/static/agents/groups/sections.js';
import { mountTitled, titledItems } from '../../src/agentctl_core/web/static/ui/titled.js';
import { installDom } from './fakedom.mjs';

const sdkWith = (items) => ({ points: { items: () => items } });
const mount = () => ({ update() {}, destroy() {} });

test('sections are those with a title and a mount, in their order', () => {
  const items = [
    { id: 'b', title: 'B', order: 2, mount },
    { id: 'none', mount },
    { id: 'last', title: 'L', mount },
    { id: 'idle', title: 'I' },
    { id: 'a', title: 'A', order: 1, mount },
  ];
  const found = titledItems(sdkWith(items), 'core.rail_sections').map((item) => item.id);
  assert.deepEqual(found, ['a', 'b', 'last']);
});

test('each section has its heading, is updated, fails alone and ends', (t) => {
  t.mock.method(console, 'warn', () => {});
  const host = installDom();
  /** @type {any} */ (globalThis.document).head = { append() {} };
  const seen = [];
  const good = {
    id: 'good',
    title: '<b>Today</b>',
    mount: (el, ctx) => ({
      update: () => seen.push(ctx.phone),
      destroy: () => seen.push('end'),
    }),
  };
  const bad = {
    id: 'bad',
    title: 'Broken',
    mount() {
      throw new Error('no');
    },
  };
  const view = mountTitled(/** @type {any} */ (host), [bad, good], { phone: false });
  assert.equal(host.children.length, 2);
  assert.match(host.textContent, /<b>Today<\/b>/);
  assert.match(host.textContent, /A part of this page failed: bad/);
  view.update();
  view.destroy();
  assert.deepEqual(seen, [false, false, 'end']);
  assert.equal(host.children.length, 0);
});

test('a section of a group stays mounted while the page draws, and ends with its group', () => {
  installDom();
  /** @type {any} */ (globalThis.document).head = { append() {} };
  const seen = [];
  const item = {
    id: 'pins',
    title: 'Pins',
    mount: (_el, ctx) => ({
      update: (next) => seen.push(['update', next.group.name, next.project?.id]),
      destroy: () => seen.push(['destroy', ctx.group.id]),
    }),
  };
  const sdk = { ...sdkWith([item]), state: { get: () => ({ ui: { phone: true } }) } };
  const sections = createGroupSections(sdk);
  const group = { id: 'g', name: 'one' };
  const first = sections.at(group);
  sections.at(group, { id: 'p' });
  sections.sweep();
  assert.equal(sections.at({ ...group, name: 'two' }), first);
  sections.sweep();
  sections.destroy();
  assert.deepEqual(seen, [
    ['update', 'one', undefined],
    ['update', 'one', 'p'],
    ['update', 'two', undefined],
    ['destroy', 'g'],
    ['destroy', 'g'],
  ]);
  assert.equal(createGroupSections({ ...sdk, ...sdkWith([]) }).at(group), false);
});
