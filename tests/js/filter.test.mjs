/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { FIELDS } from '../../src/agentctl_core/web/static/builtins/filter.js';
import { byAgent, createGrep } from '../../src/agentctl_core/web/static/filter/grep.js';
import {
  compile,
  grepWords,
  hasField,
  parse,
  quoteValue,
} from '../../src/agentctl_core/web/static/filter/query.js';

const card = (ref, more = {}) => ({
  ref,
  sid: ref,
  title: ref,
  word: 'idle',
  kind: 'claude',
  host: 'box1',
  ...more,
});

const CARDS = [
  card('a', { title: 'Fix the lint job', host: 'box1', word: 'done', group_id: 'g1' }),
  card('b', { title: 'Build the docs', host: 'box2', word: 'working', kind: 'codex' }),
  card('c', { title: 'Lint the fixer', host: 'box12', word: 'dead', project_id: 'p1' }),
  card('d', { title: 'say "ab"c', word: 'needs_permission', pinned: true, sub: true }),
  card('e', { title: 'see http://example.com', word: 'waiting_input', dismissed: true }),
];
const fleet = {
  groups: [{ id: 'g1', name: 'Two words' }],
  projects: [{ id: 'p1', name: 'site' }],
  cards: Object.fromEntries(CARDS.map((c) => [c.ref, c])),
};
const ctx = { state: () => ({ fleet }), drafts: (ref) => ref === 'b' };

const found = (text, more = {}, fields = FIELDS) =>
  CARDS.filter(compile(text, fields, { ...ctx, ...more }))
    .map((c) => c.ref)
    .join('');

test('words are ANDed, phrases stay whole, a minus excludes', () => {
  assert.equal(found(''), 'abcde');
  assert.equal(found('lint fix'), 'ac');
  assert.equal(found('"lint the"'), 'c');
  assert.equal(found('-lint'), 'bde');
  assert.equal(found('-"lint the"'), 'abde');
  assert.equal(found('-host:box2'), 'acde');
  assert.equal(found('ab"c'), 'd');
  assert.equal(found('http://example.com'), 'e');
});

test('OR and | join two neighbours and bind tighter than AND; stray ones are dropped', () => {
  assert.equal(found('docs OR lint'), 'abc');
  assert.equal(found('docs | lint'), 'abc');
  assert.equal(found('the docs OR job'), 'ab');
  for (const text of ['OR docs', 'docs OR', 'OR OR docs', '| docs |']) {
    assert.equal(found(text), 'b', text);
  }
  assert.equal(found('docs OR OR job'), 'ab');
  assert.deepEqual(
    parse('a or b').groups.map((g) => g.length),
    [1, 1, 1],
  );
});

test('fields: substring or prefix, quoted is exact, empty asks nothing', () => {
  assert.equal(found('host:box1'), 'acde');
  assert.equal(found('host:"box1"'), 'ade');
  assert.equal(found('host:'), 'abcde');
  assert.equal(found('kind:co'), 'b');
  assert.equal(found('kind:dex'), '');
  assert.equal(found('state:work'), 'b');
  assert.equal(found('state:ork'), '');
  assert.equal(found('state:needs'), 'd');
  assert.equal(found('state:waiting'), 'e');
  assert.equal(found('state:question'), 'e');
  assert.equal(found('state:ended'), 'c');
  assert.equal(found('group:two'), 'a');
  assert.equal(found('group:"Two words"'), 'a');
  assert.equal(found('group:"Two"'), '');
  assert.equal(found('group:none'), 'bcde');
  assert.equal(found('project:sit'), 'c');
  assert.equal(found('is:pinned'), 'd');
  assert.equal(found('is:draft'), 'b');
  assert.equal(found('is:sub'), 'd');
  assert.equal(found('is:dismissed'), 'e');
  assert.equal(found('is:ended'), 'c');
});

test('a list learns from the query that ended or dismissed agents are asked for', () => {
  assert.ok(hasField('x is:dismissed', 'is', 'dismissed'));
  assert.ok(hasField('is:ended', 'is', 'ended'));
  assert.ok(hasField('state:ended', 'state'));
  assert.ok(!hasField('-is:ended', 'is', 'ended'));
  assert.ok(!hasField('dismissed', 'is'));
});

test('an unknown field is a word; a plugin field gets the value', (t) => {
  t.mock.method(console, 'warn', () => {});
  assert.equal(found('nope:x'), '');
  const seen = [];
  const cluster = { name: 'cluster', match: (c, value) => (seen.push(value), c.ref === 'b') };
  assert.equal(found('cluster:North', {}, [...FIELDS, cluster]), 'b');
  assert.equal(seen[0], 'North');
  const broken = { name: 'bad', match: () => assert.fail('no') };
  assert.equal(found('bad:1', {}, [broken]), '');
});

test('conversation hits satisfy positive plain words only', () => {
  const grep = new Map([['b', { words: new Set(['halfway']) }]]);
  assert.equal(found('halfway', { grep }), 'b');
  assert.equal(found('halfway docs', { grep }), 'b');
  assert.equal(found('halfway lint', { grep }), '');
  assert.equal(found('-halfway', { grep }), 'abcde');
});

test('the words sent to the search: positive, plain, three letters, four of them', () => {
  assert.deepEqual(grepWords('ab abc "a phrase" -not host:box1 def ghi jkl mno'), [
    'abc',
    'def',
    'ghi',
    'jkl',
  ]);
  assert.deepEqual(grepWords('or a'), []);
  assert.equal(quoteValue('two words'), '"two words"');
  assert.equal(quoteValue('box1'), 'box1');
});

test('hits are grouped by agent, the first being the newest', () => {
  const hit = (ref, turn, word) => ({ ref, turn, snippet: turn, words: [word] });
  const map = byAgent([hit('a', 't9', 'x'), hit('a', 't2', 'y'), hit('b', 't1', 'x')]);
  assert.deepEqual(
    { ...map.get('a'), words: [...map.get('a').words] },
    { count: 2, turn: 't9', snippet: 't9', words: ['x', 'y'] },
  );
  assert.equal(map.get('b').count, 1);
});

/** @param {any[]} answers @param {{search?: boolean}} [features] */
function searching(answers, features = { search: true }) {
  const calls = [];
  const results = [];
  const queued = [];
  const sdk = {
    state: { get: () => ({ session: { features } }) },
    api: {
      get: (path, query) => {
        calls.push(query.q);
        const next = answers.shift();
        return next instanceof Error ? Promise.reject(next) : Promise.resolve(next);
      },
    },
  };
  const grep = createGrep(sdk, {
    onResult: (r) => results.push(r.state),
    timers: {
      set: (fn, ms) => queued[queued.push({ fn, ms }) - 1],
      clear: (job) => job && (job.fn = () => {}),
    },
  });
  const run = async () => {
    for (const item of queued.splice(0)) await item.fn();
  };
  return { grep, calls, results, queued, run };
}

test('a search waits, drops a stale answer, retries a 429 once and turns off', async (t) => {
  t.mock.method(console, 'warn', () => {});
  const limited = Object.assign(new Error('slow'), { status: 429, retryAfter: 60 });
  const gone = Object.assign(new Error('no'), { status: 501 });
  const s = searching([limited, { hits: [], partial: false }, gone]);
  s.grep.query(['one']);
  s.grep.query(['two']);
  assert.equal(s.queued.length, 2);
  await s.run();
  assert.deepEqual(s.calls, ['two']);
  assert.equal(s.queued[0].ms, 5000);
  await s.run();
  assert.deepEqual(s.calls, ['two', 'two']);
  assert.equal(s.results.at(-1), 'done');
  s.grep.query(['three']);
  await s.run();
  assert.equal(s.results.at(-1), 'off');
  s.grep.query(['four']);
  assert.equal(s.queued.length, 0);
  assert.equal(s.results.at(-1), 'off');
});

test('a server that does not name search is never asked', async () => {
  const s = searching([], {});
  s.grep.query(['one']);
  await s.run();
  assert.deepEqual(s.calls, []);
  assert.equal(s.results.at(-1), 'off');
});
