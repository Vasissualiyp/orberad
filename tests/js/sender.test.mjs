/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import { createSender, unmatched } from '../../src/agentctl_core/web/static/chat/sender.js';
import { drafts } from '../../src/agentctl_core/web/static/kernel/drafts.js';
import { createStore, emptyFleet } from '../../src/agentctl_core/web/static/kernel/store.js';

const settled = () => new Promise((resolve) => setTimeout(resolve, 0));

function setup() {
  const store = createStore({
    chat: { pending: {}, chips: {} },
    fleet: emptyFleet(),
    transcripts: { r: { turns: [{ id: 'u0', role: 'user', text: 'hello' }] } },
    pending: {},
    ui: { all: false },
    x: {},
  });
  const posts = [];
  const events = [];
  const sdk = {
    state: { get: () => store.get(), slice: (name) => store.slice(name) },
    api: {
      post: (path, body) =>
        new Promise((resolve, reject) => posts.push({ path, body, resolve, reject })),
    },
    events: { emit: (name, data) => events.push([name, data]) },
    ui: { toast() {} },
  };
  const addTurn = (turn) =>
    store.slice('transcripts').update((all) => ({
      ...all,
      r: { turns: [...all.r.turns, turn] },
    }));
  return { made: createSender(sdk, 'r'), sdk, posts, events, addTurn };
}

test('a message is pending until the conversation has it, and carries no state', async () => {
  const { made, posts, addTurn, events } = setup();
  drafts({ events: { emit() {} } }).set('r', 'hello');
  made.send('hello');
  assert.equal(made.list()[0].state, 'sending');
  assert.deepEqual(posts[0].body, { text: 'hello' });
  made.settle();
  assert.equal(made.list().length, 1, 'the older turn with the same text is not it');
  posts[0].resolve({ sent: true });
  await settled();
  assert.equal(made.list()[0].state, 'sent');
  assert.equal(drafts(null).get('r'), '', 'the draft of a sent message goes');
  assert.deepEqual(events.at(-1), ['composer.sent', { ref: 'r', text: 'hello' }]);
  addTurn({ id: 'u1', role: 'user', text: 'hello' });
  made.settle();
  assert.equal(made.list().length, 0);
});

test('a turn that comes before the answer settles the draft too', () => {
  const { made, addTurn } = setup();
  drafts({ events: { emit() {} } }).set('r', 'early');
  made.send('early');
  addTurn({ id: 'u1', role: 'user', text: 'early' });
  made.settle();
  assert.equal(made.list().length, 0);
  assert.equal(drafts(null).get('r'), '');
});

test('a draft typed meanwhile stays', async () => {
  const { made, posts } = setup();
  drafts({ events: { emit() {} } }).set('r', 'the next one');
  made.send('first');
  posts[0].resolve({});
  await settled();
  assert.equal(drafts(null).get('r'), 'the next one');
});

test('two equal messages need two turns, also when they arrive one by one', () => {
  const entry = { sent: 'go', known: [] };
  const turns = [{ id: '1', role: 'user', text: 'go' }];
  const left = unmatched([entry, { ...entry }], turns);
  assert.equal(left.length, 1);
  assert.equal(unmatched(left, turns).length, 1, 'the taken turn answers no second message');
  assert.equal(unmatched(left, [...turns, { id: '2', role: 'user', text: 'go' }]).length, 0);
});

test('a long message is matched by its start', () => {
  const long = 'x'.repeat(300);
  const turns = [{ id: '1', role: 'user', text: `${'x'.repeat(250)}…` }];
  assert.equal(unmatched([{ sent: long, known: [] }], turns).length, 0);
});

// the server's own words: a change of web/refs.py must change sender.js too
const NOTE = readFileSync(
  new URL('../../src/agentctl_core/web/refs.py', import.meta.url),
  'utf8',
).match(/^NOTE = \(\s*"(.*)"\s*\)$/m)[1];
const withData = (text, token = '@job:7', more = ' (Job)') =>
  `${text}\n\n${NOTE}\n\n${token}${more}\n<data of ${token}>\n1\n</data of ${token}>`;

test('a message is matched when the server added the data of its references', () => {
  const left = (sent, text) =>
    unmatched([{ sent, known: [] }], [{ id: '1', role: 'user', text }]).length;
  assert.equal(left('see @job:7 ', withData('see @job:7')), 0);
  assert.equal(left('is it @job:7.', withData('is it @job:7.', '@job:7', ': look')), 0);
  const long = `${'x'.repeat(190)} see @job:7`;
  assert.equal(left(long, withData(long)), 0);
});

test('a message is not taken for another one that begins like it', () => {
  const left = (sent, text) =>
    unmatched([{ sent, known: [] }], [{ id: '1', role: 'user', text }]).length;
  assert.equal(left('see', withData('see @job:7')), 1);
  assert.equal(left('see @job:7', withData('see @job:7 and @job:8')), 1);
  assert.equal(left('see @job:7', 'see @job:7\n\nReferences in this message, my own words'), 1);
  assert.equal(left('see that', withData('see that')), 1, 'it names no such reference');
});

test('two equal messages with a reference stay until each has its own turn', () => {
  const { made, addTurn } = setup();
  made.send('see @job:7');
  made.send('see @job:7');
  assert.equal(made.list().length, 2);
  addTurn({ id: 'u1', role: 'user', text: withData('see @job:7') });
  made.settle();
  made.settle();
  assert.equal(made.list().length, 1, 'one turn answers one message');
  addTurn({ id: 'u2', role: 'user', text: withData('see @job:7') });
  made.settle();
  assert.equal(made.list().length, 0);
});

test('a failed message waits for Retry, which sends once', async () => {
  const { made, posts } = setup();
  made.send('posted words', { shown: 'typed', attachments: [{ rel: 'a' }] });
  posts[0].reject(Object.assign(new Error('gone'), { status: 0 }));
  await settled();
  const [entry] = made.list();
  assert.equal(entry.state, 'failed');
  assert.equal(entry.error, 'You are offline: nothing was sent.');
  assert.equal(entry.text, 'typed');
  made.retry(entry.id);
  assert.equal(made.retry(entry.id), null);
  assert.equal(posts.length, 2);
  assert.deepEqual(posts[1].body, { text: 'posted words', attachments: [{ rel: 'a' }] });
  posts[1].resolve({});
  await settled();
  assert.equal(made.list()[0].state, 'sent');
});

test('a permission prompt refuses with its own words; Edit takes the message back', async () => {
  const { made, posts } = setup();
  made.send('y');
  const refusal = { status: 409, code: 'permission_pending', message: 'answer the prompt first' };
  posts[0].reject(Object.assign(new Error(), refusal));
  await settled();
  const [entry] = made.list();
  assert.equal(entry.error, 'answer the prompt first');
  assert.equal(made.take(entry.id), 'y');
  assert.equal(made.list().length, 0);
});
