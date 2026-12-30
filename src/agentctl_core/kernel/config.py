"""The owner's configuration: TOML files, deep-merged, read-only."""

from __future__ import annotations

import copy
import re
import tomllib
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

from agentctl_core.kernel.errors import ConfigError
from agentctl_core.kernel.paths import Paths

DEFAULT_LISTEN = {"address": "127.0.0.1:8790", "trust": "none"}

DEFAULTS: dict[str, Any] = {
    "instance": {"host_name": ""},
    "agents": {
        "default_kind": "claude",
        "env": {},
        "watch_s": 2.0,
        "mcp": True,
        "worktree_root": "",
        "answer_from": [],
    },
    "names": {"enabled": True, "category": "animals", "hosts": {}},
    "harness": {
        "claude": {"command": ["claude"], "args": [], "pretrust": False},
        "fake": {"work_s": 0.2},
        "codex": {"command": ["codex"], "args": []},
        "opencode": {"command": ["opencode"], "args": [], "db": ""},
    },
    "tmux": {"socket": ""},
    "web": {
        "public_url": "",
        "insecure_lan": False,
        "listen": [DEFAULT_LISTEN],
        "tailscale": {"bin": "tailscale", "timeout_s": 3.0},
        "session": {"idle_days": 7.0, "absolute_days": 90.0, "step_up_s": 600.0},
    },
    "login": {"tailscale": {"confirm_new_machines": True}},
    "discover": {"extra_sockets": []},
    "models": {"deny": [], "alias": {}, "on_denied": "warn", "fallback": {}, "cache_s": 300},
    "handoff": {"kind": "", "model": {}},
    "attach": {"command": "", "opener": ""},
    "revive": {"max_age_days": 30, "boot_max_age_days": 7, "boot_max_agents": 12},
}


def _is_str(value: Any) -> bool:
    return isinstance(value, str)


def _is_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_strings(value: Any) -> bool:
    return isinstance(value, list) and all(map(_is_str, value))


def _is_string_table(value: Any) -> bool:
    return isinstance(value, dict) and all(map(_is_str, value.values()))


def _is_listeners(value: Any) -> bool:
    return isinstance(value, list) and all(
        isinstance(item, dict)
        and _is_str(item.get("address"))
        and _is_str(item.get("trust", "none"))
        for item in value
    )


_STR = (_is_str, "a string")
_ON_DENIED = (("warn", "switch").__contains__, '"warn" or "switch"')
_BOOL = (_is_bool, "true or false")
_NUMBER = (_is_number, "a number")
_STRINGS = (_is_strings, "an array of strings")
_STRING_TABLE = (_is_string_table, "a table of strings")

TYPES: dict[str, tuple[Callable[[Any], bool], str]] = {
    "instance.host_name": _STR,
    "agents.default_kind": _STR,
    "agents.env": _STRING_TABLE,
    "agents.watch_s": _NUMBER,
    "agents.mcp": _BOOL,
    "agents.worktree_root": _STR,
    "agents.answer_from": _STRINGS,
    "fleet.accept_relayed_people": _BOOL,
    "names.enabled": _BOOL,
    "names.category": _STR,
    "names.hosts": _STRING_TABLE,
    "harness.claude.command": _STRINGS,
    "harness.claude.args": _STRINGS,
    "harness.claude.pretrust": _BOOL,
    "harness.claude.models": _STRINGS,
    "harness.fake.work_s": _NUMBER,
    "harness.codex.command": _STRINGS,
    "harness.codex.args": _STRINGS,
    "harness.opencode.command": _STRINGS,
    "harness.opencode.args": _STRINGS,
    "harness.opencode.db": _STR,
    "tmux.socket": _STR,
    "notify.subject": _STR,
    "notify.push_hosts": _STRINGS,
    "timeline.retention_short": _NUMBER,
    "timeline.retention_normal": _NUMBER,
    "timeline.retention_long": _NUMBER,
    "timeline.journal_days": _NUMBER,
    "timeline.wal": ((lambda v: v in ("auto", True, False)), '"auto", true or false'),
    "web.public_url": _STR,
    "web.insecure_lan": _BOOL,
    "web.listen": (_is_listeners, "an array of tables with a string address and trust"),
    "web.session.idle_days": _NUMBER,
    "web.session.absolute_days": _NUMBER,
    "web.session.step_up_s": _NUMBER,
    "web.tailscale.bin": _STR,
    "web.tailscale.timeout_s": _NUMBER,
    "login.tailscale.confirm_new_machines": _BOOL,
    "discover.extra_sockets": _STRINGS,
    "models.deny": _STRINGS,
    "models.alias": _STRING_TABLE,
    "models.on_denied": _ON_DENIED,
    "models.fallback": _STRING_TABLE,
    "models.cache_s": _NUMBER,
    "handoff.kind": _STR,
    "handoff.model": _STRING_TABLE,
    "attach.command": _STR,
    "attach.opener": _STR,
    "revive.max_age_days": _NUMBER,
    "revive.boot_max_age_days": _NUMBER,
    "revive.boot_max_agents": _NUMBER,
    "plugins.paths": _STRINGS,
    "plugins.indexes": _STRINGS,
    "plugins.import_warn_s": _NUMBER,
    "plugins.trial_timeout_s": _NUMBER,
}


class View(Mapping[str, Any]):
    """A read-only nested mapping with dotted lookup; what it hands out are copies."""

    def __init__(self, data: Mapping[str, Any] | None = None) -> None:
        self._data = copy.deepcopy(dict(data or {}))

    def __getitem__(self, key: str) -> Any:
        return copy.deepcopy(self._data[key])

    def __iter__(self) -> Iterator[str]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self._data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return copy.deepcopy(node)

    def section(self, dotted: str) -> Mapping[str, Any]:
        value = self.get(dotted)
        return value if isinstance(value, dict) else {}


class Config(View):
    """The core defaults overlaid with `data`."""

    files: tuple[Path, ...]  # files read, in merge order

    def __init__(self, data: Mapping[str, Any] | None = None, files: tuple[Path, ...] = ()) -> None:
        super().__init__(merge(DEFAULTS, data or {}))
        for listener in self._data["web"]["listen"]:
            listener.setdefault("trust", "none")
        self.files = files


def merge(base: Mapping[str, Any], over: Mapping[str, Any]) -> dict[str, Any]:
    """Tables merge recursively; every other value, arrays included, is replaced."""
    out = copy.deepcopy(dict(base))
    for key, value in over.items():
        if isinstance(value, Mapping) and isinstance(out.get(key), Mapping):
            out[key] = merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load(paths: Paths) -> Config:
    """config.d/*.toml in name order, then config.toml; a missing file is not an error."""
    fragments = sorted(
        (p for p in paths.config_d.glob("*.toml") if not p.name.startswith(".")),
        key=lambda p: p.name,
    )
    data: dict[str, Any] = {}
    read = []
    for path in [*fragments, paths.config_file]:
        content = _read(path)
        if content is None:
            continue
        _check(path, content)
        data = merge(data, content)
        read.append(path)
    return Config(data, tuple(read))


def _read(path: Path) -> dict[str, Any] | None:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except tomllib.TOMLDecodeError as error:
        message = str(error)
        found = re.search(r"at line (\d+)", message)
        line = int(found[1]) if found else None
        raise ConfigError(str(path), line, message) from error
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(str(path), None, f"cannot read: {error}") from error


def _check(path: Path, content: dict[str, Any]) -> None:
    """Types of the core keys, per file so that the error names the file at fault."""
    for dotted, (accepts, expected) in TYPES.items():
        node: Any = content
        done = []
        for part in dotted.split("."):
            if not isinstance(node, dict):
                raise ConfigError(str(path), None, f"{'.'.join(done)} must be a table")
            if part not in node:
                break
            node = node[part]
            done.append(part)
        else:
            if not accepts(node):
                raise ConfigError(str(path), None, f"{dotted} must be {expected}")
