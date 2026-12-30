// The choice of a design. The installed looks are the style sheets that the page carries; the
// chosen one is applied by shell/theme.js, so a change loads the page again.

import { segmented } from '../ui/form.js';

export const shownLook = () => document.documentElement.dataset.look || 'base';

/** @returns {{value: string, label: string}[]} the installed looks, without the base */
export function looks() {
  const found = new Map();
  for (const link of document.querySelectorAll('link[data-look]')) {
    const { look, label } = /** @type {HTMLElement} */ (link).dataset;
    found.set(look, label || look);
  }
  return [...found].map(([value, label]) => ({ value, label }));
}

export const lookChoices = () => [{ value: 'base', label: 'Base' }, ...looks()];

export function chooseLook(look) {
  try {
    localStorage.setItem('orberad.look', look);
  } catch {
    return; // without storage a reload would bring the old design back
  }
  // the way out of a broken design is for one load only
  const address = new URL(window.location.href);
  const out = address.searchParams.has('look');
  address.searchParams.delete('look');
  if (out) window.history.replaceState(window.history.state, '', address);
  if (look !== shownLook()) window.location.reload();
}

/** The segmented row of the designs, or null when none is installed. */
export const lookSwitch = () =>
  looks().length ? segmented(lookChoices(), shownLook(), chooseLook, { label: 'Design' }) : null;
