"""Names of agents: word lists, assignment, what a person may call an agent, and finding by name.

A stored name (`Agent.name`) is assigned at start or typed by a person. A record without one is
shown under a name derived from its key, which is never stored and never resolves.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any

from agentctl_core.agents import rails, records
from agentctl_core.kernel import log
from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model import ids
from agentctl_core.model.types import WORDS, Actor, Agent, Event

WORDS_DIR = Path(__file__).with_name("wordlists")
PIN_RE = re.compile(r"[A-Za-z][A-Za-z0-9-]{1,23}")  # also: no "--", no trailing "-"
HEXLIKE_RE = re.compile(r"[0-9A-Fa-f]{4,}")
LINEAGE_RE = re.compile(r"(.+)-(\d+)")
RESERVED = frozenset(
    """new ls send peek kill hook doctor answer continue wait run attach mark unmark seen pin
    label name dismiss undismiss model models delete revive handoff duplicate transcript brief
    search grep recent put uploads outbox symbols claude codex opencode fake
    all me self here none null true false yes no help""".split()  # noqa: SIM905 - a list of words reads best so
) | frozenset(WORDS)
MAX_NAME = 24


@lru_cache(maxsize=16)
def _load(path: Path, mtime_ns: int | None) -> tuple[str, ...]:
    """Cached per file version, so a broken list is warned about once."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        lines = _packaged(path)
    found = tuple(w for w in (x.strip().lower() for x in lines) if PIN_RE.fullmatch(w))
    if not found:
        log.get("names").warning("no usable word list at %s", path)
    return found or ("agent",)


def _packaged(path: Path) -> list[str]:
    """A list of this package read through its loader: inside the node's zip archive there is
    no directory to read from."""
    if path.parent != WORDS_DIR:
        return []
    try:
        found = resources.files("agentctl_core.agents").joinpath("wordlists", path.name)
        return found.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []


def words(category: str) -> tuple[str, ...]:
    """A list of agents/wordlists/ by its name, or a file by its absolute path."""
    path = Path(category) if Path(category).is_absolute() else WORDS_DIR / f"{category}.txt"
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        mtime = None
    return _load(path, mtime)


def category_for(host: str) -> str:
    config = records.context().config
    return config.section("names.hosts").get(host) or config.get("names.category")


def derive(host: str, key: str) -> str:
    found = words(category_for(host))
    digest = hashlib.sha1(f"{host}/{key}".encode()).hexdigest()  # noqa: S324
    return found[int(digest[:8], 16) % len(found)]


def _enabled() -> bool:
    return records.context().config.get("names.enabled", True)


def display(rec: Agent) -> tuple[str | None, bool]:
    """(name, derived); (None, False) for subagents and when names are off."""
    if rec.parent or not _enabled():
        return None, False
    if rec.name:
        return rec.name, False
    return derive(rec.host, rec.key), True


def _store() -> JsonStore:
    ctx = records.context()
    return JsonStore(ctx.paths.state_dir / "names.json", clock=ctx.clock)


def assign(rec: Agent, *, successor_of: Agent | None = None) -> dict[str, Any]:
    """The name fields of a new record; {} when it gets none. Never raises."""
    try:
        if rec.parent or rec.name or not _enabled():
            return {}
        picked: dict[str, Any] = {}
        _store().update(lambda data: _pick(data, rec, successor_of, picked))
        return picked
    except Exception as error:  # a name must never stop a start
        log.get("names").warning("no name for %s: %s", rec.key, error)
        return {}


def _pick(data: dict, rec: Agent, parent: Agent | None, picked: dict[str, Any]) -> dict | None:
    """Fill `picked`; returns the counters to write, or None when none moved."""
    others = [r for r in records.context().store.all() if r.key != rec.key and r.name]
    if rec.session_id:  # resumed: the same conversation keeps its name
        for other in others:
            if other.session_id == rec.session_id:
                picked["name"] = other.name
                if other.name_seq is not None:
                    picked["name_seq"] = other.name_seq
                return None
    others = [r for r in others if r.host == rec.host]
    if parent is not None and parent.name:
        match = LINEAGE_RE.fullmatch(parent.name)
        base = match[1] if match else parent.name
        used = re.compile(re.escape(base) + r"-(\d+)", re.I)
        lineage = data.setdefault("lineage", {}).setdefault(rec.host, {})
        numbers = [int(m[1]) for r in others if (m := used.fullmatch(r.name or ""))]
        lineage[base] = max([lineage.get(base, 1), *numbers]) + 1
        suffix = f"-{lineage[base]}"
        picked["name"] = base[: MAX_NAME - len(suffix)] + suffix
        return data
    found = words(category_for(rec.host))
    taken = {r.name.lower() for r in others if r.name and r.state != "dead"}
    counters = data.setdefault("next", {})
    # the records remember the counter should names.json be lost
    first = max([counters.get(rec.host, 1), *((r.name_seq or 0) + 1 for r in others)])
    for seq in range(first, first + len(found)):
        word = found[(seq - 1) % len(found)]
        if word not in taken:
            picked.update(name=word, name_seq=seq)
            counters[rec.host] = seq + 1
            return data
    return None


def check(name: str, records: Iterable[Agent], *, self_key: str | None = None) -> str:
    """The name as it may be stored, or Refused("bad_request") saying why not."""
    text = name.strip()
    if not PIN_RE.fullmatch(text) or "--" in text or text.endswith("-"):
        why = "name must be 2-24 letters, digits or '-', starting with a letter"
    elif HEXLIKE_RE.fullmatch(text):
        why = "name looks like a hex id: pick a word"
    elif text.lower() in RESERVED:
        why = f"name is reserved: {text}"
    elif LINEAGE_RE.fullmatch(text):
        why = "names ending in -<number> are kept for successors (otter-2)"
    else:
        taken = next(
            (
                r
                for r in records
                if r.key != self_key
                and r.state != "dead"
                and not r.parent
                and (r.name or "").lower() == text.lower()
            ),
            None,
        )
        if taken is None:
            return text
        why = f"name taken: {text} is {ids.ref(taken.host, taken.key)}"
    raise Refused("bad_request", why)


def rename(ref: str | Agent, name: str | None, *, actor: Actor) -> Agent:
    """Set the name, or clear it with None."""
    ctx = records.context()
    rec = records.fetch(ref)
    rails.check(actor, "name", rec)
    if rec.parent:
        raise Refused("subagent", "a subagent has no name")
    with _store().lock():  # nobody takes the name between the check and the write
        if name is not None:
            name = check(name, ctx.store.all(), self_key=rec.key)
        out = ctx.store.set_fields(rec.key, {"name": name}, source=actor.surface)
    ctx.journal.append(
        Event(
            "agent.renamed",
            {"key": rec.key, "old": rec.name, "new": name},
            scope=ids.ref(rec.host, rec.key),
            origin=actor.surface,
            ts=iso(clock=ctx.clock),
        )
    )
    return out


def lookup(text: str, records: Iterable[Agent], *, host: str) -> list[Agent]:
    """By stored name: an exact one (any case), else a prefix of at least 3 characters. `host/name`
    is accepted for this host. Live agents win over dead ones of the same tier."""
    head, slash, tail = text.partition("/")
    if slash and head != host:
        return []
    wanted = (tail if slash else text).lower()
    named = [r for r in records if r.host == host and r.name and not r.parent]
    found = [r for r in named if r.name.lower() == wanted]
    if not found and len(wanted) >= 3:
        found = [r for r in named if r.name.lower().startswith(wanted)]
    return [r for r in found if r.state != "dead"] or found
