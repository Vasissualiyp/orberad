"""Made-up plugins in every state, behind the service `core.plugins` of the fixture server.

`FixtureManager` is the real Manager over an installation held in memory: the jobs, the kept
notices, the rows, the viewer's view and the refusals are the real code (the loader, the status
rows, the notice). Only what would touch git, the disk, another machine or the process is made up.
Two control routes (fixture/control.py) change what happens next: safe mode, and a slow job or a
failing one. Beside the made-up plugins it shows the trees that the loader of this very server
found through `[plugins] paths`, which are only shown: nothing here changes one.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from agentctl_core.kernel.config import Config
from agentctl_core.kernel.contrib import BootEntry
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.plugins import gitsafe, install, loader, manager, manifest, notice, ops, status
from agentctl_core.web.fixture.plugindata import (
    MISSING,
    OFFERED,
    Item,
    installation,
    made,
    notice_of,
    url_of,
)
from agentctl_core.web.settingsfile import editable

JOB_SECONDS = 0.3
INDEX = "https://example.com/actl-index.git"


class FixtureManager(manager.Manager):
    def __init__(self, backend: Any, seed: int = 0) -> None:
        super().__init__(
            Paths.from_env(),
            # `notes` has a section in the made-up config.toml but no settings schema
            Config({"plugins": {"indexes": [INDEX], "notes": {"remote": "box2"}}}),
            settings_owners=lambda: editable(backend.schemas),
            restart=self._restarted,
            node_hosts=lambda: ["box2", "box3"],
            ask_host=self._answer,
        )
        self.backend, self.seed = backend, seed
        self.safe = False
        self.delay, self.fail = JOB_SECONDS, ""  # of the next jobs
        self.removed: dict[str, dict] = {}  # removed, but the server still runs it
        self.items = installation(seed)
        self.server_config = Config({})  # of the running fixture server, once it has booted
        self._load()
        self.items["lamps"].running = None  # added since the server started

    # What is there.

    def _found(self) -> list[loader.Found]:
        """What the loader would find, with its own checks of what each needs."""
        found = []
        for plugin_id, item in sorted(self.items.items()):
            m = replace(item.manifest, python=()) if item.synced else item.manifest
            source = item.source(plugin_id)
            root = Path("/fixture") / plugin_id
            found.append(
                loader.Found(plugin_id, root, source, m, item.enabled, item.commit, "load")
            )
        found = [loader._switched_off(f, []) for f in found]
        found = loader._prerequisites(self._paths, {}, found)
        return [self._as_installed(f) for f in found]

    def _trees(self) -> list[loader.Found]:
        """What this server's loader found through its own `[plugins] paths`."""
        loaded = loader.last()
        found = loaded.found if loaded else []
        return [f for f in found if f.source.get("kind") == "config"]

    def _tree_rows(self, report: Sequence[BootEntry]) -> list[dict]:
        """Their rows, made by the code of the real ones, with the source the real server says."""
        trees = self._trees()
        loaded = loader.last()
        running = {"safe": bool(loaded and loaded.safe)}
        owners = self._settings_owners()
        rows = []
        for plugin in trees:
            row = status._row(self._paths, self.server_config, plugin, {}, trees)
            status._resolve(row, plugin, running, report)
            row["has_settings"] = plugin.id in owners
            status.where_to_set(row, owners)
            row["settings_note"] = status.settings_note(
                self.server_config, plugin.id, plugin.manifest, row["has_settings"]
            )
            rows.append(row)
        return rows

    def _only_shown(self, plugin_id: str) -> None:
        """Refuse a change to a tree of `[plugins] paths`."""
        if any(f.id == plugin_id for f in self._trees()):
            why = f"{plugin_id} comes from [plugins] paths; the fixture server only shows it"
            raise Refused("bad_request", why)

    def _as_installed(self, found: loader.Found) -> loader.Found:
        item = self.items[found.id]
        found = replace(found, manifest=item.manifest)
        if item.double:
            where = f"{url_of(found.id)} and /home/alice/src/actl-{found.id}"
            why = f"{found.id} is installed twice: {where}; remove one"
            return replace(found, state="conflict", reason=why)
        return found

    def _report(self, found: Sequence[loader.Found]) -> list[BootEntry]:
        """The boot report of the made-up server: what failed, and what that took along."""
        out = [
            BootEntry(i, i, "failed", item.broken) for i, item in self.items.items() if item.broken
        ]
        for plugin in found:
            bad = [o for o in plugin.manifest.requires if o in {e.owner for e in out}]
            if bad:
                why = f"requires {bad[0]}, which failed"
                out.append(BootEntry(plugin.id, plugin.id, "skipped", why))
        return out

    def _rows(self, running: dict | None, report: Sequence[BootEntry]) -> list[dict]:
        real = self._tree_rows(report)  # before `report` becomes the made-up one
        found = self._found()
        loaded = {i: item.running for i, item in self.items.items() if item.running}
        running = {"plugins": loaded, "safe": self.safe}
        report = self._report(found)
        rows = []
        for plugin in found:
            item = self.items[plugin.id]
            entry = {"version": item.manifest.version, "previous": item.previous}
            entry["installed"] = "2030-03-17T12:00:00Z"
            row = status._row(self._paths, self._config, plugin, entry, found)
            status._resolve(row, plugin, running, report)
            self._made_up(row, item)
            rows.append(row)
        rows += [status._removed(i, ran) for i, ran in self.removed.items()]
        # a tree stands for a made-up plugin of the same id
        shown = {row["id"] for row in real}
        rows = [row for row in rows if row["id"] not in shown] + real
        return sorted(rows, key=lambda r: r["id"])

    def _made_up(self, row: dict, item: Item) -> None:
        """What the real rows take from this machine, said of the made-up one instead."""
        row["has_settings"] = row["id"] in self._settings_owners()
        row["settings_note"] = status.settings_note(
            self._config, row["id"], item.manifest, row["has_settings"]
        )
        needed = [c for c in item.manifest.commands if c.name == MISSING]
        row["missing"]["commands"] = [
            {"name": c.name, "reason": c.reason, "optional": c.optional} for c in needed
        ]
        for wanted in row["missing"]["plugins"]:
            if wanted["id"] in OFFERED:
                wanted["url"] = url_of(wanted["id"])

    def overview(self, *, owner: bool, report: Sequence[BootEntry] = ()) -> dict:
        out = super().overview(owner=owner, report=report)
        why = "the last start of the server stopped while loading plugins"
        out["safe"], out["safe_reason"] = self.safe, why if self.safe and owner else ""
        return out

    def info(self, plugin_id: str, *, owner: bool, report: Sequence[BootEntry] = ()) -> dict:
        out = super().info(plugin_id, owner=owner, report=report)
        tree = next((f for f in self._trees() if f.id == plugin_id), None)
        if owner and tree:
            out["manifest"] = manifest.to_dict(tree.manifest) if tree.manifest else None
        return out

    def _offered(self) -> list[dict]:
        return [
            {"id": i, "name": name, "description": text, "url": url_of(i)}
            for i, (name, text) in OFFERED.items()
        ]

    # Changes that answer at once; the refusals are those of plugins/ops.py.

    def enable(self, plugin_id: str, *, force: bool, cascade: bool) -> dict:
        self._only_shown(plugin_id)
        with self._alone():
            found = {f.id: f for f in self._found()}
            start = ops._usable(self._config, ops._installed(found, plugin_id))
            needed = ops._requirements(
                self._paths,
                self._config,
                found,
                [start],
                cascade=cascade,
                asked={plugin_id},
            )
            changed = [m.id for m in needed if not found[m.id].enabled]
            for ident in changed:
                if not force and any(c.name == MISSING for c in found[ident].manifest.commands):
                    why = f"{ident} needs the command {MISSING}; install it or use --force"
                    raise Refused("missing_prereq", why)
            for ident in changed:
                self.items[ident].enabled = True
            return {"changed": changed, "restart": bool(changed)}

    def disable(self, plugin_id: str, *, cascade: bool) -> dict:
        self._only_shown(plugin_id)
        with self._alone():
            found = {f.id: f for f in self._found()}
            ops._installed(found, plugin_id)
            others = ops._dependants(found, [plugin_id], cascade=cascade)
            changed = [i for i in [plugin_id, *others] if found[i].enabled]
            for ident in changed:
                self.items[ident].enabled = False
            return {"changed": changed, "restart": bool(changed)}

    def remove(self, plugin_id: str, *, purge: bool, cascade: bool) -> dict:
        self._only_shown(plugin_id)
        manifest.check_id(plugin_id, reserved=False)
        with self._alone():
            found = {f.id: f for f in self._found()}
            ops._installed(found, plugin_id)
            item = self.items[plugin_id]
            if item.kind == "config":
                why = (
                    f"{plugin_id} comes from [plugins] paths in your config files; remove it there"
                )
                raise Refused("bad_request", why)
            for ident in ops._dependants(found, [plugin_id], cascade=cascade):
                self.items[ident].enabled = False
            if item.running:
                self.removed[plugin_id] = item.running
            del self.items[plugin_id]
            return {"removed": plugin_id, "kept": [], "purged": purge, "restart": True}

    # Jobs: the real ones, with made-up work.

    def _run(self, job: dict, work: manager.Work) -> None:
        delay, fail = self.delay, self.fail

        def slow(job: dict) -> dict:
            time.sleep(delay)
            if fail:
                raise Refused(fail, "demo did not start: ValueError: made to fail")
            return work(job)

        super()._run(job, slow)

    def _git(self, plugin_id: str) -> Item:
        self._only_shown(plugin_id)
        item = self.items.get(plugin_id)
        if item is None or item.kind == "config":  # the lock holds no entry for it
            raise NotFound(f"no installed plugin {plugin_id!r}")
        if item.kind != "git":
            raise Refused("bad_request", f"{plugin_id} was not installed from git")
        return item

    def _notice(self, kind: str, m: Any, ref: str, update: dict | None = None) -> dict:
        installed = {i: item.manifest.version for i, item in self.items.items()}
        return notice_of(kind, m, seed=self.seed, ref=ref, installed=installed, update=update)

    def _fetch(self, args: dict) -> manager.Work:
        ref, index_id = args.get("ref") or "", args.get("index_id") or ""
        if index_id:
            manifest.check_id(index_id)
        else:
            gitsafe.parse_source(args.get("url") or "", ref=ref, allow_local=False)

        def work(job: dict) -> dict:
            if index_id and index_id not in OFFERED:
                raise NotFound(f"no index knows a plugin {index_id!r}")
            ident = index_id or _name_in(args["url"])
            manifest.check_id(ident)
            url = url_of(ident) if index_id else args["url"]
            notice._check_new(self._found(), ident, url)
            name, text = OFFERED.get(ident, (ident.capitalize(), ""))
            m = made(ident, description=text, name=name, commands=["git"])
            return {"notice": self._keep(self._notice("add", m, ref))}

        return work

    def _check(self, plugin_id: str, ref: str) -> manager.Work:
        item = self._git(plugin_id)

        def work(job: dict) -> dict:
            if not item.update:
                return {"notice": None}
            old = item.manifest
            new = made(plugin_id, item.update, old.description, python=["httpx>=0.27"])
            update = {
                "from": {"commit": item.commit, "version": old.version},
                "subjects": ["Release 0.2.0", "Fetch the forecast"],
                "more": False,
                "rewritten": False,
                "downgrade": False,
                "changes": notice.changes(old, new),
                "files": {"added": 1, "changed": 3, "removed": 0, "list": []},
            }
            return {"notice": self._keep(self._notice("update", new, ref, update))}

        return work

    def _apply(self, notice_id: str, plugin_id: str | None) -> tuple[str, manager.Work]:
        shown = self._take(notice_id, plugin_id)

        def work(job: dict) -> dict:
            job["step"] = "trial start"
            time.sleep(self.delay)
            job["step"] = "writing"
            ident, version = shown["id"], shown["version"]
            if plugin_id is None:
                m = made(ident, version, name=shown["name"], commands=["git"])
                self.items[ident] = Item(m, shown["commit"])
                self.removed.pop(ident, None)
            else:
                item = self.items[ident]
                item.previous.insert(0, item.now)
                item.manifest = replace(item.manifest, version=version)
                item.commit, item.update, item.synced = shown["commit"], "", True
            return {"id": ident, "restart": True}

        return "installing Python packages" if shown["python"] else "writing", work

    def _rollback(self, plugin_id: str, commit: str) -> manager.Work:
        item = self._git(plugin_id)

        def work(job: dict) -> dict:
            past = install._chosen(plugin_id, item.previous, commit)
            item.previous = [item.now, *(p for p in item.previous if p != past)][:2]
            item.manifest = replace(item.manifest, version=past["version"])
            item.commit = past["commit"]
            return {"id": plugin_id, "restart": True}

        return work

    def _sync(self, job: dict) -> dict:
        for item in self.items.values():
            item.synced = True
        return {"restart": True}

    def _refresh(self, job: dict) -> dict:
        return {"indexes": self._offered(), "errors": []}

    def _answer(self, host: str) -> dict:
        if host != "box2":
            raise Refused("host_down", f"{host} did not answer in 5 s")
        here = self.items.get("forecast")
        rows = [{"id": "forecast", "version": "0.0.9", "commit": "", "state": "ok"}] if here else []
        notes = {"id": "notes", "version": "0.1.0", "commit": "", "state": "disabled"}
        return {"plugins": [*rows, notes]}

    def set_safe(self, on: bool) -> None:
        self.safe = on
        self._load()

    def set_jobs(self, seconds: float = JOB_SECONDS, fail: str = "") -> None:
        """How long the next jobs take, and the error code they fail with ("" = none)."""
        self.delay, self.fail = seconds, fail

    def _restarted(self) -> None:
        """What a restart does: the server loads again, and is another one to the browser."""
        self._load()
        self.backend.epoch = hashlib.sha256(self.backend.epoch.encode()).hexdigest()[:6]

    def _load(self) -> None:
        """The made-up server loads what can be loaded now."""
        self.removed.clear()
        found = {f.id: f for f in self._found()}
        for plugin_id, item in self.items.items():
            loads = found[plugin_id].state == "load" and not self.safe
            item.running = item.now if loads else None


def _name_in(url: str) -> str:
    """The id a made-up repository holds: the last part of its address."""
    name = url.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    return name.removesuffix(".git").removeprefix("actl-").lower()
