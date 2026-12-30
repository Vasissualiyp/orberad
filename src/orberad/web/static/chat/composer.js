// The message box of one agent, with what goes with it: its draft, references, files to send
// and files the agent put out.

import { answerTyped } from '../actions/answer/index.js';
import { viaOf } from '../actions/errors.js';
import { tokenPrefixes } from '../kernel/tokens.js';
import { hostDown } from '../kernel/cards.js';
import { h, set, text } from '../kernel/dom.js';
import { enterAction, touchOnly } from '../kernel/enter.js';
import { paneOf } from '../kernel/panes.js';
import { grabFile } from './agent-file.js';
import { canSend, composeText } from './attach.js';
import { createHooks, NOT_SENT } from './before-send.js';
import {
  composerState,
  expandRefs,
  insertAt,
  insertToken,
  takesTyped,
  tokenBefore,
} from './compose-logic.js';
import { build, createBox, mountActions } from './composer-box.js';
import { createOutbox } from './outbox.js';
import { createRefs } from './refs.js';
import { createSender } from './sender.js';
import { mountSlots } from './slots.js';
import { createChipRow, createPicker, createUploads, installDrop, pasteFiles } from './upload.js';
import { takeInsert, tokenOf, watchFocus } from './reference.js';

const media = (query) => Boolean(globalThis.matchMedia?.(query).matches);

/** Post the words as the answer to the question the agent waits at. */
async function answer(c, typed, via) {
  const words = expandRefs(typed.trim(), c.sdk.state.get().fleet);
  if (!(await answerTyped(c.card(), words, c.sdk, { via }))) return;
  c.field.kept.clear(c.ref);
  if (c.box.value === typed) c.field.write('');
}

/** Upload what is attached, then send the words with it. */
async function message(c, typed) {
  const words = typed.trim();
  let held = [];
  if (c.uploads.chips().length) {
    const done = await c.uploads.run();
    if (!done) return; // the text stays and the chip says why
    held = c.uploads.take(done);
  }
  const results = held.map((chip) => chip.result);
  const posted = composeText(expandRefs(words, c.sdk.state.get().fleet), results);
  // the draft stays until the server has the message
  if (c.box.value === typed) c.field.write('', { keep: true });
  const attachments = results.map(({ rel, mime, bytes }) => ({ rel, mime, bytes }));
  c.sender.send(posted, { attachments, shown: words, chips: held });
}

function mayWrite(c) {
  const { hidden, loading } = composerState(c.card(), c.sdk.state.get().session);
  return !hidden && !loading;
}

const mayAttach = (c) => mayWrite(c) && Boolean(c.sdk.state.get().session.features?.uploads);

const open = (c) => {
  const { why, hidden } = composerState(c.card(), c.sdk.state.get().session);
  return !why && !hidden;
};

const holds = (c) => canSend(c.box.value ?? '', c.uploads.chips());

/** Whether Send does something: a hook may still have words for an empty box. */
function ready(c) {
  const waiting = c.hooks.size > 0 && !c.uploads.chips().some((x) => x.state === 'uploading');
  return !c.busy && open(c) && (waiting || holds(c));
}

async function submit(c, via) {
  if (!ready(c)) return;
  c.refs.close();
  c.busy = true;
  c.refresh();
  try {
    if (c.hooks.size) {
      if (!(await c.hooks.run())) return void c.sdk.ui.toast(NOT_SENT, { tone: 'error' });
      // the chat may have turned away, the agent may ask something, the box may still be empty
      if (c.gone || !open(c) || !holds(c)) return;
    }
    const typed = c.box.value;
    const typedAnswer = takesTyped(c.card(), c.sdk.state.get().session);
    if (typedAnswer && !c.uploads.chips().length) await answer(c, typed, via);
    else await message(c, typed);
  } finally {
    c.busy = false;
    c.refresh();
  }
}

/** A new text in place of the selection, and the caret after it. */
function replace(c, start, end, value) {
  const made = insertAt(c.box.value, start, end, value);
  c.field.write(made.value, { caret: made.caret });
}

/** Backspace directly after a token takes all of it. */
function removeBefore(c, event) {
  const { box } = c;
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  if (box.selectionStart !== box.selectionEnd) return;
  const token = tokenBefore(box.value, box.selectionStart, tokenPrefixes(c.sdk.points));
  if (!token) return;
  event.preventDefault();
  c.refs.close();
  replace(c, token.start, token.end, '');
}

function halfPage(c, event) {
  const handle = paneOf(c.box)?.handle;
  if (!handle?.scroll) return;
  event.preventDefault();
  handle.scroll(event.key === 'd' ? 'half-down' : 'half-up');
}

/** Back to the conversation; the text stays. */
function leave(c) {
  const log = /** @type {HTMLElement|null} */ (c.root.querySelector?.('[data-log]'));
  if (log) log.focus();
  else c.box.blur();
}

function enter(c, event) {
  const { box } = c;
  const action = enterAction(event, {
    touch: touchOnly(),
    empty: !box.value.trim() && !c.uploads.chips().length && !c.hooks.size,
  });
  if (action === 'send' || action === 'swallow') event.preventDefault();
  if (action === 'send') submit(c, viaOf(event));
  // the browser makes a new line for Shift only
  if (action === 'newline' && event.altKey) {
    event.preventDefault();
    replace(c, box.selectionStart, box.selectionEnd, '\n');
  }
}

function onKey(c, event) {
  if (c.refs.key(event) || event.isComposing) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    return leave(c);
  }
  if (event.key === 'Backspace') return removeBefore(c, event);
  const chord = event.ctrlKey && !event.altKey && !event.metaKey;
  if (chord && (event.key === 'd' || event.key === 'u')) return halfPage(c, event);
  return enter(c, event);
}

/** A token at the caret, apart from the words around it. */
function put(c, token, { focus = true } = {}) {
  const at = c.box.selectionStart ?? c.box.value.length;
  const made = insertToken(c.box.value, at, c.box.selectionEnd ?? at, token);
  c.field.write(made.value, { caret: made.caret });
  if (focus) c.box.focus();
}

/** A card, a group or a plugin's thing dropped on the chat, handed over by the drop target. */
function reference(c, event) {
  const { kind, payload } = event.detail;
  const drags = c.sdk.points.items('core.drag_kinds');
  const token = tokenOf(kind, payload, c.sdk.state.get().fleet, drags);
  if (token) put(c, token);
}

/** The `ctx.chat` of the slots that sit at the box. */
function chatApi(c) {
  return {
    focusComposer: () => (c.box.focus(), true),
    insert: (value, opts) => put(c, value, opts),
    text: () => ({
      value: c.box.value,
      start: c.box.selectionStart ?? c.box.value.length,
      end: c.box.selectionEnd ?? c.box.value.length,
    }),
    submit: (via) => void submit(c, via === 'click' || via === 'key' ? via : null),
    beforeSend: (fn) => c.hooks.add(fn),
    attach: (files) => void (mayAttach(c) && c.uploads.attach(files)),
    openTab() {},
    scrollToTurn() {},
  };
}

/** The composer's elements and the parts that work in them. */
function assemble(el, ref, sdk, hooks) {
  const parts = build();
  const { box } = parts;
  const c = {
    ref,
    sdk,
    box,
    parts,
    root: /** @type {HTMLElement} */ (el.closest?.('.chat') ?? el),
    uploads: createUploads(sdk, ref),
    sender: createSender(sdk, ref),
    outbox: createOutbox(sdk, ref),
    busy: false,
    gone: false,
    hooks,
    card: /** @type {() => any} */ (null),
    refresh() {
      parts.send.toggleAttribute('disabled', !ready(c));
      c.refs.render();
    },
    field: null,
    refs: null,
  };
  c.field = createBox(box, { ref, sdk, changed: () => c.refresh() });
  c.refs = createRefs({
    box,
    sdk,
    change: (value, caret) => {
      c.field.write(value, { caret });
      box.focus();
    },
  });
  return c;
}

/** Listen to the keys, the buttons, drops and what changes elsewhere. */
function wire(c, { picker, chipRow, openPicker }) {
  const { sdk, ref, box, root } = c;
  const attach = () => mayAttach(c);
  const onReference = (event) => reference(c, event);
  c.parts.send.addEventListener('click', (event) => submit(c, viaOf(event)));
  box.addEventListener('keydown', (event) => onKey(c, event));
  box.addEventListener('paste', (event) =>
    pasteFiles(event, { uploads: c.uploads, allowed: attach }),
  );
  c.parts.el.addEventListener('orberad:attach', openPicker);
  root.addEventListener('orberad:reference', onReference);
  watchFocus(box);
  c.parts.el.append(picker.el);
  return [
    installDrop(root, { sdk, files: attach, cards: () => mayWrite(c), add: c.uploads.add }),
    () => root.removeEventListener('orberad:reference', onReference),
    // the box keeps the focus as it is: the one who asks may be holding the keys
    sdk.events.on('composer.insert', (data) =>
      takeInsert(data, box, sdk, (token) => put(c, token, { focus: false })),
    ),
    sdk.events.on('composer.attach', (data) => data.ref === ref && openPicker()),
    sdk.events.on('composer.sent', (data) => {
      // a retry, or a box that came back while its message was on the way
      if (data.ref === ref && data.text && box.value.trim() === data.text) {
        c.field.write('', { keep: true });
      }
    }),
    sdk.state.subscribe(
      (s) => s.transcripts[ref],
      () => {
        c.sender.settle();
        c.outbox.refresh();
      },
    ),
    sdk.state.subscribe(
      (s) => s.chat.chips[ref],
      () => {
        chipRow.render();
        c.refresh();
      },
    ),
    sdk.state.subscribe((s) => s.fleet, c.refs.render),
  ];
}

/** Show the card's state: whether there is a box, what it says, what may be sent. */
function createPainter(c, { chipRow, actions, top, above }) {
  const { parts, box } = c;
  let shown = false;
  let word = null;
  let offline = false;

  function placeholder(card, session) {
    if (takesTyped(card, session)) return 'Type your own answer…';
    const keys = media('(pointer: fine)') ? ' (Enter sends)' : '';
    return `Message ${card?.kind ?? 'the agent'}…${keys}`;
  }

  return function update(card) {
    const session = c.sdk.state.get().session;
    const now = composerState(card, session);
    parts.row.hidden = Boolean(now.hidden);
    above.hidden = Boolean(now.hidden);
    chipRow.el.hidden = Boolean(now.hidden) || !c.uploads.chips().length;
    parts.reason.hidden = !now.why;
    text(parts.reason, now.why ?? '');
    set(box, 'disabled', Boolean(now.loading));
    set(box, 'placeholder', placeholder(card, session));
    actions.update(card);
    top.update(card);
    // a new state, or the machine back from offline: the files may have changed
    const down = hostDown(c.sdk.state.get(), card?.ref);
    if (card?.word !== word || (offline && !down)) {
      word = card?.word;
      c.outbox.refresh();
    }
    offline = down;
    c.refresh();
    if (shown || !box.offsetParent) return;
    shown = true; // a height can be measured only once the box is shown
    c.field.grow();
  };
}

/** What was typed before, unless it is the message now on its way. */
function restoreDraft(c) {
  const draft = c.field.kept.get(c.ref);
  const onItsWay = c.sender.list().some((e) => e.state !== 'failed' && e.text === draft.trim());
  c.field.write(onItsWay ? '' : draft, { keep: true });
}

/** A failed message back into the box, with its files. */
function edit(c, id) {
  const chips = c.sender.entry(id)?.chips ?? [];
  const words = c.sender.take(id);
  const rest = c.box.value.trim() === words ? '' : c.box.value;
  c.uploads.restore(chips);
  c.field.write([words, rest].filter(Boolean).join('\n'));
  c.box.focus();
}

/**
 * @param {HTMLElement} el
 * @param {{ref: string, sdk: any, card: () => any, phone: boolean, hooks?: any}} ctx
 *   `hooks`: those of chat.beforeSend, when the chat's other parts add some too
 * @returns {{update: (card: any) => void, focus: () => void, chat: any,
 *   insert: (text: string, opts?: {focus?: boolean}) => void,
 *   addFiles: (files: File[]) => void, retry: (id: string) => void,
 *   edit: (id: string) => void, destroy: () => void}}
 */
export function createComposer(el, { ref, sdk, card, phone, hooks = createHooks() }) {
  const c = assemble(el, ref, sdk, hooks);
  c.card = card;
  const { parts, box, uploads } = c;
  const chipRow = createChipRow(uploads, (event, rel, row) => grabFile(sdk, event, ref, rel, row));
  const picker = createPicker({ sdk, add: uploads.add });
  const above = h('div', { class: 'composer-slots' });
  parts.top.append(c.refs.pills, c.outbox.el);
  parts.el.insertBefore(above, parts.top);
  parts.el.insertBefore(chipRow.el, parts.row);
  el.append(parts.el);

  const openPicker = () => mayAttach(c) && picker.open(parts.actions);
  const chat = chatApi(c);
  const ctx = { ref, card, sdk, phone, chat };
  const actions = mountActions(parts.actions, ctx);
  const top = mountSlots(above, 'composer-top', ctx, sdk.points);
  const update = createPainter(c, { chipRow, actions, top, above });
  hooks.watch(() => c.refresh());
  const stops = wire(c, { picker, chipRow, openPicker });
  restoreDraft(c);
  chipRow.render();
  c.sender.settle();

  return {
    update,
    chat,
    focus: () => box.focus(),
    insert(value, { focus = true } = {}) {
      replace(c, box.selectionStart, box.selectionEnd, value);
      if (focus) box.focus();
    },
    addFiles: (files) => void (mayAttach(c) && uploads.add(files)),
    retry: (id) => void c.sender.retry(id),
    edit: (id) => edit(c, id),
    destroy() {
      c.gone = true;
      hooks.watch(() => {});
      top.destroy();
      c.field.kept.flush();
      for (const stop of stops) stop();
      c.refs.close();
      c.outbox.destroy();
      actions.destroy();
      parts.el.remove();
    },
  };
}
