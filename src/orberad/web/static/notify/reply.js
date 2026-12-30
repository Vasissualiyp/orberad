// A reply typed into a notification, here for a person to check: a sheet with the text and a Send
// button. Nothing is sent before the tap; the text is for a question the agent asked, never a
// permission prompt.

import { agentPath } from '../kernel/api.js';
import { cardOf, titleOf } from '../kernel/cards.js';
import { loadCss } from '../kernel/css.js';
import { h, text as setText } from '../kernel/dom.js';
import { replyText } from './swlogic.js';

function sheet(sdk, ref, value) {
  const card = () => cardOf(sdk.state.get(), ref);
  const label = titleOf(card()) || ref;
  const area = /** @type {HTMLTextAreaElement} */ (
    h('textarea', { class: 'notify-reply-text', rows: 4, 'aria-label': 'Reply' })
  );
  area.value = value;
  area.setAttribute('data-autofocus', '');
  const about = h('p', { class: 'muted' });
  const send = /** @type {HTMLButtonElement} */ (
    h('button', { type: 'button', class: 'btn primary notify-send' }, 'Send')
  );
  const cancel = h('button', { type: 'button', class: 'btn notify-cancel' }, 'Cancel');
  let busy = false;
  const viewer = () => {
    const { role, read_only } = sdk.state.get().session;
    return role === 'viewer' || Boolean(read_only);
  };
  const asks = () => card()?.word === 'needs_permission';

  function paint() {
    setText(
      about,
      asks()
        ? 'This agent is asking for permission: answer it in the app, not with text.'
        : 'Typed in a notification. Check it, then send.',
    );
    send.disabled = busy || asks() || viewer() || !area.value.trim();
  }

  let off = () => {};
  const shown = sdk.ui.sheet(
    `Send this reply to ${label}?`,
    h(
      'div',
      { class: 'notify-reply' },
      about,
      area,
      h('div', { class: 'notify-reply-row' }, cancel, send),
    ),
    { onClose: () => off() },
  );
  async function go() {
    const t = area.value.trim();
    paint();
    if (!t || send.disabled) return;
    busy = true;
    paint();
    const now = card();
    const body = { text: t, ...(now ? { expect_since: now.state_since } : {}) };
    try {
      await sdk.api.post(agentPath(ref, '/send'), body, { via: 'click' });
      shown.close();
      sdk.ui.toast(`Sent to ${label}`);
    } catch (error) {
      sdk.ui.toast(error.message, { tone: 'error' });
      busy = false;
      paint();
    }
  }
  cancel.addEventListener('click', () => shown.close());
  send.addEventListener('click', go);
  area.addEventListener('input', paint);
  area.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) void go();
  });
  off = sdk.state.subscribe((s) => s.fleet, paint);
  paint();
}

/** @param {{sdk: any, ref: string, text: string}} what */
export function openReply({ sdk, ref, text }) {
  const value = replyText(text);
  if (!ref || !value) return;
  // the sheet waits for the fleet: whether the agent is at a permission prompt decides about Send
  const ready = () => loadCss('css/notify.css').then(() => sheet(sdk, ref, value));
  if (sdk.state.get().fleet.loaded) return void ready();
  const off = sdk.state.subscribe(
    (s) => s.fleet.loaded,
    (loaded) => {
      if (!loaded) return;
      off();
      void ready();
    },
  );
}
