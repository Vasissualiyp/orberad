// What the core contributes to the browser's points.

import { registerAll } from '../builtins/index.js';
import { points } from '../kernel/points.js';

export function registerBuiltin(registry = points) {
  registerAll(registry);
}
