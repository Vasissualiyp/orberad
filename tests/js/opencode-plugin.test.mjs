import assert from 'node:assert/strict';
import * as fs from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { makePlugin } from '../../src/orberad/harness/opencode/plugin/index.js';

const ROOT = 'ses_0000demo';
const CHILD = 'ses_0000child';
const name = (n) => `${String(n).padStart(32, '0')}.json`;
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

/** A started plugin with a scripted event stream and recorders for everything it calls. */
async function start({ events = [], env = {}, files = fs, form = {} } = {}) {
  const dir = fs.mkdtempSync(join(tmpdir(), 'orberad-oc-'));
  const inbox = join(dir, 'in');
  const replies = join(dir, 'out');
  fs.mkdirSync(inbox);
  fs.mkdirSync(replies);
  const reports = [];
  const calls = [];
  const timers = { tick: null, cleared: false };
  const spawn = (command, args) => {
    const child = { on() {}, unref() {} };
    child.stdin = {
      on() {},
      end: (body) => reports.push({ argv: [command, ...args], data: JSON.parse(body) }),
    };
    return child;
  };
  const call = (op, result) => async (args) => {
    calls.push([op, args]);
    return result;
  };
  let signal;
  const ctx = {
    event: {
      async *subscribe(options) {
        signal = options.signal;
        yield* events;
      },
    },
    permission: { get: call('permission.get'), reply: call('permission.reply') },
    session: {
      form: { get: call('form.get', form), reply: call('form.reply') },
      switchModel: call('switchModel'),
    },
  };
  const plugin = makePlugin({
    spawn,
    fs: files,
    env: {
      ORBERAD_OC_HOOK: '["py","-m","hook","opencode"]',
      ORBERAD_OC_INBOX: inbox,
      ORBERAD_OC_REPLIES: replies,
      ...env,
    },
    setInterval: (tick) => (timers.tick = tick),
    clearInterval: () => (timers.cleared = true),
  });
  const cleanup = await plugin.setup(ctx);
  await settle();
  const put = (n, body) => fs.writeFileSync(join(inbox, n), body);
  const reply = (n) => JSON.parse(fs.readFileSync(join(replies, n), 'utf8'));
  const tick = async () => {
    timers.tick();
    await settle();
  };
  return {
    reports,
    calls,
    timers,
    cleanup,
    inbox,
    replies,
    put,
    reply,
    tick,
    signal: () => signal,
  };
}

const event = (type, data) => ({ type, data: { sessionID: ROOT, ...data } });
const request = (op, args) => JSON.stringify({ id: 'x', op, args: { sessionID: ROOT, ...args } });

test('reports the listed events of the root session only', async () => {
  const run = await start({
    events: [
      event('session.created', {}),
      { type: 'session.created', data: { sessionID: CHILD, parentID: ROOT } },
      event('session.execution.started', { sessionID: CHILD }),
      event('session.inbox.enqueued', { item: { type: 'synthetic' } }),
      event('session.inbox.enqueued', { item: { type: 'user' } }),
      event('session.text.delta', { delta: 'x' }),
      event('session.text.ended', { text: 'Hello!' }),
      event('session.execution.succeeded', {}),
      { type: 'form.created', data: { form: { id: 'frm_1', sessionID: CHILD } } },
    ],
  });
  assert.deepEqual(
    run.reports.map((r) => r.argv.at(-1)),
    ['session.created', 'session.inbox.enqueued', 'session.execution.succeeded', 'form.created'],
  );
  assert.deepEqual(run.reports[3].data, {
    form: { id: 'frm_1', sessionID: CHILD },
    child: true,
  });
  assert.deepEqual(run.reports[0].argv.slice(0, 4), ['py', '-m', 'hook', 'opencode']);
  assert.equal(run.reports[2].data.last_output, 'Hello!');
  assert.equal(run.reports[2].data.background, '');
});

test("a subagent's permission prompts and forms are reported, marked, and nothing else", async () => {
  const run = await start({
    events: [
      { type: 'session.created', data: { sessionID: CHILD, parentID: ROOT } },
      event('session.execution.started', { sessionID: CHILD }),
      event('permission.asked', { sessionID: CHILD, id: 'per_9' }),
      event('session.text.ended', { sessionID: CHILD, text: 'x' }),
      event('permission.replied', { sessionID: CHILD, requestID: 'per_9' }),
      event('session.execution.succeeded', { sessionID: CHILD }),
    ],
  });
  assert.deepEqual(
    run.reports.map((r) => [r.argv.at(-1), r.data.sessionID, r.data.child]),
    [
      ['permission.asked', CHILD, true],
      ['permission.replied', CHILD, true],
    ],
  );
});

test('background work is reported when its text changes', async () => {
  const job = (id, kind, status, sessionID = ROOT) => ({
    type: 'experimental.job.updated',
    data: { info: { id, kind, status, sessionID } },
  });
  const run = await start({
    env: { ORBERAD_OC_SESSION: ROOT },
    events: [
      job('a', 'shell', 'running'),
      job('a', 'shell', 'running'),
      job('b', 'subagent', 'running'),
      job('c', 'subagent', 'running'),
      job('d', 'shell', 'running', CHILD),
      job('a', 'shell', 'completed'),
    ],
  });
  assert.deepEqual(
    run.reports.map((r) => r.data.background),
    ['1 shell', '1 shell · 1 subagent', '1 shell · 2 subagents', '2 subagents'],
  );
});

test('does inbox requests and writes replies', async () => {
  const run = await start();
  run.put(name(1), request('permission.reply', { requestID: 'per_1', decision: 'once' }));
  await run.tick();
  assert.deepEqual(run.calls, [
    ['permission.get', { sessionID: ROOT, requestID: 'per_1' }],
    ['permission.reply', { sessionID: ROOT, requestID: 'per_1', decision: 'once' }],
  ]);
  assert.deepEqual(run.reply(name(1)), { id: name(1).slice(0, 32), ok: true });
  assert.deepEqual(fs.readdirSync(run.inbox), []);
});

test('refuses what is closed, unknown or malformed', async () => {
  const run = await start({ form: { state: { status: 'answered' } } });
  run.put(name(1), request('session.form.reply', { formID: 'frm_1', answer: {} }));
  run.put(name(2), request('session.remove', {}));
  run.put(name(3), request('permission.reply', { requestID: 'p', decision: 'yes' }));
  run.put(name(4), 'not json');
  await run.tick();
  for (const n of [1, 2, 3, 4]) assert.equal(run.reply(name(n)).ok, false);
  assert.deepEqual(
    run.calls.map((c) => c[0]),
    ['form.get'],
  );
});

test('leaves files with a bad name or too large alone', async () => {
  const run = await start();
  run.put('note.json', request('session.switchModel', {}));
  run.put(name(1), ' '.repeat(65537));
  await run.tick();
  assert.equal(fs.readdirSync(run.inbox).length, 2);
  assert.deepEqual(fs.readdirSync(run.replies), []);
});

test('skips a request somebody else took', async () => {
  const taken = {
    ...fs,
    unlinkSync: () => {
      throw new Error('ENOENT');
    },
  };
  const run = await start({ files: taken });
  run.put(name(1), request('permission.reply', { requestID: 'per_1', decision: 'once' }));
  await run.tick();
  assert.deepEqual(run.calls, []);
  assert.deepEqual(fs.readdirSync(run.replies), []);
});

test('does nothing without a hook command; cleanup stops polling', async () => {
  const idle = await start({
    env: { ORBERAD_OC_HOOK: '' },
    events: [event('session.created', {})],
  });
  assert.equal(idle.timers.tick, null);
  assert.deepEqual(idle.reports, []);
  idle.cleanup();
  const run = await start();
  run.cleanup();
  assert.ok(run.timers.cleared);
  assert.ok(run.signal().aborted);
});
