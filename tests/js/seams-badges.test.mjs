/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { badges, events } from '../../src/agentctl_core/web/static/sdk/index.js';
import { badgeNode, badgesOf } from '../../src/agentctl_core/web/static/ui/badges.js';
import { installDom } from './fakedom.mjs';

const item = (place, made, order) => ({ id: place, place, order, render: () => made });

test('badges of a place keep only what can be drawn', (t) => {
  t.mock.method(console, 'warn', () => {});
  const circular = { text: 'loop' };
  circular.self = circular;
  const items = [
    item('card', { text: 3, tone: 'ok', extra: 1 }),
    item('card', 'words'),
    item('card', { text: {}, glyph: 7, tone: 'x y' }),
    item('card', circular),
    item('host', { text: 'via box2', tone: 'info' }),
    {
      place: 'host',
      render() {
        throw new Error('no');
      },
    },
  ];
  const onCard = badgesOf({}, items);
  assert.deepEqual(
    onCard.map((badge) => [badge.text, badge.tone]),
    [
      ['3', 'ok'],
      ['loop', ''],
    ],
  );
  assert.equal(JSON.stringify(badgesOf({}, items, 'host')).includes('via box2'), true);
});

test('a long text says itself whole in the tooltip', () => {
  installDom();
  const said = 'waiting for review';
  const long = badgeNode({ glyph: '', text: said, tone: '', label: 'CI' });
  assert.equal(long.getAttribute('title'), `${said} · CI`);
  const short = badgeNode({ glyph: '', text: 'ok', tone: '', label: '' });
  assert.equal(short.getAttribute('title'), null);
});

test('refresh draws once in a frame, with the refs asked for', (t) => {
  const frames = [];
  globalThis.requestAnimationFrame = (fn) => frames.push(fn);
  const told = [];
  const stop = events.on('badges.refresh', (data) => told.push(data));
  t.after(() => stop());
  badges.refresh(['a']);
  badges.refresh(['b', 'a']);
  assert.equal(frames.length, 1);
  frames.shift()();
  badges.refresh(['c']);
  badges.refresh();
  frames.shift()();
  assert.deepEqual(told, [{ refs: ['a', 'b'] }, {}]);
});
