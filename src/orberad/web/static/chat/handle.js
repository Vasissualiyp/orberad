// What keys and palette words do to one chat.

import { unstamp } from '../kernel/stamp.js';

/**
 * @param {{sdk: any, ref: () => string|null, card: () => any, turns: any, find: any,
 *   tab: () => string, tabs: () => string[], openTab: (id: string) => void,
 *   composer: () => any, menu: () => void, screenText: () => string}} chat
 */
export function createHandle(chat) {
  const { sdk, turns, find } = chat;

  async function copy(value, what) {
    if (!value) return;
    const done = await sdk.ui.copy(value);
    sdk.ui.toast(done ? `${what} copied` : 'Could not copy', { tone: done ? 'info' : 'warn' });
  }

  return {
    ref: chat.ref,
    /** When this chat last had the person's pointer or focus: the newest one is followed. */
    touched: 0,
    scroll: (how) => turns.scroll(how),
    back() {
      sdk.nav.back();
    },
    focusComposer() {
      const composer = chat.composer();
      composer?.focus();
      return Boolean(composer);
    },
    cycleTab() {
      const ids = chat.tabs();
      chat.openTab(ids[(ids.indexOf(chat.tab()) + 1) % ids.length]);
    },
    openTab: chat.openTab,
    ownTurn: (dir) => turns.own(dir),
    toggleTool: () => turns.toggleTool(),
    copyTurn() {
      if (chat.tab() === 'screen') return copy(chat.screenText(), 'Screen');
      const id = turns.middle();
      const turn = sdk.state.get().transcripts[chat.ref()]?.turns.find((t) => t.id === id);
      // the line that says who sent a message is not part of it
      const text = turn?.role === 'user' ? (unstamp(turn.text)?.text ?? turn.text) : turn?.text;
      return copy(text, 'Turn');
    },
    find(value) {
      chat.openTab('conversation');
      find.open(value);
    },
    findNext: (dir) => find.isOpen() && find.step(dir),
    /** @returns {boolean} whether the digit meant something */
    answer(digit, via, event) {
      const card = chat.card();
      if (!card?.permission && !card?.question) return false;
      import('../actions/answer/index.js').then((module) =>
        module.answerKey(card, digit, sdk, event),
      );
      return true;
    },
    menu: chat.menu,
    send(value) {
      const composer = chat.composer();
      if (!composer || !value) return;
      composer.insert(value);
      composer.focus();
    },
    async model() {
      const card = chat.card();
      if (!card?.model || sdk.state.get().session.features?.model_switch !== true) {
        sdk.ui.toast('This agent cannot switch its model', { tone: 'warn' });
        return;
      }
      const { openModelSheet } = await import('./model.js');
      openModelSheet(card, sdk);
    },
  };
}
