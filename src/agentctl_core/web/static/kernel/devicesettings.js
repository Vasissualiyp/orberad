// Settings that belong to this device rather than to the server, one object for each owner.

/**
 * @param {{load: (key: string, fallback?: any) => any, save: (key: string, value: any) => void}}
 *   storage kernel/storage.js; the key of an owner is "settings.<owner>"
 */
export function createDeviceSettings(storage) {
  const listeners = new Map(); // owner -> Set of functions

  function get(owner) {
    const kept = storage.load(`settings.${owner}`, {});
    return kept && typeof kept === 'object' && !Array.isArray(kept) ? { ...kept } : {};
  }

  return {
    /** @param {string} owner @returns {{[key: string]: any}} a copy; {} when nothing is kept */
    get,
    /**
     * Lay `values` over what is kept; a key set to undefined goes.
     * @param {string} owner @param {{[key: string]: any}} values
     */
    set(owner, values) {
      const next = { ...get(owner), ...values };
      for (const [key, value] of Object.entries(next)) if (value === undefined) delete next[key];
      storage.save(`settings.${owner}`, next);
      for (const fn of listeners.get(owner) ?? []) {
        try {
          fn({ ...next });
        } catch (error) {
          console.error(error);
        }
      }
    },
    /** @param {string} owner @param {(values: object) => void} fn @returns {() => void} */
    subscribe(owner, fn) {
      if (!listeners.has(owner)) listeners.set(owner, new Set());
      listeners.get(owner).add(fn);
      return () => listeners.get(owner).delete(fn);
    },
  };
}
