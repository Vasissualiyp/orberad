import assert from 'node:assert/strict';
import test from 'node:test';
import { createPoints, withCorePoints } from '../../src/agentctl_core/web/static/kernel/points.js';

const at = '../../src/agentctl_core/web/static/builtins/';
const { register: workspaces } = await import(`${at}workspaces.js`);
const { register: timeline } = await import(`${at}timeline.js`);

const registry = () => withCorePoints(createPoints());

/** Set globals for one test and put back what was there. */
function withGlobals(t, values) {
  for (const [name, value] of Object.entries(values)) {
    const before = Object.getOwnPropertyDescriptor(globalThis, name);
    Object.defineProperty(globalThis, name, { value, configurable: true, writable: true });
    t.after(() =>
      before ? Object.defineProperty(globalThis, name, before) : delete globalThis[name],
    );
  }
}

test('workspaces contribute a page, two drag kinds, one drop target and two templates', () => {
  const points = registry();
  workspaces(points);
  const page = points.get('core.pages', 'workspaces');
  assert.equal(page.key, 'g w');
  assert.equal(page.gate({ features: {} }), false);
  assert.equal(page.gate({ features: { workspaces: true } }), true);
  assert.ok(points.get('core.drag_kinds', 'ws-pane'));
  assert.ok(points.get('core.drag_kinds', 'ws-type'));
  const target = points.get('core.drop_targets', 'workspace');
  const kinds = ['agent', 'agents', 'group', 'project', 'files', 'ws-pane', 'ws-type'];
  assert.deepEqual(kinds.filter(target.accepts), ['agent', 'group', 'ws-pane', 'ws-type']);
  assert.equal(points.get('core.workspace_templates', 'empty').build({ current: null }), null);
  const current = { root: { type: 'panel', id: 'p-aaaaaaaa', panel: 'chat', state: {} } };
  const copy = points.get('core.workspace_templates', 'copy').build({ current });
  assert.deepEqual(copy, current.root);
  assert.notEqual(copy, current.root);
});

test('the timeline contributes its page, panel, tab and keys', () => {
  const points = registry();
  timeline(points);
  assert.equal(points.get('core.pages', 'timeline').key, 'g t');
  assert.equal(points.get('core.panels', 'timeline').multiple, true);
  assert.equal(points.get('core.chat_slots', 'history').place, 'tab');
  const commands = points.items('core.commands');
  assert.ok(commands.every((command) => command.scope === 'timeline'));
  // the digits belong to the answers of a permission prompt
  assert.ok(commands.every((command) => command.keys.every((key) => !/^[1-9]$/.test(key))));
  const calls = [];
  const handle = { pan: (quarters) => calls.push(quarters) };
  points.get('core.commands', 'timeline.left').run({ handle });
  assert.deepEqual(calls, [-1]);
});

test('a reply in the address is taken out of it at boot', async (t) => {
  const replaced = [];
  withGlobals(t, {
    location: { hash: '#reply=go%20on', pathname: '/app/agents/box1/x', search: '?turn=2' },
    history: { state: null, replaceState: (...args) => replaced.push(args[2]) },
  });
  const { register } = await import(`${at}notify.js?reply`);
  register(registry());
  assert.deepEqual(replaced, ['/app/agents/box1/x?turn=2']);
});

test('an install offer made before the client has loaded is kept for it', async (t) => {
  /** @type {any} */
  let offered = null;
  withGlobals(t, {
    location: { hash: '', pathname: '/app/agents', search: '' },
    addEventListener: (name, fn) => name === 'beforeinstallprompt' && (offered = fn),
  });
  const { register } = await import(`${at}notify.js?install`);
  const points = registry();
  register(points);
  assert.equal(points.get('core.pages', 'notifications').count(), 0);
  let prevented = false;
  offered({ preventDefault: () => (prevented = true) });
  assert.ok(prevented);
});
