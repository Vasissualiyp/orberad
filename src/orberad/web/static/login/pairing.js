// "Pair a new device": a code, a link and a QR code for another browser.

import { h, text } from '../kernel/dom.js';
import { clock, formatCode } from './common.js';
import { check, copyButton, field, submitForm } from './enrol.js';
import { sheet } from './rows.js';

/** Count down under the code; when it runs out, grey it out and offer a new one. */
function countdown(result, seconds, again) {
  const end = Date.now() + seconds * 1000;
  const line = result.querySelector('.pair-time');
  let timer = 0;
  const tick = () => {
    if (!result.isConnected) return clearInterval(timer);
    const left = (end - Date.now()) / 1000;
    if (left > 0) return text(line, `Works once, for ${clock(left)}`);
    clearInterval(timer);
    result.classList.add('expired');
    text(line, 'This code has expired.');
    const fresh = h('button', { type: 'button', class: 'btn primary', onclick: again }, 'New code');
    line.after(fresh);
    return undefined;
  };
  timer = setInterval(tick, 1000);
  tick();
}

function codeView(created) {
  const link = field('pair-link', 'Link', { readonly: true });
  link.input.value = created.link;
  return h(
    'div',
    { class: 'pair-result' },
    h('img', { class: 'qr', src: created.qr, alt: 'QR code of the pairing link' }),
    h('p', { class: 'pair-code' }, formatCode(created.code)),
    h('div', { class: 'pair-link' }, link.row, copyButton(created.link)),
    h('p', { class: 'pair-time hint', role: 'timer' }),
  );
}

export function pairDialog(page) {
  const into = h('div', {});
  const form = () => {
    const name = field('pair-name', 'Name', { maxlength: '40', autocomplete: 'off' });
    name.input.value = 'device';
    const viewer = check('This device can only look', false);
    const step = submitForm(
      'Create code',
      [name.row, viewer.row],
      async () => {
        const body = { name: name.input.value.trim() || 'device', viewer: viewer.box.checked };
        const created = await page.change('/api/pair', body, { via: 'click' });
        const view = codeView(created);
        into.replaceChildren(view);
        shown.leave('Close'); // nothing is left to cancel
        countdown(view, created.expires_in_s, form);
        return '';
      },
      'That did not work.',
    );
    into.replaceChildren(step.form);
    shown.leave('Cancel');
    name.input.select();
  };
  const shown = sheet('Pair a device', into, { onClose: page.refresh });
  form();
}
