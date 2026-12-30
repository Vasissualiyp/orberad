// Setup mode: the one browser that knows the code of the terminal adds the first sign-in method.

import { h, text } from '../kernel/dom.js';
import { clock, deviceName, explain, post, remaining } from './common.js';
import { codeField, field, passwordSteps, submitForm } from './enrol.js';
import { addPasskey, available } from './webauthn.js';

const ENDED = () => [
  'Setup mode has ended. Start it again with ',
  h('code', {}, 'orberad web serve --setup'),
  '.',
];
const TRIES = 8;
const RETRY_MS = 500;

/** The server needs a moment to leave setup mode; until then it answers "setup". */
async function afterSetup(run) {
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await run();
    } catch (failure) {
      if (failure.code !== 'setup' || attempt >= TRIES) throw failure;
      await new Promise((resolve) => setTimeout(resolve, RETRY_MS));
    }
  }
}

/** The card with its countdown; returns the element each step is drawn into. */
function frame(page, state) {
  const skew = state.date - Date.now();
  // the Date header has whole seconds: the whole time caps what they would add
  const left = () => remaining(state.setup.until, Date.now() + skew, state.setup.total_s);
  const time = h('p', { class: 'muted setup-time' });
  const body = h('div', { class: 'setup-step' });
  page.show(h('h1', {}, 'Set up sign-in'), time, body);
  let timer = 0;
  const stop = () => clearInterval(timer);
  const tick = () => {
    if (!body.isConnected) return stop();
    if (left() > 0) return text(time, `Setup ends in ${clock(left())}`);
    stop();
    page.show(h('h1', {}, 'Set up sign-in'), h('p', { role: 'alert' }, ENDED()));
  };
  tick();
  timer = setInterval(tick, 1000);
  return { body, stop, page };
}

function codeStep(view, linked) {
  const code = codeField('code', 'Setup code');
  const name = field('name', 'Device name', { autocomplete: 'off', maxlength: '64' });
  name.input.value = deviceName(navigator.userAgent);
  const step = submitForm(
    'Continue',
    [
      h(
        'p',
        {},
        'Enter the setup code shown in the terminal where you ran ',
        h('code', {}, 'orberad web serve --setup'),
        '.',
      ),
      code.row,
      name.row,
    ],
    async () => {
      await post('/login/setup', { code: code.input.value, name: name.input.value.trim() });
      view.stop();
      showSetup(await view.page.loadState(), view.page);
      return '';
    },
    'That code did not work.',
  );
  view.body.replaceChildren(step.form);
  if (linked) {
    code.input.value = linked;
    /** @type {HTMLFormElement} */ (step.form).requestSubmit();
  } else {
    code.input.focus();
  }
}

/** The new method signs the browser in; the setup session is gone by now. */
async function signIn(view, password) {
  const { page } = view;
  view.stop();
  page.show(h('h1', {}, 'Set up sign-in'), h('p', { role: 'status' }, 'Done. Signing you in…'));
  try {
    if (!password) return await afterSetup(page.signInWithPasskey);
    const state = await afterSetup(async () => {
      const found = await page.loadState();
      if (found.setup || !found.methods.some((m) => m.id === 'password')) {
        throw { code: 'setup' };
      }
      return found;
    });
    page.showMethods(state, { password });
    if (!state.methods.find((m) => m.id === 'password').totp) {
      document.querySelector('.login-card .sheet-form')?.querySelector('button')?.click();
    }
  } catch {
    page.showMethods(await page.loadState());
  }
}

function methodStep(view, state) {
  const { setup } = state;
  // no CSRF token: the server takes the setup browser by its cookie and Origin
  const send = post;
  const error = h('p', { class: 'form-error', role: 'alert' });
  const parts = [h('p', {}, `Add a sign-in method for ${setup.rp_id}.`)];
  if (setup.allowed.includes('passkey') && available()) {
    const add = h('button', { type: 'button', class: 'btn primary wide' }, 'Add a passkey');
    add.addEventListener('click', async () => {
      add.setAttribute('disabled', '');
      text(error, '');
      try {
        await addPasskey(send, 'Passkey 1');
        await signIn(view, '');
      } catch (failure) {
        text(error, explain(failure.status === undefined ? { status: 403 } : failure, ''));
        if (!error.textContent) text(error, 'That passkey was not added.');
        add.removeAttribute('disabled');
      }
    });
    parts.push(add);
  } else if (state.rp_id !== setup.rp_id) {
    parts.push(
      h(
        'p',
        { class: 'hint' },
        `A passkey made here would only work at ${state.rp_id || 'this address'}. To add one ` +
          `for ${setup.rp_id}, open the link shown in the terminal instead.`,
      ),
    );
  }
  if (setup.allowed.includes('password')) {
    const second = parts.some((part) => part.tagName === 'BUTTON');
    const other = h('button', {
      type: 'button',
      class: `btn wide ${second ? 'quiet' : 'primary'}`,
    });
    other.append(
      second
        ? 'Use a password and an authenticator app instead'
        : 'Set a password and an authenticator app',
    );
    other.addEventListener('click', () => {
      passwordSteps(view.body, {
        send,
        totpRequired: setup.totp_required,
        onDone: ({ password }) => signIn(view, password),
      });
    });
    parts.push(other);
  }
  view.body.replaceChildren(h('div', { class: 'sheet-form' }, parts, error));
}

/** `page` is what the login page offers: see PAGE in main.js. */
export function showSetup(state, page) {
  if (!state.setup) return page.showMethods(state);
  const view = frame(page, state);
  const linked = page.takeFragment('setup');
  if (state.setup.paired) methodStep(view, state);
  else codeStep(view, linked);
}
