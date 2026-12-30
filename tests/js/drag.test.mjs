/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test, { afterEach, beforeEach } from 'node:test';
import { startDrag } from '../../src/agentctl_core/web/static/ui/drag.js';
import { Element, installDom } from './fakedom.mjs';

const win = /** @type {any} */ (globalThis);
let listeners;
let frames;
let under; // what elementsFromPoint answers, topmost first

function element(name) {
  const el = /** @type {any} */ (new Element('div'));
  el.className = name;
  el.matches = (selector) => selector.split(', ').includes(`.${name}`);
  el.contains = () => false;
  el.cloneNode = () => new Element('div');
  return el;
}

beforeEach(() => {
  installDom();
  listeners = new Map();
  frames = [];
  under = [];
  const doc = /** @type {any} */ (globalThis.document);
  doc.body = new Element('body');
  doc.head = new Element('head');
  doc.documentElement = { setPointerCapture() {}, releasePointerCapture() {} };
  doc.elementsFromPoint = () => under;
  const make = doc.createElement;
  doc.createElement = (tag) => Object.assign(make(tag), { contains: () => false });
  win.window = {
    addEventListener(name, fn) {
      if (!listeners.has(name)) listeners.set(name, new Set());
      listeners.get(name).add(fn);
    },
    removeEventListener: (name, fn) => listeners.get(name)?.delete(fn),
  };
  win.requestAnimationFrame = (fn) => frames.push(fn);
  win.cancelAnimationFrame = () => (frames = []);
  win.matchMedia = () => ({ matches: true }); // reduced motion: nothing to wait for
});

function fire(name, more = {}) {
  const event = {
    type: name,
    pointerId: 1,
    buttons: 1,
    prevented: false,
    preventDefault() {
      this.prevented = true;
    },
    stopPropagation() {},
    ...more,
  };
  for (const fn of [...(listeners.get(name) ?? [])]) fn(event);
  return event;
}
const at = (x, y, more) => ({ clientX: x, clientY: y, ...more });
const paint = () => frames.splice(0).forEach((fn) => fn());

afterEach(() => fire('keydown', { key: 'Escape' }));

/** A drag of one card with a mouse from (100, 100), and what it told. */
function drag({ targets = [], type = 'pointerdown', pointerType = 'mouse', ...more } = {}) {
  const seen = { starts: 0, moves: [], ends: [] };
  const source = element('card');
  source.isConnected = false;
  const down = { type, pointerType, button: 0, pointerId: 1, target: source, ...at(100, 100) };
  startDrag(
    { preventDefault() {}, ...down },
    {
      kind: 'agent',
      payload: { ref: 'box1/a' },
      targets,
      sdk: 'sdk',
      onStart: () => (seen.starts += 1),
      onMove: (move) => seen.moves.push(move),
      onEnd: (end) => seen.ends.push(end),
      ...more,
    },
  );
  return seen;
}

const target = (zone, kinds = ['agent']) => {
  const drops = [];
  return { zone, drops, accepts: (k) => kinds.includes(k), drop: (p, ctx) => drops.push([p, ctx]) };
};

test('below the threshold it is a click and nothing is told', () => {
  const seen = drag();
  fire('pointermove', at(104, 103));
  fire('pointerup', at(104, 103));
  assert.deepEqual([seen.starts, seen.ends.length], [0, 0]);
  assert.equal(document.body.dataset.dragging, undefined);
  assert.equal(listeners.get('pointermove').size, 0);
});

test('a finger must go further than a mouse', () => {
  const seen = drag({ pointerType: 'touch' });
  fire('pointermove', at(107, 100));
  assert.equal(seen.starts, 0);
  fire('pointermove', at(109, 100));
  assert.equal(seen.starts, 1);
  assert.equal(document.body.dataset.dragging, 'agent');
});

test('the target is found by its selector among those that accept the kind', () => {
  const refuses = target('.top', ['group']);
  const takes = target('.below');
  const seen = drag({ targets: [refuses, takes] });
  const [top, below] = [element('top'), element('below')];
  under = [top, below];
  fire('pointermove', at(120, 100));
  paint();
  assert.equal(below.classList.contains('drop-over'), true);
  assert.equal(top.classList.contains('drop-over'), false);
  assert.equal(seen.moves.at(-1).el, below);
  fire('pointerup', at(130, 110));
  assert.equal(below.classList.contains('drop-over'), false);
  const [[payload, ctx]] = takes.drops;
  assert.deepEqual(payload, { ref: 'box1/a' });
  assert.deepEqual([ctx.el, ctx.x, ctx.y, ctx.kind, ctx.sdk], [below, 130, 110, 'agent', 'sdk']);
  assert.equal(ctx.event.type, 'pointerup');
  const [end] = seen.ends;
  assert.deepEqual([end.dropped, end.cancelled, end.target], [true, false, takes]);
});

test('the topmost matching element wins over the order of the targets', () => {
  const low = target('.low');
  const high = target('.high');
  drag({ targets: [low, high] });
  under = [element('high'), element('low')];
  fire('pointermove', at(120, 100));
  fire('pointerup', at(120, 100));
  assert.deepEqual([high.drops.length, low.drops.length], [1, 0]);
});

test('a release over nothing drops nothing and leaves no ghost', () => {
  const seen = drag({ targets: [target('.zone')] });
  fire('pointermove', at(120, 100));
  assert.equal(document.body.children.length, 1);
  fire('pointerup', at(120, 100));
  assert.deepEqual([seen.ends[0].dropped, seen.ends[0].cancelled], [false, false]);
  assert.equal(document.body.children.length, 0);
});

for (const [name, event, more] of [
  ['Escape', 'keydown', { key: 'Escape' }],
  ['a second pointer', 'pointerdown', { pointerId: 2 }],
  ['a cancelled pointer', 'pointercancel', {}],
]) {
  test(`${name} cancels the drag`, () => {
    const takes = target('.zone');
    const seen = drag({ targets: [takes] });
    under = [element('zone')];
    fire('pointermove', at(120, 100));
    paint();
    fire(event, more);
    fire('pointerup', at(120, 100));
    assert.deepEqual([seen.ends.length, seen.ends[0].cancelled], [1, true]);
    assert.equal(takes.drops.length, 0);
    assert.equal(under[0].classList.contains('drop-over'), false);
    assert.equal(document.body.dataset.dragging, undefined);
  });
}

test('a dragstart is refused and followed from the first move of its pointer', () => {
  const takes = target('.zone');
  let refused = false;
  const source = element('card');
  startDrag(
    {
      type: 'dragstart',
      button: 0,
      target: source,
      clientX: 100,
      clientY: 100,
      preventDefault: () => (refused = true),
    },
    { kind: 'agent', payload: {}, targets: [takes], ghost: () => element('ghost') },
  );
  under = [element('zone')];
  fire('pointermove', at(102, 100, { pointerId: 7 }));
  fire('pointerup', at(140, 100, { pointerId: 7 }));
  assert.deepEqual([refused, takes.drops.length], [true, 1]);
});

test('the click that follows a drag does not reach the page', async () => {
  drag();
  fire('pointermove', at(120, 100));
  fire('pointerup', at(120, 100));
  assert.equal(fire('click').prevented, true);
  await new Promise((resolve) => setTimeout(resolve, 5));
  assert.equal(fire('click').prevented, false);
});
