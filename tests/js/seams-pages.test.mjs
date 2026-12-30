/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { words } from '../../src/agentctl_core/web/static/sdk/index.js';
import * as logic from '../../src/agentctl_core/web/static/settings/logic.js';
import { buildFields } from '../../src/agentctl_core/web/static/settings/form.js';
import { followPlugins, pageIcon } from '../../src/agentctl_core/web/static/shell/rail.js';
import { toast } from '../../src/agentctl_core/web/static/shell/ui.js';
import { targetOn } from '../../src/agentctl_core/web/static/ui/drag.js';
import { mountTitled, titledItems } from '../../src/agentctl_core/web/static/ui/titled.js';
import { Element, installDom } from './fakedom.mjs';

test("a section's title may follow its context", () => {
  installDom();
  /** @type {any} */ (globalThis.document).head = { append() {} };
  const item = {
    id: 'plan',
    title: (ctx) => (ctx.project ? `Plan of ${ctx.project}` : 'Plan'),
    mount: () => ({ update() {}, destroy() {} }),
  };
  const sdk = { points: { items: () => [item] } };
  assert.equal(titledItems(sdk, 'core.group_sections').length, 1);
  const host = new Element('div');
  const view = mountTitled(/** @type {any} */ (host), [item], { project: 'web' });
  assert.equal(host.textContent, 'Plan of web');
  view.update({});
  assert.equal(host.textContent, 'Plan');
});

test("a plugin's slice redraws the counts, once a frame", (t) => {
  const frames = [];
  const world = /** @type {any} */ (globalThis);
  world.requestAnimationFrame = (fn) => frames.push(fn);
  world.cancelAnimationFrame = () => {};
  let changed = () => {};
  const sdk = { state: { subscribe: (_of, fn) => ((changed = fn), () => {}) } };
  const run = t.mock.fn();
  followPlugins(sdk, run);
  changed();
  changed();
  assert.equal(frames.length, 1);
  frames.shift()();
  changed();
  assert.equal(frames.length, 1);
  assert.equal(run.mock.callCount(), 1);
});

test('the later of two pages with one icon carries its first letter', () => {
  installDom();
  const pages = [
    { title: 'Documents', icon: 'file' },
    { title: 'Jobs', icon: 'file' },
    { title: 'Hosts', icon: 'server' },
  ];
  const letters = pages.map((page) => /** @type {any} */ (pageIcon(page, pages)).textContent);
  assert.deepEqual(letters, ['', 'J', '']);
});

test('a target that names a kind beats one that takes every kind', () => {
  const el = /** @type {any} */ ({ matches: () => true });
  const all = { zone: '.box', accepts: () => true };
  const own = { zone: '.box', accepts: (kind) => kind === 'doc' };
  assert.equal(targetOn([all, own], el, 'doc'), own);
  assert.equal(targetOn([all, own], el, 'job'), all);
});

test('the state words are those of the page', () => {
  assert.equal(words.state('waiting_input'), 'Waiting for you');
  assert.equal(words.state(''), 'Unknown');
});

test("toasts stand under the header while a plugin's box is shown at the bottom", () => {
  installDom();
  let boxes = [];
  let region;
  Object.assign(Element.prototype, {
    /** @this {any} */
    prepend(node) {
      region = this;
      this.insertBefore(node, this.firstChild);
    },
  });
  Object.assign(/** @type {any} */ (globalThis), { window: { innerHeight: 800 } });
  Object.assign(/** @type {any} */ (globalThis.document), {
    querySelectorAll: (selector) => (selector === '[data-bottom-box]' ? boxes : []),
    body: { append() {} },
  });
  toast('one', { tone: 'error' });
  const list = () => /** @type {any} */ (region);
  assert.equal(list().getAttribute('data-top'), null);
  boxes = [{ getBoundingClientRect: () => ({ height: 40 }) }];
  toast('two', { tone: 'error' });
  assert.equal(list().getAttribute('data-top'), '');
});

test("an object's locked fields are read-only under one note", () => {
  installDom();
  const whole = {
    type: 'object',
    'x-file-only': true,
    properties: { a: { type: 'string' }, b: { type: 'string' } },
  };
  const part = {
    type: 'object',
    properties: { a: { type: 'string', 'x-file-only': true }, b: { type: 'string' } },
  };
  const restart = { type: 'integer', 'x-restart': true, description: 'Takes effect after restart' };
  const fields = logic.fieldsOf({ properties: { whole, part, restart } });
  const form = /** @type {any} */ (buildFields(fields, {}));
  const said = (node) => node.textContent.match(/config file/g)?.length ?? 0;
  const locked = (node) =>
    node.all((el) => el.tagName === 'INPUT').map((el) => el.getAttribute('disabled') !== null);
  assert.deepEqual([said(form.nodes[0]), locked(form.nodes[0])], [1, [true, true]]);
  assert.deepEqual([said(form.nodes[1]), locked(form.nodes[1])], [1, [true, false]]);
  assert.equal(form.nodes[2].textContent.match(/takes effect/gi).length, 1);
});

test('an ordinary object has no note, and a viewer is told once', () => {
  installDom();
  const plain = { type: 'object', title: 'Plain', properties: { a: { type: 'string' } } };
  const inner = { type: 'string', 'x-file-only': true };
  const part = { type: 'object', properties: { a: inner, b: { type: 'string' } } };
  const fields = logic.fieldsOf({ properties: { plain, part } });
  const first = (opts) =>
    /** @type {any} */ (buildFields(fields, {}, opts)).nodes.map((node) => node.textContent);
  assert.equal(first({})[0], 'Plaina');
  // a viewer gets a line in place of each locked field, which says it already
  assert.equal(first({ viewer: true, locked: true })[1].match(/config file/g).length, 1);
});
