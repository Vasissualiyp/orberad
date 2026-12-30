import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import {
  appInForeground,
  clickPlan,
  DEFAULTS,
  inQuiet,
  keyBytes,
  KINDS,
  notificationFor,
  readPayload,
  refFromUrl,
  replyText,
  replyUrl,
  sameKey,
  statusLine,
} from '../../src/agentctl_core/web/static/notify/swlogic.js';

const payload = (more) =>
  JSON.stringify({
    v: 1,
    id: 'n-1',
    kind: 'question',
    title: 'alice-api asked a question',
    text: 'web/api',
    url: '/app/agents/box1/a1',
    tag: 'a-1',
    since: '2030-01-01T00:00:00Z',
    count: 2,
    actions: ['open', 'reply'],
    ...more,
  });

test('a payload of version 1 is read and clamped', () => {
  const long = 'x'.repeat(500);
  const p = readPayload(payload({ title: long, text: long, detail: long }));
  assert.deepEqual([p.title.length, p.text.length, p.detail.length], [120, 160, 100]);
  for (const bad of [
    undefined,
    '',
    'no',
    '[]',
    'null',
    payload({ v: 2 }),
    payload({ title: '' }),
  ]) {
    assert.equal(readPayload(bad), null, String(bad));
  }
});

test('a url that leaves the app becomes the list of agents', () => {
  for (const url of [
    'https://example.com/',
    '//example.com/app/x',
    '/api/agents',
    '/app/../api/session',
    '/app/%2e%2E/api',
    '/app/a?x=1',
    7,
  ]) {
    assert.equal(readPayload(payload({ url })).url, '/app/agents', String(url));
  }
  assert.equal(readPayload(payload({})).url, '/app/agents/box1/a1');
});

test('a notification has at most the buttons asked for, none answering a prompt', () => {
  const p = readPayload(payload({ actions: ['open', 'answer', 'allow', 'seen', 'mute', 'send'] }));
  assert.deepEqual(p.actions, ['open', 'seen', 'mute']);
  const [title, options] = notificationFor(p, 2);
  assert.equal(title, 'alice-api asked a question');
  assert.deepEqual(
    options.actions.map((a) => a.action),
    ['open', 'seen'],
  );
  assert.equal(options.body, 'web/api');
  assert.equal(options.tag, 'a-1');
  assert.equal(options.renotify, true);
  assert.deepEqual(options.data, {
    url: '/app/agents/box1/a1',
    ref: 'box1/a1',
    since: '2030-01-01T00:00:00Z',
    kind: 'question',
    id: 'n-1',
  });
  const detailed = notificationFor(readPayload(payload({ detail: 'npm test' })))[1];
  assert.equal(detailed.body, 'web/api · npm test');
  assert.ok(notificationFor(readPayload(payload({ tag: '' })))[1].tag);
});

test('a ref comes from an agent url only', () => {
  assert.equal(refFromUrl('/app/agents/box1/a%201'), 'box1/a 1');
  for (const url of [
    '/app/agents',
    '/app/settings',
    '/app/agents/box1/a/b',
    '/app/agents/box1/%2F',
    '/app/agents/box1/%E0',
    undefined,
  ]) {
    assert.equal(refFromUrl(url), null, String(url));
  }
});

test('what each click does', () => {
  const data = { url: '/app/agents/box1/a1', since: 's' };
  assert.deepEqual(clickPlan('', data), { open: data.url });
  assert.deepEqual(clickPlan('open', data), { open: data.url });
  assert.deepEqual(clickPlan('seen', data), {
    post: '/api/agents/box1/a1/seen',
    body: { expect_since: 's' },
  });
  assert.deepEqual(clickPlan('seen', { url: data.url, since: '' }).body, {});
  assert.deepEqual(clickPlan('mute', data), { post: '/api/notify/mute', body: { minutes: 60 } });
  assert.deepEqual(clickPlan('reply', data, '  yes, use postgres & retry  '), {
    reply: { ref: 'box1/a1', url: data.url, text: 'yes, use postgres & retry' },
  });
  assert.deepEqual(clickPlan('reply', data, '   '), { open: data.url });
  assert.deepEqual(clickPlan('reply', data), { open: data.url });
  // no agent: nothing to reply to or mark
  assert.deepEqual(clickPlan('reply', { url: '/app/settings' }, 'x'), { open: '/app/settings' });
  assert.deepEqual(clickPlan('seen', { url: '/app/settings' }), { open: '/app/settings' });
  assert.deepEqual(clickPlan('', undefined), { open: '/app/agents' });
  for (const action of ['allow', 'deny', '1', 'yes', 'answer']) {
    assert.deepEqual(clickPlan(action, data, 'x'), { open: data.url }, action);
  }
});

test('a reply opens with its text in the fragment only', () => {
  assert.equal(
    replyUrl('/app/agents/box1/a1', 'yes & no'),
    '/app/agents/box1/a1#reply=yes%20%26%20no',
  );
  const long = replyUrl('/app/agents/box1/a1', '€'.repeat(800)).split('#reply=')[1];
  assert.equal(decodeURIComponent(long), '€'.repeat(500));
  assert.doesNotThrow(() => replyUrl('/app', 'a\ud800'));
  assert.equal(replyText(' hi '), 'hi');
  assert.equal(replyText(undefined), '');
  assert.equal(replyText(7), '');
  assert.equal(replyText('x'.repeat(3000)).length, 2000);
});

test('the reply button takes text, and a prompt or a question stays on the screen', () => {
  const made = (kind, actions) => notificationFor(readPayload(payload({ kind, actions })), 3)[1];
  const question = made('question', ['reply', 'open']);
  assert.equal(question.actions[0].type, 'text');
  assert.ok(question.actions[0].placeholder);
  assert.equal(question.actions[1].type, undefined);
  assert.equal(question.requireInteraction, true);
  assert.equal(made('permission', ['open']).requireInteraction, true);
  assert.equal(made('done', ['open']).requireInteraction, false);
  assert.equal(question.icon, '/static/icons/app-192.png');
});

test('the key of the server as bytes, and whether a subscription was made for it', () => {
  assert.deepEqual([...keyBytes('AQID_w')], [1, 2, 3, 255]); // 01 02 03 ff
  assert.ok(sameKey(Uint8Array.from([1, 2, 3, 255]).buffer, 'AQID_w'));
  assert.ok(!sameKey(Uint8Array.from([1, 2, 3]).buffer, 'AQID_w'));
  assert.ok(!sameKey(null, 'AQID_w'));
});

test('the line about this device', () => {
  const on = { available: true, supported: true, permission: 'granted', subscribed: true };
  assert.match(statusLine({ ...on, available: false }), /Not available/);
  assert.match(statusLine({ ...on, supported: false }), /cannot/);
  assert.match(statusLine({ ...on, permission: 'denied' }), /Blocked/);
  assert.match(statusLine({ ...on, permission: 'default', subscribed: false }), /Off/);
  assert.match(statusLine({ ...on, subscribed: false }), /not subscribed/);
  assert.match(statusLine(on), /On for this device/);
  const until = '2030-01-01T12:00:00Z';
  assert.match(
    statusLine({ ...on, muted_until: until, now: Date.parse(until) - 1000 }),
    /muted until/,
  );
  assert.match(
    statusLine({ ...on, muted_until: until, now: Date.parse(until) + 1000 }),
    /On for this/,
  );
});

test('the app is in the foreground only when visible and focused', () => {
  assert.equal(appInForeground([]), false);
  assert.equal(appInForeground([{ visibilityState: 'visible', focused: false }]), false);
  assert.equal(appInForeground([{ visibilityState: 'hidden', focused: true }]), false);
  assert.equal(appInForeground([{ visibilityState: 'visible', focused: true }]), true);
});

test('quiet hours wrap past midnight in the zone', () => {
  const at = (hh, mm = 0) => Date.UTC(2030, 0, 1, hh, mm);
  const night = { from: '22:00', to: '07:00', tz: '+02:00' };
  assert.equal(inQuiet(night, at(20)), true);
  assert.equal(inQuiet(night, at(4, 59)), true);
  assert.equal(inQuiet(night, at(5)), false);
  assert.equal(inQuiet(night, at(19, 59)), false);
  assert.equal(inQuiet({ ...night, tz: '-01:00' }, at(23)), true);
  assert.equal(inQuiet({ from: '09:00', to: '10:00', tz: 'Etc/Named' }, at(8), 60), true);
  assert.equal(inQuiet({ from: '09:00', to: '09:00', tz: '+00:00' }, at(9)), false);
  assert.equal(inQuiet(null, at(9)), false);
});

const server = (name) =>
  readFileSync(new URL(`../../src/agentctl_core/notify/${name}`, import.meta.url), 'utf8');

test('the defaults and kinds are those of the server', () => {
  const literal = /^DEFAULTS[^=]*=\s*(\{.*?^\})/ms.exec(server('policy.py'))[1];
  const json = literal
    .replace(/\bTrue\b/g, 'true')
    .replace(/\bFalse\b/g, 'false')
    .replace(/\bNone\b/g, 'null')
    .replace(/,(\s*[}\]])/g, '$1');
  assert.deepEqual(DEFAULTS, JSON.parse(json));
  const kinds = [...server('kinds.py').matchAll(/NotifyKind\("([a-z]+)"/g)].map((m) => m[1]);
  assert.deepEqual(KINDS, kinds);
});

test('how to allow notifications again depends on the browser and on an installed app', async () => {
  const { unblockHint } = await import('../../src/agentctl_core/web/static/notify/hints.js');
  const chrome = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36';
  const firefox = 'Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Firefox/130.0';
  const safari = 'Mozilla/5.0 (Macintosh) AppleWebKit/605.1.15 Version/18.0 Safari/605.1.15';
  const phone =
    'Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/130.0 Mobile Safari/537.36';
  assert.match(unblockHint(chrome, false), /Site settings/);
  assert.match(unblockHint(firefox, false), /blocked notifications/);
  assert.match(unblockHint(safari, false), /Safari, Settings, Websites/);
  assert.match(unblockHint(phone, true), /phone's settings/);
  assert.match(unblockHint(phone, false), /Site settings/);
});
