// Matching and completing the words of the command palette, and its history. Pure.

const ROWS = 8;
const HISTORY = 20;

const split = (input) => {
  const [, word = '', rest = ''] = /^\s*(\S*)\s*([\s\S]*)$/.exec(input) ?? [];
  return { word: word.toLowerCase(), arg: rest.trim() || undefined };
};

/**
 * The commands whose palette word starts with the first word typed, then those that only hold
 * it; what follows the word is the argument.
 * @param {any[]} commands @param {string} input
 * @returns {{command: any, arg: string|undefined}[]}
 */
export function matchCommands(commands, input, max = ROWS) {
  const { word, arg } = split(input);
  const rank = (command) => command.palette.indexOf(word);
  return commands
    .filter((command) => command.palette && rank(command) >= 0)
    .sort(
      (a, b) =>
        Number(rank(a) > 0) - Number(rank(b) > 0) ||
        (a.order ?? 100) - (b.order ?? 100) ||
        a.palette.localeCompare(b.palette),
    )
    .slice(0, max)
    .map((command) => ({ command, arg }));
}

/** The line after Tab: the row's word, and a space when it takes something after it. */
export function completeWord(row, input) {
  const { arg } = split(input);
  if (!row.command.args) return row.command.palette;
  return `${row.command.palette} ${arg ?? ''}`;
}

/** The command of exactly the typed word, if there is one, with its argument. */
export function exactCommand(commands, input) {
  const { word, arg } = split(input);
  const command = commands.find((one) => one.palette === word);
  return command ? { command, arg } : null;
}

/** History with `line` at its end, the newest 20, the same line not twice in a row. */
export function addHistory(history, line) {
  const value = line.trim();
  if (!value || history.at(-1) === value) return history;
  return [...history, value].slice(-HISTORY);
}

/**
 * Walk the history: `at` is the index shown, or history.length for the empty line.
 * @returns {{at: number, text: string}}
 */
export function stepHistory(history, at, dir) {
  const next = Math.min(history.length, Math.max(0, at + dir));
  return { at: next, text: history[next] ?? '' };
}
