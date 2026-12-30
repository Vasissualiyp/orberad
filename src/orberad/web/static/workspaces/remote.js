// The saved workspaces on the server: reading the list, making and saving one, and the local form
// of what comes back.

import { phonePick } from './phone.js';
import { isChat, isEmptyChat } from './plan.js';
import { createSync, taken } from './sync.js';
import * as tree from './tree.js';

const ID_LETTERS = 'abcdefghijklmnopqrstuvwxyz0123456789';
export const postPath = (id, rest = '') => `/api/workspaces/${encodeURIComponent(id)}${rest}`;
const newWsId = () =>
  `w-${Array.from({ length: 8 }, () => ID_LETTERS[Math.floor(Math.random() * 36)]).join('')}`;

// where a chat was opened at is not part of the layout
function unplaced(node) {
  if (!node) return node;
  if (node.type === 'split') return { ...node, a: unplaced(node.a), b: unplaced(node.b) };
  const state = { ...node.state };
  delete state.around;
  return { ...node, state };
}

/**
 * The server's workspace as this device shows it: with the focus it had here.
 * @param {any} server @param {{focus?: any, phone?: any}} settings @param {boolean} phone
 */
export function localWs(server, settings, phone) {
  const settled = taken(server, { id: server.id, focus: null, target: null });
  const { root } = settled;
  const all = tree.panels(root);
  const last = settings.focus?.[server.id];
  const focus = phone
    ? phonePick(root, settings.phone?.[server.id], last)
    : (all.find((p) => p.id === last)?.id ?? all[0]?.id ?? null);
  const target =
    all.find((p) => p.id === focus && isChat(p))?.id ?? all.find(isEmptyChat)?.id ?? null;
  return { ...settled, focus, target };
}

// changes a page could not see saved before it went, kept in the browser until the next start
const UNSENT = (id) => `orberad.ws.unsent.${id}`;

/**
 * @param {{sdk: any, alive: () => boolean, onList: (list: any[], stale: boolean) => void}} page
 */
export function createRemote({ sdk, alive, onList }) {
  let list = [];
  let asked = 0;
  let applied = 0;
  let told = false; // the trouble with saving has been said

  async function load() {
    const mine = ++asked;
    const answer = await sdk.api.get('/api/workspaces');
    if (!alive()) return null;
    // an answer that a later one overtook is old news
    if (mine > applied) {
      applied = mine;
      list = answer.workspaces;
      onList(list, Boolean(answer.stale));
    }
    return list;
  }

  async function create(name, root) {
    const id = newWsId();
    const body = { name, root: tree.toWire(root), expect_rev: 0 };
    const saved = await sdk.api.post(postPath(id), body);
    list = [...list, saved];
    return saved;
  }

  /** The first one: the list of agents beside a chat that follows the clicks. */
  async function createMain() {
    const ref = sdk.state.get().ui.selection?.[0] ?? null; // the agent that was open
    const chat = tree.makePanel('chat', { ref, mode: 'follow' }, Math.random);
    const agents = tree.makePanel('list', {}, Math.random);
    const root = { type: 'split', dir: 'h', ratio: 0.34, a: agents, b: chat };
    try {
      return await create('Main', root);
    } catch {
      // another device made one at the same moment
      return (await load())?.[0] ?? null;
    }
  }

  function save(current, { keepalive }) {
    const body = {
      name: current.name,
      root: tree.toWire(unplaced(current.root)),
      expect_rev: current.rev,
    };
    return sdk.api.post(postPath(current.id), body, { keepalive });
  }

  function trouble(error) {
    if (error.status === 413) sdk.ui.toast('Workspace is too large', { tone: 'error' });
    else if (error.status === 400 || error.status === 403) {
      sdk.ui.toast(error.message, { tone: 'error' });
    } else if (error.status && !told) {
      told = true;
      sdk.ui.toast(error.message, { tone: 'warn' });
    }
  }

  /**
   * The saving of one shown workspace; what it says is dropped once another is shown.
   * @param {{canSave: () => boolean, current: (sync: any) => boolean, redraw: () => void,
   *   refresh: () => void}} page
   */
  function sync({ canSave, current, redraw, refresh }) {
    const made = createSync({
      post: save,
      schedule: (fn, ms) => setTimeout(fn, ms),
      cancel: (timer) => clearTimeout(timer),
      canSave,
      paused: () => sdk.state.get().conn.sse === 'down',
      onSaved() {
        told = false;
        if (!made.pending()) localStorage.removeItem(UNSENT(made.ws().id));
        if (current(made) && made.dirty()) refresh();
      },
      onRebased: () => current(made) && redraw(),
      onTaken() {
        if (!current(made)) return;
        sdk.ui.toast('Changed on another device');
        redraw();
      },
      onGone: () => current(made) && refresh(),
      onError(error) {
        if (!current(made)) return;
        trouble(error);
        redraw();
      },
    });
    return made;
  }

  /** The page goes: what is not known to be saved stays in the browser, as sent. */
  function keepUnsent(made) {
    const kept = made?.unsent();
    if (!kept) return;
    kept.made.root = tree.toWire(unplaced(made.ws().root));
    try {
      localStorage.setItem(UNSENT(kept.id), JSON.stringify(kept));
    } catch (error) {
      console.warn('the unsaved workspace changes could not be kept', error);
    }
  }

  /** At the start: what an earlier page kept goes out now, and nothing of it is lost unsaid. */
  function replayUnsent(made) {
    const id = made.ws().id;
    let kept = null;
    try {
      kept = JSON.parse(localStorage.getItem(UNSENT(id)) ?? 'null');
      localStorage.removeItem(UNSENT(id));
    } catch {
      return;
    }
    const { laid, dropped } = made.replay(kept);
    if (laid) sdk.ui.toast('Changes made before the page closed are saved now');
    if (dropped) {
      const what = dropped === 1 ? 'One change' : `${dropped} changes`;
      sdk.ui.toast(`${what} made before the page closed no longer fit and were left out`, {
        tone: 'warn',
      });
    }
  }

  return { load, create, createMain, sync, keepUnsent, replayUnsent, list: () => list };
}
