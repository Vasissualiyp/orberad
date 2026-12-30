// The plugin of Orberad inside an agent's own opencode server: it reports events through the hook
// command and does what is put into the agent's inbox directory. Every failure is swallowed: the
// agent must not notice that it is watched.
import { spawn } from 'node:child_process';
import * as fs from 'node:fs';
import * as path from 'node:path';

const REPORTED = new Set([
  'session.inbox.enqueued',
  'session.execution.started',
  'session.execution.succeeded',
  'session.execution.failed',
  'session.execution.interrupted',
  'permission.asked',
  'permission.replied',
  'form.created',
  'form.replied',
  'form.cancelled',
]);
// A subagent's prompts wait for the person too: they are reported, marked, on the parent.
const FROM_CHILDREN = new Set([...REPORTED].filter((t) => /^(permission|form)\./.test(t)));
const MAX_REPORT = 900000; // the hook reads at most 1 MiB
const MAX_REQUEST = 65536;
const REQUEST_NAME = /^[0-9a-f]{32}\.json$/;
const POLL_MS = 300;

const isText = (/** @type {any} */ v) => typeof v === 'string' && v !== '';
const isObject = (/** @type {any} */ v) => v !== null && typeof v === 'object' && !Array.isArray(v);

/** Does one request of the inbox; throws when it cannot or must not. */
async function perform(/** @type {any} */ ctx, /** @type {string} */ op, /** @type {any} */ args) {
  if (!isObject(args) || !isText(args.sessionID)) throw new Error('bad arguments');
  const { sessionID, requestID, decision, formID, answer, model } = args;
  if (op === 'permission.reply') {
    if (!isText(requestID) || !['once', 'always', 'reject'].includes(decision))
      throw new Error('bad arguments');
    await ctx.permission.get({ sessionID, requestID }); // fails when no longer pending
    await ctx.permission.reply({ sessionID, requestID, decision });
  } else if (op === 'session.form.reply') {
    if (!isText(formID) || !isObject(answer)) throw new Error('bad arguments');
    const form = await ctx.session.form.get({ sessionID, formID });
    const status = form?.state?.status;
    if (status && status !== 'pending') throw new Error('the question is no longer open');
    await ctx.session.form.reply({ sessionID, formID, answer });
  } else if (op === 'session.switchModel') {
    if (!isText(model?.providerID) || !isText(model?.id)) throw new Error('bad arguments');
    await ctx.session.switchModel({ sessionID, model });
  } else {
    throw new Error('unknown request');
  }
}

/**
 * @param {{spawn: any, fs: any, env: Record<string, string | undefined>,
 *   setInterval: any, clearInterval: any}} deps
 */
export function makePlugin(deps) {
  const { env, fs: files } = deps;

  async function setup(/** @type {any} */ ctx) {
    let hook;
    try {
      hook = JSON.parse(env.ORBERAD_OC_HOOK ?? '');
    } catch {
      return () => {};
    }
    if (!Array.isArray(hook) || !hook.length) return () => {};
    const children = new Set();
    const lastText = new Map();
    const jobs = new Map();
    let root = env.ORBERAD_OC_SESSION || '';
    let background = '';

    function report(/** @type {string} */ event, /** @type {any} */ data) {
      try {
        let body = JSON.stringify(data);
        if (new TextEncoder().encode(body).length > MAX_REPORT) {
          const { sessionID, id, requestID, form } = data;
          const short = form && { id: form.id, sessionID: form.sessionID };
          body = JSON.stringify({ sessionID, id, requestID, form: short });
        }
        const child = deps.spawn(hook[0], [...hook.slice(1), event], {
          stdio: ['pipe', 'ignore', 'ignore'],
          detached: true,
          env,
        });
        child.on('error', () => {});
        child.stdin.on('error', () => {});
        child.stdin.end(body);
        child.unref();
      } catch {
        // a report that cannot be sent is lost
      }
    }

    function jobChanged(/** @type {any} */ info) {
      if (!info || info.sessionID !== root) return;
      jobs.set(info.id, { kind: info.kind, status: info.status });
      const running = new Map();
      for (const job of jobs.values())
        if (job.status === 'running') running.set(job.kind, (running.get(job.kind) || 0) + 1);
      const text = [...running].map(([kind, n]) => `${n} ${kind}${n > 1 ? 's' : ''}`).join(' · ');
      if (text === background) return;
      background = text;
      report('orberad.background', { sessionID: root, background });
    }

    function handle(/** @type {any} */ event) {
      const { type } = event;
      const data = event.data || {};
      if (type === 'session.created') {
        if (data.parentID) {
          children.add(data.sessionID);
          return;
        }
        root = data.sessionID;
        jobs.clear();
        background = '';
        report(type, data);
        return;
      }
      const id = data.sessionID || data.form?.sessionID || data.info?.sessionID;
      if (children.has(id)) {
        if (FROM_CHILDREN.has(type)) report(type, { ...data, child: true });
        return;
      }
      if (type === 'session.text.ended') lastText.set(id, data.text);
      else if (type === 'experimental.job.updated') jobChanged(data.info);
      else if (REPORTED.has(type)) {
        if (type === 'session.inbox.enqueued' && data.item?.type !== 'user') return;
        const extra = { background };
        if (type === 'session.execution.succeeded') extra.last_output = lastText.get(id) || '';
        report(type, { ...data, ...extra });
      }
    }

    async function serve(/** @type {string} */ name) {
      const request = path.join(env.ORBERAD_OC_INBOX, name);
      let raw;
      try {
        const stat = files.lstatSync(request);
        if (!stat.isFile() || stat.size > MAX_REQUEST) return;
        raw = files.readFileSync(request, 'utf8');
        files.unlinkSync(request); // whoever removes it does it
      } catch {
        return;
      }
      const reply = { id: name.slice(0, -'.json'.length), ok: true };
      try {
        const { op, args } = JSON.parse(raw);
        await perform(ctx, op, args);
      } catch (error) {
        Object.assign(reply, { ok: false, error: String(error?.message ?? error).slice(0, 300) });
      }
      try {
        const target = path.join(env.ORBERAD_OC_REPLIES, name);
        files.writeFileSync(`${target}.tmp`, JSON.stringify(reply), { mode: 0o600 });
        files.renameSync(`${target}.tmp`, target);
      } catch {
        // the asker times out
      }
    }

    function poll() {
      let names;
      try {
        names = files.readdirSync(env.ORBERAD_OC_INBOX);
      } catch {
        return;
      }
      for (const name of names) if (REQUEST_NAME.test(name)) void serve(name);
    }

    const controller = new AbortController();
    void (async () => {
      try {
        for await (const event of ctx.event.subscribe({ signal: controller.signal })) {
          try {
            handle(event);
          } catch {
            // one odd event must not end the reports
          }
        }
      } catch {
        // aborted, or the server is going away
      }
    })();
    const timer = deps.setInterval(poll, POLL_MS);
    return () => {
      controller.abort();
      deps.clearInterval(timer);
    };
  }

  return { id: 'orberad-report', setup };
}

const env = globalThis.process.env;
export default makePlugin({ spawn, fs, env, setInterval, clearInterval });
