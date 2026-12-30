// The Devices page: signed-in devices, pairing another one and the sign-in methods.

import { api as kernelApi } from '../kernel/api.js';
import { h } from '../kernel/dom.js';
import { events } from '../kernel/events.js';
import { ui } from '../sdk/index.js';
import { explain } from './common.js';
import { methodsCard, newCodes } from './methods.js';
import { pairDialog } from './pairing.js';
import {
  badge,
  button,
  card,
  facts,
  list,
  measureFrom,
  methodWord,
  notice,
  row,
  when,
} from './rows.js';
import { withStepUp } from './stepup.js';

const EXPOSURE = {
  local: 'Only this computer',
  tailnet: 'Your tailnet',
  lan: 'Your local network',
  public: 'The internet',
};
const ENDED = {
  logout: 'signed out',
  manual: 'signed out by you',
  mass: 'signed out by you',
  expired: 'expired',
  idle: 'unused for too long',
  not_owner: 'not the owner any more',
  method_removed: 'its sign-in method was removed',
  setup: 'setup finished',
  unlinked: 'unlinked from the chat',
  replaced: 'linked again',
};
const INSECURE =
  'Plain HTTP: anyone on this network can read what you send, and your sign-in lasts 24 hours. ' +
  'Only pairing works here. For passkeys and passwords, set up HTTPS (docs/deploy/home-network.md).';
const CAN_ANSWER = 'Can answer prompts';
const CANNOT_ANSWER = 'Reads and writes; cannot answer prompts';
const FEW_CODES = 2;
const CHUNK = 100;

/** How a device signs in; of a linked chat, its channel. */
const signIn = (page, device) =>
  device.channel?.title ?? methodWord(device.method, page.login.methods);

const isNew = (device, page) => page.data.new.includes(device.id);
const ambient = (page, method) =>
  page.login.methods.find((m) => m.id === method)?.kind === 'ambient';

/** Whether signing `device` out also blocks its machine from signing in by itself again: an
 * ambient method, unless it is another browser of the machine this page runs on. */
function blocks(page, device) {
  const own = page.current;
  const sameMachine =
    own &&
    own.id !== device.id &&
    own.method === device.method &&
    own.device_hint === device.device_hint;
  return Boolean(ambient(page, device.method) && device.device_hint && !sameMachine);
}

/** What else ends with `device`, and what still lets the same person in. */
function afterwards(page, device) {
  if (device.channel) return 'The chat is unlinked at once. It needs a new code to come back.';
  const by = methodWord(device.method, page.login.methods);
  const method = page.login.methods.find((m) => m.id === device.method);
  if (ambient(page, device.method)) {
    if (!device.device_hint) return `It can sign in again by itself with ${by}.`;
    const same = page.data.devices.filter(
      (d) =>
        d.method === device.method &&
        d.device_hint === device.device_hint &&
        d.id !== device.id &&
        !d.current,
    ).length;
    const more = same === 1 ? 'other sign-in' : `${same} other sign-ins`;
    const also = same > 0 ? `Its ${more} with ${by} will end too. ` : '';
    return blocks(page, device)
      ? `${also}It is also blocked from signing in by ${by} until you allow it again.`
      : `${also}It is not blocked, as this page is open on the same machine.`;
  }
  if (device.method === 'password') {
    return 'Whoever knows the password can sign in again: change it if you do not trust this device.';
  }
  if (device.method === 'passkey') {
    return 'Its passkey still works: remove that too if you do not trust this device.';
  }
  if (method?.kind === 'redirect') return `It can sign in again with ${by}.`;
  if (device.method === 'pair') {
    return 'It needs a new code to come back. Passkeys made on it and devices it paired go on working.';
  }
  return device.device_hint // a method that this server has no longer
    ? 'Its other sign-ins of the same kind will end too, and it is blocked until you allow it again.'
    : 'It will have to sign in again.';
}

/** `body`: `from_notice` when it answers "New device. Not you?", which asks for no proof. */
async function signOut(page, device, body = {}) {
  const sure = await ui.confirm({
    title: `Sign out ${device.name}?`,
    body: afterwards(page, device),
    confirmLabel: 'Sign out',
    danger: true,
  });
  if (sure) await page.run(() => page.change(`/api/devices/${device.id}/revoke`, body));
}

async function signOutOthers(page, others) {
  const sure = await ui.confirm({
    title: 'Sign out every other device?',
    body:
      'All devices except this one will have to sign in again. Passkeys, the password and ' +
      'accounts of identity providers go on working.' +
      (others.some((d) => blocks(page, d))
        ? ' Those that signed in by themselves, like with Tailscale, are blocked until you ' +
          'allow them again.'
        : ''),
    confirmLabel: 'Sign out all other devices',
    danger: true,
  });
  if (!sure) return;
  await page.run(async () => {
    const ids = others.map((d) => d.id);
    for (let at = 0; at < ids.length; at += CHUNK) {
      const body = { ids: ids.slice(at, at + CHUNK), confirm: true };
      await page.change('/api/devices/revoke', body, { via: 'click' });
    }
  });
}

async function signOutHere(page) {
  await page.run(async () => {
    await page.change('/api/session/logout', {}, { via: 'click' });
    location.assign('/login');
  });
}

function notices(page, others) {
  const { data, login, dismissed } = page;
  const shown = [];
  const add = (key, tone, content, actions = []) => {
    if (dismissed.has(key)) return;
    const hide = button('Dismiss', () => {
      dismissed.add(key);
      page.render();
    });
    hide.className = 'btn quiet';
    shown.push(notice(tone, content, [...actions, hide]));
  };
  const fresh = others.filter((d) => isNew(d, page));
  if (fresh.length === 1) {
    const [device] = fresh;
    add(
      `new ${device.id}`,
      'warn',
      [
        `New device: ${device.name}, ${device.channel ? 'linked through' : 'signed in with'} ${signIn(page, device)} `,
        when(device.created),
        '. Not you?',
      ],
      [
        button(
          'Sign it out',
          () => signOut(page, device, { from_notice: true }),
          'quiet danger-text',
        ),
      ],
    );
  } else if (fresh.length > 1) {
    const names = fresh.map((d) => d.name).join(', ');
    add(
      `new ${fresh.map((d) => d.id).join(' ')}`,
      'warn',
      `${fresh.length} new devices in the last day: ${names}. Not you? Sign them out below.`,
    );
  }
  if (login.exposure.insecure) add('insecure', 'warn', INSECURE);
  const { password } = login;
  if (password.totp && password.recovery_left <= FEW_CODES) {
    add('codes', 'warn', `Only ${password.recovery_left} recovery codes left.`, [
      button('Make new codes', () => newCodes(page)),
    ]);
  }
  if (data.pairing.locked) {
    const until = new Date(data.pairing.until * 1000).toLocaleTimeString();
    add('locked', 'warn', [
      `Pairing is locked after wrong codes until ${until}. Unlock it on the host with `,
      h('code', {}, 'orberad web pair --unlock'),
      '.',
    ]);
  }
  return shown;
}

function thisDevice(page) {
  const own = page.current;
  if (!own) return null;
  const role = own.role === 'viewer' ? 'can only look' : 'full access';
  return card(
    'This device',
    list([
      row({
        title: own.name,
        lines: [
          facts(
            methodWord(own.method, page.login.methods),
            h('span', {}, 'signed in ', when(own.created)),
            role,
          ),
        ],
        actions: [button('Sign out', () => signOutHere(page), 'quiet')],
      }),
    ]),
  );
}

function otherDevices(page, others) {
  const item = (device) =>
    row({
      title: device.name,
      badges: [
        device.channel && badge('Chat', 'tone-info'),
        device.role === 'viewer' && badge('Viewer'),
        isNew(device, page) && badge('New', 'tone-info'),
      ],
      lines: [
        facts(
          signIn(page, device),
          h('span', {}, 'last seen ', when(device.last_seen)),
          device.last_address,
        ),
        device.channel && facts(device.channel.answers ? CAN_ANSWER : CANNOT_ANSWER),
      ],
      actions: [button('Sign out', () => signOut(page, device), 'quiet danger-text')],
    });
  return card(
    'Signed-in devices',
    others.length > 0
      ? [
          list(others.map(item)),
          h(
            'div',
            { class: 'part-actions' },
            button('Sign out all other devices', () => signOutOthers(page, others), 'danger'),
          ),
        ]
      : h('p', { class: 'muted' }, 'No other devices.'),
  );
}

function recentlyEnded(page) {
  const rows = page.data.revoked;
  if (rows.length === 0) return null;
  const details = h(
    'details',
    { class: 'devices-card ended', open: page.endedOpen },
    h('summary', {}, `Recently signed out (${rows.length})`),
    list(
      rows.map((device) =>
        row({
          title: device.name,
          lines: [
            facts(
              h(
                'span',
                {},
                `${ENDED[device.revoked_reason] ?? device.revoked_reason} `,
                when(device.revoked_at),
              ),
            ),
          ],
        }),
      ),
    ),
  );
  details.addEventListener('toggle', () => (page.endedOpen = details.hasAttribute('open')));
  return details;
}

function header({ exposure }) {
  return h(
    'header',
    { class: 'devices-head' },
    h('h2', {}, 'Devices and sign-in'),
    h('span', { class: `exposure ${exposure.class}` }, EXPOSURE[exposure.class]),
    exposure.public_url && h('span', { class: 'muted url' }, exposure.public_url),
  );
}

function render(page) {
  const others = page.data.devices.filter((d) => !d.current);
  measureFrom(page.data.now);
  page.current = page.data.devices.find((d) => d.current);
  page.box.replaceChildren(
    header(page.login),
    ...notices(page, others),
    ...[
      thisDevice(page),
      otherDevices(page, others),
      card(
        'Pair a new device',
        h('p', { class: 'muted' }, 'Open a link or scan a code on the other device.'),
        h(
          'div',
          { class: 'part-actions' },
          button('Pair a device', () => pairDialog(page), 'primary'),
        ),
      ),
      methodsCard(page),
      recentlyEnded(page),
    ].filter(Boolean),
  );
}

/**
 * @param {HTMLElement} el
 * @param {object} _state
 * @param {{sdk?: {api: typeof kernelApi}}} view
 */
export function createDevicesPage(el, _state, view) {
  const api = view?.sdk?.api ?? kernelApi;
  const box = h('div', { class: 'devices-page' }, h('p', { class: 'muted' }, 'Loading…'));
  el.append(box);
  let asked = 0;
  let timer = 0;
  const page = {
    box,
    data: null,
    login: null,
    current: null,
    dismissed: new Set(),
    endedOpen: false,
    render: () => render(page),
    /** A change, after confirming who is asking when the server wants that. */
    change: (path, body = {}, opts) => withStepUp(() => api.post(path, body, opts)),
    async run(action) {
      try {
        await action();
      } catch (failure) {
        if (failure.code !== 'step_up') {
          ui.toast(explain(failure, 'That did not work.'), { tone: 'error' });
        }
      }
      await page.refresh();
    },
    async refresh() {
      const turn = ++asked;
      try {
        const [data, login] = await Promise.all([api.get('/api/devices'), api.get('/api/login')]);
        if (turn !== asked) return; // a later answer is on its way
        page.data = data;
        page.login = login;
        render(page);
      } catch (failure) {
        if (turn !== asked) return;
        const reason =
          failure.code === 'viewer'
            ? 'This device can view only. Use a device with full access to manage sign-in.'
            : explain(failure, 'That did not work.');
        box.replaceChildren(
          h('header', { class: 'devices-head' }, h('h2', {}, 'Devices and sign-in')),
          h('p', { class: 'muted', role: 'alert' }, reason),
          ...(failure.code === 'viewer' ? [] : [button('Try again', () => page.refresh())]),
        );
      }
    },
  };
  // several devices can go at once: one reload for all of them
  const soon = () => {
    clearTimeout(timer);
    timer = setTimeout(() => page.refresh(), 100);
  };
  const off = events.on('device', soon);
  page.refresh();
  return {
    update: soon,
    focus() {
      box.querySelector('button')?.focus();
    },
    destroy() {
      off();
      clearTimeout(timer);
      el.replaceChildren();
    },
  };
}
