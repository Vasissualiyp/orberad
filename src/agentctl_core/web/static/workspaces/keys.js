// The workspace keys behind a prefix, Ctrl-b, as a state machine: the page feeds it key events
// and the time, and runs the action it names.

export const PREFIX_MS = 1500;
export const MAP = {
  h: 'focus left',
  j: 'focus down',
  k: 'focus up',
  l: 'focus right',
  ArrowLeft: 'focus left',
  ArrowDown: 'focus down',
  ArrowUp: 'focus up',
  ArrowRight: 'focus right',
  v: 'split right',
  s: 'split down',
  x: 'close',
  H: 'move left',
  J: 'move down',
  K: 'move up',
  L: 'move right',
  '=': 'equalize',
  e: 'edit mode',
  w: 'switcher',
  c: 'leave',
  f: 'follow',
  '?': 'help',
  1: 'switch 1',
  2: 'switch 2',
  3: 'switch 3',
  4: 'switch 4',
  5: 'switch 5',
  6: 'switch 6',
  7: 'switch 7',
  8: 'switch 8',
  9: 'switch 9',
};
// pressed on the way to a key: H needs Shift, which arrives first
const MODIFIERS = ['Shift', 'Control', 'Alt', 'AltGraph', 'Meta', 'CapsLock'];

/** @param {{key:string, ctrl?:boolean, alt?:boolean, meta?:boolean, shift?:boolean}} event */
const isPrefix = ({ key, ctrl, alt, meta, shift }) =>
  !!ctrl && !alt && !meta && !shift && (key === 'b' || key === 'B');

export function createPrefix() {
  let since = null;
  return {
    /** @param {{key:string, ctrl?:boolean, alt?:boolean, meta?:boolean, shift?:boolean}} key
     *  @param {number} now milliseconds */
    feed(key, now) {
      if (since !== null && now - since > PREFIX_MS) since = null;
      if (since === null) {
        const armed = isPrefix(key);
        if (armed) since = now;
        return { action: null, armed, consumed: armed };
      }
      if (MODIFIERS.includes(key.key)) return { action: null, armed: true, consumed: false };
      since = null;
      if (isPrefix(key)) return { action: null, armed: false, consumed: false };
      const action = Object.hasOwn(MAP, key.key) ? MAP[key.key] : null;
      return { action, armed: false, consumed: true };
    },
  };
}
