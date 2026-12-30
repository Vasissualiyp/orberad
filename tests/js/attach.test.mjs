/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import {
  canSend,
  composeText,
  createChips,
  MAX_FILE,
  pastedName,
  sizeText,
} from '../../src/agentctl_core/web/static/chat/attach.js';
import { outboxRows } from '../../src/agentctl_core/web/static/chat/outbox.js';

const file = (name, size = 10, more = {}) =>
  /** @type {any} */ ({ name, size, type: 'text/plain', lastModified: 1, ...more });

test('limits name what is refused and why', () => {
  const chips = createChips();
  const big = chips.add([file('big', MAX_FILE + 1)]);
  assert.deepEqual(big.refused, [{ name: 'big', why: 'larger than 100 MB' }]);
  chips.add([file('a', MAX_FILE), file('b', MAX_FILE), file('c', MAX_FILE)]);
  assert.match(chips.add([file('d', 1)]).refused[0].why, /300 MB in one message/);
  const count = createChips();
  count.add(Array.from({ length: 20 }, (_, i) => file(`f${i}`)));
  assert.match(count.add([file('one more')]).refused[0].why, /more than 20 files/);
  assert.equal(count.items().length, 20);
});

test('the same file twice is one chip', () => {
  const chips = createChips();
  chips.add([file('a')]);
  const again = chips.add([file('a'), file('a', 10, { lastModified: 2 })]);
  assert.equal(again.added.length, 1);
  assert.equal(again.refused.length, 0);
  chips.remove(chips.items()[0].id);
  assert.equal(chips.items().length, 1);
});

test('pasted names are readable and do not repeat', () => {
  const at = new Date(2026, 0, 2, 3, 4, 5).getTime();
  const image = file('image.png', 1, { type: 'image/png' });
  const first = pastedName(image, at);
  assert.equal(first, 'pasted-20260102-030405.png');
  assert.equal(pastedName(image, at, [first]), 'pasted-20260102-030405-2.png');
  assert.match(pastedName(file('x', 1, { type: 'image/jpeg' }), at), /\.jpg$/);
});

test('the line that names the files follows the words', () => {
  const results = [
    { rel: '.uploads/b/a.png', mime: 'image/png', bytes: 12288, in_cwd: true },
    { rel: 'b.txt', path: '/tmp/b.txt', mime: 'text/plain', bytes: 3, in_cwd: false },
  ];
  const line =
    '[attached files: .uploads/b/a.png (image/png, 12 KB), /tmp/b.txt (text/plain, 3 B)]';
  assert.equal(composeText('look', results), `look\n\n${line}\nOpen these files to read them.`);
  assert.ok(composeText('', results).startsWith('[attached files:'));
  assert.equal(composeText('plain', []), 'plain');
  assert.equal(sizeText(1.5 * 1024 * 1024), '1.5 MB');
});

test('nothing is sent blank or while a file is on its way', () => {
  assert.equal(canSend('  ', []), false);
  assert.equal(canSend('a', []), true);
  assert.equal(canSend('', [{ state: 'queued' }]), true);
  assert.equal(canSend('a', [{ state: 'uploading' }]), false);
});

test('the outbox is newest first, at most 50, and takes only names', () => {
  const files = Array.from({ length: 60 }, (_, i) => ({ name: `f${i}`, size: 1, mtime: i }));
  const rows = outboxRows({ files: [...files, { size: 3 }] });
  assert.equal(rows.length, 50);
  assert.equal(rows[0].name, 'f59');
  assert.deepEqual(outboxRows(null), []);
});
