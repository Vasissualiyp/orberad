// The card "Sign-in methods" of the Devices page: passkeys, the password, other identities, and the
// machines that may, or may not, sign in by themselves.

import { h, icon } from '../kernel/dom.js';
import { ui } from '../sdk/index.js';
import { field, passwordSteps, recoveryView, submitForm } from './enrol.js';
import {
  badge,
  button,
  card,
  day,
  facts,
  list,
  methodWord,
  row,
  sheet,
  signedOutLine,
  when,
} from './rows.js';
import { addPasskey, available, b64urlToBytes } from './webauthn.js';

/** The id a passkey is listed by: of its credential id, which is the device's subject. */
async function passkeyId(subject) {
  const hash = await crypto.subtle.digest(
    'SHA-256',
    /** @type {Uint8Array<ArrayBuffer>} */ (b64urlToBytes(subject)),
  );
  return Array.from(new Uint8Array(hash).slice(0, 4), (b) => b.toString(16).padStart(2, '0')).join(
    '',
  );
}

async function removeMethod(page, provider, subject, title, count) {
  const sure = await ui.confirm({
    title,
    body: signedOutLine(count),
    confirmLabel: 'Remove',
    danger: true,
  });
  if (sure) await page.run(() => page.change(`/api/login/${provider}/remove`, { subject }));
}

function addPasskeyDialog(page, count) {
  const label = field('passkey-label', 'Name', { maxlength: '40', autocomplete: 'off' });
  label.input.value = `Passkey ${count + 1}`;
  const step = submitForm(
    'Continue',
    [label.row, h('p', { class: 'hint' }, 'Your browser then asks you to create the passkey.')],
    async () => {
      try {
        await addPasskey(page.change, label.input.value.trim());
      } catch (failure) {
        if (failure.status === undefined) return 'The passkey was not added.';
        throw failure;
      }
      shown.close();
      return '';
    },
    'That did not work.',
  );
  const shown = sheet('Add a passkey', step.form, { onClose: page.refresh });
  label.input.select();
}

function passkeys(page) {
  const { passkeys: rows, methods, exposure } = page.login;
  const here = page.current;
  const host = exposure.public_url ? new URL(exposure.public_url).hostname : '';
  const method = methods.find((m) => m.id === 'passkey');
  const why = !available()
    ? 'This browser cannot use passkeys.'
    : method && !method.ok
      ? method.reason
      : '';
  const item = (key) =>
    row({
      title: key.label,
      lines: [
        facts(
          `for ${key.rp_id}`,
          `added ${day(key.created)}`,
          key.last_used ? h('span', {}, 'last used ', when(key.last_used)) : 'last used never',
        ),
        key.here
          ? h('div', { class: 'row-facts works' }, icon('check'), 'Works here')
          : h('div', { class: 'row-facts' }, `Use it at ${key.rp_id}`),
        host &&
          key.rp_id !== host &&
          h('div', { class: 'row-facts' }, `Does not count as a sign-in method for ${host}`),
      ],
      actions: [
        button(
          'Remove',
          async () => {
            const own =
              here?.method === 'passkey' && (await passkeyId(here.subject)) === key.id ? 1 : 0;
            await removeMethod(
              page,
              'passkey',
              key.id,
              `Remove passkey ${key.label}?`,
              key.devices - own,
            );
          },
          'quiet danger-text',
        ),
      ],
    });
  const add = button('Add a passkey', () => addPasskeyDialog(page, rows.length));
  if (why) add.setAttribute('disabled', '');
  const local = ['127.0.0.1', '[::1]'].includes(location.hostname);
  const there = `${location.protocol}//localhost:${location.port}/app/devices`;
  return h(
    'div',
    { class: 'method-part', id: 'passkeys' },
    h('h4', {}, 'Passkeys'),
    rows.length > 0 ? list(rows.map(item)) : h('p', { class: 'muted' }, 'No passkeys yet.'),
    h('div', { class: 'part-actions' }, add),
    why &&
      h(
        'p',
        { class: 'hint' },
        why,
        local && [' ', h('a', { href: there }, `Open this page at localhost`)],
      ),
  );
}

/** A dialog that shows recovery codes does not lose them to one press of Esc. */
function guard(shown) {
  let unsaved = false;
  shown.el.addEventListener('cancel', async (event) => {
    if (!unsaved) return;
    event.preventDefault();
    const sure = await ui.confirm({
      title: 'You have not saved the codes. Close anyway?',
      confirmLabel: 'Close',
      danger: true,
    });
    if (sure) shown.close();
  });
  return (value) => (unsaved = value);
}

function passwordDialog(page) {
  const { password, exposure } = page.login;
  const into = h('div', {});
  const others = password.devices - (page.current?.method === 'password' ? 1 : 0);
  const title = password.set ? 'Change password' : 'Set a password';
  const shown = sheet(title, into, { onClose: page.refresh });
  const unsaved = guard(shown);
  passwordSteps(into, {
    send: page.change,
    totpRequired: exposure.class === 'public',
    hadTotp: password.totp,
    onCodes: (value) => {
      unsaved(value);
      shown.leave(value ? null : 'Cancel'); // the codes have "I have saved them"
    },
    onDone: () => {
      shown.close();
      const gone = others === 1 ? '1 device' : `${others} devices`;
      ui.toast(
        password.set && others > 0
          ? `Password changed. ${gone} that used the old one signed out.`
          : 'The password is set.',
      );
    },
  });
}

export async function newCodes(page) {
  const sure = await ui.confirm({
    title: 'Make new recovery codes?',
    body: 'The old codes stop working.',
    confirmLabel: 'Make new codes',
  });
  if (!sure) return;
  await page.run(async () => {
    const { recovery } = await page.change('/api/login/recovery');
    const into = h('div', {});
    const shown = sheet('New recovery codes', into, { onClose: page.refresh, label: 'Close' });
    const unsaved = guard(shown);
    unsaved(true);
    into.append(
      recoveryView(recovery, () => {
        unsaved(false);
        shown.close();
      }),
    );
  });
}

function password(page) {
  const { password: known, exposure } = page.login;
  const heading = h('h4', {}, 'Password');
  if (exposure.insecure) {
    return h(
      'div',
      { class: 'method-part' },
      heading,
      h('p', { class: 'muted' }, 'Passwords are off on plain HTTP.'),
    );
  }
  const status = !known.set
    ? 'Not set'
    : [
        `Set ${day(known.set_at)}`,
        `authenticator code ${known.totp ? 'on' : 'off'}`,
        known.totp && `${known.recovery_left} recovery codes left`,
      ]
        .filter(Boolean)
        .join(' · ');
  const own = page.current?.method === 'password' ? 1 : 0;
  return h(
    'div',
    { class: 'method-part', id: 'password-part' },
    heading,
    h('p', { class: 'muted' }, status),
    h(
      'div',
      { class: 'part-actions' },
      button(known.set ? 'Change password' : 'Set a password', () => passwordDialog(page)),
      known.totp && button('Make new recovery codes', () => newCodes(page)),
      known.set &&
        button(
          'Remove password',
          () =>
            removeMethod(page, 'password', 'owner', 'Remove the password?', known.devices - own),
          'quiet danger-text',
        ),
    ),
  );
}

function identities(page) {
  const { identities: rows, methods } = page.login;
  const own = (e) =>
    page.current?.method === e.provider && page.current.subject === e.subject ? 1 : 0;
  const item = (entry) => {
    const name = entry.label || entry.subject;
    return row({
      title: name,
      lines: [
        facts(
          methodWord(entry.provider, methods),
          h('span', { class: 'subject' }, entry.subject),
          `added ${day(entry.added)}`,
        ),
      ],
      actions: [
        button(
          'Remove',
          () =>
            removeMethod(
              page,
              entry.provider,
              entry.subject,
              `Remove ${name}?`,
              entry.devices - own(entry),
            ),
          'quiet danger-text',
        ),
      ],
    });
  };
  const ways = page.login.identity_methods ?? [];
  if (rows.length === 0 && ways.length === 0) return null;
  return h(
    'div',
    { class: 'method-part', id: 'identities' },
    h('h4', {}, 'Identities'),
    rows.length > 0 && list(rows.map(item)),
    ways.map(addHint),
  );
}

/** How an identity of this method is added, on the host. */
function addHint({ id, label }) {
  const command =
    id === 'tailscale'
      ? 'orberad web login add tailscale --me'
      : `orberad web login add identity ${id} <subject>`;
  return h(
    'p',
    { class: 'hint' },
    `To add an identity of ${label}, run on the host: `,
    h('code', {}, command),
  );
}

function machines(page) {
  const { machines: rows = [], methods } = page.login;
  if (rows.length === 0) return null;
  const forget = async ({ provider, device_hint, label }) => {
    const sure = await ui.confirm({
      title: `Forget ${label || device_hint}?`,
      body: `It is signed out and has to be confirmed again before ${methodWord(provider, methods)} signs it in.`,
      confirmLabel: 'Forget',
      danger: true,
    });
    if (!sure) return;
    await page.run(() => page.change('/api/login/machines/forget', { provider, device_hint }));
  };
  const item = (entry) =>
    row({
      title: entry.label || entry.device_hint,
      lines: [
        facts(methodWord(entry.provider, methods), h('span', {}, 'confirmed ', when(entry.at))),
      ],
      actions: [button('Forget', () => forget(entry), 'quiet danger-text')],
    });
  return h(
    'div',
    { class: 'method-part', id: 'machines' },
    h('h4', {}, 'Confirmed machines'),
    list(rows.map(item)),
    h('p', { class: 'hint' }, 'They sign in by themselves; so can any program on them.'),
  );
}

function blocked(page) {
  const { blocked: rows, methods } = page.login;
  if (rows.length === 0) return null;
  const item = (entry) =>
    row({
      title: entry.label || entry.device_hint,
      badges: [badge('Blocked', 'tone-warn')],
      lines: [
        facts(methodWord(entry.provider, methods), h('span', {}, 'blocked ', when(entry.at))),
      ],
      actions: [
        button('Allow again', () =>
          page.run(async () => {
            const { provider, device_hint } = entry;
            await page.change('/api/login/unblock', { provider, device_hint });
          }),
        ),
      ],
    });
  return h('div', { class: 'method-part' }, h('h4', {}, 'Blocked devices'), list(rows.map(item)));
}

export function methodsCard(page) {
  return card(
    'Sign-in methods',
    passkeys(page),
    password(page),
    identities(page),
    machines(page),
    blocked(page),
    h(
      'p',
      { class: 'hint closing' },
      'Pairing always works from the host: ',
      h('code', {}, 'orberad web pair'),
      '.',
    ),
  );
}
