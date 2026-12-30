"""What a new agent can be started with: the directories used lately, directory completion and
the choices of a start form."""

from __future__ import annotations

import os
import shutil

from agentctl_core.agents import records
from agentctl_core.harness import registry
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import Refused, TmuxError
from agentctl_core.kernel.paths import expand_user
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.types import DirListing, HostRef, KindInfo, StartOptions

MAX_PATHS, MAX_ENTRIES = 500, 50


def _store() -> JsonStore:
    return JsonStore(records.context().paths.state_dir / "frecency.json")


def _score(entry: dict, now: float) -> float:
    return entry["n"] * 0.5 ** (max(0.0, now - entry["last"]) / 86400 / 7)


def remember(path: str) -> None:
    now = records.context().clock.now()

    def count(data: dict) -> dict:
        dirs = data.get("dirs", {})
        dirs[path] = {"n": dirs.get(path, {}).get("n", 0) + 1, "last": now}
        best = sorted(dirs, key=lambda p: (p != path, -_score(dirs[p], now)))[:MAX_PATHS]
        return {"dirs": {p: dirs[p] for p in best}}

    _store().update(count)


def frecent(limit: int = 20) -> tuple[dict, ...]:
    """Existing directories, the most used of late first."""
    ctx = records.context()
    dirs, now = _store().read().get("dirs", {}), ctx.clock.now()
    best = sorted(filter(os.path.isdir, dirs), key=lambda p: -_score(dirs[p], now))[:limit]
    return tuple({"path": p, "host": ctx.host, "ts": iso(dirs[p]["last"])} for p in best)


def complete_dir(path: str) -> DirListing:
    """The subdirectories that start with the last part of `path`."""
    path = "~/" if path in ("", "~") else path
    head, _, prefix = path.rpartition("/")
    base = f"{head}/"
    real = expand_user(base)
    if not os.path.isabs(real):
        raise Refused("bad_request", "path must be an absolute path or start with ~")
    try:
        with os.scandir(real) as entries:
            names = [e.name for e in entries if e.name.startswith(prefix) and e.is_dir()]
    except OSError:
        return DirListing(base, prefix, (), os.path.isdir(real))
    shown = sorted(n for n in names if prefix.startswith(".") or not n.startswith("."))
    return DirListing(base, prefix, tuple(shown[:MAX_ENTRIES]), True)


def start_options(*, kind: str | None = None) -> StartOptions:
    ctx = records.context()
    chosen = kind or ctx.config.get("agents.default_kind", "claude")
    if not kind and chosen == "claude" and not shutil.which("claude"):
        chosen = "fake"  # nothing to preselect on a machine without it
    if chosen not in registry.kinds():
        chosen = registry.kinds()[0]
    kinds = tuple(
        KindInfo(name, harness.label, tuple(sorted(harness.caps)), default=name == chosen)
        for name in registry.kinds()
        for harness in (registry.get(name),)
    )
    try:
        used = {pane.session for pane in ctx.tmux().panes()}
    except TmuxError:
        used = set()
    number = 1
    while f"actl-{number}" in used:
        number += 1
    recent = frecent()
    cwd = max(recent, key=lambda r: r["ts"])["path"] if recent else "~"
    return StartOptions(
        (HostRef(ctx.host, local=True),),
        kinds,
        recent=recent,
        tmux_sessions=tuple(sorted(used)),
        next_session=f"actl-{number}",
        defaults={"kind": chosen, "host": ctx.host, "cwd": cwd},
    )
