// The strip of quick zones along the nearest edge while something is dragged: dropping on a zone
// runs its action and moves nothing.

import { runMany } from '../actions/bulk.js';
import { runAction } from '../actions/menu.js';
import { cardOf } from '../kernel/cards.js';
import { h, icon } from '../kernel/dom.js';
import { groupActions } from './menus.js';
import { zoneEdge, zoneSlots } from './zonelogic.js';

const HEIGHT = 64;
// nearer to its edge than this the pointer is on its way to a zone, and the strip holds still
const REACH = 150;

const counted = (label, n) =>
  /^Mark /.test(label) ? label.replace('Mark ', `Mark ${n} `) : `${label} (${n})`;

/** The zones of dragged agents: the quick agent actions that apply to at least one. */
function agentZones(sdk, refs) {
  const state = sdk.state.get();
  const { role, features = {} } = state.session;
  const cards = refs.map((ref) => cardOf(state, ref)).filter(Boolean);
  const ctx = { surface: 'graph', role, features, via: 'click' };
  const many = refs.length > 1;
  return [...sdk.points.items('core.agent_actions')]
    .filter((item) => item.zone === 'quick' && (!many || item.many) && role !== 'viewer')
    .map((item) => ({ item, fit: cards.filter((card) => item.applies(card, ctx)) }))
    .filter(({ fit }) => fit.length)
    .sort((a, b) => a.item.order - b.item.order)
    .map(({ item, fit }) => ({
      id: item.id,
      label: many ? counted(item.label, fit.length) : item.label,
      icon: item.icon,
      danger: item.danger,
      run: (event) =>
        many
          ? runMany(sdk, item, fit, { ...ctx, event })
          : runAction(item, fit[0], sdk, { ...ctx, event }),
    }));
}

function zonesOf(sdk, subject, event) {
  if (subject.refs) return agentZones(sdk, subject.refs);
  const { target, ctx, items } = groupActions(sdk, subject.kind, subject.id, { event });
  const run = (item) => (up) => runAction(item, target, sdk, { ...ctx, event: up });
  const found = items
    .filter((item) => item.zone === 'quick')
    .map((item) => ({ ...item, run: run(item) }));
  if (subject.kind === 'group' && sdk.state.get().session.features?.timeline) {
    // before what destroys
    const at = found.findIndex((item) => item.danger);
    found.splice(at < 0 ? found.length : at, 0, history(sdk, subject.id));
  }
  return found;
}

const history = (sdk, id) => ({
  id: 'group-history',
  label: 'History',
  icon: 'clock',
  danger: false,
  run: () => sdk.nav.go(`/app/timeline/group:${encodeURIComponent(id)}`),
});

/** @param {any} view of createView */
export function createZones(view) {
  const { sdk } = view;
  let zones = [];
  let edge = null;
  let strip = null;

  function place(x, y) {
    const outer = view.el.getBoundingClientRect();
    const box = view.svg.getBoundingClientRect();
    const cover = parseFloat(view.el.style.getPropertyValue('--cover')) || 0;
    const rect = { left: box.left, top: box.top, width: box.width - cover, height: box.height };
    const phone = sdk.state.get().ui.phone;
    // a phone's zones share its width, so they only go above or below
    const middle = rect.top + rect.height / 2;
    const next = phone ? (y < middle ? 'top' : 'bottom') : zoneEdge({ x, y }, rect, edge);
    const away = {
      top: y - rect.top,
      bottom: rect.top + rect.height - y,
      left: x - rect.left,
      right: rect.left + rect.width - x,
    }[next];
    if (next === edge && away < REACH) return;
    edge = next;
    const avoid = [...view.el.querySelectorAll('.graph-legend, .graph-controls')].map((el) =>
      el.getBoundingClientRect(),
    );
    const slots = zoneSlots(
      zones.length,
      edge,
      rect,
      { x, y },
      {
        min: phone ? Infinity : 120,
        height: HEIGHT,
        avoid,
      },
    );
    slots.forEach((slot, i) => {
      const at = { ...slot, left: slot.left - outer.left, top: slot.top - outer.top };
      for (const [name, value] of Object.entries(at)) {
        strip.children[i].style.setProperty(name, `${value}px`);
      }
    });
  }

  function hide() {
    strip?.remove();
    strip = null;
    edge = null;
  }

  return {
    /**
     * @param {any} subject `{refs}` for agents, else `{kind, id}`
     */
    show(subject, x, y, event) {
      hide();
      zones = zonesOf(sdk, subject, event);
      if (!zones.length) return;
      strip = h(
        'div',
        { class: 'qzones', 'aria-hidden': 'true' },
        zones.map((zone) =>
          h(
            'div',
            { class: zone.danger ? 'qzone danger' : 'qzone', 'data-action': zone.id },
            zone.icon && icon(zone.icon),
            h('span', {}, zone.label),
          ),
        ),
      );
      view.el.append(strip);
      place(x, y);
    },
    move(x, y) {
      if (strip) place(x, y);
    },
    hide,
    /** Run the zone of an element, though the strip may be gone by now. */
    run(el, event) {
      zones.find((zone) => zone.id === el.getAttribute('data-action'))?.run(event);
    },
  };
}
