// The Notifications page: this device's push subscription, what it hears, when it is quiet, and
// what has arrived since the page was opened.

import { loadCss } from '../kernel/css.js';
import { h, text as setText } from '../kernel/dom.js';
import { absolute } from '../kernel/time.js';
import * as push from './client.js';
import { unblockHint } from './hints.js';
import { inQuiet, statusLine } from './swlogic.js';

const HINTS = {
  permission: 'A prompt is waiting for your answer',
  question: 'An agent asked you something',
  error: 'An agent stopped on an error',
  done: 'An agent finished and you have not looked',
  handoff: 'A handoff reached its end',
  limited: 'An agent ran out of quota',
  device: 'Another device was paired',
};
const CHANNELS = {
  page: ['In this page', 'A short notice while the app is open'],
  webpush: ['Push', 'Through your browser, also when the app is closed'],
};
const IOS_HINT =
  'On iPhone and iPad, notifications work only for the app on the home screen: Share → Add to ' +
  'Home Screen, then open it from there and turn notifications on.';
const VENDOR_NOTE =
  "Push messages pass through your browser maker's push service (Google, Mozilla or Apple). " +
  'They are encrypted end to end; the service sees only when and how big.';

const isIos = () =>
  /iP(hone|ad|od)/.test(navigator.userAgent) ||
  (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);

const button = (label, cls, onclick) =>
  /** @type {HTMLButtonElement} */ (
    h('button', { type: 'button', class: `btn ${cls}`, onclick }, label)
  );

const part = (title, ...children) =>
  h('section', { class: 'notify-part' }, h('h2', {}, title), ...children);

/** A row with a title, a line under it and a switch. */
function toggle(title, hint, onChange) {
  const box = /** @type {HTMLInputElement} */ (
    h('input', { type: 'checkbox', role: 'switch', class: 'notify-switch', 'aria-label': title })
  );
  box.addEventListener('change', () => onChange(box.checked));
  const words = h('span', {}, h('b', {}, title), hint && h('small', { class: 'muted' }, hint));
  return { box, row: h('label', { class: 'notify-row' }, words, box) };
}

/** What the push service said to a test. */
const testSaid = (r) =>
  r.status === null
    ? 'No subscription: shown in this page only.'
    : r.ok
      ? `Sent (${r.status}).`
      : `The push service refused it (${r.status})` +
        (r.dropped ? ": this device's subscription was removed." : '.');

/** @type {(el: HTMLElement, initial: any, view: any) => any} */
export function createNotifyPage(el, _initial, view) {
  const { sdk } = view;
  loadCss('css/notify.css');
  push.startClient(sdk);
  const service = () => sdk.services.get('core.notify', '>=1,<2');
  const body = h('div', { class: 'notify' }, h('p', { class: 'placeholder' }, 'Loading…'));
  el.append(body);

  let st = null; // the server's view of this device
  let alive = true;
  let busy = false;
  let syncers = [];
  let saving = Promise.resolve();
  const session = () => sdk.state.get().session;
  const shown = () => !el.closest('[hidden]') && document.visibilityState === 'visible';
  const fail = (error) => sdk.ui.toast(error.message, { tone: 'error' });
  const sync = () => st && alive && syncers.forEach((fn) => fn());

  /** One change after another: an answer that came late would show what the next one replaced.
   *  A failure shows the server's copy again. */
  function save(send) {
    saving = saving.then(async () => {
      try {
        await send();
      } catch (error) {
        fail(error);
      }
      sync();
    });
  }

  const change = (patch) =>
    save(async () => {
      const { settings } = await sdk.api.post('/api/notify/settings', { settings: patch });
      st.settings = settings;
    });

  function device() {
    const line = h('p', { class: 'notify-state', role: 'status' });
    const answer = h('p', { class: 'muted notify-answer', role: 'status' });
    const muted = h('span', { class: 'muted notify-muted' });
    const onoff = button('', 'notify-onoff', async () => {
      busy = true;
      sync();
      try {
        if (st.subscribed) await push.disable(sdk);
        else await push.enable(sdk);
        st = await push.loadState(sdk);
        sdk.ui.toast(st.subscribed ? 'Notifications on' : 'Notifications off');
      } catch (error) {
        fail(error);
      }
      busy = false;
      sync();
    });
    const test = button('Send a test', 'notify-test', async () => {
      setText(answer, 'Sending…');
      try {
        const r = await sdk.api.post('/api/notify/test', {});
        setText(answer, testSaid(r));
        if (r.dropped) {
          await push.disable(sdk);
          st = await push.loadState(sdk);
        }
      } catch (error) {
        setText(answer, '');
        fail(error);
      }
      sync();
    });
    const isMuted = () => Date.parse(st.settings.muted_until ?? '') > Date.now();
    const mute = button('', 'notify-mute', () => {
      const minutes = isMuted() ? 0 : 60; // what the button said when it was pressed
      save(async () => {
        const { muted_until } = await sdk.api.post('/api/notify/mute', { minutes });
        st.settings.muted_until = muted_until;
      });
    });
    const blocked = h('p', { class: 'notify-blocked' });
    syncers.push(() => {
      const supported = push.supported();
      // blocked by the browser: only its settings can allow it, so the button waits for them
      const denied = globalThis.Notification?.permission === 'denied' && !st.subscribed;
      blocked.hidden = !denied;
      setText(blocked, denied ? unblockHint(navigator.userAgent, push.isStandalone()) : '');
      setText(
        line,
        statusLine({
          available: st.available,
          supported,
          permission: globalThis.Notification?.permission ?? 'default',
          subscribed: st.subscribed,
          muted_until: st.settings.muted_until,
        }),
      );
      setText(onoff, st.subscribed ? 'Turn off on this device' : 'Turn on for this device');
      onoff.classList.toggle('primary', !st.subscribed);
      onoff.disabled = busy || !st.available || !supported || denied;
      setText(mute, isMuted() ? 'Unmute' : 'Mute for 1 hour');
      const until = isMuted() ? new Date(st.settings.muted_until).toTimeString().slice(0, 5) : '';
      setText(muted, until && `Muted until ${until}`);
    });
    return part(
      session().device?.name || 'This device',
      line,
      blocked,
      isIos() && !push.isStandalone() && h('p', { class: 'notify-hint' }, IOS_HINT),
      !window.isSecureContext &&
        h('p', { class: 'notify-hint' }, 'Push needs https: this page came over plain http.'),
      h('p', { class: 'muted notify-vendor' }, VENDOR_NOTE),
      h('div', { class: 'notify-buttons' }, onoff, test, mute, muted),
      answer,
      h(
        'p',
        { class: 'muted notify-fine' },
        'Permission prompts are never answered from a notification. Open the app and tap the answer.',
      ),
    );
  }

  function kinds() {
    const owner = session().role !== 'viewer';
    const rows = st.kinds
      .filter((kind) => kind.id !== 'test' && (owner || kind.id !== 'device'))
      .map((kind) => {
        const made = toggle(kind.title, HINTS[kind.id], (on) =>
          change({ kinds: { [kind.id]: on } }),
        );
        syncers.push(() => (made.box.checked = st.settings.kinds[kind.id] ?? kind.default));
        return made.row;
      });
    const words = toggle(
      'Show message text on the lock screen',
      'Adds the first words of a question or a permission request. They show on the lock screen ' +
        'and on a watch.',
      (on) => change({ show_text: on }),
    );
    syncers.push(() => (words.box.checked = st.settings.show_text));
    const channels = st.channels
      .filter((channel) => channel.per_device)
      .map((channel) => {
        const [title, hint] = CHANNELS[channel.id] ?? [channel.id, 'Added by a plugin'];
        const made = toggle(title, hint, (on) => change({ channels: { [channel.id]: on } }));
        syncers.push(() => (made.box.checked = st.settings.channels[channel.id] !== false));
        return made.row;
      });
    return [part('What to hear about', ...rows, words.row), part('Where', ...channels)];
  }

  function quiet() {
    const time = (label, value) =>
      /** @type {HTMLInputElement} */ (
        h('input', { type: 'time', 'aria-label': label, class: 'notify-time', value })
      );
    const from = time('Quiet from', st.settings.quiet?.from ?? '22:00');
    const to = time('Quiet to', st.settings.quiet?.to ?? '07:00');
    const value = () => ({ from: from.value, to: to.value, tz: push.timeZone() });
    const on = toggle('Quiet hours', 'No notifications between these times', (checked) =>
      change({ quiet: checked ? value() : null }),
    );
    const now = h('p', { class: 'muted notify-now' });
    for (const input of [from, to]) {
      input.addEventListener('change', () => {
        if (on.box.checked && from.value && to.value) change({ quiet: value() });
      });
    }
    syncers.push(() => {
      const held = st.settings.quiet;
      on.box.checked = Boolean(held);
      if (held) {
        from.value = held.from;
        to.value = held.to;
      }
      from.disabled = to.disabled = !held;
      // the server reads the zone by name; here it is this clock's own
      const offset = -new Date().getTimezoneOffset();
      setText(now, held && inQuiet(held, Date.now(), offset) ? 'Quiet now.' : '');
    });
    return part(
      'Quiet hours',
      on.row,
      h('div', { class: 'notify-times' }, from, h('span', {}, 'to'), to),
      now,
    );
  }

  function recent() {
    const list = h('ul', { class: 'notify-recent' });
    const draw = () => {
      const notes = service()?.recent() ?? [];
      list.replaceChildren(
        ...(notes.length
          ? notes.map((note) =>
              h(
                'li',
                {},
                h(
                  'button',
                  { type: 'button', onclick: () => service().open(note.url) },
                  h('span', {}, note.title),
                  h('time', { class: 'muted', datetime: note.ts }, absolute(note.ts)),
                ),
              ),
            )
          : [h('li', { class: 'muted' }, 'Nothing since this page was opened.')]),
      );
    };
    syncers.push(draw);
    return { el: part('Recent', list), draw };
  }

  function install() {
    const go = button('Install', 'primary notify-install', () => push.installOffer()?.prompt());
    const el = part(
      'Install as app',
      h('p', { class: 'muted' }, 'A window of its own, with an icon.'),
      h('div', { class: 'notify-buttons' }, go),
    );
    syncers.push(() => (el.hidden = !push.installOffer()));
    return el;
  }

  function build() {
    syncers = [];
    const notes = recent();
    body.replaceChildren(device(), ...kinds(), quiet(), notes.el, install());
    sync();
    return notes;
  }

  let notes = null;
  async function refresh() {
    try {
      const fresh = await push.loadState(sdk);
      if (!alive) return;
      st = fresh;
      if (notes) sync();
      else notes = build();
      service()?.readAll();
    } catch (error) {
      if (!alive || st) return;
      const again = button('Try again', '', refresh);
      body.replaceChildren(h('p', { class: 'placeholder' }, `${error.message}. `, again));
    }
  }

  const stops = [
    sdk.events.on('notify.note', () => {
      notes?.draw();
      if (shown()) service()?.readAll();
    }),
    sdk.events.on('notify.install', sync),
  ];
  const awake = () => shown() && st && refresh(); // the browser's settings may have changed
  // the permission changed in the browser's settings: the page follows without a reload
  navigator.permissions
    ?.query({ name: 'notifications' })
    .then((status) => {
      if (!alive) return;
      status.addEventListener('change', sync);
      stops.push(() => status.removeEventListener('change', sync));
    })
    .catch(() => {});
  document.addEventListener('visibilitychange', awake);
  stops.push(() => document.removeEventListener('visibilitychange', awake));
  void refresh();

  return {
    update: () => void refresh(),
    focus: () => body.querySelector('button')?.focus(),
    destroy() {
      alive = false;
      for (const off of stops) off();
      body.remove();
    },
  };
}
