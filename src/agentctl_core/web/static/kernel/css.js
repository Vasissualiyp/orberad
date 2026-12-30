// Styles of a page or a view, fetched when it is first shown instead of with the shell.

const loaded = new Map(); // path -> promise

/**
 * One <link> per path. Resolves when it has loaded, and also when it could not be: a page
 * without its styles is better than no page.
 * @param {string} path below /static/, for example "css/graph.css" @returns {Promise<void>}
 */
export function loadCss(path) {
  let waiting = loaded.get(path);
  if (waiting) return waiting;
  waiting = new Promise((resolve) => {
    const link = document.createElement('link');
    link.rel = 'stylesheet';
    link.onload = link.onerror = () => resolve();
    link.href = `/static/${path}`;
    document.head.append(link);
  });
  loaded.set(path, waiting);
  return waiting;
}
