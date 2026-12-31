// The prompt of the New agent form: a box with `@` completion and the Enter rule of the message
// box, and what plugins put beside it (`core.chat_slots`, place `prompt-action`).

import { viaOf } from '../../actions/errors.js';
import { h } from '../../kernel/dom.js';
import { enterAction, touchOnly } from '../../kernel/enter.js';

/**
 * @param {any} sdk @param {(via: 'click'|'key'|null) => void} submit starts what the form says,
 *   with the mark of the event that asked for it
 */
export async function promptField(sdk, submit) {
  const [{ createRefs }, compose, { createHooks }, { mountSlots }, taking] = await Promise.all([
    import('../../chat/refs.js'),
    import('../../chat/compose-logic.js'),
    import('../../chat/before-send.js'),
    import('../../chat/slots.js'),
    import('../../chat/reference.js'),
  ]);
  const box = /** @type {HTMLTextAreaElement} */ (
    h('textarea', { rows: '4', class: 'new-prompt' })
  );
  const hooks = createHooks();
  const change = (value, caret = value.length) => {
    box.value = value;
    box.setSelectionRange?.(caret, caret);
    refs.render();
  };
  const refs = createRefs({ box, sdk, change });
  box.addEventListener('input', refs.render);
  box.addEventListener('keydown', (event) => {
    if (refs.key(event)) return;
    const empty = !box.value.trim() && !hooks.size;
    const what = enterAction(event, { touch: touchOnly(), empty });
    if (what === 'send' || what === 'swallow') event.preventDefault();
    if (what === 'send') submit(viaOf(event));
  });
  const put = (token, { focus = true } = {}) => {
    const at = box.selectionStart ?? box.value.length;
    const made = compose.insertToken(box.value, at, box.selectionEnd ?? at, token);
    change(made.value, made.caret);
    if (focus) box.focus();
  };
  box.addEventListener('orberad:reference', (event) => {
    const { kind, payload } = /** @type {CustomEvent} */ (event).detail;
    const drags = sdk.points.items('core.drag_kinds');
    const token = taking.tokenOf(kind, payload, sdk.state.get().fleet, drags);
    if (token) put(token);
  });
  taking.watchFocus(box);
  const stopInsert = sdk.events.on('composer.insert', (data) =>
    taking.takeInsert(data, box, sdk, (token) => put(token, { focus: false })),
  );
  const expanded = () => compose.expandRefs(box.value.trim(), sdk.state.get().fleet);

  const actions = h('div', { class: 'new-prompt-actions' });
  const chat = {
    focusComposer: () => (box.focus(), true),
    insert: put,
    text: () => ({
      value: box.value,
      start: box.selectionStart ?? box.value.length,
      end: box.selectionEnd ?? box.value.length,
    }),
    submit: (via) => submit(via === 'click' || via === 'key' ? via : null),
    beforeSend: (fn) => hooks.add(fn),
  };
  const ctx = { sdk, phone: sdk.state.get().ui.phone, chat };
  const slots = mountSlots(actions, 'prompt-action', ctx, sdk.points);
  slots.update(null);
  const destroy = () => {
    stopInsert();
    hooks.clear();
    slots.destroy();
    refs.close();
  };
  return { box, refs, change, expanded, actions, hooks, destroy };
}
