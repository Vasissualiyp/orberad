// Small values that this browser keeps, as JSON under "actl.". Storage can be off, full or hold
// something unreadable: every such failure is swallowed, and the fallback is used.

/** @param {string} key without the prefix @param {any} [fallback] */
export function load(key, fallback = null) {
  try {
    const text = globalThis.localStorage.getItem(`actl.${key}`);
    return text === null || text === undefined ? fallback : JSON.parse(text);
  } catch {
    return fallback;
  }
}

/** @param {string} key @param {any} value */
export function save(key, value) {
  try {
    globalThis.localStorage.setItem(`actl.${key}`, JSON.stringify(value));
  } catch {
    // the value lasts until the page is closed
  }
}

/** @param {string} key */
export function drop(key) {
  try {
    globalThis.localStorage.removeItem(`actl.${key}`);
  } catch {
    // nothing is kept, so there is nothing to drop
  }
}

/** The chosen theme, `system` by default; kept as a plain word, which shell/theme.js reads first. */
export function storedTheme() {
  try {
    return localStorage.getItem('actl.theme') || 'system';
  } catch {
    return 'system';
  }
}
