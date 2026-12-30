// One timeline, as a page or in a pane: what it shows, loading, live updates and the keys. Each
// instance keeps its own range, scope, filter and folded sections.

import { loadCss } from '../kernel/css.js';
import { h } from '../kernel/dom.js';
import { bindPane } from '../kernel/panes.js';
import { createData } from './data.js';
import { AXIS_H } from './draw.js';
import { clustersOf, onRatio } from './paint.js';
import { createFeed } from './feed.js';
import { draw, fitNow, layout, load, message, paintHead, redraw, relane, resize } from './flow.js';
import { decide, setView, shownNow, tick } from './flow.js';
import { createHandle, createSelect } from './handle.js';
import { createHead } from './head.js';
import { wire } from './input.js';
import { renderLabels } from './labels.js';
import { apply, current, normalised, save, seconds } from './model.js';
import { agentInfo, createSide, offset, openAgent, openAt } from './side.js';

const LANE_H = 26;
const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

function build(p) {
  p.head = createHead(p);
  p.msg = h('div', { class: 'tl-msg', role: 'status', hidden: true });
  p.cv = h('canvas', { class: 'tl-cv', role: 'img', 'aria-label': 'Timeline' });
  p.labels = h('div', { class: 'tl-labels', 'aria-label': 'Agents' });
  p.tip = h('div', { class: 'tl-tip', hidden: true, role: 'tooltip' });
  p.live = h('div', { class: 'tl-sr', 'aria-live': 'polite' });
  p.plot = h('div', { class: 'tl-plot' }, p.cv, p.tip);
  p.panel = h('aside', {
    class: 'tl-panel',
    role: 'complementary',
    hidden: true,
    'aria-label': 'Event details',
  });
  p.feedEl = h('div', { class: 'tl-feed scroll' });
  const lanes = h('div', { class: 'tl-lanes' }, p.labels, p.plot);
  const main = h('div', { class: 'tl-main' }, lanes, p.feedEl, p.panel);
  p.root = h('div', { class: 'tl', tabindex: '-1' }, p.head.el, p.msg, main, p.live);
}

function setTab(p, tab) {
  p.tab = tab;
  p.root.dataset.tab = tab;
  p.head.tabbed(tab, Boolean(p.sdk.state.get().ui.phone));
  if (tab === 'feed') {
    p.side.hide();
    p.sel = null;
    p.feed.update(p.scope);
  } else {
    p.w = 0;
    resize(p);
    tick(p);
  }
}

// ---- the instance ----------------------------------------------------------------------------

function instance(sdk) {
  const p = {
    sdk,
    born: performance.now(),
    seq: 0,
    ver: 0,
    zoomAt: 0,
    scroll: 0,
    rows: [],
    tops: [0],
    total: 0,
    lanes: [],
    raw: null,
    loaded: null,
    cur: null,
    curKey: null,
    sel: null,
    w: 0,
    height: 0,
    plotH: 0,
    dpr: 1,
    laneH: LANE_H,
    float: false,
    error: '',
    loading: false,
    asked: 0,
    all: false,
    frame: 0,
    seconds,
    offset,
    clock: () => performance.now(),
    canvas: () => document.createElement('canvas'),
    keyOf: (row) => (row.k === 'lane' ? row.lane.ref : row.k === 'sec' ? `§${row.id}` : '+quiet'),
  };
  return p;
}

/** What the rest of the instance calls. */
function connect(p, api) {
  p.data = createData({ sdk: p.sdk, scope: () => p.scope });
  p.info = (lane) => agentInfo(p.sdk, lane.ref, lane.group);
  p.title = (lane) => {
    const i = p.info(lane);
    return [i.name, i.kind, i.model, i.host].filter(Boolean).join(' · ');
  };
  p.span = () => p.view.end - p.view.start;
  p.setView = (view, follow) => {
    p.chosen = true; // only the person moves the range this way
    setView(p, view, follow);
  };
  p.fitNow = (span, snap) => fitNow(p, span, snap);
  p.layout = () => {
    layout(p);
    draw(p);
    save(p);
  };
  p.redraw = () => draw(p);
  p.scrollBy = (dy) => {
    const next = Math.max(0, Math.min(p.scroll + dy, Math.max(0, p.total - p.plotH)));
    if (next === p.scroll) return;
    p.scroll = next;
    renderLabels(p.labels, p);
    redraw(p);
  };
  p.grab = () => p.root.focus({ preventScroll: true });
  p.openConversation = ({ lane, t }) => {
    if (p.sdk.state.get().ui.phone) p.deselect();
    void openAt({ sdk: p.sdk, data: p.data, open: api?.open, gone: lane.gone }, lane.ref, t);
  };
  p.agent = (ref) => {
    const lane = p.lanes.find((l) => l.ref === ref);
    if (lane?.gone) return p.openConversation({ lane, t: lane.last });
    openAgent({ sdk: p.sdk, open: api?.open }, ref);
  };
  p.setScope = (scope) => {
    p.scope = scope;
    Object.assign(p, { raw: null, loaded: null, lanes: [], scroll: 0, curKey: null });
    p.deselect();
    p.layout();
    p.head.scopes(p.sdk.state.get(), scope);
    paintHead(p);
    void load(p);
    if (p.tab === 'feed') p.feed.update(scope);
  };
  p.setFilter = (value) => {
    p.filter = value;
    if (p.tab === 'feed') p.feed.paint();
    p.layout();
  };
  p.setOption = (name, value) => {
    p[name] = value;
    p.layout();
  };
  p.setTab = (tab) => setTab(p, tab);
  p.toggleAll = () => {
    p.all = !p.all;
    paintHead(p);
    p.feed.update(p.scope);
  };
}

/** The pieces that hang on the built element: the side panel, the feed, keys and gestures. */
function attach(p) {
  p.ctx0 = p.cv.getContext('2d');
  Object.assign(p, createSelect(p));
  p.side = createSide(p.panel, {
    sdk: p.sdk,
    data: p.data,
    onOpen: (sel) => p.openConversation(sel),
    onAgent: (ref) => p.agent(ref),
    onFilter: (sid) => {
      p.deselect();
      p.head.filter.value = sid;
      p.setFilter(sid);
    },
    onClose: () => p.deselect(),
  });
  p.feed = createFeed(p.feedEl, {
    sdk: p.sdk,
    data: p.data,
    scope: p.scope,
    filter: () => p.filter,
    all: () => p.all,
    onOpen: (row) => {
      const lane = p.lanes.find((l) => l.ref === row.ref) ?? {
        ref: row.ref,
        seg: [],
        mk: [],
        gone: !p.sdk.state.get().fleet.cards[row.ref],
      };
      p.side.show({ lane, t: row.t, id: row.e.id, res: p.res || 60, markRes: p.markRes });
    },
    onName: (name) => {
      p.head.filter.value = name;
      p.setFilter(name);
    },
    onError: (said) => {
      p.error = said;
      message(p);
    },
  });
  p.handle = createHandle(p);
  wire(p);
  ends(p);
}

/** G and g g go to the last and the first row; the shell's `g` chords leave them to us. */
function ends(p) {
  let g = 0;
  p.root.addEventListener('keydown', (event) => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.target.tagName === 'INPUT') return;
    if (event.key === 'G') p.handle.lane(Infinity);
    else if (event.key === 'g' && event.timeStamp - g < 600) p.handle.lane(-Infinity);
    g = event.key === 'g' ? event.timeStamp : 0;
  });
}

/** Timers and subscriptions, all ended by the returned function. */
function watch(p) {
  const ro = new ResizeObserver(() => resize(p));
  ro.observe(p.plot);
  ro.observe(p.root);
  const theme = new MutationObserver(() => {
    p.colours = null;
    p.ver++;
    draw(p);
  });
  theme.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  let soon = 0;
  let news = 0;
  let sse = p.sdk.state.get().conn.sse;
  let phone = Boolean(p.sdk.state.get().ui.phone);
  const stops = [
    onRatio(() => resize(p)),
    p.sdk.state.subscribe(
      (s) => s.fleet,
      () => {
        soon ||= requestAnimationFrame(() => {
          soon = 0;
          p.head.scopes(p.sdk.state.get(), p.scope);
          if (p.tab === 'lanes' && shownNow(p.root)) relane(p);
        });
        // a change of the fleet is written in its history: the Feed asks for it a moment later
        news ||= setTimeout(() => {
          news = 0;
          if (p.tab === 'feed' && shownNow(p.root)) void p.feed.fresh();
        }, 1000);
      },
    ),
    p.sdk.state.subscribe(
      (s) => s.conn.sse,
      (value) => {
        if (value === 'open' && sse !== 'open') void (load(p), p.feed.fresh());
        sse = value;
      },
    ),
    p.sdk.state.subscribe(
      (s) => s.ui.phone,
      (value) => {
        if (Boolean(value) === phone) return;
        phone = Boolean(value);
        p.deselect();
        setTab(p, phone ? 'feed' : 'lanes');
      },
    ),
  ];
  // drawn on a change only; the present moves by itself unless motion is to be reduced
  const timer = setInterval(() => tick(p), reduced() ? 60000 : 5000);
  return () => {
    clearInterval(timer);
    clearTimeout(news);
    cancelAnimationFrame(soon);
    cancelAnimationFrame(p.frame);
    clearTimeout(p.fetching);
    ro.disconnect();
    theme.disconnect();
    for (const stop of stops) stop();
  };
}

/** For tests and measuring: where things are, and how long frames take. */
function hook(p) {
  return {
    lane: (ref) => {
      const l = p.lanes.find((x) => x.ref === ref);
      return l && { mk: l.mk, seg: l.seg };
    },
    probe: (on) => {
      const taken = p.probe || [];
      p.probe = on ? [] : null;
      return taken;
    },
    state: () => ({
      first: p.first,
      view: p.view,
      loaded: p.loaded,
      rows: p.rows.length,
      scroll: p.scroll,
      total: p.total,
    }),
    pointOf: (ref, t) => {
      const i = p.rows.findIndex((r) => r.k === 'lane' && r.lane.ref === ref);
      if (i < 0) return null;
      const r0 = p.rows[i];
      const r = p.cv.getBoundingClientRect();
      // where the mark that stands for this time is drawn
      const pps = p.w / (p.view.end - p.view.start);
      const mark = clustersOf(r0.lane.mk, pps).findLast((m) => m[0] <= t);
      const at = mark && (t - mark[0]) * pps < 20 ? mark[0] : t;
      const x = r.left + (at - p.view.start) * pps;
      const y = r.top + AXIS_H + p.tops[i] - p.scroll;
      return { x, y: y + (p.float ? 30 : 17), mk: y + (p.float ? 18 : 6) };
    },
  };
}

/**
 * @param {HTMLElement} el @param {any} initial the pane's state, or {route} for the page
 * @param {any} api the pane's or the page's view
 */
export function createTimeline(el, initial, api) {
  const sdk = api.sdk;
  const page = Boolean(initial && 'route' in initial);
  const kept = page ? sdk.services.get('core.device_settings', '>=1,<2') : null;
  const p = instance(sdk);
  p.store = page ? (state) => kept?.set('timeline', state) : (state) => api.setState(state);
  apply(p, page ? (kept?.get('timeline') ?? {}) : initial);
  // /app/timeline/<scope> shows that scope, as the graph opens it
  let asked = page ? (initial.route?.rest ?? '') : '';
  if (asked) p.scope = asked;
  p.saved = JSON.stringify(current(p));
  connect(p, api);
  build(p);
  el.classList.add('tl-host');
  p.root.style.visibility = 'hidden'; // until its style sheets are there
  el.append(p.root);
  attach(p);
  const unbind = bindPane(p.root, 'timeline', p.handle);
  let stop = null;
  p.root.__tl = hook(p);
  const phone = Boolean(sdk.state.get().ui.phone);
  p.head.scopes(sdk.state.get(), p.scope);
  paintHead(p);
  // the sizes and colours come from the style sheet
  // with no range chosen, the first one comes from the history's age: decided before it is drawn
  const sheets = ['css/timeline.css', 'css/timeline-panels.css'].map(loadCss);
  void Promise.all([...sheets, decide(p)]).then(() => {
    if (p.dead) return;
    p.root.style.visibility = '';
    p.root.dataset.span = String(Math.round(p.span()));
    p.root.dataset.follow = p.follow ? '1' : '0';
    stop = watch(p);
    setTab(p, phone ? 'feed' : 'lanes');
    void load(p);
  });

  return {
    update(next) {
      if (page) {
        const rest = next?.route?.rest ?? asked;
        if (rest !== asked && (asked = rest)) p.setScope(rest);
        return void tick(p);
      }
      const wanted = JSON.stringify(normalised(next));
      if (wanted === p.saved) return;
      p.saved = wanted;
      const scope = p.scope;
      const { view, follow } = p;
      apply(p, next);
      // a range nobody chose stays as it was decided
      if (!p.chosen) Object.assign(p, { view, follow });
      p.saved = JSON.stringify(current(p));
      paintHead(p);
      if (p.scope !== scope) p.setScope(p.scope);
      else {
        setView(p, p.view, p.follow);
        layout(p);
      }
    },
    focus: () => p.root.focus({ preventScroll: true }),
    destroy() {
      p.dead = true;
      clearTimeout(p.saving);
      if (p.saved !== JSON.stringify(current(p))) p.store(current(p));
      stop?.();
      unbind();
      p.side.destroy();
      p.feed.destroy();
      p.root.remove();
      el.classList.remove('tl-host');
    },
  };
}
