// The keys of a chat and the palette words that act on it.

// id, label, help section, keys, the method of the chat's handle and its argument
const [TALK, OPEN] = ['Conversation', 'Open'];
const COMMANDS = /** @type {[string, string, string, string[], string, any?][]} */ ([
  ['down', 'Scroll down', TALK, ['j', 'ArrowDown'], 'scroll', 'line-down'],
  ['up', 'Scroll up', TALK, ['k', 'ArrowUp'], 'scroll', 'line-up'],
  ['halfdown', 'Half a screen down', TALK, ['Ctrl-d'], 'scroll', 'half-down'],
  ['halfup', 'Half a screen up', TALK, ['Ctrl-u'], 'scroll', 'half-up'],
  ['top', 'Top of the conversation', TALK, ['g g'], 'scroll', 'top'],
  ['bottom', 'Newest turn', TALK, ['G'], 'scroll', 'bottom'],
  ['back', 'Back to the list', OPEN, ['h', 'Backspace'], 'back'],
  ['compose', 'Write a message', 'Compose', ['i', 'a', 's', 'Enter'], 'focusComposer'],
  ['tab', 'Conversation or Screen', 'Views', ['t'], 'cycleTab'],
  ['find-next', 'Next match', TALK, ['n'], 'findNext', 1],
  ['find-prev', 'Previous match', TALK, ['N'], 'findNext', -1],
  ['menu', 'Actions of this agent', OPEN, ['.'], 'menu'],
  ['own-prev', 'Your previous message', TALK, ['['], 'ownTurn', -1],
  ['own-next', 'Your next message', TALK, [']'], 'ownTurn', 1],
  ['tool', 'Open or close a tool row', TALK, ['e'], 'toggleTool'],
  ['copy', 'Copy the turn or the screen', TALK, ['y'], 'copyTurn'],
]);

function commands(points) {
  COMMANDS.forEach(([id, label, group, keys, method, value], order) => {
    const count = id === 'down' || id === 'up';
    const run = (ctx) => {
      for (let n = 0; n < (ctx.count || 1); n += 1) ctx.handle?.[method](value);
    };
    const command = { id: `chat.${id}`, label, group, keys, order, count, run };
    points.contribute('core.commands', { ...command, scope: 'chat' });
  });
  points.contribute('core.commands', {
    id: 'chat.answer',
    label: 'Answer with a numbered choice',
    group: 'Conversation',
    keys: ['1', '2', '3', '4', '5', '6', '7', '8', '9'],
    scope: 'chat',
    run: (ctx) => ctx.handle?.answer(Number(/** @type {any} */ (ctx.event)?.key), 'key', ctx.event),
  });
  points.contribute('core.commands', {
    id: 'chat.find',
    label: 'Find in the conversation',
    group: 'Conversation',
    keys: ['/'],
    scope: 'chat',
    palette: 'find',
    args: 'text',
    run: (ctx, arg) => ctx.handle?.find(arg),
  });
}

/** Palette words that act on the chat, from wherever the key focus is. */
function words(points) {
  const chatOf = async (ctx) => {
    if (ctx.scope === 'chat' && ctx.handle) return ctx.handle;
    const { panes } = await import('../kernel/panes.js');
    return panes().find((pane) => pane.scope === 'chat')?.handle ?? null;
  };
  const word = (name, label, args, run) =>
    points.contribute('core.commands', {
      id: `chat.${name}-word`,
      label,
      scope: 'global',
      palette: name,
      args,
      group: 'Conversation',
      run: async (ctx, arg) => {
        const chat = await chatOf(ctx);
        if (!chat?.ref()) return ctx.sdk.ui.toast('No agent is open', { tone: 'warn' });
        return run(chat, arg);
      },
    });
  word('send', 'Send a message to this agent', 'text', (chat, arg) => chat.send(arg));
  word('screen', 'Show the screen', null, (chat) => chat.openTab('screen'));
  word('model', 'Switch the model', null, (chat) => chat.model());
}

export function registerKeys(points) {
  commands(points);
  words(points);
}
