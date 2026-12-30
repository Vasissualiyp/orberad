// The connection chip (a banner on a phone): hidden while the event stream is live.

import { h, text } from '../kernel/dom.js';
import { store } from '../kernel/store.js';

export function connectionChip(retry) {
  const label = h('span', { class: 'conn-label' });
  const button = h('button', { type: 'button', class: 'btn quiet', onclick: retry }, 'Retry now');
  const chip = h(
    'div',
    { class: 'conn', role: 'status', hidden: true },
    h('span', { class: 'conn-dot', 'aria-hidden': 'true' }),
    label,
    button,
  );
  let ticking = null;

  function paint() {
    const { sse, retryAt } = store.get().conn;
    chip.hidden = sse === 'open';
    chip.dataset.state = sse;
    button.hidden = sse !== 'down' || !retryAt;
    if (sse === 'connecting') text(label, 'Connecting…');
    else if (!retryAt) text(label, 'Offline');
    else {
      const seconds = Math.max(1, Math.ceil((retryAt - Date.now()) / 1000));
      text(label, `Offline · retrying in ${seconds} s`);
    }
    clearTimeout(ticking);
    if (sse === 'down' && retryAt) ticking = setTimeout(paint, 500);
  }

  store.subscribe((state) => state.conn, paint);
  // a stream that opens at once must not flash "Connecting"
  setTimeout(paint, 700);
  return chip;
}
