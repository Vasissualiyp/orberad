// What the base contributes to the browser's points, through the same calls a plugin uses.
// These files are on the boot path: heavy code is imported when it is first needed.

import { register as chat } from './chat.js';
import { register as composer } from './composer.js';
import { register as filter } from './filter.js';
import { register as graph } from './graph.js';
import { register as groups } from './groups.js';
import { register as inbox } from './inbox.js';
import { register as list } from './list.js';
import { register as pages } from './pages.js';
import { register as shell } from './shell.js';
import { register as timeline } from './timeline.js';
import { register as workspaces } from './workspaces.js';
import { register as notify } from './notify.js';

/** @param {{contribute: (point: string, item: object) => void}} points */
export function registerAll(points) {
  const first = [shell, list, filter, inbox, chat, composer];
  const rest = [graph, groups, pages, workspaces, timeline, notify];
  for (const register of [...first, ...rest]) register(points);
}
