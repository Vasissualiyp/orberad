// Which drag kinds a message box takes as a reference: agents, groups, and a plugin's kind with
// a token of its own.

const OWN_TOKEN = /^@(?!(?:agent|group):$)[a-z][a-z0-9-]{0,39}:$/;

/** The token of a plugin's drag kind; null for a kind that a message box does not take. */
export const tokenPrefix = (item) =>
  typeof item?.token === 'string' && OWN_TOKEN.test(item.token) ? item.token : null;

export const tokenPrefixes = (points) =>
  points.items('core.drag_kinds').map(tokenPrefix).filter(Boolean);

/** Whether a message box takes what is dragged as a reference. */
export const referable = (points, kind) =>
  kind === 'agent' ||
  kind === 'group' ||
  Boolean(tokenPrefix(points.items('core.drag_kinds').find((item) => item.id === kind)));
