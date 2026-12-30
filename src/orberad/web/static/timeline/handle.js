// Choosing a lane, a section or a time on the timeline, and what the keys do with the choice.

import { followNow, panView, PRESETS, MAX_SPAN, zoomView } from './scale.js';
import { SEC_H } from './draw.js';
import { sectionOf, tooltip } from './logic.js';

const SPANS = Object.values(PRESETS);

/** Selecting, and folding: what a click and a key both do. */
export function createSelect(p) {
  function deselect() {
    p.sel = null;
    p.side?.hide();
    p.redraw();
  }

  /** @param {{lane: any, t: number, id?: string}} sel */
  function select(sel) {
    p.sel = { ...sel, ref: sel.lane.ref };
    const mark = sel.lane.mk.find((m) => m[2] === sel.id);
    const who = p.info(sel.lane).name;
    p.live.textContent = mark ? tooltip(who, mark, p.offset()) : who;
    p.layout();
    p.side.show({ ...sel, res: p.res || 60, markRes: p.markRes });
  }

  function toggle(row) {
    if (p.collapsed.has(row.id)) p.collapsed.delete(row.id);
    else p.collapsed.add(row.id);
    p.layout();
  }

  const showQuiet = () => p.setOption('quiet', false);

  /** A lane chosen by name: its latest mark, else the end of its work. */
  function latest(lane) {
    const m = lane.mk[lane.mk.length - 1];
    select({ lane, t: m ? m[0] : Math.min(p.seconds(), lane.last), id: m?.[2] });
  }

  return {
    deselect,
    select,
    toggle,
    showQuiet,
    latest,
    pick(i) {
      p.curKey = p.keyOf(p.rows[i]);
      latest(p.rows[i].lane);
    },
    click(k) {
      if (!k) return deselect();
      p.curKey = p.keyOf(k.row);
      if (k.row.k === 'sec') return toggle(k.row);
      if (k.row.k === 'quiet') return showQuiet();
      const mark = Array.isArray(k.hit) ? k.hit : null;
      if (!k.hit) return p.layout();
      select({ lane: k.lane, t: mark ? mark[0] : k.t, id: mark?.[2] });
    },
  };
}

/** The methods the timeline's commands call. */
export function createHandle(p) {
  const row = () => (p.cur === null ? null : p.rows[p.cur]);

  /** `d` steps over lanes and section heads; Infinity goes to an end. */
  function lane(d) {
    const rs = p.rows.map((r, i) => (r.k === 'quiet' ? -1 : i)).filter((i) => i >= 0);
    if (!rs.length) return;
    const at = rs.indexOf(p.cur);
    const from = at < 0 ? (d > 0 ? -1 : rs.length) : at;
    const i =
      d === Infinity
        ? rs[rs.length - 1]
        : d === -Infinity
          ? rs[0]
          : rs[Math.max(0, Math.min(rs.length - 1, from + d))];
    const chosen = p.rows[i];
    const high = chosen.k === 'lane' ? p.laneH : SEC_H;
    const y = p.tops[i];
    if (y < p.scroll) p.scroll = y;
    else if (y + high > p.scroll + p.plotH) p.scroll = y + high - p.plotH;
    p.curKey = p.keyOf(chosen);
    p.deselect();
    p.live.textContent = chosen.k === 'lane' ? p.title(chosen.lane) : chosen.name;
    p.layout();
  }

  function mark(d) {
    const r = row();
    if (r?.k !== 'lane') return;
    const mk = r.lane.mk;
    const span = p.span();
    const from = p.sel ? p.sel.t : p.view.start + span / 2;
    let m = null;
    if (d > 0) m = mk.find((x) => x[0] > from + 1e-6);
    else m = mk.findLast((x) => x[0] < from - 1e-6);
    if (!m) {
      p.live.textContent = d > 0 ? 'no later event' : 'no earlier event';
      return;
    }
    p.select({ lane: r.lane, t: m[0], id: m[2] });
    if (m[0] < p.view.start + span * 0.05 || m[0] > p.view.end - span * 0.05) {
      const dt = m[0] - (p.view.start + span / 2);
      p.setView(panView(p.view, dt, p.seconds()), false);
    }
  }

  function zoom(dir) {
    const factor = dir > 0 ? 1 / 1.5 : 1.5;
    const span = p.span();
    const next = zoomView(p.view, factor, p.view.end - span / 2, p.seconds());
    // while following, the present line keeps its place
    if (p.follow) p.fitNow(next.end - next.start);
    else p.setView(next, false);
  }

  return {
    zoom,
    pan: (quarters) => p.setView(panView(p.view, (quarters * p.span()) / 4, p.seconds()), false),
    preset(step) {
      if (typeof step === 'string') return p.fitNow(PRESETS[step]);
      const i = SPANS.findIndex((s) => s >= p.span() - 2);
      const at = Math.max(0, Math.min(SPANS.length - 1, (i < 0 ? SPANS.length - 1 : i) + step));
      p.fitNow(SPANS[at]);
    },
    now() {
      const view = followNow(p.view, p.seconds());
      p.setView(view, true);
    },
    fit() {
      const t = p.seconds();
      const starts = p.lanes.flatMap((l) => [l.seg[0]?.[0], l.mk[0]?.[0]]).filter(Boolean);
      const first = starts.length ? Math.min(...starts) : t - 86400;
      p.setView({ start: Math.max(first, t - MAX_SPAN), end: t }, true);
    },
    lane,
    mark,
    enter() {
      const r = row();
      if (p.sel) p.side.show({ ...p.sel, res: p.res || 60, markRes: p.markRes });
      else if (r?.k === 'sec') p.toggle(r);
      else if (r?.k === 'lane') p.latest(r.lane);
    },
    open() {
      const r = row();
      if (p.sel) p.openConversation(p.sel);
      else if (r?.k === 'lane') p.agent(r.lane.ref);
    },
    fold() {
      const r = row();
      if (r?.k === 'sec') return p.toggle(r);
      if (r?.k !== 'lane') return;
      const id = sectionOf(r.lane);
      p.curKey = `§${id}`;
      p.toggle({ id });
    },
    filter() {
      p.root.classList.add('fopen');
      p.head.filter.focus();
    },
    escape() {
      if (p.sel) return p.deselect();
      p.curKey = null;
      p.layout();
    },
  };
}
