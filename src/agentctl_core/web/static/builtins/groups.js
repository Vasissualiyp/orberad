// The page of the groups and what can be done to groups, projects and their agents.

import * as sdk from '../sdk/index.js';

const lazy = (module, name, ...args) => module().then((m) => m[name](...args));
const sheets = (name, ...args) => lazy(() => import('../actions/group-sheets.js'), name, ...args);
const projects = (name, ...args) =>
  lazy(() => import('../actions/project-sheets.js'), name, ...args);
const offer = (name, ...args) => lazy(() => import('../actions/group-offer.js'), name, ...args);
const alive = (c) => c.word !== 'dead';
const owner = (ctx) => ctx.role === 'owner';

const picked = () => sdk.state.get().ui.picked;
const projectOf = (c) => sdk.state.get().fleet.projects?.find((p) => p.id === c.project_id);
const master = (on) => (c, ctx) => {
  const project = ctx.features?.groups && !c.sub && projectOf(c);
  return Boolean(project) && (project.master === c.ref) !== on;
};
const setMaster = (on) => (c) => projects('setMaster', sdk, projectOf(c), on ? c.ref : null);
const many = (ctx, card) => ctx.cards ?? [card];
const refsOf = (ctx, card) => many(ctx, card).map((one) => one.ref);
const move = (c, s, ctx) => sheets('openMoveSheet', s, refsOf(ctx, c), ctx);

// prettier-ignore
const [MENU, ALL] = [['menu', 'chat'], ['menu', 'chat', 'bulk']];
// id, label, order, icon, surfaces, applies, run, zone
// prettier-ignore
/** @type {any[][]} */
const AGENT = [
  ['move', 'Move to group…', 44, 'folder', ['menu', 'chat', 'tray', 'bulk'],
    (c, ctx) => ctx.features?.groups && !c.sub, move],
  ['ask', 'Ask…', 20, 'chat', ALL, (c) => alive(c) && !c.host_stale,
    (c, s, ctx) => lazy(() => import('../actions/ask.js'), 'askSheet', s, many(ctx, c)), 'quick'],
  ['handoff', 'Hand off…', 45, 'arrow-right', MENU,
    (c, ctx) => ctx.features?.handoff && alive(c) && !c.sub,
    (c, s) => lazy(() => import('../actions/handoff.js'), 'handoffSheet', s, c), 'quick'],
  ['duplicate', 'Duplicate…', 46, 'copy', MENU, (c, ctx) => ctx.features?.duplicate && !c.sub,
    (c, s) => lazy(() => import('../actions/duplicate.js'), 'duplicateSheet', s, c), 'quick'],
  ['project-new', 'New project with…', 47, 'diamond', ['bulk'],
    (c, ctx) => ctx.features?.groups && !c.sub && picked().length > 1,
    (c, s, ctx) => projects('projectFromSheet', s, many(ctx, c))],
  ['master', 'Make project master', 48, 'diamond', ['menu'], master(true), setMaster(true), 'quick'],
  ['unmaster', 'Not master', 48, 'diamond', ['menu'], master(false), setMaster(false), 'quick'],
];

const groupNew = (g) => sdk.nav.go(`/app/new?group=${g.id}`);
const rules = (g) => lazy(() => import('../agents/groups/rules.js'), 'rulesSheet', sdk, g);
function fold(g, s, ctx) {
  if (ctx.surface === 'graph') s.events.emit('graph.fold', { gid: g.id });
  else s.events.emit('list.fold', { section: g.id });
}

// id, label, order, icon, run, zone, more
// prettier-ignore
/** @type {any[][]} */
const GROUP = [
  ['group-new-agent', 'New agent here', 10, 'plus', groupNew, 'quick',
    { applies: (g, ctx) => owner(ctx) && Boolean(sdk.points.get('core.pages', 'new')) }],
  ['group-rename', 'Rename…', 20, 'pencil', (g, s) => sheets('renameGroup', s, g), 'quick'],
  ['group-describe', 'Describe…', 30, 'info', (g, s) => sheets('describeGroup', s, g)],
  ['group-rules', 'Rules…', 40, 'list', rules],
  ['group-merge', 'Merge into…', 50, 'arrow-right', (g, s) => sheets('mergeGroup', s, g), 'quick'],
  ['group-done', 'Mark all done', 60, 'check-square',
    (g, s, ctx) => sheets('markAllDone', s, ctx.members), 'quick'],
  ['group-fold', 'Fold / Unfold', 70, 'chevron-down', fold, undefined,
    { applies: (g, ctx) => ctx.surface !== 'groups-page' }],
  ['group-archive', 'Archive…', 90, 'trash', (g, s, ctx) => sheets('archiveGroup', s, g, ctx.members),
    'quick', { danger: true }],
];
// prettier-ignore
/** @type {any[][]} */
const PROJECT = [
  ['project-rename', 'Rename…', 20, 'pencil', (p, s) => projects('renameProject', s, p), 'quick'],
  ['project-fold', 'Fold / Unfold', 30, 'chevron-down', (p, s) => projects('foldProject', s, p)],
  ['project-master', 'Master…', 40, 'diamond',
    (p, s, ctx) => projects('masterSheet', s, p, ctx.members), 'quick'],
  ['project-rm', 'Remove project', 90, 'trash', (p, s) => projects('removeProject', s, p), 'quick',
    { danger: true }],
];

const writable = () => {
  const { role, features } = sdk.state.get().session;
  return role !== 'viewer' && Boolean(features?.groups);
};

/** Every live agent of the cursor's section is marked done. */
function sectionDone(ctx) {
  const card = ctx.handle?.target();
  if (!card || !writable()) return;
  const { groups, cards } = sdk.state.get().fleet;
  const known = new Set(groups.map((g) => g.id));
  const of = (one) => (known.has(one.group_id) ? one.group_id : '__none');
  const members = Object.values(cards).filter((one) => one.main !== false && of(one) === of(card));
  sheets('markAllDone', sdk, members);
}

function moveCursor(ctx) {
  const card = ctx.handle?.target();
  const refs = picked().length ? picked() : card && [card.ref];
  if (!refs || !writable()) return;
  sheets('openMoveSheet', sdk, refs, { cards: picked().length > 0 });
}

export function register(points) {
  points.contribute('core.pages', {
    id: 'groups',
    title: 'Groups',
    icon: 'folder',
    key: 'g m',
    route: '/app/groups',
    section: 'other',
    order: 40,
    gate: (session) => Boolean(session.features?.groups),
    load: () => import('../agents/groups/page.js').then((module) => module.createGroupsPage),
  });
  for (const [id, label, order, icon, surfaces, applies, run, zone] of AGENT) {
    points.contribute('core.agent_actions', {
      id,
      label,
      order,
      icon,
      surfaces,
      group: 'manage',
      many: surfaces.includes('bulk'),
      applies: (c, ctx) => ctx.role !== 'viewer' && Boolean(applies(c, ctx)),
      run,
      zone,
    });
  }
  for (const [kind, table] of Object.entries({ group: GROUP, project: PROJECT })) {
    for (const [id, label, order, icon, run, zone, more] of table) {
      const applies = (t, ctx) => owner(ctx) && Boolean(ctx.features?.groups);
      const item = { id, label, order, icon, kind, run, zone, applies };
      points.contribute('core.group_actions', { ...item, ...more });
    }
  }
  points.contribute('core.drop_targets', {
    id: 'section',
    accepts: (kind) => ['agent', 'agents', 'group'].includes(kind),
    zone: '.sec-head[data-gid], .sec-newdrop, .grp-row[data-gid]',
    drop: (payload, ctx) => offer('dropOnSection', payload, ctx),
  });
  const commands = [
    ['groups.move', 'Move to a group', ['M'], moveCursor],
    ['groups.done', 'Mark the section done', ['D'], sectionDone],
  ];
  for (const [id, label, keys, run] of commands) {
    points.contribute('core.commands', { id, label, keys, run, group: 'Marks', scope: 'list' });
  }
}
