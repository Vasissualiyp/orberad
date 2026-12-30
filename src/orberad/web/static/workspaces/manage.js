// The switcher of the page: what its rows and buttons do on the server.

import { postPath } from './remote.js';
import { openSwitcher } from './switcher.js';

/**
 * @param {{sdk: any, remote: any, ws: () => any, sync: () => any, wanted: () => string|null,
 *   canWrite: () => boolean, change: (op: any) => boolean, go: (id: string) => void,
 *   drop: (next: string|null) => void}} page `drop` lets the deleted workspace on show go
 */
export function createManager(page) {
  const { sdk, remote } = page;
  let switcher = null;
  const failed = (error) => sdk.ui.toast(error.message, { tone: 'error' });

  async function then(work) {
    try {
      await work();
    } catch (error) {
      failed(error);
    }
    await remote.load().catch(failed);
  }

  const acts = {
    onOpen: page.go,
    onRename: (row, name) =>
      then(async () => {
        if (row.id === page.ws()?.id) {
          page.change({ op: 'rename', name });
          return page.sync().flush();
        }
        await sdk.api.post(postPath(row.id), { name, root: row.root, expect_rev: row.rev });
      }),
    onMove: (id, by) =>
      then(async () => {
        const ids = remote.list().map((one) => one.id);
        const at = ids.indexOf(id);
        [ids[at], ids[at + by]] = [ids[at + by], ids[at]];
        await sdk.api.post('/api/workspaces', { order: ids });
      }),
    async onDelete(row) {
      const body = 'This cannot be undone.';
      const title = `Delete “${row.name}”?`;
      if (!(await sdk.ui.confirm({ title, body, confirmLabel: 'Delete', danger: true }))) return;
      const here = row.id === page.ws()?.id;
      await then(async () => {
        if (here) await page.sync().flush();
        const rev = here ? page.ws().rev : row.rev;
        await sdk.api.post(postPath(row.id, '/delete'), { expect_rev: rev });
        if (!here) return;
        switcher?.close();
        page.drop(remote.list().find((one) => one.id !== row.id)?.id ?? null);
      });
    },
    onNew: (template) =>
      then(async () => {
        const names = new Set(remote.list().map((one) => one.name.toLowerCase()));
        let n = remote.list().length + 1;
        while (names.has(`workspace ${n}`)) n += 1;
        const root = template.build({ sdk, current: page.ws(), rand: Math.random });
        const made = await remote.create(`Workspace ${n}`, root);
        page.go(made.id);
      }),
  };

  return {
    async open() {
      try {
        if (!(await remote.load())) return;
      } catch (error) {
        return failed(error);
      }
      const templates = [...sdk.points.items('core.workspace_templates')];
      templates.sort((a, b) => (a.order ?? 100) - (b.order ?? 100));
      switcher = openSwitcher({
        sdk,
        list: remote.list(),
        active: page.wanted(),
        canWrite: page.canWrite(),
        templates,
        onClose: () => (switcher = null),
        ...acts,
      });
    },
    update: () => switcher?.update(remote.list(), page.wanted()),
  };
}
