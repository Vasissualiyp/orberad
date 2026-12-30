// Saving a workspace: the wait, the replay over another device's version and what is given up.

import assert from 'node:assert/strict';
import test from 'node:test';

import { createSync } from '../../src/agentctl_core/web/static/workspaces/sync.js';
import { fromWire, toWire } from '../../src/agentctl_core/web/static/workspaces/tree.js';

const leaf = (id, panel = 'list', state = {}) => ({ type: 'panel', id, panel, state });
const two = () => ({
  type: 'split',
  dir: 'h',
  ratio: 0.5,
  a: leaf('p-aaaaaa'),
  b: leaf('p-bbbbbb'),
});
const start = () => ({
  id: 'w-1',
  name: 'Main',
  rev: 1,
  root: fromWire(two()),
  focus: 'p-aaaaaa',
  target: null,
});
const refused = (status, current) =>
  Object.assign(new Error('no'), { status, extra: current === undefined ? {} : { current } });

/** A sync over a server that answers from `answers`, with the timer run by hand. */
function make(answers = [], more = {}) {
  const posts = [];
  const seen = [];
  let timer = null;
  const sync = createSync({
    post(ws) {
      posts.push({ rev: ws.rev, name: ws.name, root: toWire(ws.root) });
      const next = answers.shift() ?? { rev: ws.rev + 1 };
      return next instanceof Error ? Promise.reject(next) : Promise.resolve(next);
    },
    schedule(fn, ms) {
      timer = { fn, ms };
      return timer;
    },
    cancel(held) {
      if (timer === held) timer = null;
    },
    onSaved: () => seen.push('saved'),
    onTaken: () => seen.push('taken'),
    onGone: () => seen.push('gone'),
    onError: (error) => seen.push(error.status ?? 'network'),
    ...more,
  });
  sync.reset(start());
  const tick = async () => {
    const held = timer;
    timer = null;
    held?.fn();
    await new Promise((done) => setTimeout(done, 0));
  };
  return { sync, posts, seen, tick, timer: () => timer };
}

const rename = (name) => ({ op: 'rename', name });

test('changes wait a moment and go out together', async () => {
  const { sync, posts, seen, tick, timer } = make();
  sync.op(sync.ws(), rename('One'));
  sync.op(sync.ws(), rename('Two'));
  assert.equal(posts.length, 0);
  assert.equal(timer().ms, 1000);
  await tick();
  assert.deepEqual(
    posts.map((p) => [p.rev, p.name]),
    [[1, 'Two']],
  );
  assert.equal(sync.ws().rev, 2);
  assert.equal(sync.busy(), false);
  assert.deepEqual(seen, ['saved']);
});

test('where this device looks is not saved, and a viewer saves nothing', async () => {
  const { sync, timer } = make();
  sync.op(sync.ws(), { op: 'focus', id: 'p-bbbbbb' });
  assert.equal(sync.ws().focus, 'p-bbbbbb');
  assert.equal(timer(), null);
  const viewer = make([], { canSave: () => false });
  viewer.sync.op(viewer.sync.ws(), rename('Mine'));
  assert.equal(viewer.sync.ws().name, 'Mine');
  assert.equal(viewer.timer(), null);
});

test("another device's version takes the changes made here", async () => {
  const server = { id: 'w-1', name: 'Theirs', rev: 5, root: two() };
  const { sync, posts, tick } = make([refused(409, server)]);
  sync.op(sync.ws(), { op: 'close', id: 'p-bbbbbb' });
  await tick();
  assert.equal(sync.ws().name, 'Theirs');
  await tick();
  assert.deepEqual(posts.at(-1), { rev: 5, name: 'Theirs', root: leaf('p-aaaaaa') });
  assert.equal(sync.ws().rev, 6);
});

test('after three conflicts the server wins; a deleted one is said', async () => {
  const theirs = (rev) => ({ id: 'w-1', name: 'Theirs', rev, root: two() });
  const answers = [5, 6, 7].map((rev) => refused(409, theirs(rev)));
  const { sync, seen, tick } = make(answers);
  sync.op(sync.ws(), { op: 'close', id: 'p-bbbbbb' });
  for (let i = 0; i < 3; i += 1) await tick();
  assert.deepEqual(seen, ['taken']);
  assert.equal(sync.ws().rev, 7);
  assert.equal(sync.busy(), false);
  const gone = make([refused(409, null)]);
  gone.sync.op(gone.sync.ws(), rename('x'));
  await gone.tick();
  assert.deepEqual(gone.seen, ['gone']);
});

test('what the server refuses is taken back; what did not reach it is kept', async () => {
  const large = make([refused(413)]);
  large.sync.op(large.sync.ws(), rename('Huge'));
  await large.tick();
  assert.equal(large.sync.ws().name, 'Main');
  assert.equal(large.sync.busy(), false);
  const away = make([new Error('offline')]);
  away.sync.op(away.sync.ws(), rename('Kept'));
  await away.tick();
  assert.deepEqual(away.seen, ['network']);
  assert.equal(away.timer().ms, 30000);
  await away.sync.flush();
  assert.equal(away.posts.at(-1).name, 'Kept');
  assert.equal(away.sync.pending(), 0);
});

test("another device's news waits for the save", async () => {
  const { sync, seen, tick } = make([], {
    onSaved: (ws) => seen.push(['saved', ws.rev]),
  });
  sync.op(sync.ws(), rename('One'));
  sync.setDirty();
  await tick();
  assert.deepEqual(seen, [['saved', 2]]);
  assert.equal(sync.dirty(), true);
  sync.take({ name: 'Theirs', rev: 9, root: two() });
  assert.equal(sync.dirty(), false);
  assert.equal(sync.ws().name, 'Theirs');
  assert.equal(sync.ws().focus, 'p-aaaaaa');
});

test('with the server away changes wait, except when the page is left', async () => {
  let away = true;
  const { sync, posts, tick } = make([], { paused: () => away });
  sync.op(sync.ws(), rename('One'));
  await tick();
  assert.equal(posts.length, 0);
  assert.equal(sync.pending(), 1);
  away = false;
  await sync.flush();
  assert.equal(posts.length, 1);
  away = true;
  sync.op(sync.ws(), rename('Two'));
  await sync.flush({ keepalive: true });
  assert.equal(posts.length, 2);
});

test('a refused save takes back what it carried; what came while it was out stays and is sent', async () => {
  let refuse = () => {};
  const held = new Promise((_, no) => {
    refuse = () => no(refused(413));
  });
  const { sync, posts, tick } = make([held]);
  sync.op(sync.ws(), rename('Huge'));
  await tick(); // out, waiting for the answer
  sync.op(sync.ws(), { op: 'ratio', path: [], ratio: 0.3 });
  refuse();
  await new Promise((done) => setTimeout(done, 0));
  assert.equal(sync.ws().name, 'Main');
  assert.equal(sync.ws().root.ratio, 0.3);
  assert.equal(sync.pending(), 1);
  await sync.flush();
  assert.deepEqual([posts.at(-1).name, posts.at(-1).root.ratio], ['Main', 0.3]);
  assert.equal(sync.pending(), 0);
});

test('what a page that went kept is laid over the server, unless the server holds it', async () => {
  const first = make([new Promise(() => {})]); // the save never comes back: the page goes
  first.sync.op(first.sync.ws(), rename('Mine'));
  await first.tick();
  first.sync.op(first.sync.ws(), { op: 'ratio', path: [], ratio: 0.3 });
  const kept = JSON.parse(JSON.stringify(first.sync.unsent()));
  assert.equal(kept.ops.length, 2);

  const lost = make(); // the save did not arrive: both are laid again and sent
  assert.deepEqual(lost.sync.replay(kept), { laid: 2, dropped: 0 });
  assert.equal(lost.timer().ms, 0);
  await lost.tick();
  assert.deepEqual([lost.posts[0].name, lost.posts[0].root.ratio], ['Mine', 0.3]);

  const landed = make(); // the server has them already: nothing is done twice
  landed.sync.reset({ ...start(), name: 'Mine', root: fromWire({ ...two(), ratio: 0.3 }) });
  assert.deepEqual(landed.sync.replay(kept), { laid: 0, dropped: 0 });
  assert.equal(landed.sync.pending(), 0);

  const changed = make(); // another device closed the pane a change was about: it is counted
  const gone = { op: 'state', id: 'p-cccccc', state: {} };
  assert.deepEqual(changed.sync.replay({ ...kept, ops: [gone, ...kept.ops] }), {
    laid: 2,
    dropped: 1,
  });
  assert.equal(make().sync.unsent(), null);
});
