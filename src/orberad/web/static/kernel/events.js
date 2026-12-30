// A local event bus. Server events arrive here through sse.js under their own names.

export function createEvents() {
  /** @type {{pattern: string, fn: (data: any, name: string) => void}[]} */
  let listeners = [];
  const watchers = [];

  function matches(pattern, name) {
    if (pattern === '*' || pattern === name) return true;
    return pattern.endsWith('.*') && name.startsWith(pattern.slice(0, -1));
  }

  return {
    /** @returns {() => void} */
    on(pattern, fn) {
      const entry = { pattern, fn };
      listeners = [...listeners, entry];
      for (const watch of watchers) watch(pattern);
      return () => {
        listeners = listeners.filter((other) => other !== entry);
      };
    },
    emit(name, data) {
      for (const { pattern, fn } of listeners) {
        if (!matches(pattern, name)) continue;
        try {
          fn(data, name);
        } catch (error) {
          console.warn(`a listener of ${name} failed`, error);
        }
      }
    },
    /** Told about every pattern listened to, past and future. */
    watchPatterns(fn) {
      watchers.push(fn);
      for (const { pattern } of listeners) fn(pattern);
    },
  };
}

export const events = createEvents();
