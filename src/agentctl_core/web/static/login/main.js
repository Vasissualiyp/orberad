// The login page: the sign-in methods this server offers, pairing with a code from the host, the
// return from an identity provider and, on a server that is being set up, setup mode.

import { h, icon, text } from '../kernel/dom.js';
import { deviceName, explain, formatCode, fragmentCode, post, safeNext } from './common.js';
import { codeInput, field, otpField, passwordField, submitForm } from './enrol.js';
import { showSetup } from './setup.js';
import { assertion, available } from './webauthn.js';

export { deviceName, formatCode, fragmentCode, safeNext };

const REFUSED = {
  pair: 'That code did not work. Codes last 5 minutes and work once.',
  passkey: 'That passkey did not work here.',
  password: 'That did not work. Check the password and the code.',
  tailscale: 'Tailscale did not sign you in here.',
};
const INSECURE =
  'Plain HTTP: anyone on this network can read what you send, and your sign-in lasts 24 hours. ' +
  'Only pairing works here. For passkeys and passwords, set up HTTPS (docs/deploy/home-network.md).';

export const leave = () =>
  location.replace(safeNext(new URLSearchParams(location.search).get('next')));

function version() {
  try {
    return JSON.parse(document.getElementById('boot')?.textContent || '{}').version || '';
  } catch {
    return ''; // the footer then has no version
  }
}

/** The one card of the page, with the footer under it. */
export function show(...children) {
  document
    .getElementById('app')
    .replaceChildren(
      h(
        'main',
        { class: 'login' },
        h('div', { class: 'login-card' }, children),
        h(
          'footer',
          {},
          h('span', {}, ['agentctl-core', version()].filter(Boolean).join(' ')),
          h('span', {}, 'Free software under the GNU AGPL v3 or later'),
          h('a', { href: '/about/licence' }, 'Licence'),
        ),
      ),
    );
}

const heading = (title = 'Sign in to agentctl-core') => [
  h('h1', {}, title),
  h('p', { class: 'muted login-host' }, location.host),
];

function banner(tone, ...content) {
  return h(
    'div',
    { class: `login-banner ${tone}`, role: 'status' },
    icon(tone === 'warn' ? 'warn' : 'info'),
    h('p', {}, content),
  );
}

function banners(state) {
  return [
    state.insecure && banner('warn', INSECURE),
    state.localhost &&
      banner(
        'info',
        'Passkeys work only at a name, not an address. ',
        h('a', { href: state.localhost }, `Open ${state.localhost}`),
      ),
  ];
}

const NEW_MACHINE = 'new_machine';
let ambientMethod = null; // the ambient method that this page names, if it can use one

/** What goes with a proof: the server then remembers this machine for the method named here. */
const confirming = () =>
  ambientMethod ? { confirm_machine: true, confirm_method: ambientMethod.id } : {};

const newMachineBanner = (label) =>
  banner(
    'info',
    `${label} knows you, but this machine is new here. Confirm it once with a code from `,
    h('code', {}, 'actl web pair'),
    ' on the machine running the server, a passkey, or a password with its authenticator code. ' +
      `After that ${label} signs this machine in by itself.`,
  );

const errorLine = () => h('p', { class: 'login-error', role: 'alert' });

/** A button that signs in at once. `run` throws when it did not. */
function methodButton(label, run, refused, primary = false) {
  const error = errorLine();
  const button = h('button', { type: 'button', class: `btn wide${primary ? ' primary' : ''}` });
  button.append(label);
  button.addEventListener('click', async () => {
    button.setAttribute('disabled', '');
    text(error, '');
    try {
      await run();
    } catch (failure) {
      // the browser's own dialog was closed or timed out: it is not the server's refusal
      text(error, explain(failure.status === undefined ? { status: 403 } : failure, refused));
      button.removeAttribute('disabled');
    }
  });
  return h('div', { class: 'method' }, button, error);
}

export async function signInWithPasskey() {
  const found = await assertion(post, '/login/passkey/begin');
  const name = deviceName(navigator.userAgent);
  await post('/login/passkey/verify', { ...found, name, ...confirming() });
  leave();
}

async function goToProvider(id) {
  const { redirect } = await post(`/login/${id}/begin`);
  const url = new URL(redirect, location.href);
  if (url.protocol !== 'https:' && url.protocol !== 'http:') throw new Error('not an address');
  location.assign(url.href);
}

async function ambient(id) {
  await post(`/login/${id}/verify`);
  leave();
}

/** Sign in by an ambient method; a machine it may not use yet gets the page to confirm it. */
async function ambientOrConfirm(state, method) {
  try {
    await ambient(method.id);
  } catch (failure) {
    if (failure.code !== NEW_MACHINE) throw failure;
    showMethods({ ...state, newMachine: method });
  }
}

function buttonFor(state, method) {
  if (method.id === 'passkey') {
    return methodButton('Sign in with a passkey', signInWithPasskey, REFUSED.passkey, true);
  }
  const run =
    method.kind === 'redirect'
      ? () => goToProvider(method.id)
      : () => ambientOrConfirm(state, method);
  const refused = method.offered
    ? 'Refused: nobody is listed for this method yet. The host now knows who tried.'
    : (REFUSED[method.id] ?? 'That sign-in did not work.');
  return methodButton(`Continue with ${method.label}`, run, refused);
}

export function passwordBlock({ totp }, prefill = '') {
  const password = passwordField('password');
  password.input.required = true;
  password.input.value = prefill;
  const code = otpField('otp');
  const recovery = field('recovery', 'Recovery code', {
    autocomplete: 'off',
    autocapitalize: 'characters',
    spellcheck: 'false',
    maxlength: '11',
    placeholder: 'XXXXX-XXXXX',
  });
  recovery.row.hidden = true;
  const swap = h('button', { type: 'button', class: 'btn quiet link' });
  swap.append('Use a recovery code instead');
  swap.addEventListener('click', () => {
    const useRecovery = recovery.row.hidden;
    recovery.row.hidden = !useRecovery;
    code.row.hidden = useRecovery;
    text(swap, useRecovery ? 'Use the authenticator code instead' : 'Use a recovery code instead');
    (useRecovery ? recovery : code).input.focus();
  });
  const rows = [password.row, totp && [code.row, recovery.row, swap]];
  const { form } = submitForm(
    'Sign in',
    rows,
    async () => {
      const name = deviceName(navigator.userAgent);
      /** @type {{[key: string]: any}} */
      const body = { password: password.input.value, name, ...confirming() };
      if (totp && recovery.row.hidden) body.otp = code.input.value.trim();
      if (totp && !recovery.row.hidden) body.recovery = recovery.input.value.trim();
      await post('/login/password/verify', body);
      leave();
      return '';
    },
    REFUSED.password,
  );
  return { form, code: totp ? code.input : null };
}

/** Pairing works always; it is the open form when nothing else is offered. */
function pairBlock(folded) {
  const code = codeInput(
    /** @type {HTMLInputElement} */ (
      h('input', {
        id: 'code',
        class: 'code-input',
        autocomplete: 'one-time-code',
        autocapitalize: 'characters',
        autocorrect: 'off',
        spellcheck: 'false',
        placeholder: 'XXXX-XXXX',
        maxlength: '11',
        required: true,
      })
    ),
  );
  const name = field('name', 'Device name', { autocomplete: 'off', maxlength: '64' });
  name.input.value = deviceName(navigator.userAgent);
  const error = h('p', { class: 'login-error', 'aria-live': 'assertive', id: 'code-error' });
  const button = h('button', { type: 'submit', class: 'btn primary' }, 'Pair');
  const form = h(
    'form',
    { class: 'sheet-form pair-form' },
    h(
      'p',
      { class: 'hint' },
      'Pair this browser with a code from ',
      h('code', {}, 'actl web pair'),
      ' on the machine running the server.',
    ),
    h('div', { class: 'field' }, h('label', { for: 'code' }, 'Pairing code'), code, error),
    name.row,
    button,
  );
  code.addEventListener('input', () => {
    text(error, '');
    code.removeAttribute('aria-invalid');
  });
  let busy = false;
  async function submit() {
    const value = formatCode(code.value);
    if (busy || !value) return;
    busy = true;
    button.setAttribute('disabled', '');
    text(error, '');
    try {
      const typed = name.input.value.trim() || deviceName(navigator.userAgent);
      await post('/login/pair', { code: value, name: typed, ...confirming() });
      leave();
    } catch (failure) {
      busy = false;
      button.removeAttribute('disabled');
      text(error, explain(failure, REFUSED.pair));
      code.setAttribute('aria-invalid', 'true');
      code.setAttribute('aria-describedby', 'code-error');
      code.select();
    }
  }
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    submit();
  });
  const el = folded
    ? h(
        'details',
        { class: 'pair-details' },
        h('summary', {}, 'Pair with a code from the host'),
        form,
      )
    : form;
  return {
    el,
    code,
    use(found) {
      if (folded) el.setAttribute('open', '');
      code.value = found;
      submit();
    },
  };
}

const divider = () => h('div', { class: 'or', role: 'separator' }, 'or');

/** The page as the server's state says; `password` fills that form in (after setup). */
export function showMethods(state, { password = '' } = {}) {
  const offered = state.methods.filter((m) => m.ok && m.id !== 'pair');
  // the machine that is new is confirmed for the method that said so
  ambientMethod =
    state.newMachine || offered.find((m) => m.kind === 'ambient' && !m.offered) || null;
  const ambientLabel = ambientMethod?.label ?? '';
  const usable = offered.filter(
    (m) => (m.id !== 'passkey' || available()) && m.id !== state.newMachine?.id,
  );
  const buttons = usable.filter((m) => m.id !== 'password').map((m) => buttonFor(state, m));
  const secret = usable.find((m) => m.id === 'password');
  const form = secret && passwordBlock(secret, password);
  const pair = pairBlock(buttons.length > 0 || Boolean(form));
  const missing = state.methods
    .filter((m) => !m.ok && m.reason && m.id !== 'pair')
    .map((m) => `${m.label}: ${m.reason}`);
  if (offered.some((m) => m.id === 'passkey') && !available()) {
    missing.push('Passkey: this browser cannot use passkeys.');
  }
  show(
    banners(state),
    state.newMachine && newMachineBanner(ambientLabel),
    heading(),
    buttons,
    buttons.length > 0 && divider(),
    form && form.form,
    pair.el,
    ambientLabel &&
      !state.newMachine &&
      h('p', { class: 'hint' }, `Signing in also lets ${ambientLabel} sign this machine in later.`),
    missing.map((line) => h('p', { class: 'hint missing' }, line)),
  );
  if (password && form) (form.code ?? form.form.querySelector('[type=submit]')).focus();
  return pair;
}

/** Sign in by itself: each ambient method once, in turn, and say nothing if none works. The first
 * that knows the person but not the machine is kept in `state.newMachine`. */
async function tryAmbient(state) {
  for (const found of state.methods.filter((m) => m.ok && m.auto)) {
    const button = h('button', { type: 'button', class: 'btn wide', disabled: true });
    button.append(h('span', { class: 'spinner' }), `Signing in with ${found.label}…`);
    show(banners(state), heading(), h('div', { class: 'method', role: 'status' }, button));
    try {
      await ambient(found.id);
      return true;
    } catch (failure) {
      if (failure.code === NEW_MACHINE) state.newMachine ??= found;
    }
  }
  return false;
}

async function callback(provider) {
  const body = Object.fromEntries(new URLSearchParams(location.search));
  // the code of the identity provider does not stay in the address bar or the history
  history.replaceState(null, '', location.pathname);
  show(heading(), h('p', { role: 'status' }, 'Finishing sign-in…'));
  try {
    await post(`/login/${provider}/verify`, body);
    leave();
  } catch {
    show(
      heading(),
      h('p', { class: 'login-error', role: 'alert' }, 'That sign-in did not work.'),
      h('a', { class: 'btn wide', href: '/login' }, 'Back to sign in'),
    );
  }
}

const PAIR_ONLY = { methods: [{ id: 'pair', ok: true }], setup: null };

export async function loadState() {
  try {
    const response = await fetch('/login/state', { credentials: 'same-origin' });
    if (!response.ok) return PAIR_ONLY;
    const state = await response.json();
    state.date = Date.parse(response.headers.get('date') || '') || Date.now();
    return state;
  } catch {
    return PAIR_ONLY; // pairing is what always works
  }
}

/** Take a code out of the address bar and the history before anything is sent. */
export function takeFragment(name) {
  const found = fragmentCode(location.hash, name);
  if (found) history.replaceState(null, '', location.pathname + location.search);
  return found;
}

async function start() {
  // a notification's reply rides in the fragment of the app's address, which a redirect keeps
  if (location.hash.startsWith('#reply=')) {
    history.replaceState(null, '', location.pathname + location.search);
  }
  const returned = /^\/login\/([^/]+)\/callback$/.exec(location.pathname);
  if (returned) return callback(returned[1]);
  const state = await loadState();
  if (state.setup) return showSetup(state, PAGE);
  const linked = takeFragment('pair');
  if (!linked && (await tryAmbient(state))) return;
  const pair = showMethods(state);
  if (linked) pair.use(linked);
  window.addEventListener('hashchange', () => {
    const later = takeFragment('pair');
    if (later) pair.use(later);
  });
  if (!linked && !pair.el.matches('details')) pair.code.focus();
}

// what setup mode needs of this page
const PAGE = { show, showMethods, loadState, takeFragment, signInWithPasskey };

if (globalThis.document) start();
