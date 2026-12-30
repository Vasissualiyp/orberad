/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { createCard } from '../../src/agentctl_core/web/static/agents/list/card.js';
import { createRows } from '../../src/agentctl_core/web/static/agents/list/render.js';
import { panelFor, readLayout } from '../../src/agentctl_core/web/static/agents/page.js';
import { createPoints, withCorePoints } from '../../src/agentctl_core/web/static/kernel/points.js';
import {
  deviceName,
  formatCode,
  fragmentCode,
} from '../../src/agentctl_core/web/static/login/main.js';
import { pageFor } from '../../src/agentctl_core/web/static/shell/layout.js';
import { installDom } from './fakedom.mjs';

const card = (ref, more = {}) => ({
  ref,
  sid: ref,
  title: `Task ${ref}`,
  word: 'idle',
  state: 'idle',
  kind: 'fake',
  place: 'demo-project',
  last_event_at: new Date().toISOString(),
  ...more,
});

test('200 cards: rows are made once, reused and moved only when out of place', () => {
  const list = installDom();
  const { held, patch } = createRows(/** @type {any} */ (list), null);
  const refs = Array.from({ length: 200 }, (_, i) => `box1/a${i}`);
  const cards = Object.fromEntries(refs.map((ref) => [ref, card(ref)]));
  const paint = (order) =>
    patch(
      order.map((ref) => ({ type: 'card', key: ref, ref, depth: 0 })),
      {
        make: (row) => createCard(row.ref, { href: (r) => `/app/agents/${r}`, open: () => {} }),
        update: (item, row) => item.update(cards[row.ref], {}),
      },
    );
  paint(refs);
  const first = held.get(refs[0]).el;
  list.moves = 0;
  const order = [refs[199], ...refs.slice(0, 199)];
  cards[refs[5]] = card(refs[5], { word: 'working' });
  const started = performance.now();
  paint(order);
  assert.ok(performance.now() - started < 50, 'an update of 200 rows takes under 50 ms');
  assert.equal(list.moves, 1);
  assert.equal(held.get(refs[0]).el, first);
  assert.deepEqual(
    list.children.map((li) => li.children[0].getAttribute('data-ref')),
    order,
  );
  paint(order.slice(1));
  assert.equal(list.childElementCount, 199);
});

test('a card says its state in words and shows the badges of plugins', (t) => {
  t.mock.method(console, 'warn', () => {});
  installDom();
  const made = createCard('box1/a', { href: (r) => r, open: () => {} });
  const badges = [
    { id: 'b', place: 'card', render: () => ({ glyph: '*', text: 'B', tone: 'info' }) },
    { id: 'broken', place: 'card', render: () => assert.fail('no') },
    { id: 'elsewhere', place: 'node', render: () => ({ text: 'N' }) },
  ];
  made.update(card('box1/a', { word: 'needs_permission', attention: 'Run it?' }), {
    badges,
    selected: true,
  });
  const link = made.el.children[0];
  assert.match(link.textContent, /Needs permission/);
  assert.match(link.textContent, /\*B/);
  assert.doesNotMatch(link.textContent, /N$/);
  assert.match(
    link.getAttribute('aria-label'),
    /^Task box1\/a, Needs permission, demo-project, now$/,
  );
  assert.equal(link.getAttribute('aria-current'), 'page');
});

test('a card of another machine names that machine once', () => {
  installDom();
  const made = createCard('box2/a', { href: (r) => r, open: () => {} });
  const host = { name: 'box2', colour: '#a0a' };
  made.update(
    card('box2/a', { host: 'box2', place: 'box2', kind: 'fake', title: 'Tidy', sid: '9a62fe' }),
    {
      host,
    },
  );
  const meta = () => made.el.children[0].children[1].textContent;
  assert.equal(meta().split('box2').length - 1, 1, meta());
  made.update(card('box2/a', { host: 'box2', place: 'api', kind: 'fake', title: 'Tidy' }), {
    host,
  });
  assert.match(meta(), /api/);
});

test('a delta keeps the node under the cursor, and picking adds and removes checkboxes', () => {
  const list = installDom();
  const rows = createRows(/** @type {any} */ (list), null);
  const cards = { a: card('a'), b: card('b'), c: card('c') };
  const paint = (order, ctx = {}) =>
    rows.patch(
      order.map((ref) => ({ type: 'card', key: ref, ref, depth: 0 })),
      {
        make: (row) => createCard(row.ref, { href: (r) => r, open: () => {} }),
        update: (item, row) =>
          item.update(cards[row.ref], { ...ctx, cursor: row.ref === 'b', badges: [] }),
      },
    );
  const boxes = () => list.all((el) => el.tagName === 'INPUT');
  paint(['a', 'b', 'c']);
  const under = rows.held.get('b').el;
  assert.equal(boxes().length, 0);
  cards.c = card('c', { word: 'needs_permission' });
  paint(['c', 'a', 'b'], { picking: true, picked: true });
  assert.equal(rows.held.get('b').el, under);
  assert.ok(under.attributes.has('data-cursor'));
  assert.deepEqual(
    list.children.map((el) => el.getAttribute('data-key')),
    ['c', 'a', 'b'],
  );
  assert.equal(boxes().length, 3);
  assert.ok(boxes().every((box) => /** @type {any} */ (box).checked));
  paint(['c', 'b']);
  assert.equal(boxes().length, 0);
  assert.equal(list.childElementCount, 2);
});

test('a saved layout keeps a panel type that is not installed and says so', () => {
  const points = withCorePoints(createPoints());
  points.contribute('core.panels', { type: 'list' });
  const saved = JSON.stringify([{ type: 'list' }, { type: 'graph', state: { z: 1 } }]);
  const layout = readLayout({ getItem: () => saved });
  assert.deepEqual(layout[1], { type: 'graph', state: { z: 1 } });
  assert.ok(panelFor(points, layout[0]).panel);
  assert.equal(panelFor(points, layout[1]).missing, 'Plugin missing: graph');
  for (const bad of ['{', '{"a":1}', '[1]', '[]', null]) {
    assert.deepEqual(
      readLayout({ getItem: () => bad }).map((p) => p.type),
      ['list', 'chat'],
    );
  }
});

test('a page is found by the longest route that leads to it', () => {
  const pages = [
    { id: 'agents', route: '/app/agents' },
    { id: 'sample', route: '/app/x/sample' },
  ];
  assert.equal(pageFor(pages, '/app/agents/box1/a').id, 'agents');
  assert.equal(pageFor(pages, '/app/x/sample').id, 'sample');
  assert.equal(pageFor(pages, '/app/nothing').id, 'agents');
});

test('the pairing code is shaped, found in the fragment and the device named', () => {
  assert.equal(formatCode(' abcd efgh zz'), 'ABCD-EFGH');
  assert.equal(formatCode('ab'), 'AB');
  assert.equal(fragmentCode('#pair=ABCD-EFGH'), 'ABCD-EFGH');
  assert.equal(fragmentCode('#other'), '');
  assert.equal(deviceName('Mozilla/5.0 (X11; Linux x86_64; rv:1) Firefox/1'), 'Firefox on Linux');
  assert.equal(deviceName('Mozilla/5.0 (iPhone; CPU like Mac OS X) Safari/1'), 'Safari on iPhone');
});
