/// <reference path="./node-shim.d.ts" />
import assert from 'node:assert/strict';
import test from 'node:test';

import { createPoints, withCorePoints } from '../../src/agentctl_core/web/static/kernel/points.js';
import { createRouter } from '../../src/agentctl_core/web/static/kernel/router.js';
import { commandList } from '../../src/agentctl_core/web/static/shell/keys.js';
import { dockPages } from '../../src/agentctl_core/web/static/shell/rail.js';

/** A browser's history of one tab, as far as the router uses it. */
function browser(path = '/app/agents') {
  const entries = [{ path, state: null }];
  let at = 0;
  let popped = () => {};
  const history = {
    get state() {
      return entries[at].state;
    },
    pushState(state, _title, to) {
      entries.splice(++at, entries.length, { path: to, state });
    },
    replaceState(state, _title, to) {
      entries[at] = { path: to ?? entries[at].path, state };
    },
    back() {
      at -= 1;
      popped();
    },
  };
  const location = {
    get pathname() {
      return entries[at].path.split('?')[0];
    },
    get search() {
      const query = entries[at].path.split('?')[1];
      return query ? `?${query}` : '';
    },
  };
  const target = { addEventListener: (_name, fn) => (popped = fn) };
  const router = createRouter({ history, location, target });
  router.start();
  return { router, history, location, target };
}

test('a dock page keeps the route of the page behind, and back leads to it', () => {
  const { router } = browser();
  router.go('/app/agents/box1/a?turn=t1');
  router.go('/app/dock/notes');
  assert.equal(router.current().page, 'dock');
  assert.equal(router.behind().rest, 'box1/a');
  assert.equal(router.behind().turn, 't1');
  router.go('/app/dock/other', { replace: true });
  assert.equal(router.behindPath(), '/app/agents/box1/a?turn=t1');
  router.back();
  assert.equal(router.behind(), router.current());
  assert.equal(router.current().rest, 'box1/a');
});

test('a loaded dock page knows what it lies over from its entry, else the agents', () => {
  const first = browser('/app/dock/notes');
  assert.equal(first.router.behindPath(), '/app/agents');
  const second = browser();
  second.router.go('/app/inbox');
  second.router.go('/app/dock/notes');
  const again = createRouter(second);
  again.start();
  assert.equal(again.behindPath(), '/app/inbox');
});

test('docks are listed in order, only those that can open, and each has a command', () => {
  const registry = withCorePoints(createPoints());
  const load = async () => () => ({});
  registry.contribute('core.docks', { id: 'b', title: 'B', icon: 'x', order: 2, load });
  registry.contribute('core.docks', { id: 'a', title: 'A', icon: 'x', key: 'c', order: 1, load });
  registry.contribute('core.docks', { id: 'no-load', title: 'N', icon: 'x' });
  const found = dockPages({ points: registry });
  assert.deepEqual(
    found.map((page) => page.route),
    ['/app/dock/a', '/app/dock/b'],
  );
  const commands = commandList(registry).filter((command) => command.id.startsWith('dock.'));
  assert.deepEqual(
    commands.map((command) => [command.id, command.keys, command.scope]),
    [
      ['dock.a', ['c'], 'global'],
      ['dock.b', [], 'global'],
    ],
  );
});
