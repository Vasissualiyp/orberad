// The list of agents: in the server's order or by group, with what can be done to them.

import { openActionMenu } from '../../actions/menu.js';
import { clearPicked, picked, pickRange, togglePick } from '../../actions/pick.js';
import { viaOf } from '../../actions/errors.js';
import { createFilterBar } from '../../filter/bar.js';
import { hasField } from '../../filter/query.js';
import { cardList, cardOf, groupList, projectList } from '../../kernel/cards.js';
import { drafts } from '../../kernel/drafts.js';
import { set, text } from '../../kernel/dom.js';
import { applyFleet } from '../../kernel/fleet.js';
import { bindPane } from '../../kernel/panes.js';
import { load, save } from '../../kernel/storage.js';
import * as sdk from '../../sdk/index.js';
import { unlessDismissed } from '../../ui/overlay.js';
import { createBelow } from './below.js';
import { createBulk } from './bulk.js';
import { cardExtras, createCard } from './card.js';
import { bindList, createHandle } from './handle.js';
import { buildRows, grepOf, nextFoldMode } from './model.js';
import { createFrame, createRows, createTools, emptyNote, rowItem } from './render.js';
import { bindSections } from './sections.js';
import { alsoShown, createReveal, KIDS_KEPT } from './reveal.js';
import { attachTouch, cardActions } from './swipe.js';

const { api, events, nav, points, state } = sdk;

const AGE_TICK_MS = 30000;
const isDead = (c) => c.word === 'dead';

export function createList(el, initial, pane = {}) {
  el.classList.add('list');
  let selected = initial.selected ?? null;
  let failure = '';
  let noteKind = '';
  let selecting = false;
  let lastPick = null;
  let rows = [];
  let filter = { text: '', test: null, grep: new Map() };
  const restOpen = new Set();

  const viewer = () => state.get().session.role === 'viewer';
  const picking = () => !viewer() && (selecting || state.get().ui.picked.length > 0);
  const card = (ref) => cardOf(state.get(), ref);
  const groups = () => groupList(state.get());
  const mode = () => load('list.mode') ?? (groups().length ? 'group' : 'rank');
  const fold = () => load('list.fold') ?? { m: 'active', o: {} };
  const kidsOpen = () => new Set(load('list.kids', []));
  const context = (event) => ({
    surface: /** @type {any} */ ('menu'),
    role: state.get().session.role,
    features: state.get().session.features ?? {},
    via: viaOf(event) ?? 'click',
    event,
    open: openAgent,
  });

  const { select, tools, filterHost, scroller, note, items, count, newDrop, ...frame } =
    createFrame(el, {
      select: () => setSelecting(!picking()),
      ended: (on) => {
        save('list.ended', on);
        paint();
      },
      purge: async (event) => {
        const found = cardRefs()
          .map(card)
          .filter((c) => c.word === 'dead');
        const sheets = await unlessDismissed(import('../../actions/sheets.js'));
        sheets?.deleteEndedSheet(found, sdk, event);
      },
      dismissed: () => bar.set('is:dismissed'),
    });
  const sections = bindSections(sdk, items);
  const bulk = createBulk(sdk, {
    shown: () => cardRefs(),
    leave: () => setSelecting(false),
    context,
    left: (c) => c.dismissed && !hasField(filter.text, 'is', 'dismissed'),
  });
  el.append(bulk.el);
  const below = createBelow(el, sdk);

  // -- what the reader does

  const rowsOn = createRows(items, scroller);
  const cardRefs = () => rows.filter((row) => row.type === 'card').map((row) => row.ref);
  const itemOf = (ref) => rowsOn.held.get(ref);

  /** A conversation search hit opens the chat at the turn it was found in. */
  const turnOf = (ref) => grepOf(filter.grep.get(ref))?.turn || '';
  const hrefOf = (ref) =>
    nav.agent(ref) + (turnOf(ref) ? `?turn=${encodeURIComponent(turnOf(ref))}` : '');

  function openAgent(ref) {
    if (pane.open) return pane.open(ref, { turn: turnOf(ref) || undefined });
    nav.go(hrefOf(ref), { replace: Boolean(selected) });
  }

  function open(ref, event) {
    if (event.ctrlKey || event.metaKey || (event.shiftKey && !picking())) return;
    event.preventDefault();
    if (picking()) pick(ref, event.shiftKey);
    else openAgent(ref);
  }

  function pick(ref, range) {
    selecting = true;
    if (range && lastPick) pickRange(sdk, cardRefs(), lastPick, ref);
    else togglePick(sdk, ref);
    lastPick = ref;
    paint();
  }

  function setSelecting(on = !picking()) {
    if (viewer()) return;
    selecting = on;
    lastPick = null;
    if (!on) clearPicked(sdk);
    paint();
  }

  function toggleKids(ref) {
    if (!rows.find((row) => row.ref === ref)?.kids) return;
    const kept = kidsOpen();
    if (!kept.delete(ref)) kept.add(ref);
    save('list.kids', [...kept].slice(-KIDS_KEPT));
    paint({ animate: true });
  }

  function toggleSection(id) {
    const key = `section:${id}`;
    const section = rows.find((row) => row.key === key);
    if (!section) return;
    const held = fold();
    save('list.fold', { m: held.m, o: { ...held.o, [id]: !section.open } });
    paint({ pin: key, animate: true });
  }

  function openMenu(ref, at) {
    const target = card(ref);
    const anchor = at ?? itemOf(ref)?.link;
    if (target && anchor) openActionMenu(anchor, target, sdk, context(null));
  }

  function setFoldMode(m) {
    save('list.fold', { m, o: {} });
    paint({ animate: true });
  }

  function setMode(next = mode() === 'group' ? 'rank' : 'group') {
    save('list.mode', next);
    paint();
  }

  const handle = createHandle({
    refs: cardRefs,
    selected: () => selected,
    link: (ref) => itemOf(ref)?.link,
    scroller,
    card,
    paint: () => paint(),
    open: openAgent,
    menu: (ref) => openMenu(ref),
    kids: toggleKids,
    fold(ref) {
      const section = rows.find((row) => row.ref === ref)?.section;
      if (section) toggleSection(section);
    },
    foldMode: () => setFoldMode(nextFoldMode(fold().m)),
    byGroup: setMode,
    picking,
    select: setSelecting,
    toggle: (ref) => pick(ref, false),
    focusFilter: () => bar.focus(),
  });

  bindList(el, items, {
    viewer,
    picking,
    card,
    follow: (ref) => handle.follow(ref),
    touching: () => touch.touching(),
    menu: openMenu,
    leave: () => setSelecting(false),
    act: {
      ...sections.act,
      project(button, event) {
        if (revealing.close(button.getAttribute('data-project'))) return paint();
        return sections.act.project(button, event);
      },
      all: () => state.slice('ui').update({ all: true }),
      rest(button) {
        const id = button.getAttribute('data-section');
        if (!restOpen.delete(id)) restOpen.add(id);
        paint({ animate: true });
      },
      fold: (button) => toggleSection(button.getAttribute('data-section')),
      kids: (button) => toggleKids(button.getAttribute('data-ref')),
      menu: (button) => openMenu(button.getAttribute('data-ref'), button),
      pick: (box, event) => pick(box.getAttribute('data-ref'), event.shiftKey),
    },
  });

  const touch = attachTouch(scroller, {
    enabled: () => !viewer() && !picking(),
    menu: openMenu,
    open: openAgent,
    refresh: () => loadFleet(),
    ...cardActions(sdk, card, context),
  });

  // -- drawing

  const toolbar = createTools(tools, { setMode, setFoldMode });

  /** What a card needs beyond its own fields. */
  function cardContext(row, shown, badges) {
    return {
      ...cardExtras(state.get().fleet, shown),
      badges,
      selected: row.ref === selected,
      picking: picking(),
      picked: picked(state.get()).has(row.ref),
      cursor: row.ref === handle.at(),
      grep: grepOf(filter.grep.get(row.ref)),
      kids: row.kids,
      open: row.open,
      orphan: row.orphan,
      menu: !viewer(),
      section: row.section && groups().find((g) => g.id === row.section)?.name,
      fold: row.project,
    };
  }

  const make = (row) => {
    if (row.type !== 'card') return rowItem(row);
    return createCard(row.ref, { href: hrefOf, open, nested: row.depth > 0 });
  };

  const allCards = () => cardList(state.get(), { ended: true, dismissed: true });

  /** What the rows are made of: the reader's choices and the filter's. */
  function rowOptions() {
    const current = state.get();
    return {
      ...alsoShown(filter.text),
      mode: mode(),
      fold: fold(),
      kids: kidsOpen(),
      all: current.ui.all,
      filterTest: filter.test,
      groups: groups(),
      projects: revealing.projects(projectList(current)),
      picking: picking(),
      hidden: current.fleet.hidden_count,
      keep: new Set([selected, handle.at()]),
      restOpen,
    };
  }

  const revealing = createReveal({
    sdk,
    options: rowOptions,
    cards: allCards,
    rows: () => rows,
    restOpen,
    paint: () => paint(),
    element: (ref) => itemOf(ref)?.el,
    scroller,
  });

  function paint({ pin = null, animate = false } = {}) {
    const current = state.get();
    const fleet = current.fleet;
    const all = allCards();
    rows = buildRows(all, rowOptions());
    const refs = cardRefs();
    const shown = rows.reduce((n, row) => n + (row.type === 'section' ? row.total : 0), 0);
    const matched = mode() === 'group' ? shown : refs.length;
    text(count, fleet.loaded ? matched : '');
    const [kind, makeNote] = emptyNote({
      fleet,
      failure,
      matched,
      filter,
      canNew: Boolean(points.get('core.pages', 'new')) && !viewer(),
      retry: loadFleet,
      clear: () => bar.set(''),
    });
    if (kind !== noteKind) {
      noteKind = kind;
      const content = makeNote();
      note.replaceChildren(...(content ? [content] : []));
    }
    toolbar.paint(groups().length > 0, mode(), fold().m);
    const badges = points.items('core.badges');
    const flags = sections.flags();
    newDrop.hidden = !flags.canWrite || mode() !== 'group';
    const hadFocus = items.contains(document.activeElement);
    rowsOn.patch(!fleet.loaded || (filter.test && !matched) ? [] : rows, {
      make,
      pin,
      animate,
      update(item, row) {
        if (row.type !== 'card') return item.update({ ...row, ...flags });
        const found = card(row.ref);
        item.update(found, cardContext(row, found, badges));
        set(item.link, 'draggable', current.ui.phone ? 'false' : false);
        set(item.link, 'href', hrefOf(row.ref));
      },
    });
    rowsOn.prune((key) => (key.includes(':') ? rows.some((r) => r.key === key) : fleet.cards[key]));
    handle.settle(hadFocus && !items.contains(document.activeElement));
    set(select, 'aria-pressed', String(picking()));
    select.hidden = viewer();
    frame.foot({
      ended: load('list.ended', false),
      dead:
        viewer() || !current.session.features?.delete ? 0 : refs.map(card).filter(isDead).length,
      // counted here: the stream's frames do not carry the server's number
      dismissed: all.filter((c) => c.dismissed).length,
    });
    bulk.update(picking());
  }

  async function loadFleet() {
    failure = '';
    paint();
    try {
      const all = state.get().ui.all;
      const answer = await api.get('/api/fleet', { all: all ? '1' : '' });
      const fleet = state.slice('fleet');
      const older = fleet.get().loaded && answer.rev < fleet.get().rev; // the stream was faster
      if (state.get().ui.all === all && !older) {
        fleet.set(applyFleet(fleet.get(), answer, state.get().conn.epoch));
      }
    } catch (error) {
      failure = error.message;
    }
    paint();
  }

  // a list in a pane keeps its words with the pane, so that two can show different agents
  let kept = initial.filter ?? '';
  const bar = createFilterBar(filterHost, {
    value: initial.filter,
    page: pane.beside ? `ws.${pane.id}` : 'agents',
    kept: !pane.beside,
    sdk,
    onChange(result) {
      const wasEmpty = !filter.test;
      const used = result.text.trim() !== '';
      filter = { text: result.text, test: used ? result.test : null, grep: result.grep };
      if (pane.beside && result.text !== kept) pane.setState({ filter: (kept = result.text) });
      // the first call comes while the bar is being made, before there is anything to draw
      if (!wasEmpty || used) queueMicrotask(() => paint());
    },
  });

  const unbind = bindPane(el, 'list', handle);
  const repaint = () => paint();
  const stops = [
    unbind,
    ...['fleet', 'pending', 'pendingGroups', 'ui', 'session'].map((name) =>
      state.subscribe((s) => s[name], repaint),
    ),
    ...['draft.changed', 'list.ended', 'badges.refresh'].map((name) => events.on(name, repaint)),
    events.on('list.fold', ({ section }) => toggleSection(section)),
  ];
  drafts(sdk); // so that drafts written elsewhere are read
  const tick = setInterval(() => paint(), AGE_TICK_MS);
  paint();
  if (!state.get().fleet.loaded) loadFleet();

  return {
    update(next) {
      if (pane.beside && next.filter !== undefined && next.filter !== kept) {
        bar.set((kept = next.filter));
      }
      if (next.selected === undefined || next.selected === selected) return;
      selected = next.selected;
      paint();
    },
    focus() {
      itemOf(selected)?.link.focus();
    },
    destroy() {
      clearInterval(tick);
      for (const stop of stops) stop();
      touch.destroy();
      sections.destroy();
      revealing.destroy();
      below.destroy();
      bar.destroy();
      el.replaceChildren();
    },
  };
}
