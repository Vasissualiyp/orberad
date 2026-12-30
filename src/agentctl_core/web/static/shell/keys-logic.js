// Keys as names, chords and count prefixes. Pure.

const LAPSE_MS = 1500;

/**
 * A key entry as its alternatives, each a list of presses: "g i" is one chord of two.
 * @param {string} str alternatives are separated by " · " @returns {string[][]}
 */
export function parseKeys(str) {
  return String(str ?? '')
    .split(' · ')
    .map((part) => part.split(/\s+/).filter(Boolean))
    .filter((keys) => keys.length);
}

/**
 * The name of a key press; null for one the page leaves to the browser.
 * @param {{key: string, ctrlKey?: boolean, metaKey?: boolean, altKey?: boolean,
 *   isComposing?: boolean}} event @returns {string|null}
 */
export function keyName({ key, ctrlKey, metaKey, altKey, isComposing }) {
  if (isComposing || metaKey || altKey) return null;
  if (ctrlKey) return key === 'd' || key === 'u' ? `Ctrl-${key}` : null;
  if (['Shift', 'Control', 'Alt', 'Meta', 'CapsLock', 'Dead'].includes(key)) return null;
  return key === ' ' ? 'Space' : key;
}

/**
 * Collects a count ("5j") and the presses of a chord ("g i").
 * @param {{prefixes?: () => Set<string>, lapse?: number}} [opts] the beginnings of chords
 */
export function createKeyState({ prefixes = () => new Set(['g']), lapse = LAPSE_MS } = {}) {
  let chord = '';
  let digits = '';
  let at = 0;
  const reset = () => {
    chord = '';
    digits = '';
  };
  return {
    reset,
    /** What has been typed towards a command and not lapsed. */
    pending: (now) => (now - at > lapse ? '' : `${digits}${chord}`),
    /**
     * @param {string} name of a key @param {number} now in ms
     * @returns {{command?: string, count: number, pending: string}} `command` is the finished
     *   chord
     */
    feed(name, now) {
      if (now - at > lapse) reset();
      at = now;
      if (!chord && /^\d$/.test(name) && (digits || name !== '0')) {
        digits = `${digits}${name}`.slice(-3);
        return { count: Number(digits), pending: digits };
      }
      const next = chord ? `${chord} ${name}` : name;
      const count = Number(digits || 1);
      if (prefixes().has(next)) {
        chord = next;
        return { count, pending: `${digits}${chord}` };
      }
      reset();
      return { command: next, count, pending: '' };
    },
  };
}

/** The beginnings of every chord of the commands. @returns {Set<string>} */
export function chordPrefixes(commands) {
  const found = new Set();
  for (const command of commands) {
    for (const [keys] of (command.keys ?? []).map(parseKeys)) {
      for (let size = 1; size < (keys?.length ?? 0); size += 1) {
        found.add(keys.slice(0, size).join(' '));
      }
    }
  }
  return found;
}

/** The scope `page:<id>` of the page an address is on; null on none. */
export function pageScope(pages, path) {
  const on = pages
    .filter((page) => path === page.route || path.startsWith(`${page.route}/`))
    .sort((a, b) => b.route.length - a.route.length)[0];
  return on ? `page:${on.id}` : null;
}

/**
 * Keys that two commands would both answer in one pane; a global one meets every scope.
 * @param {{id: string, scope: string, keys?: string[]}[]} commands @returns {[string, string[]][]}
 */
export function conflicts(commands) {
  const byKey = new Map();
  for (const command of commands) {
    for (const key of (command.keys ?? []).filter(Boolean)) {
      byKey.set(key, [...(byKey.get(key) ?? []), command]);
    }
  }
  const found = [];
  for (const [key, all] of byKey) {
    const clash = all.filter((a) =>
      all.some((b) => a !== b && (a.scope === b.scope || [a.scope, b.scope].includes('global'))),
    );
    if (clash.length) found.push([key, clash.map((command) => command.id)]);
  }
  return /** @type {[string, string[]][]} */ (found);
}
