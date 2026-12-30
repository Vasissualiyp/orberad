// The timeline's page, panel, History tab and keys; drawn when first shown.

import { later } from './chat.js';

/** @type {[string, string, string[], string, any?][]} */
const COMMANDS = [
  ['zoomin', 'Zoom in', ['+', '='], 'zoom', 1],
  ['zoomout', 'Zoom out', ['-'], 'zoom', -1],
  ['left', 'Earlier', ['ArrowLeft'], 'pan', -1],
  ['right', 'Later', ['ArrowRight'], 'pan', 1],
  ['shorter', 'Shorter range', ['['], 'preset', -1],
  ['longer', 'Longer range', [']'], 'preset', 1],
  ['now', 'Now', ['t'], 'now'],
  ['fit', 'Fit everything loaded', ['0'], 'fit'],
  ['down', 'Next lane', ['j'], 'lane', 1],
  ['up', 'Previous lane', ['k'], 'lane', -1],
  ['first', 'First lane', ['g g'], 'lane', -Infinity],
  ['last', 'Last lane', ['G'], 'lane', Infinity],
  ['prev', 'Previous mark', ['h'], 'mark', -1],
  ['next', 'Next mark', ['l'], 'mark', 1],
  ['enter', 'Details of the selection', ['Enter'], 'enter'],
  ['open', 'Open the conversation there', ['o'], 'open'],
  ['fold', 'Fold the section', ['x'], 'fold'],
  ['filter', 'Filter lanes', ['/'], 'filter'],
  ['escape', 'Close details, then clear the selection', ['Escape'], 'escape'],
];

export function register(points) {
  points.contribute('core.pages', {
    id: 'timeline',
    title: 'Timeline',
    icon: 'clock',
    key: 'g t',
    section: 'other',
    order: 40,
    route: '/app/timeline',
    gate: (session) => session.features?.timeline === true,
    load: () => import('../timeline/view.js').then((module) => module.createTimeline),
  });
  points.contribute('core.panels', {
    type: 'timeline',
    title: 'Timeline',
    icon: 'clock',
    multiple: true,
    defaultState: { scope: null, end: null, collapsed: [] },
    load: () => import('../timeline/view.js').then((module) => module.createTimeline),
  });
  points.contribute('core.chat_slots', {
    id: 'history',
    place: 'tab',
    label: 'History',
    order: 20,
    mount: later(() => import('../timeline/history-tab.js'), 'mountHistory'),
  });
  for (const [name, label, keys, method, arg] of COMMANDS) {
    points.contribute('core.commands', {
      id: `timeline.${name}`,
      label,
      keys,
      scope: 'timeline',
      group: 'Timeline',
      run: (ctx) => ctx.handle?.[method]?.(arg),
    });
  }
}
