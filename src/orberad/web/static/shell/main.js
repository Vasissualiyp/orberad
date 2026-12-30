// Start of the shell: the page's start-up (startPage of the sdk), then the frame, router and keys.

import { drafts } from '../kernel/drafts.js';
import { router } from '../kernel/router.js';
import { services } from '../kernel/services.js';
import { store } from '../kernel/store.js';
import { createUndo } from '../kernel/undo.js';
import * as sdk from '../sdk/index.js';
import { startDrag } from '../ui/drag.js';
import { registerBuiltin } from './builtin.js';
import { connectionChip } from './conn.js';
import { installKeys } from './keys.js';
import { mountLayout } from './layout.js';
import { markPerformance } from './marks.js';
import { toast } from './ui.js';

const SWEEP_MS = 2000;

/** The services of the shell, and what keeps the page's own state tidy. */
function housekeeping() {
  const onError = (error, label) =>
    toast(`Could not undo "${label}": ${error.message}`, { tone: 'error' });
  services.provide('core.undo', createUndo({ onError }), '1.0.0');
  services.provide('core.drag', { start: startDrag }, '1.0.0');
  setInterval(async () => {
    if (!Object.keys(store.get().pending).length) return;
    const { sweep } = await import('../actions/optimistic.js');
    sweep(Date.now());
  }, SWEEP_MS);
  const flush = () => drafts(sdk).flush();
  window.addEventListener('pagehide', flush);
  router().onChange(flush);
  window.addEventListener('storage', () => drafts(sdk).reload());
}

async function start() {
  const root = document.getElementById('app');
  let lost = () => {};
  const { failed, sse } = await sdk.startPage({
    before: () => {
      markPerformance(root);
      registerBuiltin();
    },
    onLost: () => lost(),
  });
  store.slice('x.shell').set({ failed });

  router().start();
  housekeeping();
  const layout = mountLayout(
    root,
    connectionChip(() => sse.retry()),
  );
  const stopKeys = installKeys(layout.focus);
  lost = () => {
    stopKeys();
    layout.signedOut();
  };
}

start().catch((error) => {
  if (error.status === 401) {
    location.assign('/login');
    return;
  }
  console.warn('the app could not start', error);
  const note = document.createElement('p');
  note.className = 'placeholder';
  note.textContent = 'Could not start. Reload the page to try again.';
  document.getElementById('app').replaceChildren(note);
});
