// core.workspace: other modules show an agent in a pane while the page is the one on screen.

import { dockCovers } from '../kernel/router.js';

/** @param {any} sdk @param {() => any} mounted the page's own way in, once it has one */
export function offerService(sdk, mounted) {
  if (sdk.services.get('core.workspace', '>=1,<2')) return;
  const shown = () =>
    Boolean(mounted()) && !dockCovers() && sdk.nav.current().page === 'workspaces';
  const open = (ref, opts) => shown() && mounted().open(ref, opts);
  sdk.services.provide('core.workspace', { shown, open }, '1.0.0');
}
