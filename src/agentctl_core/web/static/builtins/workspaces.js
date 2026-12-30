// Workspaces: the page, what it is dragged with and dropped on, and its templates. The code
// loads when the page is first opened.

export function register(points) {
  points.contribute('core.pages', {
    id: 'workspaces',
    title: 'Workspaces',
    icon: 'grid',
    key: 'g w',
    section: 'main',
    order: 25,
    ownHeader: true, // its own bar is the header
    route: '/app/workspaces',
    gate: (session) => session.features?.workspaces === true,
    load: () => import('../workspaces/page.js').then((module) => module.createWorkspacesPage),
  });
  for (const id of ['ws-pane', 'ws-type']) {
    points.contribute('core.drag_kinds', { id, token: '', preview: (payload) => payload.title });
  }
  points.contribute('core.drop_targets', {
    id: 'workspace',
    zone: '.ws-area, .ws-veil',
    accepts: (kind) => ['agent', 'group', 'ws-pane', 'ws-type'].includes(kind),
    drop: (payload, ctx) =>
      import('../workspaces/dragdrop.js').then((module) => module.drop(payload, ctx)),
  });
  points.contribute('core.workspace_templates', {
    id: 'empty',
    label: 'Empty',
    order: 10,
    build: () => null,
  });
  points.contribute('core.workspace_templates', {
    id: 'copy',
    label: 'Copy of current',
    order: 20,
    build: ({ current }) => (current ? structuredClone(current.root) : null),
  });
  const command = (id, label, palette, run) =>
    points.contribute('core.commands', {
      id,
      label,
      palette,
      scope: 'global',
      group: 'Workspaces',
      run,
    });
  command('ws.help', 'Workspace keys', 'workspace-keys', (ctx) =>
    import('../workspaces/prefix-ui.js').then((module) => module.openHelp(ctx.sdk)),
  );
  command('ws.switch', 'Switch workspace', 'workspaces', (ctx) => {
    ctx.sdk.nav.go('/app/workspaces');
    return import('../workspaces/page.js').then((module) => module.askSwitcher());
  });
}
