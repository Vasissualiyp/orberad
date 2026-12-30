// Setting a password, the authenticator app that goes with it, and the recovery codes. Setup mode
// and the devices page both show these steps.

import { copyText, h, text } from '../kernel/dom.js';
import { explain, formatCode, grouped } from './common.js';

const WRONG_CODE = 'That code is not right. Check the time on your phone.';
const SAVE_DELAY_MS = 3000;

export function field(id, label, attrs) {
  const input = /** @type {HTMLInputElement} */ (h('input', { id, ...attrs }));
  return { input, row: h('div', { class: 'field' }, h('label', { for: id }, label), input) };
}

/** The fields every sign-in form uses, the same everywhere. */
export const passwordField = (id, autocomplete = 'current-password') =>
  field(id, 'Password', { type: 'password', autocomplete, maxlength: '1024' });

export const otpField = (id, label = 'Authenticator code') =>
  field(id, label, {
    inputmode: 'numeric',
    autocomplete: 'one-time-code',
    maxlength: '6',
    placeholder: '123456',
  });

/** A field for an XXXX-XXXX code, kept in that shape while it is typed. */
export function codeField(id, label) {
  const code = field(id, label, {
    class: 'code-input',
    autocomplete: 'one-time-code',
    autocapitalize: 'characters',
    spellcheck: 'false',
    placeholder: 'XXXX-XXXX',
    maxlength: '11',
  });
  codeInput(code.input);
  return code;
}

export function check(label, checked, disabled = false) {
  const box = /** @type {HTMLInputElement} */ (h('input', { type: 'checkbox', disabled }));
  box.checked = checked;
  return { box, row: h('label', { class: 'check' }, box, h('span', {}, label)) };
}

export function copyButton(value, label = 'Copy') {
  const button = h('button', { type: 'button', class: 'btn' }, label);
  button.addEventListener('click', async () => {
    text(button, (await copyText(value)) ? 'Copied' : 'Not copied');
    setTimeout(() => text(button, label), 2000);
  });
  return button;
}

/** A form whose submit runs `action` once at a time and shows its failure below. */
export function submitForm(label, rows, action, refused) {
  const error = h('p', { class: 'form-error', role: 'alert' });
  const button = h('button', { type: 'submit', class: 'btn primary' }, label);
  const form = h('form', { class: 'sheet-form', novalidate: true }, rows, error, button);
  let busy = false;
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (busy) return;
    busy = true;
    button.setAttribute('disabled', '');
    text(error, '');
    try {
      text(error, (await action()) ?? '');
    } catch (failure) {
      if (failure.code !== 'step_up') text(error, explain(failure, refused));
    }
    busy = false;
    button.removeAttribute('disabled');
  });
  return { form, error, button };
}

/** The ten codes, shown once. `onSaved` runs when the person says they are kept. */
export function recoveryView(codes, onSaved) {
  const all = codes.join('\n') + '\n';
  const download = h('a', { class: 'btn', download: 'agentctl-core-recovery-codes.txt' });
  download.append('Download');
  download.setAttribute('href', URL.createObjectURL(new Blob([all], { type: 'text/plain' })));
  const saved = h('button', { type: 'button', class: 'btn primary', disabled: true });
  saved.append('I have saved them');
  setTimeout(() => saved.removeAttribute('disabled'), SAVE_DELAY_MS);
  saved.addEventListener('click', () => {
    URL.revokeObjectURL(download.getAttribute('href'));
    onSaved();
  });
  return h(
    'div',
    { class: 'recovery' },
    h('h3', {}, 'Recovery codes'),
    h(
      'ul',
      { class: 'recovery-codes' },
      codes.map((code) => h('li', {}, code)),
    ),
    h(
      'p',
      { class: 'muted' },
      'Each code works once instead of the authenticator code. They are shown only now.',
    ),
    h('div', { class: 'row-actions' }, copyButton(all, 'Copy all'), download),
    saved,
  );
}

/** The checkboxes about the authenticator app; `value` says what the server is asked for. */
function totpChoice({ totpRequired, hadTotp }) {
  if (!hadTotp) {
    const ask = check('Also ask for a code from an authenticator app', true, Boolean(totpRequired));
    const rows = [ask.row];
    if (totpRequired) {
      rows.push(h('p', { class: 'hint' }, 'Required: this server is reachable from the internet.'));
    }
    return { rows, value: () => (ask.box.checked ? 'new' : 'off') };
  }
  const keep = check('Keep the authenticator code', true, Boolean(totpRequired));
  const fresh = check('Use a new authenticator secret', false);
  keep.box.addEventListener('change', () => (fresh.row.hidden = !keep.box.checked));
  return {
    rows: [keep.row, fresh.row],
    value: () => (!keep.box.checked ? 'off' : fresh.box.checked ? 'new' : 'keep'),
  };
}

/**
 * The steps of setting or changing the password, drawn into `into`.
 * @param {HTMLElement} into
 * @param {object} opts
 * @param {(path: string, body: object) => Promise<any>} opts.send a POST with its JSON answer
 * @param {boolean} [opts.totpRequired] an authenticator code cannot be left out
 * @param {boolean} [opts.hadTotp] one is already set
 * @param {(done: {password: string, totp: boolean}) => void} opts.onDone
 * @param {(codes: boolean) => void} [opts.onCodes] unsaved recovery codes are on screen or not
 */
export function passwordSteps(into, { send, totpRequired, hadTotp, onDone, onCodes }) {
  const first = field('new-password', 'New password', {
    type: 'password',
    autocomplete: 'new-password',
    maxlength: '1024',
  });
  const second = field('repeat-password', 'Repeat it', {
    type: 'password',
    autocomplete: 'new-password',
    maxlength: '1024',
  });
  const totp = totpChoice({ totpRequired, hadTotp });
  const rows = [
    first.row,
    h('p', { class: 'hint' }, 'At least 12 characters.'),
    second.row,
    totp.rows,
  ];
  const finish = (result, withTotp) => {
    const done = () => onDone({ password: first.input.value, totp: withTotp });
    if (!result.recovery) return done();
    onCodes?.(true);
    into.replaceChildren(
      recoveryView(result.recovery, () => {
        onCodes?.(false);
        done();
      }),
    );
  };
  const start = submitForm(
    'Continue',
    rows,
    async () => {
      if (first.input.value !== second.input.value) return 'The two passwords differ.';
      const wanted = totp.value();
      const begun = await send('/api/login/password/enrol/begin', {
        password: first.input.value,
        totp: wanted,
      });
      if (begun.secret) {
        into.replaceChildren(appStep(begun, send, (result) => finish(result, true)));
        /** @type {HTMLInputElement} */ (into.querySelector('#app-code')).focus();
        return '';
      }
      finish(await send('/api/login/password/enrol', {}), wanted === 'keep');
      return '';
    },
    'That did not work.',
  );
  into.replaceChildren(start.form);
  first.input.focus();
}

/** The QR code and secret for the app, then the code it shows. */
function appStep({ secret, qr }, send, onDone) {
  const code = otpField('app-code', 'Code from the app');
  const step = submitForm(
    'Finish',
    [
      h('img', { class: 'qr', src: qr, alt: 'QR code for the authenticator app' }),
      h('div', { class: 'secret' }, h('code', {}, grouped(secret)), copyButton(secret)),
      h(
        'p',
        { class: 'hint' },
        'Scan it with an authenticator app, then enter the 6-digit code it shows.',
      ),
      code.row,
    ],
    async () => {
      onDone(await send('/api/login/password/enrol', { otp: code.input.value.trim() }));
      return '';
    },
    WRONG_CODE,
  );
  return step.form;
}

/** Keep a code field in the XXXX-XXXX shape while it is typed. */
export function codeInput(input) {
  input.addEventListener('input', () => {
    const atEnd = input.selectionStart === input.value.length;
    const shown = formatCode(input.value);
    if (shown !== input.value && atEnd) input.value = shown;
  });
  return input;
}
