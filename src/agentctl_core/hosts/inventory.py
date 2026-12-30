"""The machines of config `[[hosts]]`, checked. This machine is always one of them."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from agentctl_core.agents import records
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model import ids
from agentctl_core.model.types import Event

NODE_PATH = ".local/share/actl/node.pyz"
# An installation on the other machine is used when there is one, else the archive of `setup`.
NODE_SH = (
    'PATH="$HOME/.local/bin:$PATH"; if command -v actl >/dev/null 2>&1; then exec actl "$@"; '
    f'elif [ -f {NODE_PATH} ]; then exec python3 {NODE_PATH} "$@"; else exit 127; fi'
)
DEFAULT_NODE = ("sh", "-c", NODE_SH, "actl")
MODES = ("node", "agentless", "off")
# No leading "-", which ssh would read as an option, and no blanks.
SSH_DESTINATION = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@:%+\[\]-]{0,252}")


@dataclass(frozen=True)
class HostConf:
    name: str
    ssh: str = ""  # filled with name when absent
    local: bool = False
    mode: str = "node"
    transport: str = "ssh"
    node: tuple[str, ...] = DEFAULT_NODE
    tmux_socket: str | None = None
    colour: int | None = None
    group: str | None = None
    number: str | None = None
    kind: str | None = None
    interactive: bool = True
    tmux: bool = True
    timeout: float = 20.0
    error: str | None = None  # why the entry cannot be used; such a host is never called


def _text(value: Any, limit: int = 200) -> bool:
    return isinstance(value, str) and 0 < len(value) <= limit and not {"\0", "\n"} & set(value)


def _number(value: Any, low: float, high: float) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and low <= value <= high


def _node(value: Any) -> bool:
    return isinstance(value, list) and 0 < len(value) <= 8 and all(map(_text, value))


_DISPLAY: dict[str, Callable[[Any], bool]] = {
    "colour": lambda v: isinstance(v, int) and _number(v, 0, 255),
    "group": _text,
    "number": _text,
    "kind": _text,
    "interactive": lambda v: isinstance(v, bool),
    "tmux": lambda v: isinstance(v, bool),
}
_CHECKS: dict[str, Callable[[Any], bool]] = {
    **_DISPLAY,
    "ssh": lambda v: isinstance(v, str) and SSH_DESTINATION.fullmatch(v) is not None,
    "mode": lambda v: v in MODES,
    "transport": _text,
    "node": _node,
    "tmux_socket": lambda v: _text(v) and v.startswith("/"),
    "timeout": lambda v: _number(v, 1, 120),
}

_said: set[tuple[str, str]] = set()  # one journal line per problem and process


def _complain(text: str) -> None:
    ctx = records.context()
    if (str(ctx.paths.journal_dir), text) in _said:
        return
    _said.add((str(ctx.paths.journal_dir), text))
    ctx.journal.append(Event("hosts.config", {"error": text}, ts=iso(clock=ctx.clock)))


def _entry(name: str, raw: Mapping[str, Any], *, local: bool) -> HostConf:
    """This machine takes only the display fields of its entry."""
    values: dict[str, Any] = {}
    bad = []
    for field, accepts in (_DISPLAY if local else _CHECKS).items():
        if field not in raw:
            continue
        if accepts(raw[field]):
            values[field] = tuple(raw[field]) if field == "node" else raw[field]
        else:
            bad.append(field)
    error = f"bad value of {', '.join(bad)}" if bad else None
    if error:
        _complain(f"host {name}: {error}")
    values.setdefault("ssh", name)
    return HostConf(name, local=local, error=None if local else error, **values)


def hosts(config: Config | None = None) -> tuple[HostConf, ...]:
    """This machine first, then the others in config order."""
    config = records.context().config if config is None else config
    listed = config.get("hosts", [])
    if not isinstance(listed, list) or not all(isinstance(e, dict) for e in listed):
        _complain("hosts must be an array of tables ([[hosts]])")
        listed = []
    me = own()
    found: dict[str, Mapping[str, Any]] = {}
    for raw in listed:
        name = raw.get("name")
        if not isinstance(name, str) or not ids.valid_host(name):
            _complain(f"a host without a valid name is skipped: {str(name)[:80]!r}")
        elif name in found:
            _complain(f"host {name} is listed twice; the first entry counts")
        else:
            found[name] = raw
    first = _entry(me, found.pop(me, {}), local=True)
    return (first, *(_entry(name, raw, local=False) for name, raw in found.items()))


def get(name: str, config: Config | None = None) -> HostConf:
    for conf in hosts(config):
        if conf.name == name:
            return conf
    raise NotFound(f"no host {name!r}")


def own() -> str:
    return records.context().host
