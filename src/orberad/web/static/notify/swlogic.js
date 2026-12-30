// What the service worker decides, without any browser object. The server puts this file in front
// of sw.js and drops the `export`s, so each export starts its line.

export const KINDS = [
  'permission',
  'question',
  'error',
  'done',
  'handoff',
  'limited',
  'device',
  'test',
];

export const DEFAULTS = {
  kinds: {},
  show_text: false,
  quiet: null,
  muted_until: null,
  channels: { webpush: true, page: true },
};

// None of them answers a prompt: a reply only opens the app, which asks before it sends.
const ACTIONS = { open: 'Open', reply: 'Reply', seen: 'Mark seen', mute: 'Mute 1 h' };
const HOME = '/app/agents';
const ICON = '/static/icons/app-192.png';
export const REPLY_MAX = 2000;

const cut = (value, length) => (typeof value === 'string' ? value.slice(0, length) : '');

function safeUrl(url) {
  if (typeof url !== 'string' || !/^\/app\/[A-Za-z0-9/_.%-]*$/.test(url)) return HOME;
  // the browser would resolve dot segments, also encoded ones, to somewhere else
  return /(^|\/)(\.|%2e){1,2}(\/|$)/i.test(url) ? HOME : url;
}

/** The payload of a push, clamped; null when it is not one of version 1. */
export function readPayload(text) {
  let p;
  try {
    p = JSON.parse(text);
  } catch {
    return null;
  }
  if (p?.v !== 1 || typeof p.title !== 'string' || !p.title) return null;
  const actions = Array.isArray(p.actions) ? p.actions : [];
  return {
    id: cut(p.id, 64),
    kind: cut(p.kind, 64),
    title: cut(p.title, 120),
    text: cut(p.text, 160),
    detail: cut(p.detail, 100),
    url: safeUrl(p.url),
    tag: cut(p.tag, 64),
    since: cut(p.since, 40),
    count: Number.isInteger(p.count) && p.count > 0 ? p.count : 0,
    actions: actions.filter((action) => Object.hasOwn(ACTIONS, action)),
  };
}

/** '/app/agents/<host>/<key>' -> 'host/key', else null. */
export function refFromUrl(url) {
  const found = /^\/app\/agents\/([^/?#]+)\/([^/?#]+)$/.exec(url ?? '');
  if (!found) return null;
  let parts;
  try {
    parts = found.slice(1).map((part) => decodeURIComponent(part));
  } catch {
    return null;
  }
  const bad = parts.some((part) => part === '.' || part === '..' || part.includes('/'));
  return bad ? null : parts.join('/');
}

/** The arguments of showNotification. Buttons are cut to what the platform can show
 *  (`Notification.maxActions`). The reply button is a text input where the platform supports it
 *  (Android Chrome); elsewhere an unknown `type` makes it a plain button. */
export function notificationFor(p, maxActions = 2) {
  const data = { url: p.url, ref: refFromUrl(p.url), since: p.since, kind: p.kind, id: p.id };
  const actions = p.actions
    .slice(0, maxActions)
    .map((action) =>
      action === 'reply'
        ? { action, title: ACTIONS[action], type: 'text', placeholder: 'Answer the agent…' }
        : { action, title: ACTIONS[action] },
    );
  const body = p.detail ? `${p.text} · ${p.detail}` : p.text;
  const held = p.kind === 'permission' || p.kind === 'question'; // stays until it is looked at
  return [
    p.title,
    // renotify is refused without a tag
    {
      body,
      tag: p.tag || 'orberad',
      data,
      actions,
      renotify: true,
      requireInteraction: held,
      icon: ICON,
      badge: ICON,
    },
  ];
}

export function appInForeground(clients) {
  return clients.some((client) => client.visibilityState === 'visible' && client.focused);
}

/** The url a window is opened with for a reply: the text rides in the fragment, which never
 *  reaches a server; the page only offers it for sending. */
export function replyUrl(url, text) {
  const cut = [...String(text).replace(/\p{Surrogate}/gu, '\ufffd')].slice(0, 500).join('');
  return `${url}#reply=${encodeURIComponent(cut)}`;
}

/** What a click does: {open: url}, {reply: {ref, url, text}} or {post: path, body}. Never anything
 *  that answers a permission prompt: there is no such action.
 * @param {string} action @param {{url?: string, since?: string}} [data] @param {string} [reply] */
export function clickPlan(action, data, reply) {
  const url = safeUrl(data?.url);
  const ref = refFromUrl(url);
  if (action === 'mute') return { post: '/api/notify/mute', body: { minutes: 60 } };
  if (action === 'seen' && ref) {
    const path = ref.split('/').map(encodeURIComponent).join('/');
    return {
      post: `/api/agents/${path}/seen`,
      body: data.since ? { expect_since: data.since } : {},
    };
  }
  const text = action === 'reply' && ref ? replyText(reply) : '';
  return text ? { reply: { ref, url, text } } : { open: url };
}

/** The text of a reply, trimmed and capped, or ''. */
export function replyText(value) {
  return typeof value === 'string' ? value.trim().slice(0, REPLY_MAX) : '';
}

/** The base64url key of the server as the bytes `pushManager.subscribe` wants. */
export function keyBytes(b64u) {
  const pad = '='.repeat((4 - (b64u.length % 4)) % 4);
  const raw = atob((b64u + pad).replace(/-/g, '+').replace(/_/g, '/'));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

/** Same key, byte for byte? (`options.applicationServerKey` of an existing subscription against
 *  the server's current key.) */
export function sameKey(buffer, b64u) {
  if (!buffer) return false;
  const a = new Uint8Array(buffer),
    b = keyBytes(b64u);
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

/** One line for the settings page.
 * @param {{available: boolean, supported: boolean, permission: string, subscribed: boolean,
 *   muted_until?: string|null, now?: number}} device */
export function statusLine({ available, supported, permission, subscribed, muted_until, now }) {
  if (!available) return 'Not available on this server.';
  if (!supported) return 'This browser cannot receive push notifications.';
  if (permission === 'denied') return 'Blocked in the browser settings for this site.';
  if (!subscribed) {
    return permission === 'granted'
      ? 'Allowed, not subscribed on this device.'
      : 'Off on this device.';
  }
  const until = Date.parse(muted_until ?? '');
  if (until > (now ?? Date.now())) {
    return `On, muted until ${new Date(until).toTimeString().slice(0, 5)}.`;
  }
  return 'On for this device.';
}

/**
 * The server's quiet-hours rule, for the page's preview. `now` is in milliseconds; a zone of the
 * form "+HH:MM" is read from `quiet`, any other needs its offset east of UTC in minutes.
 */
export function inQuiet(quiet, now, tzOffsetMin = 0) {
  if (!quiet) return false;
  const minutes = (text) => {
    const found = /^(\d\d):(\d\d)$/.exec(text ?? '');
    return found ? Number(found[1]) * 60 + Number(found[2]) : null;
  };
  const from = minutes(quiet.from);
  const to = minutes(quiet.to);
  if (from === null || to === null || from === to) return false;
  const zone = /^([+-])(\d\d:\d\d)$/.exec(quiet.tz ?? '');
  const offset = zone ? (zone[1] === '-' ? -1 : 1) * minutes(zone[2]) : tzOffsetMin;
  const at = (((Math.floor(now / 60000) + offset) % 1440) + 1440) % 1440;
  return from < to ? at >= from && at < to : at >= from || at < to;
}
