// The event stream: one EventSource per tab, reopened by this module with a growing pause so
// that it can say where it stopped.

import { api } from './api.js';
import { events } from './events.js';
import { applyFleet, applyTurns } from './fleet.js';
import { store } from './store.js';
import { setServerTime } from './time.js';

export const BACKOFF = [1, 2, 5, 10, 20, 30];
const NAMES = [
  'hello',
  'fleet',
  'turns',
  'brief',
  'notice',
  'reset',
  'device',
  'settings',
  'workspace',
  'notify',
];

export function streamUrl({ watch, tab, lastId, epoch, rev, all }) {
  const params = new URLSearchParams();
  if (watch?.length) params.set('watch', watch.join(','));
  if (all) params.set('all', '1');
  if (epoch) params.set('have', `${epoch}.${rev}`);
  if (tab) params.set('tab', tab);
  if (lastId) params.set('lastEventId', lastId);
  return `/api/events?${params}`;
}

export function createSse({
  EventSource,
  state = store,
  bus = events,
  client = api,
  timers = { set: (fn, ms) => setTimeout(fn, ms), clear: (id) => clearTimeout(id) },
  tab = Math.random().toString(36).slice(2, 10),
}) {
  const conn = state.slice('conn');
  const fleet = state.slice('fleet');
  const transcripts = state.slice('transcripts');
  const plugins = new Set();
  let source = null;
  let timer = null;
  let attempts = 0;
  let stopped = false;
  let sentWatch = '';
  let openedAll = false; // whether the open stream carries every card
  let fresh = false; // what is held is the other set: ask for all of it again

  function listen(name) {
    source.addEventListener(name, (event) => {
      if (event.lastEventId) conn.update({ lastId: event.lastEventId });
      let data;
      try {
        data = JSON.parse(event.data);
      } catch {
        console.warn(`the server sent a ${name} frame that is not JSON`);
        return;
      }
      opened();
      handle(name, data);
      bus.emit(name, data);
    });
  }

  function handle(name, data) {
    if (name === 'hello') {
      const known = conn.get().epoch;
      if (known && known !== data.epoch) transcripts.set({});
      conn.update({ epoch: data.epoch });
      setServerTime(data.server_time);
      state.slice('session').update({ epoch: data.epoch, version: data.version });
    } else if (name === 'fleet') {
      if (data.snapshot) fresh = false;
      // a snapshot does not say which set it is; the stream was asked for one
      const frame = data.snapshot ? { ...data, all: openedAll } : data;
      fleet.set(applyFleet(fleet.get(), frame, conn.get().epoch || fleet.get().epoch));
    } else if (name === 'turns') {
      const { agent, ...page } = data;
      transcripts.update((all) => ({ ...all, [agent]: applyTurns(all[agent], page) }));
    } else if (name === 'reset') {
      transcripts.set({});
    } else if (name === 'device') {
      if (data.revoked && data.id === state.get().session.device?.id) {
        stop();
        bus.emit('session.lost', {});
      }
    }
  }

  function opened() {
    if (conn.get().sse === 'open') return;
    attempts = 0;
    conn.update({ sse: 'open', retryAt: 0 });
    // the watched agents may have changed while the stream was opening
    const { watch } = conn.get();
    if (watch.join() !== sentWatch || client.owesWatch()) client.syncWatch();
  }

  function open() {
    timers.clear(timer);
    timer = null;
    if (stopped) return;
    const { watch, lastId } = conn.get();
    sentWatch = watch.join();
    // the revision counts in the epoch of the cards held, which a new server's hello is not yet
    const { rev, loaded, epoch } = fleet.get();
    openedAll = Boolean(state.get().ui?.all);
    conn.update({ sse: 'connecting', tab, retryAt: 0 });
    source = new EventSource(
      streamUrl({
        watch,
        tab,
        lastId: fresh ? '' : lastId,
        epoch: loaded && !fresh ? epoch : '',
        rev,
        all: openedAll,
      }),
      { withCredentials: false },
    );
    for (const name of [...NAMES, ...plugins]) listen(name);
    source.onopen = opened;
    source.onerror = failed;
  }

  function failed() {
    source.close();
    source = null;
    if (stopped) return;
    const seconds = BACKOFF[Math.min(attempts, BACKOFF.length - 1)];
    attempts += 1;
    conn.update({ sse: 'down', retryAt: Date.now() + seconds * 1000 });
    timer = timers.set(open, seconds * 1000);
    // EventSource does not say why it failed: a lost session is found by asking
    client.get('/api/session').catch(() => {});
  }

  function stop() {
    stopped = true;
    timers.clear(timer);
    source?.close();
    source = null;
    conn.update({ sse: 'down', retryAt: 0 });
  }

  state.subscribe(
    (s) => Boolean(s.ui?.all),
    () => {
      fresh = true;
      conn.update({ lastId: '' });
      if (!source) return; // the next one asks for the right set
      source.close();
      open();
    },
  );

  bus.watchPatterns((pattern) => {
    if (!pattern.startsWith('x.') || pattern.endsWith('*') || plugins.has(pattern)) return;
    plugins.add(pattern);
    if (source) listen(pattern);
  });

  return {
    start: open,
    stop,
    retry() {
      if (!stopped && conn.get().sse === 'down') open();
    },
    /** The browser says the network is gone; an open stream may not notice it for minutes. */
    lost() {
      if (source) failed();
    },
  };
}
