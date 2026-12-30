// What has a say before a message box is read: the hooks of `chat.beforeSend`. A dictation that
// is still running finishes here, so that Send takes its words along.

const LIMIT_MS = 30000;

export function createHooks(limit = LIMIT_MS) {
  const held = new Set();
  let changed = () => {};
  const drop = (entry) => held.delete(entry) && changed();

  return {
    get size() {
      return held.size;
    },
    /** @param {() => any} fn */
    add(fn) {
      if (typeof fn !== 'function') return () => {};
      const entry = { fn };
      held.add(entry);
      changed();
      return () => void drop(entry);
    },
    /** Told when a hook comes or goes. */
    watch(fn) {
      changed = fn;
    },
    /**
     * One hook after another, all of them within the limit. One that fails or is late is
     * dropped, so that the next Send goes without it.
     * @returns {Promise<boolean>} whether the message may be sent
     */
    async run() {
      let timer;
      const late = new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error('it took too long')), limit);
      });
      let at = null;
      try {
        for (at of [...held]) await Promise.race([Promise.resolve().then(at.fn), late]);
        return true;
      } catch (error) {
        console.warn('a part of this page failed before a send', error);
        drop(at);
        return false;
      } finally {
        clearTimeout(timer);
      }
    },
    clear() {
      held.clear();
    },
  };
}

export const NOT_SENT =
  'Not sent: a part of this page did not finish. Your text is still in the box; send again to ' +
  'send it without that part.';

/** What `chat.text()` answers where there is no box. */
export const noText = () => ({ value: '', start: 0, end: 0 });
