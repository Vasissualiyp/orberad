// Notifications in the page: subscribe this device to push and keep the server's copy fresh, say
// whether the app is being looked at, and take what arrives while it is open. The server decides
// what to send, the worker shows it (sw.js), the pure parts are in swlogic.js. One per page.

import { needsYouCount } from '../kernel/cards.js';
import { dockCovers } from '../kernel/router.js';
import { load, save } from '../kernel/storage.js';
import { openReply } from './reply.js';
import { keyBytes, notificationFor, readPayload, refFromUrl, sameKey } from './swlogic.js';

const PRESENCE_MS = 60_000; // the server forgets a device that was looking after 90 s
const RECENT = 30;
/** Of the three toast places (shell/ui.js), those news may take. */
const NEWS_TOASTS = 2;
const LOUD = new Set(['permission', 'question', 'error']);

export const supported = () =>
  'serviceWorker' in navigator && 'PushManager' in window && typeof Notification !== 'undefined';
// set while this device is subscribed: the in-page notifications then stand down
const pushOn = () => load('notify.push', false) === true;
export const timeZone = () => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone;
  } catch {
    return '';
  }
};

/** An installed app (a window of its own), from the display-mode media query and iOS's flag. */
export function isStandalone(win = globalThis) {
  const shown = (mode) => win.matchMedia?.(`(display-mode: ${mode})`).matches;
  return Boolean(
    shown('standalone') || shown('minimal-ui') || /** @type {any} */ (win.navigator)?.standalone,
  );
}

let registered = null;
function register() {
  if (!('serviceWorker' in navigator)) return Promise.resolve(null);
  // http without localhost has no worker
  registered ??= navigator.serviceWorker.register('/sw.js').catch((error) => {
    console.warn('no notification worker', error);
    registered = null;
    return null;
  });
  return registered;
}

async function registration() {
  if (!(await register())) throw new Error('This browser could not start the notification worker.');
  return navigator.serviceWorker.ready;
}

export const loadState = (sdk) => sdk.api.get('/api/notify');

/** Ask permission (must run inside a click), subscribe with the server's key, tell the server. */
export async function enable(sdk) {
  if (!supported()) throw new Error('This browser cannot receive push notifications.');
  // asked before anything is awaited: a browser refuses once the click is over
  const perm =
    Notification.permission === 'granted' ? 'granted' : await Notification.requestPermission();
  if (perm !== 'granted') {
    throw new Error('Notifications are blocked: allow them for this site in the browser settings.');
  }
  const st = await loadState(sdk);
  if (!st.available) throw new Error('Push is not set up on the server.');
  const reg = await registration();
  let sub = await reg.pushManager.getSubscription();
  if (sub && !sameKey(sub.options?.applicationServerKey, st.key)) {
    await sub.unsubscribe(); // the server's key changed
    sub = null;
  }
  sub ??= await reg.pushManager.subscribe({
    userVisibleOnly: true,
    applicationServerKey: keyBytes(st.key),
  });
  await sdk.api.post('/api/notify/subscribe', { subscription: sub.toJSON() });
  save('notify.push', true);
}

export async function disable(sdk) {
  try {
    const sub = await (await registration()).pushManager.getSubscription();
    if (sub) await sub.unsubscribe();
  } catch {
    /* the server forgets it anyway */
  }
  try {
    await sdk.api.post('/api/notify/unsubscribe', {});
  } catch {
    /* offline: the push service drops it on the next send */
  }
  save('notify.push', false);
}

/** A page that opens while push is on keeps the server's copy fresh (clock zone for the quiet
 *  hours; a subscription the browser dropped). */
export async function refresh(sdk) {
  if (!supported() || !pushOn() || Notification.permission !== 'granted') return;
  try {
    const st = await loadState(sdk);
    if (!st.available) return;
    const sub = await (await registration()).pushManager.getSubscription();
    if (!st.subscribed || !sub) {
      save('notify.push', false);
      if (!sub && st.subscribed) await sdk.api.post('/api/notify/unsubscribe', {});
      return;
    }
    const quiet = st.settings.quiet;
    if (quiet && quiet.tz !== timeZone()) {
      const settings = { quiet: { ...quiet, tz: timeZone() } };
      await sdk.api.post('/api/notify/settings', { settings });
    }
  } catch {
    /* offline */
  }
}

let offer = null; // the browser's install prompt, kept until used
let client = null;

/** Keeps a beforeinstallprompt event that came after the client started. */
export function offerInstall(event) {
  offer = event;
  client?.installChanged();
}

/** What the page's Install row needs; null when there is nothing to offer. */
export function installOffer() {
  if (!offer || isStandalone()) return null;
  const event = offer;
  return {
    async prompt() {
      offer = null; // a prompt is used once
      client?.installChanged();
      try {
        const answer = await event.prompt();
        return (answer?.outcome ?? (await event.userChoice)?.outcome) || 'dismissed';
      } catch {
        return 'dismissed';
      }
    },
  };
}

const present = () => document.visibilityState === 'visible' && document.hasFocus();

// Tabs of one browser share its locks. Without push each of them hears a note, so a tab that is
// being looked at holds LOOKING, and only one of the others shows the browser's notification.
const LOOKING = 'orberad.looking';
const ONCE_MS = 5000; // the other tabs have had their frame by then
const forAWhile = () => new Promise((done) => setTimeout(done, ONCE_MS));

/** Show `p` as a notification of this browser, unless the app is looked at or a tab already did. */
async function showLocally(p) {
  const locks = navigator.locks;
  if (locks && (await locks.query()).held?.some((lock) => lock.name === LOOKING)) return;
  const show = async () => {
    const reg = await registration();
    const [title, options] = notificationFor(p, 0);
    await reg.showNotification(String(title), /** @type {any} */ (options));
  };
  if (!locks || !p.id) return show();
  await new Promise((shown, failed) => {
    void locks.request(`orberad.note.${p.id}`, { ifAvailable: true }, async (lock) => {
      if (!lock) return shown(undefined);
      await show().then(shown, failed);
      await forAWhile();
    });
  });
}

/** Whether the conversation of `ref` is on the screen now. */
function chatShown(sdk, ref) {
  if (document.visibilityState !== 'visible' || dockCovers()) return false;
  const { page, rest } = sdk.nav.current();
  if (page === 'agents') return rest === ref || rest.startsWith(`${ref}/`);
  return page === 'workspaces' && sdk.state.get().conn.watch.includes(ref);
}

function createClient(sdk) {
  const notes = []; // newest first, those of this page session
  const known = new Set();
  const listeners = new Set();
  const stops = [];
  const listen = (target, name, fn) => {
    target.addEventListener(name, fn);
    stops.push(() => target.removeEventListener(name, fn));
  };

  const count = () => notes.filter((note) => !note.read).length;
  let counted = 0;
  // the toasts of the latest notes: news take at most two of the three places, so that a burst
  // of them cannot push out what answers the person's own act (an Undo); the older ones stay in
  // the list of notes
  let toasted = [];
  function changed() {
    const now = count();
    if (now === counted) return;
    counted = now;
    for (const fn of listeners) fn(now);
    sdk.events.emit('notify.count', now);
  }

  function read(which) {
    for (const note of notes) if (which(note)) note.read = true;
    changed();
  }

  /** To what a note is about: into the workspace when one is shown. */
  function open(url) {
    const ref = refFromUrl(url);
    if (ref) read((note) => note.ref === ref);
    if (ref && sdk.services.get('core.workspace', '>=1,<2')?.open(ref)) return;
    sdk.nav.go(url);
  }

  /** A frame of the event stream, or what the worker passed on in place of a notification. */
  function arrived(data) {
    const p = readPayload(JSON.stringify({ ...data, v: 1 }));
    if (!p || (p.id && known.has(p.id))) return;
    if (p.id) known.add(p.id);
    const ref = data.ref ?? refFromUrl(p.url);
    const shown = Boolean(ref) && chatShown(sdk, ref);
    const ts = data.ts ?? new Date().toISOString();
    notes.unshift({ id: p.id, kind: p.kind, title: p.title, ref, url: p.url, ts, read: shown });
    notes.length = Math.min(notes.length, RECENT);
    if (present()) {
      if (!shown) {
        const somewhere = ref || p.url !== '/app/agents';
        if (toasted.length >= NEWS_TOASTS) toasted.shift().close();
        toasted.push(
          sdk.ui.toast(p.title, {
            tone: LOUD.has(p.kind) ? 'warn' : 'info',
            action: somewhere ? { label: 'Open', run: () => open(p.url) } : undefined,
          }),
        );
      }
    } else if (globalThis.Notification?.permission === 'granted' && !pushOn()) {
      showLocally(p).catch((error) => console.warn('cannot show a notification', error));
    }
    changed();
    sdk.events.emit('notify.note');
  }

  function reply(ref, text) {
    openReply({ sdk, ref, text });
  }

  function message(data) {
    if (data?.type === 'open' && data.url?.startsWith('/app/')) open(data.url);
    else if (data?.type === 'reply') reply(data.ref, data.text);
    else if (data?.type === 'push' && data.note) arrived(data.note);
  }

  let looking = null; // lets go of LOOKING
  function look(on) {
    if (on === Boolean(looking) || !navigator.locks) return;
    if (!on) {
      looking();
      looking = null;
      return;
    }
    const held = new Promise((done) => (looking = done));
    navigator.locks.request(LOOKING, { mode: 'shared' }, () => held).catch(() => {});
  }
  stops.push(() => look(false));

  // presence: a device that is looking gets no push
  let told = false;
  function tell(visible) {
    told = visible;
    sdk.api.post('/api/notify/presence', { visible }, { keepalive: true }).catch(() => {
      told = !visible; // said again at the next change
    });
  }
  const sync = () => {
    look(present());
    if (present() !== told) tell(present());
  };
  for (const name of ['focus', 'blur']) listen(window, name, sync);
  listen(window, 'pagehide', () => {
    look(false);
    if (told) tell(false);
  });
  listen(document, 'visibilitychange', sync);
  const beat = setInterval(() => (present() ? tell(true) : sync()), PRESENCE_MS);
  stops.push(() => clearInterval(beat));
  sync();

  const sweep = () => read((note) => !note.read && note.ref && chatShown(sdk, note.ref));
  listen(document, 'visibilitychange', sweep);
  stops.push(sdk.nav.onChange(sweep));
  stops.push(sdk.state.subscribe((s) => s.conn.watch, sweep));
  // the badge is an extra: missing, refused or broken, the page goes on
  const badge = async () => {
    const n = needsYouCount(sdk.state.get());
    try {
      await (n ? navigator.setAppBadge?.(n) : navigator.clearAppBadge?.());
    } catch {
      /* unsupported */
    }
  };
  stops.push(sdk.state.subscribe((s) => s.fleet, badge));
  listen(window, 'appinstalled', () => offerInstall(null));

  stops.push(sdk.events.on('notify', arrived));
  const worker = navigator.serviceWorker;
  if (worker) {
    listen(worker, 'message', (event) => message(event.data));
    worker.startMessages?.();
    register().then(() => refresh(sdk));
  }

  sdk.services.provide(
    'core.notify',
    {
      count,
      subscribe(fn) {
        listeners.add(fn);
        return () => listeners.delete(fn);
      },
      recent: () => notes,
      readAll: () => read(() => true),
      open,
    },
    '1.0.0',
  );

  return {
    message,
    reply,
    installChanged: () => sdk.events.emit('notify.install'),
    stop() {
      for (const off of stops.splice(0)) off();
    },
  };
}

/**
 * Safe to call again: the first call starts, later ones hand over what they carry.
 * @param {any} sdk @param {{reply?: string|null, install?: any, messages?: any[]}} [opts]
 */
export function startClient(sdk, { reply, install, messages = [] } = {}) {
  client ??= createClient(sdk);
  if (install) offerInstall(install);
  if (reply) {
    const { page, rest } = sdk.nav.current();
    if (page === 'agents') client.reply(rest.split('/').slice(0, 2).join('/'), reply);
  }
  for (const data of messages) client.message(data);
  return client;
}
