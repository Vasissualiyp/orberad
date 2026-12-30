// The Screen tab: what the agent's terminal shows, read only. It follows the screen while it is
// the thing being looked at.

import { agentPath } from '../kernel/api.js';
import { hostDown } from '../kernel/cards.js';
import { h, icon, set, text } from '../kernel/dom.js';
import { setHtml } from '../kernel/html.js';
import { load, save } from '../kernel/storage.js';
import { cellsThatFit, fitFont, infoLine } from './screen-fit.js';

const EVERY_MS = 2000;
const RESIZED_MS = 350;
const HISTORY = [0, 300, 1000];
const ROWS = 50; // until the pane has said how many it has
const PROBE = 50;
const GONE = 'The screen is gone (the agent ended).';

function toggle(label, key, initial, changed) {
  let on = load(key, initial) === true;
  const button = h('button', { type: 'button', class: 'btn', 'aria-pressed': String(on) }, label);
  button.addEventListener('click', () => {
    on = !on;
    save(key, on);
    set(button, 'aria-pressed', String(on));
    changed();
  });
  return { button, on: () => on };
}

/**
 * @param {HTMLElement} el
 * @param {any} ctx the chat slot context; `shown()` says whether this chat is the one followed
 * @returns {{update: (card: any) => void, destroy: () => void}}
 */
export function mountScreen(el, ctx) {
  const { sdk, ref } = ctx;
  const session = sdk.state.get().session;
  let history = HISTORY.includes(load('screen.hist', 0)) ? load('screen.hist', 0) : 0;
  let pane = null;
  let busy = false;
  let again = false;
  let gone = false;
  let alive = true;
  let timer = null;
  let resized = null;

  const scaled = toggle('Fit width', 'screen.scale', true, () => draw());
  const canFit = session.features?.fit === true && session.role !== 'viewer';
  const fitting = toggle('Fit to screen', 'screen.fit', false, () => refresh());
  const past = h('button', { type: 'button', class: 'btn' });
  const copy = h('button', { type: 'button', class: 'btn' }, icon('copy'), 'Copy');
  const info = h('p', { class: 'screen-info' });
  const note = h('p', { class: 'screen-note', hidden: true });
  const body = h('pre', { class: 'screen', tabindex: '0', 'aria-label': 'Screen' });
  const probe = h('span', { class: 'screen-probe', 'aria-hidden': 'true' }, '0'.repeat(PROBE));
  el.append(
    h('div', { class: 'screen-bar' }, scaled.button, canFit && fitting.button, past, copy, info),
    note,
    h('div', { class: 'screen-box' }, body, probe),
  );

  const paintHistory = () => text(past, `History ${history}`);
  paintHistory();
  past.addEventListener('click', () => {
    history = HISTORY[(HISTORY.indexOf(history) + 1) % HISTORY.length];
    save('screen.hist', history);
    paintHistory();
    refresh();
  });
  copy.addEventListener('click', async () => {
    const done = await sdk.ui.copy(body.textContent);
    sdk.ui.toast(done ? 'Screen copied' : 'Could not copy', { tone: done ? 'info' : 'warn' });
  });

  /** The width and height of one cell at the normal size, and the room for them. */
  function measure() {
    body.style.removeProperty('--fs');
    const style = getComputedStyle(body);
    const base = parseFloat(style.fontSize);
    const cell = { width: probe.offsetWidth / PROBE, height: parseFloat(style.lineHeight) || base };
    const pad = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight);
    return { base, cell, width: body.clientWidth - pad, height: body.clientHeight - pad };
  }

  function draw() {
    if (!pane) return;
    const bottom = body.scrollHeight - body.scrollTop - body.clientHeight < 4;
    const top = body.scrollTop;
    setHtml(body, pane.html);
    const m = measure();
    const size = scaled.on() ? fitFont(pane, m.width, m.cell.width, m.base) : m.base;
    if (size < m.base) body.style.setProperty('--fs', `${size}px`);
    body.scrollTop = bottom ? body.scrollHeight : top;
    const time = new Date().toLocaleTimeString(undefined, { hour12: false });
    text(info, infoLine(pane, { scale: size / m.base }, { fitting: fitting.on() && canFit, time }));
  }

  function query() {
    const rows = pane?.rows ?? ROWS;
    const wanted = { lines: history + rows, ansi: 1 };
    if (!canFit || !fitting.on()) return wanted;
    const m = measure();
    return {
      ...wanted,
      fit: 1,
      cols: cellsThatFit(m.width, m.cell.width, [20, 400]),
      rows: cellsThatFit(m.height, m.cell.height, [6, 200]),
    };
  }

  const visible = () => el.getClientRects().length > 0 && document.visibilityState === 'visible';

  function say(message) {
    note.hidden = !message;
    text(note, message);
  }

  async function refresh() {
    if (!alive || gone || !visible()) return;
    if (hostDown(sdk.state.get(), ref))
      return say('Its machine is offline: the screen comes back with it.');
    if (busy) {
      again = true;
      return;
    }
    busy = true;
    try {
      const answer = await sdk.api.get(agentPath(ref, '/screen'), query());
      if (!alive) return;
      pane = answer;
      say(ctx.shown() ? '' : 'Focus this panel to follow the screen');
      draw();
    } catch (error) {
      if (!alive) return;
      if (error.status === 410 || error.status === 404) {
        gone = true;
        say(GONE);
      } else say(`Could not read the screen: ${error.message}.`);
    } finally {
      busy = false;
      if (again) {
        again = false;
        refresh();
      }
    }
  }

  function tick() {
    if (!visible() || gone) return;
    if (ctx.shown()) refresh();
    else say('Focus this panel to follow the screen');
  }

  timer = setInterval(tick, EVERY_MS);
  const observer = new ResizeObserver(() => {
    clearTimeout(resized);
    resized = setTimeout(refresh, RESIZED_MS);
  });
  observer.observe(body);

  return {
    /** Called when the tab is shown and when the card changes. */
    update(card) {
      if (card?.word === 'dead' && !pane) {
        gone = true;
        say(GONE);
      } else if (card && card.word !== 'dead') gone = false;
      if (!pane) refresh();
    },
    destroy() {
      alive = false;
      clearInterval(timer);
      clearTimeout(resized);
      observer.disconnect();
      el.replaceChildren();
    },
  };
}
