"""The harness hook entry: `python -m agentctl_core.hook <kind> <event>`, payload on stdin.

A hook runs inside the agent's own turn, so it must never block, fail or print: it leaves
with 0 whatever happens, and a watchdog ends it when something stalls.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from typing import IO, Any

MAX_STDIN = 1024 * 1024
WATCHDOG_S = 2.5


def main(
    argv: Sequence[str] | None = None,
    stdin: IO[Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    argv = sys.argv[1:] if argv is None else argv
    env = os.environ if env is None else env
    order = process_order()
    watchdog = None
    try:
        key = env.get("ACTL_AGENT", "")
        everywhere = list(argv[2:]) == ["--global"]
        # A global hook stays silent in an agent the base started: that one has its own hooks.
        if len(argv) != (3 if everywhere else 2) or bool(key) == everywhere:
            return 0
        from agentctl_core.model import ids

        if key and not ids.valid_key(key):
            return 0
        if everywhere and not env.get("TMUX_PANE"):
            return 0
        watchdog = threading.Timer(_watchdog_seconds(env), lambda: os._exit(0))
        watchdog.daemon = True
        watchdog.start()
        _handle(argv[0], argv[1], key, sys.stdin if stdin is None else stdin, env, order=order)
    except BaseException as error:
        if getattr(error, "code", None) == "no_home":  # the one to tell: every hook would fail
            print(f"actl hook: {error}", file=sys.stderr)
        elif env.get("ACTL_LOG") == "debug":
            import traceback

            traceback.print_exc(file=sys.stderr)
    finally:
        if watchdog is not None:
            watchdog.cancel()
    return 0


def process_order() -> tuple[str, float]:
    """(boot id, start time of this process in seconds since boot). Harnesses start their hooks
    in order even when an interpreter is slow to load; without /proc, the time now."""
    try:
        with open("/proc/self/stat", encoding="ascii", errors="replace") as handle:
            stat = handle.read()
        ticks = int(stat[stat.rindex(")") + 2 :].split()[19])
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as handle:
            boot = handle.read().strip()
        return boot, ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return "clock", time.time()


def _watchdog_seconds(env: Mapping[str, str]) -> float:
    try:
        seconds = float(env.get("ACTL_HOOK_WATCHDOG_S", ""))
    except ValueError:
        return WATCHDOG_S
    return seconds if 0 < seconds < 3600 else WATCHDOG_S


def _read(stdin: IO[Any]) -> dict[str, Any] | None:
    raw = getattr(stdin, "buffer", stdin).read(MAX_STDIN + 1)
    if len(raw) > MAX_STDIN:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode(errors="replace")
    payload = json.loads(raw)
    return payload if isinstance(payload, dict) else None


def _handle(
    kind: str,
    event: str,
    key: str,
    stdin: IO[Any],
    env: Mapping[str, str],
    *,
    order: tuple[str, float] | None = None,
) -> None:
    payload = _read(stdin)
    if payload is None:
        return
    import logging
    from dataclasses import replace

    from agentctl_core.harness import registry
    from agentctl_core.kernel.journal import Journal
    from agentctl_core.kernel.paths import Paths
    from agentctl_core.model import ids
    from agentctl_core.model.records import RecordStore

    if env.get("ACTL_LOG") != "debug":  # warnings from below must not reach the harness
        logging.getLogger("actl").addHandler(logging.NullHandler())
    paths = Paths.from_env(env)
    store = RecordStore(paths, host=ids.own_host(env=env), journal=Journal(paths.journal_dir))
    rec = store.get(key) if key else _of_pane(store.all(), kind, env)
    if rec is None:
        return  # records are created by a start only
    patch = registry.get(kind).on_hook(event, payload, rec)
    if patch is not None:
        store.apply(rec.key, replace(patch, order=order), source="hook")


def _of_pane(recs: list[Any], kind: str, env: Mapping[str, str]) -> Any:
    """The record of the tmux pane a global hook runs in, a live one before a dead one."""
    socket, _, rest = env.get("TMUX", "").partition(",")
    server = rest.partition(",")[0]
    found = [
        r
        for r in recs
        if r.kind == kind
        and r.parent is None
        and r.tmux is not None
        and r.tmux.pane_id == env.get("TMUX_PANE")
        and os.path.realpath(r.tmux.socket) == os.path.realpath(socket)
        and str(r.tmux.server_pid or server) == server
    ]
    return max(found, key=lambda r: (r.state != "dead", r.started_at), default=None)


if __name__ == "__main__":
    sys.exit(main())
