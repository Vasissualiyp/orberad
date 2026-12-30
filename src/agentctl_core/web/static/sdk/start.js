// How a page starts: the first data, the plugins and the event stream. The shell starts this way
// (without its frame, router and keys), and so does a plugin's own page.

import { api } from '../kernel/api.js';
import { createDeviceSettings } from '../kernel/devicesettings.js';
import { h } from '../kernel/dom.js';
import { events } from '../kernel/events.js';
import { applyFleet } from '../kernel/fleet.js';
import { points } from '../kernel/points.js';
import { services } from '../kernel/services.js';
import { createSse } from '../kernel/sse.js';
import { load, save, storedTheme } from '../kernel/storage.js';
import { store } from '../kernel/store.js';
import { setServerTime } from '../kernel/time.js';

let started = false;

function bootData() {
  try {
    return JSON.parse(document.getElementById('boot')?.textContent || '{}');
  } catch {
    return {};
  }
}

const insecureBanner = () =>
  h(
    'div',
    { class: 'insecure-banner', role: 'status' },
    'Plain HTTP: anyone on this network can read what you send. Set up HTTPS to use passkeys and passwords.',
  );

async function loadPlugins(urls, sdkFor) {
  const failed = [];
  for (const url of urls) {
    const id = /\/x\/([^/]+)\//.exec(url)?.[1] ?? url;
    try {
      const module = await import(url);
      module.register(sdkFor(id));
    } catch (error) {
      console.warn(`plugin ${id} failed to load`, error);
      failed.push(id);
    }
  }
  return failed;
}

/** The fleet again when the set of agents asked for changes. */
async function refetch(all) {
  try {
    const answer = await api.get('/api/fleet', { all: all ? '1' : '' });
    if (store.get().ui.all !== all) return;
    const fleet = store.slice('fleet');
    if (fleet.get().all === all && answer.rev < fleet.get().rev) return; // the stream was faster
    fleet.set(applyFleet(fleet.get(), answer, store.get().conn.epoch));
  } catch (error) {
    console.warn('cannot read the fleet', error.message); // the new stream brings it too
  }
}

/** The event stream, retried when the page is looked at again; ended by stop() or a lost session. */
function stream(wanted, onLost) {
  const sse = wanted ? createSse({ EventSource }) : null;
  const wake = () => {
    if (document.visibilityState === 'visible') sse?.retry();
  };
  /** @type {[EventTarget, string, () => void][]} */
  const listeners = [
    [document, 'visibilitychange', wake],
    [window, 'online', () => sse?.retry()],
    [window, 'offline', () => sse?.lost()],
  ];
  const stop = () => {
    sse?.stop();
    for (const [target, name, fn] of listeners) target.removeEventListener(name, fn);
  };
  let out = false;
  events.on('session.lost', () => {
    if (out) return;
    out = true;
    stop();
    onLost();
  });
  if (sse) {
    for (const [target, name, fn] of listeners) target.addEventListener(name, fn);
    sse.start();
  }
  return { retry: () => sse?.retry(), stop };
}

/** @param {(plugin: string) => object} sdkFor @param {object} [options] see startPage */
export async function start(sdkFor, options = {}) {
  const { sse = true, plugins = true, before, onLost = () => location.assign('/login') } = options;
  if (started) throw new Error('startPage was already called');
  started = true;
  const boot = bootData();
  const session = boot.session || (await api.get('/api/session'));
  store.slice('session').set(session);
  if (session?.insecure) document.body.prepend(insecureBanner());
  const look = document.documentElement.dataset.look || 'base';
  store.slice('ui').update({ theme: storedTheme(), look });
  store.slice('conn').update({ epoch: session.epoch || '' });
  if (boot.fleet) {
    setServerTime(boot.fleet.ts);
    const fleet = store.slice('fleet');
    fleet.set(applyFleet(fleet.get(), boot.fleet, boot.fleet.epoch || session.epoch));
  }
  services.provide('core.device_settings', createDeviceSettings({ load, save }), '1.0.0');
  await before?.(sdkFor(boot.owner || 'core'));
  const failed = plugins ? await loadPlugins(boot.plugins || [], sdkFor) : [];
  points.freeze();
  store.subscribe((s) => s.ui.all, refetch);
  return { session, fleet: store.get().fleet, failed, sse: stream(sse, onLost) };
}
