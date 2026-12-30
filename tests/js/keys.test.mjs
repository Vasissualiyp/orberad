import assert from 'node:assert/strict';
import test from 'node:test';

import {
  chordPrefixes,
  conflicts,
  createKeyState,
  keyName,
  parseKeys,
} from '../../src/agentctl_core/web/static/shell/keys-logic.js';
import { registerAll } from '../../src/agentctl_core/web/static/builtins/index.js';
import { register } from '../../src/agentctl_core/web/static/builtins/shell.js';
import { createPoints, withCorePoints } from '../../src/agentctl_core/web/static/kernel/points.js';
import { commandList } from '../../src/agentctl_core/web/static/shell/keys.js';

const feed = (state, names, from = 1000, gap = 100) =>
  names.map((name, i) => state.feed(name, from + i * gap));

test('a chord is finished in time or starts again', () => {
  const state = createKeyState();
  assert.deepEqual(feed(state, ['g', 'i'])[1], { command: 'g i', count: 1, pending: '' });
  assert.equal(state.feed('g', 5000).pending, 'g');
  assert.equal(state.pending(6000), 'g');
  assert.equal(state.pending(6600), '');
  assert.equal(state.feed('i', 7000).command, 'i');
});

test('a count goes with the command after it', () => {
  const state = createKeyState();
  const [first, second] = feed(state, ['5', 'j']);
  assert.deepEqual(first, { count: 5, pending: '5' });
  assert.deepEqual(second, { command: 'j', count: 5, pending: '' });
  assert.equal(feed(state, ['1', '2', 'j'], 9000)[2].count, 12);
  assert.equal(state.feed('0', 20000).command, '0', 'a lone 0 is a key');
});

test('g g is one chord, and g then g after a pause is not', () => {
  const state = createKeyState();
  assert.equal(feed(state, ['g', 'g'])[1].command, 'g g');
  const late = feed(state, ['g', 'g'], 9000, 1600);
  assert.deepEqual(
    late.map((r) => r.command),
    [undefined, undefined],
  );
});

test('modifiers and composing are the browser’s, but for Ctrl-d and Ctrl-u', () => {
  assert.equal(keyName({ key: 'd', ctrlKey: true }), 'Ctrl-d');
  assert.equal(keyName({ key: 'u', ctrlKey: true }), 'Ctrl-u');
  assert.equal(keyName({ key: 'x', ctrlKey: true }), null);
  assert.equal(keyName({ key: 'j', metaKey: true }), null);
  assert.equal(keyName({ key: 'j', altKey: true }), null);
  assert.equal(keyName({ key: 'j', isComposing: true }), null);
  assert.equal(keyName({ key: 'Shift' }), null);
  assert.equal(keyName({ key: ' ' }), 'Space');
  assert.equal(keyName({ key: 'G' }), 'G');
});

test('key entries are read as chords, and their beginnings found', () => {
  assert.deepEqual(parseKeys('g f · g a'), [
    ['g', 'f'],
    ['g', 'a'],
  ]);
  assert.deepEqual(parseKeys(''), []);
  assert.deepEqual([...chordPrefixes([{ keys: ['g i', 'j', ''] }, { keys: ['z z'] }])], ['g', 'z']);
});

test('two commands on one key in one pane conflict', () => {
  const found = conflicts([
    { id: 'a', scope: 'list', keys: ['j'] },
    { id: 'b', scope: 'list', keys: ['j'] },
    { id: 'c', scope: 'chat', keys: ['j'] },
    { id: 'd', scope: 'global', keys: ['x'] },
    { id: 'e', scope: 'list', keys: ['x'] },
  ]);
  assert.deepEqual(found, [
    ['j', ['a', 'b']],
    ['x', ['d', 'e']],
  ]);
});

test('no built-in command of a pane takes a key that works everywhere', () => {
  const points = withCorePoints(createPoints());
  registerAll(points);
  assert.deepEqual(conflicts(commandList(points)), []);
});

test('the built-in commands do not conflict, and every page key is a command', () => {
  const points = withCorePoints(createPoints());
  register(points);
  points.contribute('core.pages', { id: 'x', title: 'X', key: 'g x', route: '/app/x' });
  const commands = commandList(points);
  assert.deepEqual(conflicts(commands), []);
  assert.deepEqual(commands.find((c) => c.id === 'go.x').keys, ['g x']);
  const keys = commands.flatMap((c) => c.keys ?? []);
  for (const key of ['?', ':', 'g f', 'g a', 'g i', 'H', 'L', '\\', 'm']) {
    assert.ok(keys.includes(key), key);
  }
  const words = commands.map((c) => c.palette).filter(Boolean);
  assert.deepEqual(words.sort(), [
    'all',
    'ended',
    'fleet',
    'help',
    'inbox',
    'look',
    'main',
    'theme',
    'undo',
  ]);
});
