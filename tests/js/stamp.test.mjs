// The line in front of an agent's message, as the pages show it: in words, never as the raw line.

import assert from 'node:assert/strict';
import test from 'node:test';

import { fromWords, unstamp } from '../../src/agentctl_core/web/static/kernel/stamp.js';
import { titles } from '../../src/agentctl_core/web/static/timeline/data.js';
import { sentence } from '../../src/agentctl_core/web/static/timeline/words.js';

const REF = 'box1/claude-0a1b2c3d';
const stamped = (text, from = REF, hop = 1) => `[actl-message from=${from} hop=${hop}/3]\n${text}`;

test('only a stamp at the very start counts, and the text is what follows it', () => {
  assert.deepEqual(unstamp(stamped('Look at the parser\nand the tests')), {
    from: REF,
    hop: 1,
    text: 'Look at the parser\nand the tests',
  });
  assert.equal(unstamp(stamped('x', 'unknown', 2)).from, null);
  assert.equal(unstamp(`Please read this:\n${stamped('x')}`), null);
  assert.equal(unstamp(` ${stamped('x')}`), null);
  assert.equal(unstamp('[actl-message from=a b hop=1/3]\nx'), null);
  assert.equal(unstamp(''), null);
  assert.equal(unstamp(undefined), null);
});

test('who sent it reads as words', () => {
  const name = (ref) => (ref === REF ? 'Builder' : '');
  assert.equal(fromWords(unstamp(stamped('x')), name), 'from Builder');
  assert.equal(
    fromWords(unstamp(stamped('x', 'box1/claude-ffff0000')), name),
    'from box1/claude-ffff0000',
  );
  assert.equal(fromWords(unstamp(stamped('x', 'unknown')), name), 'from an unknown sender');
});

test('a sent message says who sent it and the first line of its text', () => {
  titles.set(REF, 'Builder');
  const say = (text) => sentence({ kind: 'agent.sent', data: { text } });
  assert.equal(
    say(stamped('Look at the parser\nand the tests')),
    'Sent from Builder: Look at the parser',
  );
  assert.equal(say(stamped('\n\nAfter blank lines')), 'Sent from Builder: After blank lines');
  assert.equal(say(stamped('Hi', 'unknown')), 'Sent from an unknown sender: Hi');
  assert.equal(say('Typed by a person'), 'Sent: Typed by a person');
  assert.equal(
    say('a stamp later\n[actl-message from=x hop=1/3]'),
    'Sent: a stamp later [actl-message from=x hop=1/3]',
  );
  assert.equal(
    sentence({ kind: 'agent.message', data: { text: stamped('Done') } }),
    'Message from Builder: Done',
  );
});
