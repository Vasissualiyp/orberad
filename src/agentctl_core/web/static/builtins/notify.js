// Notifications: the page, and what is caught at boot until the client loads.

import * as sdk from '../sdk/index.js';

const CLIENT_DELAY_MS = 2000;

/** The text a notification's Reply left in the address, taken out of it at once. */
function takeReply() {
  const { location, history } = globalThis;
  const found = /^#reply=(.*)$/s.exec(location?.hash ?? '');
  if (!found) return null;
  history.replaceState(history.state, '', location.pathname + location.search);
  try {
    return decodeURIComponent(found[1]) || null;
  } catch {
    return null;
  }
}

export function register(points) {
  points.contribute('core.pages', {
    id: 'notifications',
    title: 'Notifications',
    icon: 'bell',
    section: 'other',
    order: 55,
    route: '/app/notifications',
    count: () => sdk.services.get('core.notify', '>=1,<2')?.count() ?? 0,
    load: () => import('../notify/page.js').then((module) => module.createNotifyPage),
  });

  const reply = takeReply();
  let install = null;
  const early = []; // worker messages and notes
  const stops = [];
  let starting = null;
  const start = () =>
    (starting ??= import('../notify/client.js').then((client) => {
      for (const stop of stops) stop();
      client.startClient(sdk, { reply, install, messages: early.splice(0) });
      return client;
    }));
  const now = () => start().catch((error) => console.warn('notifications did not start', error));
  const keep = (data) => {
    early.push(data);
    now();
  };

  globalThis.addEventListener?.('beforeinstallprompt', (event) => {
    event.preventDefault();
    install = event;
    if (starting) starting.then((client) => client.offerInstall(event));
    else now();
  });
  const worker = globalThis.navigator?.serviceWorker;
  const message = (event) => keep(event.data);
  worker?.addEventListener('message', message);
  worker?.startMessages?.();
  stops.push(() => worker?.removeEventListener('message', message));
  stops.push(sdk.events.on('notify', (note) => keep({ type: 'push', note })));
  if (reply) return void now();

  if (!globalThis.document) return; // node
  const later = () => setTimeout(now, CLIENT_DELAY_MS);
  if (sdk.state.get().fleet.loaded) return void later();
  const off = sdk.state.subscribe(
    (state) => state.fleet.loaded,
    (loaded) => {
      if (!loaded) return;
      off();
      later();
    },
  );
}
