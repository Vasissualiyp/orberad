"""A machine without actl: its tmux panes, read and typed into over ssh."""

from __future__ import annotations

import re

from agentctl_core.agents import records
from agentctl_core.agents.send import clean_text
from agentctl_core.hosts import transport
from agentctl_core.hosts.inventory import HostConf
from agentctl_core.kernel import redact
from agentctl_core.kernel import text as texts
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import Refused, TmuxError
from agentctl_core.model.types import Agent, PaneText
from agentctl_core.tmux.server import no_server

FORMAT = (
    "#{pane_id}\t#{session_name}\t#{window_index}\t#{pane_current_command}"
    "\t#{pane_current_path}\t#{pane_pid}"
)
TEXT_MAX = 4000
PANES_MAX = 500
LINES_MAX = 2000
_PANE_ID = re.compile(r"%\d{1,9}", re.ASCII)


def _tmux(conf: HostConf, *args: str, timeout: float = 10.0) -> str:
    socket = ["-S", conf.tmux_socket] if conf.tmux_socket else []
    # -u: without a UTF-8 locale tmux replaces tabs and non-ASCII characters with "_".
    argv = ["tmux", *socket, "-u", *args]
    code, out, err = transport.get(conf).run(conf, argv, timeout=min(timeout, conf.timeout))
    if code == 0:
        return out.decode(errors="replace")
    reason = err.decode(errors="replace").strip().split("\n")[0]
    reason = texts.one_line(redact.text(reason), 200) or f"exit status {code}"
    if code == 255:
        message = f"{conf.name} cannot be reached: {reason}"
        raise Refused("host_down", message, host=conf.name, status="unreachable")
    raise TmuxError(reason)


def _pane(pane_id: str) -> str:
    # an empty or odd target would reach another pane
    if not _PANE_ID.fullmatch(pane_id):
        raise Refused("bad_request", "not a pane id")
    return pane_id


def panes(conf: HostConf, *, timeout: float = 10.0) -> list[Agent]:
    """Every pane of the host's tmux server as an agent of kind "tmux"."""
    try:
        out = _tmux(conf, "list-panes", "-a", "-F", FORMAT, timeout=timeout)
    except TmuxError as error:
        if no_server(error):
            return []
        raise
    now = iso(clock=records.context().clock)
    found = []
    for line in out.split("\n"):
        values = line.split("\t")
        if len(values) != 6 or not _PANE_ID.fullmatch(values[0]):
            continue
        pane_id = values[0]
        session, window, command, path = (texts.one_line(v, 200) for v in values[1:5])
        found.append(
            Agent(
                key=f"tmux-{pane_id[1:]}",
                host=conf.name,
                kind="tmux",
                state="idle",
                state_since=now,
                cwd=path,
                name=f"{session}:{window}",
                x={"agentless": True, "pane": pane_id, "command": command},
            )
        )
        if len(found) == PANES_MAX:
            break
    return found


def capture(conf: HostConf, pane_id: str, *, lines: int = 200, ansi: bool = False) -> PaneText:
    history = max(1, min(lines, LINES_MAX))
    flags = ["-e"] if ansi else []
    out = _tmux(conf, "capture-pane", "-p", "-J", "-t", _pane(pane_id), "-S", f"-{history}", *flags)
    now = records.context().clock.now()
    return PaneText(out.rstrip(), ansi=ansi, pane_id=pane_id, ts=now)


def send(conf: HostConf, pane_id: str, text: str, *, enter: bool = True) -> None:
    """Type `text` into the pane, then Enter."""
    target = _pane(pane_id)
    if "\0" in text or len(text) > TEXT_MAX:
        raise Refused("bad_request", f"text holds a NUL or is longer than {TEXT_MAX} characters")
    text = clean_text(text)  # an escape sequence would be typed as keys
    if text.endswith(";"):  # tmux reads a final ";" as the end of its command
        text = text[:-1] + "\\;"
    _tmux(conf, "send-keys", "-t", target, "-l", "--", text)
    if enter:
        _tmux(conf, "send-keys", "-t", target, "Enter")
