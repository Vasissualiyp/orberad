// The keyboard: keys run the commands of core.commands in the pane that has them. Nothing acts
// while the person types, under an overlay, or on a device without a mouse or a keyboard.

import { h } from '../kernel/dom.js';
import { endGrab, grabbedBy, offerKey } from '../kernel/keygrab.js';
import { points } from '../kernel/points.js';
import { router } from '../kernel/router.js';
import { store } from '../kernel/store.js';
import { sdkFor } from '../sdk/index.js';
import { chordPrefixes, createKeyState, keyName, pageScope } from './keys-logic.js';
import { dockPages } from './rail.js';
import { toast } from './ui.js';

const HINT_MS = 1500;
const CONTROL = 'button, a[href], summary, input, select, [role=menuitem], [role=tab]';

/** Every command: the contributed ones, and one for each page with a key of its own. */
export function commandList(registry = points) {
  const own = registry.items('core.commands');
  const ids = new Set(own.map((command) => command.id));
  const pages = /** @type {any[]} */ ([...registry.items('core.pages')])
    .filter((page) => page.key && !ids.has(`go.${page.id}`))
    .map((page) => ({
      id: `go.${page.id}`,
      label: `Go to ${page.title}`,
      keys: [page.key],
      scope: 'global',
      group: 'Go to',
      when: () => page.gate?.(store.get().session) !== false,
      run: () => router().go(page.route),
    }));
  const docks = dockPages({ points: registry })
    .map((page) => page.dock)
    .filter((dock) => !ids.has(`dock.${dock.id}`))
    .map((dock) => ({
      id: `dock.${dock.id}`,
      label: `Open or close ${dock.title}`,
      keys: dock.key ? [dock.key] : [],
      scope: 'global',
      group: 'Views',
      palette: dock.id,
      run: () => sdkFor('core').events.emit('shell.dock', { id: dock.id }),
    }));
  return /** @type {any[]} */ ([...own, ...pages, ...docks]);
}

/** The scope `page:<id>` of the page that is shown. */
export const hereScope = () =>
  pageScope(/** @type {any[]} */ ([...points.items('core.pages')]), router().current().path);

/** @returns {import('../sdk/types.js').CommandCtx} */
export function commandCtx(pane, { count = 1, via = 'key', event = null } = {}) {
  return /** @type {any} */ ({
    sdk: sdkFor('core'),
    scope: pane?.scope ?? 'global',
    pane: pane?.el ?? null,
    handle: pane?.handle ?? null,
    count,
    via,
    event,
  });
}

export function runCommand(command, ctx, arg) {
  const failed = (error) => {
    console.warn(`command ${command.id} failed`, error);
    toast(`${command.label} failed: ${error.message}`, { tone: 'error' });
  };
  try {
    const result = command.run(ctx, arg);
    result?.then?.(null, failed);
    return result;
  } catch (error) {
    failed(error);
    return undefined;
  }
}

export function applies(command, ctx) {
  try {
    return !command.when || Boolean(command.when(ctx));
  } catch (error) {
    console.warn(`command ${command.id} failed`, error);
    return false;
  }
}

const typing = (el) =>
  el?.isContentEditable ||
  el?.tagName === 'TEXTAREA' ||
  el?.tagName === 'SELECT' ||
  (el?.tagName === 'INPUT' && !['checkbox', 'radio', 'button'].includes(el.type));

/** Keys that belong to the control they are pressed on. A card is what the keys are about. */
function nativeKey(target, name) {
  if (name.startsWith('Arrow')) {
    return Boolean(target.closest?.('[data-log], [role=radiogroup], input'));
  }
  if (name !== 'Enter' && name !== 'Space') return false;
  return Boolean(target.closest?.(CONTROL)) && !target.closest('[data-card]');
}

const touchOnly = () =>
  window.matchMedia('(any-pointer: coarse)').matches &&
  !window.matchMedia('(any-pointer: fine)').matches;

const covered = () =>
  Boolean(document.body.dataset.overlay || document.querySelector('dialog[open]'));

/** What has been typed towards a command, shown for a moment. */
function keyHint() {
  const el = h('div', { class: 'keyhint', role: 'status', hidden: true });
  let timer = null;
  document.body.append(el);
  return {
    show(value) {
      clearTimeout(timer);
      el.textContent = value;
      el.hidden = !value;
      if (value) timer = setTimeout(() => (el.hidden = true), HINT_MS);
    },
    destroy() {
      clearTimeout(timer);
      el.remove();
    },
  };
}

/** @param {ReturnType<typeof import('./focus.js').createFocus>} focus @returns {() => void} */
export function installKeys(focus) {
  const commands = commandList();
  const prefixes = chordPrefixes(commands);
  const state = createKeyState({ prefixes: () => prefixes });
  const hint = keyHint();
  let loading = false;

  /** The command of a key: the pane's scope first, then the page's, then the global ones. */
  function find(chord, pane, ctx) {
    const fits = (scope) =>
      commands.find((c) => c.scope === scope && c.keys?.includes(chord) && applies(c, ctx));
    const here = hereScope();
    return (pane && fits(pane.scope)) || (here && fits(here)) || fits('global') || null;
  }

  /** A grab ends once its pane no longer has the key focus. */
  function grabLost(target) {
    const el = grabbedBy();
    if (el && focus.current(target)?.el !== el) endGrab();
  }

  /** Offer a key to the grab, under the guards of the commands; true: it was taken. */
  function grabbed(event) {
    if (!grabbedBy() || event.defaultPrevented || loading) return false;
    if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing) return false;
    const target = /** @type {HTMLElement} */ (event.target);
    if (touchOnly() || covered() || typing(target)) return false;
    grabLost(target);
    if (!grabbedBy()) return false;
    if (offerKey(event)) {
      event.preventDefault();
      state.reset();
      hint.show('');
      return true;
    }
    // a mode that does not want Escape can still be left by it
    if (event.key === 'Escape' && event.type === 'keydown') endGrab();
    return false;
  }

  const moved = (event) => grabbedBy() && grabLost(event.target);

  function onKey(event) {
    if (grabbed(event)) return;
    const name = !event.defaultPrevented && keyName(event);
    if (!name || touchOnly()) return;
    // what is typed for an overlay that is still loading must not run commands meanwhile
    if (loading) return event.preventDefault();
    if (covered()) {
      state.reset();
      hint.show('');
      return;
    }
    const target = /** @type {HTMLElement} */ (event.target);
    const pane = focus.current(target);
    if (typing(target)) {
      // half a screen of the conversation, also from the message box
      const scrolls = name.startsWith('Ctrl-') && target.tagName === 'TEXTAREA';
      if (!scrolls || pane?.scope !== 'chat') return;
    } else if (nativeKey(target, name)) return;
    const taken = () => event.preventDefault();
    const waiting = state.pending(event.timeStamp);
    if (name === 'Escape' && waiting) {
      state.reset();
      hint.show('');
      return taken();
    }
    // a digit answers where there is something to answer, else it starts a count
    if (/^\d$/.test(name) && !waiting) {
      const ctx = commandCtx(pane, { event });
      const command = find(name, pane, ctx);
      if (command && runCommand(command, ctx) !== false) return taken();
    }
    const result = state.feed(name, event.timeStamp);
    hint.show(result.pending);
    if (!result.command) return taken();
    const ctx = commandCtx(pane, { event, count: result.count });
    const command = find(result.command, pane, ctx);
    if (!command) return;
    taken();
    runCommand(command, command.count ? ctx : { ...ctx, count: 1 });
  }

  async function lazy(load, open) {
    loading = true;
    try {
      const module = await load();
      if (!covered()) open(module);
    } catch (error) {
      console.warn('cannot load an overlay', error);
      toast('Could not open it. Reload the page to try again.', { tone: 'error' });
    } finally {
      loading = false;
    }
  }

  const events = sdkFor('core').events;
  const stops = [
    events.on('shell.help', () =>
      lazy(
        () => import('./help.js'),
        (module) => module.openHelp(commandList()),
      ),
    ),
    events.on('shell.palette', () =>
      lazy(
        () => import('./palette.js'),
        (module) => module.openPalette(commandList(), focus),
      ),
    ),
    events.on('shell.pane', ({ dir }) => focus.move(dir)),
  ];
  /** @type {[string, (event: any) => void][]} */
  const listeners = [
    ['keydown', onKey],
    ['keyup', grabbed],
    ['focusin', moved],
    ['pointerdown', moved],
  ];
  for (const [name, fn] of listeners) document.addEventListener(name, fn);
  return () => {
    for (const [name, fn] of listeners) document.removeEventListener(name, fn);
    endGrab();
    for (const stop of stops) stop();
    hint.destroy();
  };
}
