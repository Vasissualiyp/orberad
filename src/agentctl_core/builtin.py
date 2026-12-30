"""The contributors of a process: the built-ins in order, then the extra ones the owner named.

The installed plugins follow the built-ins (plugins/loader.py). An extra entry is "module:attr"
from config `[plugins] extra` or from ACTL_CONTRIB. Importing it runs its code as the owner, so only
the owner's environment and config file may name one. Safe mode (ACTL_SAFE=1, or for the web
server a last start that died while loading) leaves out both kinds.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from agentctl_core.kernel import lazy
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.contrib import Contributor
from agentctl_core.kernel.errors import ConfigError, NoHome
from agentctl_core.kernel.paths import Paths

ENV = "ACTL_CONTRIB"
_OWNER = re.compile(r"[a-z][a-z0-9-]{0,39}\Z")


def contributors(
    *,
    config: Config,
    env: Mapping[str, str],
    backend: str = "real",
    extra: Sequence[Any] = (),
    fixture: Mapping[str, Any] | None = None,
    plugins: bool = True,
    lock_path: Path | None = None,
    surface: str = "cli",
) -> list[Contributor]:
    """Built-ins, installed plugins, `extra` (objects), config `[plugins] extra` and ACTL_CONTRIB.

    `backend` is "real" or "fixture"; `fixture` holds the fixture's seed, clock and speed.
    Without `plugins`, and in safe mode, no code of a plugin or an extra entry is imported.
    `surface` is "web" in the server, which also goes by its start marker (plugins/safe.py).
    `lock_path` is a candidate lock of a trial boot.
    """
    from agentctl_core.plugins.contrib import PluginsCore

    found = [*_core(backend, fixture or {})]
    # Only the server has the service: a command need not import what it is made of.
    serving = surface == "web" and backend == "real"
    found.append(_web_plugins(config, env) if serving else PluginsCore())
    safe, why = _safety(env, surface)
    if plugins:
        found += _installed(config, env, light=False, lock_path=lock_path, safe=safe, why=why)
    for item in extra:
        found += _accept(_name(item), item)
    if plugins and not safe:
        found += _named(config, env)
    return found


def _web_plugins(config: Config, env: Mapping[str, str]) -> Contributor:
    """PluginsCore with the `core.plugins` service of the real web server."""
    from agentctl_core.plugins.contrib import PluginsCore

    paths = _paths(env)

    class WebPlugins(PluginsCore):
        def register(self, api: Any) -> None:
            booted: list[Any] = []
            api.on_ready(booted.append)

            def settings_owners() -> dict[str, set[str]]:
                from agentctl_core.web.settingsfile import editable, file_only

                return editable([s for b in booted for s in file_only(b.points)])

            self.manager = _manager(paths, config, settings_owners)
            super().register(api)

    return WebPlugins()


def _manager(paths: Paths, config: Config, settings_owners: Any) -> Any:
    """The service, with what plugins/ may not import: the web server and the other machines."""
    from agentctl_core.plugins.manager import Manager

    def restart() -> None:
        from agentctl_core.web import restart as web_restart

        web_restart.from_web(paths)

    def node_hosts() -> list[str]:
        from agentctl_core.hosts import inventory

        listed = inventory.hosts()[1:]  # the first is this machine
        return [h.name for h in listed if h.mode == "node" and not h.error]

    def ask_host(host: str) -> dict:
        from agentctl_core.hosts import node

        return node.call(host, "plugin.list", {})

    return Manager(
        paths,
        config,
        settings_owners=settings_owners,
        restart=restart,
        node_hosts=node_hosts,
        ask_host=ask_host,
    )


def disabled_owners(config: Config) -> tuple[str, ...]:
    """Config `[plugins] disabled`, the `disabled` argument of boot."""
    return tuple(_strings(config, "plugins.disabled"))


def light_contributors(
    *, config: Config, env: Mapping[str, str], lock_path: Path | None = None
) -> list[Contributor]:
    """The contributors of `actl node call` and `actl mcp`: nothing outside the standard library,
    so that both also run from the node archive, which leaves out the web, login and terminal
    packages. Plugins and extra ones load as usual."""
    from agentctl_core.groups.contrib import Groups
    from agentctl_core.harness.contrib import Harnesses
    from agentctl_core.hosts.contrib import Hosts
    from agentctl_core.kernel.corepoints import CorePoints
    from agentctl_core.mcp.contrib import Mcp
    from agentctl_core.plugins.contrib import PluginsCore
    from agentctl_core.timeline.contrib import Timeline
    from agentctl_core.workspaces.contrib import Workspaces

    found: list[Contributor] = [CorePoints(), Harnesses(), Hosts(), Groups(), Mcp(), PluginsCore()]
    found += [Timeline(), Workspaces()]
    safe, why = _safety(env, "cli")
    found += _installed(config, env, light=True, lock_path=lock_path, safe=safe, why=why)
    return found if safe else found + _named(config, env)


def _safety(env: Mapping[str, str], surface: str) -> tuple[bool, str]:
    """(safe mode, why)."""
    from agentctl_core.plugins import safe

    return safe.decide(_paths(env), env, surface)


def _installed(
    config: Config,
    env: Mapping[str, str],
    *,
    light: bool,
    lock_path: Path | None,
    safe: bool,
    why: str,
) -> list[Contributor]:
    """One guarded contributor for each installed plugin that may load; none in safe mode, but
    what is installed is still looked at, for `doctor`."""
    paths = _paths(env)
    lock = lock_path or paths.plugins_dir / "lock.json"
    if not lock.exists() and not config.get("plugins.paths"):
        return []  # nothing installed: not even the loader is imported
    from agentctl_core.plugins import loader

    loaded = loader.load(
        paths, config, light=light, lock_path=lock_path, safe=safe, safe_reason=why
    )
    return loaded.contributors


def _paths(env: Mapping[str, str]) -> Paths:
    """`env` may hold only what a caller adds (the tests of plugins pass {}): where it does not
    say where the files are, the process's own environment does."""
    try:
        return Paths.from_env(env)
    except NoHome:
        return Paths.from_env()


def _named(config: Config, env: Mapping[str, str]) -> list[Contributor]:
    """The extra entries of config and environment."""
    found: list[Contributor] = []
    named = [*_strings(config, "plugins.extra"), *env.get(ENV, "").split(",")]
    for entry in (e.strip() for e in named):
        if entry:
            found += _load(entry)
    return found


def _core(backend: str, fixture: Mapping[str, Any]) -> list[Contributor]:
    if backend not in ("real", "fixture"):
        raise ValueError(f"no backend {backend!r}")
    from agentctl_core.auth.contrib import Auth
    from agentctl_core.cli.contrib import Commands
    from agentctl_core.groups.contrib import Groups
    from agentctl_core.harness.contrib import Harnesses
    from agentctl_core.hosts.contrib import Hosts
    from agentctl_core.kernel.corepoints import CorePoints
    from agentctl_core.mcp.contrib import Mcp
    from agentctl_core.notify.contrib import Notify
    from agentctl_core.timeline.contrib import Timeline
    from agentctl_core.web.contrib import WebCore
    from agentctl_core.web.notes import NotifyWeb
    from agentctl_core.web.pages import Pages
    from agentctl_core.web.routes.contrib import ApiRoutes
    from agentctl_core.workspaces.contrib import Workspaces

    found: list[Contributor] = [
        CorePoints(),
        Harnesses(),
        Hosts(),
        Groups(),
        Mcp(),
        Auth(),
        Commands(),
        Timeline(),
        Notify(),
        Workspaces(),
    ]
    found += [WebCore(), ApiRoutes(), NotifyWeb(), Pages()]
    if backend == "fixture":
        from agentctl_core.web.fixture import Fixture

        found.append(Fixture(**fixture))
    else:
        from agentctl_core.agents.contrib import AgentsCore
        from agentctl_core.web.fleetbackend import RealFleetBackend

        found += [AgentsCore(), RealFleetBackend()]
    return found


def _strings(config: Config, key: str) -> list[str]:
    value = config.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        file = str(config.files[-1]) if config.files else "config.toml"
        raise ConfigError(file, None, f"{key} must be an array of strings")
    return value


class _Broken:
    """Stands for an entry that cannot be used, so that the boot report says why."""

    owner = "unknown"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def __init__(self, entry: str, reason: str) -> None:
        self.id, self._reason = entry, reason

    def register(self, api: Any) -> None:
        raise ImportError(self._reason)


def _load(entry: str) -> list[Contributor]:
    try:
        obj = lazy.resolve(entry)
        if isinstance(obj, type) or (callable(obj) and not hasattr(obj, "register")):
            obj = obj()
    except (Exception, SystemExit) as error:
        return [_Broken(entry, str(error) or type(error).__name__)]
    return _accept(entry, obj)


def _accept(entry: str, obj: Any) -> list[Contributor]:
    """The contributors in `obj` (one, or a list or tuple of them), each checked."""
    items = obj if isinstance(obj, (list, tuple)) else [obj]
    found: list[Contributor] = []
    for number, item in enumerate(items, 1):
        try:
            reason = _refusal(item)
        except Exception as error:
            reason = f"cannot read the contributor: {error}"
        name = entry if len(items) == 1 else f"{entry}#{number}"
        found.append(_Broken(name, reason) if reason else item)
    return found


def _refusal(item: Any) -> str:
    """Why `item` may not be booted as an extra contributor; "" when it may."""
    ident, owner = getattr(item, "id", None), getattr(item, "owner", None)
    if not isinstance(ident, str) or not ident or not callable(getattr(item, "register", None)):
        return "not a contributor: it needs id, owner and register"
    if owner == "core":
        return "extra contributors may not use owner core"
    if not isinstance(owner, str) or not _OWNER.match(owner):
        return f"not a plugin id: {owner!r}"
    for attribute in ("requires", "optional"):
        value = getattr(item, attribute, ())
        if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
            return f"{attribute} must be a tuple of plugin ids"
    return ""


def _name(item: Any) -> str:
    try:
        ident = getattr(item, "id", None)
    except Exception:
        ident = None
    return ident if isinstance(ident, str) and ident else type(item).__name__
