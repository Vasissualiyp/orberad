// The last few things that can be taken back.

/**
 * @param {{now?: () => number, ttl?: number, max?: number,
 *   onError?: (error: any, label: string) => void}} [opts]
 */
export function createUndo({ now = Date.now, ttl = 60000, max = 10, onError } = {}) {
  let entries = [];
  const fresh = () => {
    entries = entries.filter((entry) => now() - entry.at < ttl);
    return entries;
  };

  /** Each entry runs once, however it is asked for; a failure is reported and not repeated. */
  async function take(entry) {
    if (!fresh().includes(entry)) return false;
    entries = entries.filter((other) => other !== entry);
    try {
      await entry.run();
      return true;
    } catch (error) {
      if (onError) onError(error, entry.label);
      else console.warn(`cannot undo ${entry.label}`, error);
      return false;
    }
  }

  return {
    /**
     * @param {{label: string, run: () => any}} item
     * @returns {() => Promise<boolean>} takes back this one, if nothing has yet
     */
    push({ label, run }) {
      const entry = { label, run, at: now() };
      entries = [...fresh(), entry].slice(-max);
      return () => take(entry);
    },
    /** @returns {Promise<boolean>} whether the newest one was taken back */
    runLast() {
      const last = fresh().at(-1);
      return last ? take(last) : Promise.resolve(false);
    },
    size: () => fresh().length,
  };
}
