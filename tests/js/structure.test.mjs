/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';

const root = fileURLToPath(new URL('../../src/agentctl_core/web/static/', import.meta.url));

const files = (dir) =>
  readdirSync(dir, { withFileTypes: true }).flatMap((entry) =>
    entry.isDirectory() ? files(join(dir, entry.name)) : [join(dir, entry.name)],
  );
const scripts = files(root).filter((file) => file.endsWith('.js'));
const read = (file) => readFileSync(file, 'utf8');
const name = (file) => relative(root, file);
const IMPORT = /^\s*(?:import|export)\b(?:[^'"`;]*?\bfrom)?\s*['"]([^'"]+)['"]/gm;
const imports = (file) =>
  [...read(file).matchAll(IMPORT)].map((m) => name(resolve(dirname(file), m[1])));

/** Every module the shell loads at once. */
function shellGraph() {
  const seen = ['shell/main.js'];
  for (const module of seen) {
    for (const target of imports(join(root, module))) {
      if (!seen.includes(target)) seen.push(target);
    }
  }
  return seen;
}

test('what the shell loads at once holds no page or panel', () => {
  const seen = shellGraph();
  assert.ok(seen.includes('kernel/store.js'));
  assert.ok(seen.includes('builtins/index.js'));
  const eager = ['shell', 'builtins', 'ui', 'sdk', 'kernel'];
  assert.deepEqual(
    seen.filter((module) => !eager.includes(module.split('/')[0])),
    [],
  );
});

test('folders import only downwards', () => {
  const shared = ['ui', 'sdk', 'kernel'];
  const allowed = {
    sdk: ['sdk', 'kernel'],
    kernel: ['kernel'],
    ui: ['ui', 'kernel'],
    builtins: ['builtins', ...shared],
    shell: ['shell', 'builtins', ...shared],
    actions: ['actions', ...shared],
    filter: ['filter', ...shared],
    agents: ['agents', 'actions', 'filter', ...shared],
    chat: ['chat', 'actions', ...shared],
    graph: ['graph', 'actions', 'filter', ...shared],
    hosts: ['hosts', ...shared],
    settings: ['settings', ...shared],
    login: ['login', 'sdk', 'kernel'],
    workspaces: ['workspaces', ...shared],
    timeline: ['timeline', ...shared],
    notify: ['notify', ...shared],
    // the step-up sheet of the sign-in and the words for a refused click are used as they are
    plugins: ['plugins', 'login', 'actions', ...shared],
  };
  const wrong = scripts.flatMap((file) => {
    const from = name(file).split('/')[0];
    return imports(file)
      .filter((target) => !allowed[from]?.includes(target.split('/')[0]))
      .map((target) => `${name(file)} imports ${target}`);
  });
  assert.deepEqual(wrong, []);
});

test('the files that contribute the built-ins stay small', () => {
  const long = scripts.filter(
    (file) => name(file).startsWith('builtins/') && read(file).split('\n').length > 151,
  );
  assert.deepEqual(long.map(name), []);
});

test('the shell, its styles and its icons stay under 120 KB compressed', () => {
  const pages = read(
    fileURLToPath(new URL('../../src/agentctl_core/web/pages.py', import.meta.url)),
  );
  const listed = /APP_CSS = \(([^=]*?)\n\)/s.exec(pages)?.[1] ?? '';
  const sheets = [...listed.matchAll(/"([a-z-]+)"/g)].map((m) => `css/${m[1]}.css`);
  assert.ok(sheets.length > 10, 'APP_CSS was found');
  const themes = ['css/themes/light.css', 'css/themes/dark.css'];
  const boot = [...shellGraph(), ...sheets, ...themes, 'icons.svg', 'shell/theme.js'];
  const bytes = boot.reduce(
    (sum, file) => sum + gzipSync(readFileSync(join(root, file)), { level: 9 }).length,
    0,
  );
  assert.ok(bytes <= 120 * 1024, `${bytes} bytes`);
});

test('only kernel/html.js writes markup', () => {
  const found = scripts.filter((file) =>
    // by any spelling: a property set, a key of an object handed to Object.assign or h(), a string
    /\b(innerHTML|outerHTML|srcdoc)\b|insertAdjacentHTML|document\.write|createContextualFragment|parseFromString/.test(
      read(file),
    ),
  );
  assert.deepEqual(found.map(name), ['kernel/html.js']);
});

test('every file is under 400 lines', () => {
  const long = files(root).filter((file) => read(file).split('\n').length > 401);
  assert.deepEqual(long.map(name), []);
});
