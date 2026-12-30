// The Enter rule of every message box: the composer, a reply in the inbox and the bulk text.

/**
 * What a key press in a message box means. null: not ours, the browser does what it does.
 * @param {{key: string, shiftKey?: boolean, altKey?: boolean, ctrlKey?: boolean,
 *   metaKey?: boolean, isComposing?: boolean, keyCode?: number}} e
 * @param {{touch?: boolean, empty?: boolean}} how `touch`: a device without a keyboard, where
 *   there is a button to send with
 * @returns {'send'|'newline'|'swallow'|null}
 */
export function enterAction(e, { touch = false, empty = false }) {
  if (e.key !== 'Enter' || e.isComposing || e.keyCode === 229) return null;
  if (e.shiftKey || e.altKey) return 'newline';
  if (touch && !e.ctrlKey && !e.metaKey) return 'newline';
  return empty ? 'swallow' : 'send';
}

/** A device that has only a finger to point with. */
export const touchOnly = () =>
  Boolean(globalThis.matchMedia?.('(hover: none) and (pointer: coarse)').matches);

/**
 * Send a box by the rule. Alt+Enter gets the new line that the browser gives only Shift.
 * @param {HTMLTextAreaElement} box @param {(event: KeyboardEvent) => void} send
 */
export function sendOnEnter(box, send) {
  box.addEventListener('keydown', (event) => {
    const action = enterAction(event, { touch: touchOnly(), empty: !box.value.trim() });
    if (!action || (action === 'newline' && !event.altKey)) return;
    event.preventDefault();
    if (action === 'send') send(event);
    else if (action === 'newline') {
      box.setRangeText('\n', box.selectionStart, box.selectionEnd, 'end');
      box.dispatchEvent(new Event('input', { bubbles: true }));
    }
  });
}
