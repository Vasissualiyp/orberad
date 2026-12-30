import assert from 'node:assert/strict';
import test from 'node:test';

import {
  addHistory,
  completeWord,
  exactCommand,
  matchCommands,
  stepHistory,
} from '../../src/agentctl_core/web/static/shell/palette-logic.js';

const command = (palette, extra = {}) => ({ id: palette, label: palette, palette, ...extra });
const ALL = [command('unpin'), command('pin'), command('send', { args: 'text' }), command('inbox')];
const words = (input) => matchCommands(ALL, input).map((row) => row.command.palette);

test('words that start with what was typed come before those that only hold it', () => {
  assert.deepEqual(words('pi'), ['pin', 'unpin']);
  assert.deepEqual(words('inb'), ['inbox']);
  assert.deepEqual(words('zzz'), []);
  assert.equal(matchCommands(ALL, '').length, 4);
  assert.equal(matchCommands(ALL, '', 2).length, 2);
});

test('what follows the word is the argument', () => {
  assert.equal(matchCommands(ALL, 'send hello world')[0].arg, 'hello world');
  assert.equal(exactCommand(ALL, ' send  hello ').arg, 'hello');
  assert.equal(exactCommand(ALL, 'sen'), null);
});

test('Tab completes the word, with a space when something may follow', () => {
  assert.equal(completeWord(matchCommands(ALL, 'se')[0], 'se'), 'send ');
  assert.equal(completeWord(matchCommands(ALL, 'inb')[0], 'inb'), 'inbox');
});

test('history keeps 20 lines and not the same one twice in a row', () => {
  let history = [];
  for (let i = 0; i < 25; i += 1) history = addHistory(history, `send ${i}`);
  assert.equal(history.length, 20);
  assert.equal(addHistory(history, 'send 24'), history);
  assert.equal(addHistory(history, '  '), history);
  const back = stepHistory(history, history.length, -1);
  assert.deepEqual(back, { at: 19, text: 'send 24' });
  assert.deepEqual(stepHistory(history, 19, 1), { at: 20, text: '' });
  assert.equal(stepHistory(history, 0, -1).at, 0);
});
