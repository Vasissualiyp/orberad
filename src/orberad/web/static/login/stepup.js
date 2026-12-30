// "Confirm it is you": repeats a request that needs a fresh proof once the person gave one.

import { api } from '../kernel/api.js';
import { h, text } from '../kernel/dom.js';
import { services } from '../kernel/services.js';
import { explain } from './common.js';
import { codeField, otpField, passwordField, submitForm } from './enrol.js';
import { assertion, available } from './webauthn.js';

const FAILED = 'That did not work.';
const STEP_UP = '/api/login/step-up';

/**
 * @template T
 * @param {() => Promise<T>} fn
 * @returns {Promise<T>} rejects with the first error (code "step_up") when the person cancels
 */
export async function withStepUp(fn) {
  try {
    return await fn();
  } catch (error) {
    if (error.code !== 'step_up') throw error;
    return proveAndRepeat(fn, error);
  }
}

let asking = null; // the open dialog's answer: one proof serves every call that waits for it

/**
 * @template T
 * @param {() => Promise<T>} fn what was refused with `error`, a "step_up"
 * @param {any} error
 * @returns {Promise<T>} `fn` once more after a proof; rejects with `error` without one
 */
export async function proveAndRepeat(fn, error) {
  asking ??= confirmIdentity(error.extra?.methods ?? [], error.extra?.window).finally(() => {
    asking = null;
  });
  if (!(await asking)) throw error;
  return fn();
}

function passkeyBlock(done) {
  const error = h('p', { class: 'form-error', role: 'alert' });
  const button = h('button', { type: 'button', class: 'btn primary' }, 'Use a passkey');
  button.addEventListener('click', async () => {
    button.setAttribute('disabled', '');
    text(error, '');
    try {
      const send = (path, body) => api.post(path, body);
      const found = await assertion(send, `${STEP_UP}/begin`, { method: 'passkey' });
      await api.post(STEP_UP, { method: 'passkey', ...found });
      done();
    } catch (failure) {
      text(error, failure.status === undefined ? FAILED : explain(failure, FAILED));
      button.removeAttribute('disabled');
    }
  });
  return h('div', { class: 'sheet-form' }, button, error);
}

function passwordBlock(done, totp) {
  const password = passwordField('confirm-password');
  const code = otpField('confirm-otp');
  return submitForm(
    'Confirm',
    [password.row, totp && code.row],
    async () => {
      const body = { method: 'password', password: password.input.value };
      if (totp) body.otp = code.input.value.trim();
      await api.post(STEP_UP, body);
      done();
      return '';
    },
    FAILED,
  ).form;
}

function codeBlock(done) {
  const code = codeField('confirm-code', 'Code from the host');
  return submitForm(
    'Confirm',
    [
      code.row,
      h(
        'p',
        { class: 'hint' },
        'Run ',
        h('code', {}, 'orberad web login code'),
        ' on the machine running the server.',
      ),
    ],
    async () => {
      await api.post(STEP_UP, { method: 'code', code: code.input.value });
      done();
      return '';
    },
    FAILED,
  ).form;
}

/** How long a proof lasts, in words. */
function lasting(seconds) {
  const minutes = Math.round((Number(seconds) || 600) / 60);
  return minutes === 1 ? '1 minute' : `${minutes} minutes`;
}

/**
 * @param {string[]} methods @param {number} [window] seconds a proof lasts
 * @returns {Promise<boolean>} whether a proof was given
 */
async function confirmIdentity(methods, window) {
  let totp = false;
  if (methods.includes('password')) {
    // whether the password wants a code with it
    totp = await api.get('/api/login').then(
      (found) => found.password.totp,
      () => false,
    );
  }
  return new Promise((resolve) => {
    let proven = false;
    let shown = null;
    const done = () => {
      proven = true;
      shown.close();
    };
    const blocks = [
      methods.includes('passkey') && available() && passkeyBlock(done),
      methods.includes('password') && passwordBlock(done, totp),
      methods.includes('code') && codeBlock(done),
    ].filter(Boolean);
    // one way is offered first; the others do not compete with it
    for (const block of blocks.slice(1))
      block.querySelector('.primary')?.classList.remove('primary');
    const cancel = h('button', { type: 'button', class: 'btn' }, 'Cancel');
    cancel.addEventListener('click', () => shown.close());
    const content = h(
      'div',
      { class: 'stepup' },
      h(
        'p',
        { class: 'dialog-body' },
        `This change needs a fresh sign-in. It stays valid for ${lasting(window)}.`,
      ),
      blocks.flatMap((block, i) => [
        i > 0 && h('div', { class: 'or', role: 'separator' }, 'or'),
        block,
      ]),
      h('div', { class: 'dialog-actions' }, cancel),
    );
    shown = services.require('core.ui').dialog('Confirm it is you', content, {
      onClose: () => resolve(proven),
    });
    /** @type {HTMLElement} */ (content.querySelector('input, button'))?.focus();
  });
}
