// @ts-nocheck (a worker scope; the server puts swlogic.js in front of this file)
/* global readPayload, notificationFor, clickPlan, replyUrl, appInForeground, keyBytes */

const BUILD = '__BUILD__';

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));

// ---- Web Push ----------------------------------------------------------------------------------
// The payload is encrypted for this browser only and carries a title, a place and where it leads;
// the agent's own words only if the device asked for them.
self.addEventListener('message', (e) => {
  const m = e.data || {};
  if (m.type === 'build?' && e.source) e.source.postMessage({ type: 'build', build: BUILD });
});

async function setBadge(n) {
  try {
    if (self.navigator?.setAppBadge) {
      await (n ? self.navigator.setAppBadge(n) : self.navigator.clearAppBadge());
    }
  } catch {
    /* unsupported */
  }
}

/** The windows of the app; the login page is not one, it could show nothing. */
async function appWindows() {
  const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
  return windows.filter((client) => new URL(client.url).pathname.startsWith('/app'));
}

self.addEventListener('push', (e) =>
  e.waitUntil(
    (async () => {
      // a browser insists on a visible notification, also for a payload nothing can read
      const p = readPayload(e.data?.text()) || {
        id: '',
        kind: '',
        title: 'Orberad',
        text: 'Open the app',
        detail: '',
        url: '/app/agents',
        tag: 'orberad',
        since: '',
        count: 0,
        actions: [],
      };
      const windows = await appWindows();
      // the open app shows it already: no second notification on the device that is being looked at
      if (appInForeground(windows)) {
        windows.forEach((c) => c.postMessage({ type: 'push', note: p }));
        return;
      }
      await self.registration.showNotification(
        ...notificationFor(p, self.Notification?.maxActions || 2),
      );
      // after the notification: a browser whose badge breaks must not cost the person the note
      await setBadge(p.count);
    })(),
  ),
);

async function post(path, body) {
  const session = await (await fetch('/api/session', { credentials: 'same-origin' })).json();
  return fetch(path, {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'content-type': 'application/json', 'x-orberad-csrf': session.csrf },
    body: JSON.stringify(body || {}),
  });
}

/** A window that is there takes it over; else one is opened. */
async function show(plan) {
  const windows = await appWindows();
  const c = windows.find((w) => w.visibilityState === 'visible') || windows[0];
  if (!c) {
    return self.clients.openWindow(
      plan.reply ? replyUrl(plan.reply.url, plan.reply.text) : plan.open,
    );
  }
  await c.focus().catch(() => {}); // refused: the window still takes what was asked
  c.postMessage(plan.reply ? { type: 'reply', ...plan.reply } : { type: 'open', url: plan.open });
}

self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  const plan = clickPlan(e.action, e.notification.data, e.reply);
  e.waitUntil(
    (async () => {
      if (!plan.post) return show(plan);
      try {
        await post(plan.post, plan.body);
      } catch {
        /* offline or a viewer: the notification is gone, nothing else is lost */
      }
    })(),
  );
});

// Some browsers rotate the subscription; the new one replaces the old on the server (settings are
// kept there).
self.addEventListener('pushsubscriptionchange', (e) =>
  e.waitUntil(
    (async () => {
      try {
        const k = await (await fetch('/api/notify', { credentials: 'same-origin' })).json();
        if (!k.available) return;
        const sub = await self.registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: keyBytes(k.key),
        });
        await post('/api/notify/subscribe', { subscription: sub.toJSON() });
      } catch {
        /* the app resubscribes the next time it is opened */
      }
    })(),
  ),
);
