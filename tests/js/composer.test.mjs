/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  agentToken,
  composerState,
  expandRefs,
  groupToken,
  insertToken,
  refQuery,
  refRows,
  removeToken,
  takesTyped,
  tokenBefore,
  tokensIn,
} from '../../src/agentctl_core/web/static/chat/compose-logic.js';
import { enterAction } from '../../src/agentctl_core/web/static/kernel/enter.js';

const key = (more = {}) => ({ key: 'Enter', ...more });

test('what Enter means', () => {
  /** @type {[object, {touch?: boolean, empty?: boolean}, string|null][]} */
  const table = [
    [{}, {}, 'send'],
    [{ ctrlKey: true }, {}, 'send'],
    [{ metaKey: true }, {}, 'send'],
    [{ shiftKey: true }, {}, 'newline'],
    [{ altKey: true }, {}, 'newline'],
    [{ isComposing: true }, {}, null],
    [{ keyCode: 229 }, {}, null],
    [{}, { empty: true }, 'swallow'],
    [{ ctrlKey: true }, { empty: true }, 'swallow'],
    [{}, { touch: true }, 'newline'],
    [{ ctrlKey: true }, { touch: true }, 'send'],
    [{ key: 'a' }, {}, null],
  ];
  for (const [event, how, wanted] of table) {
    assert.equal(enterAction(key(event), how), wanted, JSON.stringify([event, how]));
  }
});

test('tokens, with quoted group names', () => {
  assert.equal(agentToken('abcde'), '@agent:abcde');
  assert.equal(groupToken('docs'), '@group:docs');
  assert.equal(groupToken('Two words'), '@group:"Two words"');
  const text = 'ask @agent:abcde, then @group:"Two words" and @agent:abcde. mail a@agent:x';
  assert.deepEqual(tokensIn(text), ['@agent:abcde', '@group:"Two words"']);
});

test('Backspace takes a token at its end and after its space', () => {
  const text = 'see @agent:abcde now';
  const end = 'see @agent:abcde'.length;
  assert.deepEqual(tokenBefore(text, end), { start: 4, end });
  assert.deepEqual(tokenBefore(text, end + 1), { start: 4, end: end + 1 });
  assert.equal(tokenBefore(text, end + 2), null);
  assert.equal(tokenBefore(text, end - 1), null);
});

test('removing and inserting a token keeps the words apart', () => {
  assert.equal(removeToken('a @agent:x b @agent:xy @agent:x', '@agent:x'), 'a b @agent:xy ');
  assert.deepEqual(insertToken('see', 3, 3, '@agent:x'), { value: 'see @agent:x ', caret: 13 });
  assert.equal(insertToken('a b', 2, 2, '@agent:x').value, 'a @agent:x b');
});

test('the word being completed', () => {
  assert.deepEqual(refQuery('ask @le', 7), { start: 4, query: 'le' });
  assert.deepEqual(refQuery('@', 1), { start: 0, query: '' });
  assert.equal(refQuery('a@b', 3), null);
  assert.equal(refQuery('@agent:x ', 9), null);
});

const card = (sid, more = {}) => ({
  ref: `box1/claude-${sid}`,
  sid,
  word: 'idle',
  title: `title of ${sid}`,
  last_event_at: '2026-01-01T00:00:00Z',
  ...more,
});

function fleet() {
  const list = [
    card('aaaaa', { title: 'the lead plan', last_event_at: '2026-01-03T00:00:00Z' }),
    card('leabc'),
    card('bbbbb', { name: 'lead', group_id: 'g-docs', word: 'waiting_input', place: 'repo' }),
    card('ccccc', { group_id: 'g-docs' }),
    card('sssss', { name: 'leaf', sub: true }),
  ];
  return {
    cards: Object.fromEntries(list.map((c) => [c.ref, c])),
    groups: [{ id: 'g-docs', name: 'docs' }],
  };
}

test('completion ranks by name, then sid, then title, and leaves subagents out', () => {
  const found = refRows('lea', fleet()).map((row) => row.token);
  assert.deepEqual(found, ['@agent:bbbbb', '@agent:leabc', '@agent:aaaaa']);
  assert.equal(refRows('', fleet())[0].token, '@agent:aaaaa', 'newest first');
  assert.equal(refRows('doc', fleet()).at(-1).token, '@group:docs');
  assert.deepEqual(
    refRows('group:', fleet()).map((r) => r.type),
    ['group'],
  );
});

test('the References block', () => {
  const sent = expandRefs('ask @agent:bbbbb and @group:docs or @agent:zzzzz', fleet());
  assert.equal(
    sent,
    [
      'ask @agent:bbbbb and @group:docs or @agent:zzzzz',
      '',
      'References:',
      '@agent:bbbbb = box1/claude-bbbbb "title of bbbbb" (Waiting for you) in repo',
      '@group:docs = group "docs" with 2 agents: bbbbb, ccccc',
      '@agent:zzzzz = not found',
    ].join('\n'),
  );
  assert.equal(expandRefs('no token', fleet()), 'no token');
  const many = Array.from({ length: 30 }, (_, i) => `@agent:n${i}`).join(' ');
  assert.equal(expandRefs(many, fleet()).split('References:\n')[1].split('\n').length, 20);
});

test('who may write to an agent', () => {
  const owner = { role: 'owner' };
  assert.deepEqual(composerState(card('a'), owner), {});
  assert.equal(composerState(card('a', { word: 'dead' }), owner).hidden, true);
  assert.equal(composerState(card('a'), { role: 'viewer' }).hidden, true);
  assert.equal(composerState(card('a'), { read_only: true }).hidden, true);
  assert.equal(composerState(null, owner).loading, true);
  assert.match(composerState(card('a', { word: 'needs_permission' }), owner).why, /permission/);
});

test('a question that accepts typed words takes the box', () => {
  const able = { features: { answer: true } };
  const question = { parts: [{ key: 'q', custom: true }] };
  const waiting = card('a', { word: 'waiting_input', question });
  assert.equal(takesTyped(waiting, able), true);
  assert.equal(takesTyped(waiting, { features: {} }), false);
  assert.equal(takesTyped({ ...waiting, word: 'idle' }, able), false);
  const two = { parts: [question.parts[0], question.parts[0]] };
  assert.equal(takesTyped({ ...waiting, question: two }, able), false);
});

test("a plugin's reference is not completed with an agent whose title holds it", () => {
  const made = fleet();
  Object.values(made.cards)[0].title = 'see @job:7';
  assert.deepEqual(refRows('job:7', made), []);
  assert.deepEqual(refRows('job:', made), []);
  assert.equal(refRows('job', made).length, 1, 'a word still finds the title');
  assert.ok(refRows('agent:', made).length > 0);
});
