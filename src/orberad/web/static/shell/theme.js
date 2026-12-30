// Runs before the first paint (a plain script in the head, after the style sheets), so that no page
// flashes in the wrong theme or design. It sets data-theme and, on the app's page, data-look on
// <html>, and switches on the style sheets of the chosen look.
(function () {
  const root = document.documentElement;
  const dark = window.matchMedia('(prefers-color-scheme: dark)');
  const links = /** @type {NodeListOf<HTMLLinkElement>} */ (
    document.querySelectorAll('link[data-look]')
  );
  const installed = (look) => [...links].some((link) => link.dataset.look === look);
  function stored(key) {
    try {
      return window.localStorage.getItem(key);
    } catch {
      return null; // storage can be off; the defaults are used
    }
  }
  /** The stored design, forgotten when it is not installed; `?look=base` passes it over once. */
  function chosenLook() {
    const look = stored('orberad.look');
    if (look && !installed(look)) {
      try {
        window.localStorage.removeItem('orberad.look');
      } catch {
        // nothing was kept
      }
      return 'base';
    }
    const once = new URLSearchParams(window.location.search).get('look') === 'base';
    return once ? 'base' : look || 'base';
  }
  // only the app's page says data-look: elsewhere the stored design is left alone
  if (root.dataset.look) root.dataset.look = chosenLook();
  function apply() {
    let theme = stored('orberad.theme');
    if (!theme || theme === 'system') theme = dark.matches ? 'dark' : 'light';
    root.dataset.theme = theme;
    for (const link of links) {
      const { look, scheme } = link.dataset;
      link.disabled = !(look === root.dataset.look && (!scheme || scheme === theme));
    }
  }
  apply();
  dark.addEventListener('change', apply);
  window.addEventListener('orberad-theme', apply);
})();
