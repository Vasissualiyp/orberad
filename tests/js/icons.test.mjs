/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../../src/agentctl_core/web/static/', import.meta.url));
const files = (dir) =>
  readdirSync(dir, { withFileTypes: true }).flatMap((entry) =>
    entry.isDirectory() ? files(join(dir, entry.name)) : [join(dir, entry.name)],
  );
const read = (file) => readFileSync(file, 'utf8');
const symbols = new Set(
  [...read(join(root, 'icons.svg')).matchAll(/<symbol id="([^"]+)"/g)].map((m) => m[1]),
);
const NAMED = /(?:\bicon\(|\bicon: |\bglyph: |data-icon=)['"]([^'"]+)['"]/g;

test('every icon that is named is in the sprite', () => {
  const missing = files(root)
    .filter((file) => file.endsWith('.js'))
    .flatMap((file) =>
      [...read(file).matchAll(NAMED)]
        .map((m) => m[1])
        // a glyph of at most two characters is shown as text
        .filter((name) => name.length > 2 && !symbols.has(name))
        .map((name) => `${relative(root, file)}: ${name}`),
    );
  assert.deepEqual(missing, []);
});

test('the interface holds no emoji', () => {
  const EMOJI = /[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}\u{2B00}-\u{2BFF}]|\u{FE0F}/u;
  const found = files(root)
    .filter((file) => /\.(js|css)$/.test(file) && EMOJI.test(read(file)))
    .map((file) => relative(root, file));
  assert.deepEqual(found, []);
});
