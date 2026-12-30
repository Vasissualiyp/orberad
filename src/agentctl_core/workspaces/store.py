"""The saved workspaces on the machine that keeps them: <state>/workspaces.json."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from agentctl_core.kernel.clock import Clock, SystemClock, iso
from agentctl_core.kernel.errors import Conflict, NotFound, Refused
from agentctl_core.kernel.journal import Journal
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.model.types import Event, Workspace
from agentctl_core.workspaces import tree

FILE = "workspaces.json"
NAME_MAX = 80


def prepare(
    ident: Any, name: Any, root: Any, checks: tree.Checks | None = None
) -> tuple[str, dict]:
    """(name, root) as they will be saved; Refused for what cannot be."""
    if not isinstance(ident, str) or not re.fullmatch(tree.ID_RE, ident) or ident in tree.RESERVED:
        raise Refused("bad_request", "not a workspace id")
    name = " ".join(name.split()) if isinstance(name, str) else ""
    if not 0 < len(name) <= NAME_MAX:
        raise Refused("bad_request", f"name must be a text of 1 to {NAME_MAX} characters")
    root = tree.check(dict(root) if isinstance(root, Mapping) else root, checks)
    if tree.size(name, root) > tree.LIMITS["bytes"]:
        raise Refused("too_large", f"a workspace holds at most {tree.LIMITS['bytes']} bytes")
    return name, root


def _default() -> dict[str, Any]:
    return {"order": [], "items": {}}


def _decode(raw: Any) -> Workspace:
    return from_dict(Workspace, raw)


def _check(data: dict) -> None:
    """A file of another shape counts as corrupt."""
    order, items = data["order"], data["items"]
    if not isinstance(order, list) or not all(isinstance(i, str) for i in order):
        raise ValueError("order is not a list of ids")
    for key, raw in items.items():
        if _decode(raw).id != key:
            raise ValueError(f"the entry {key!r} holds another id")


def _listed(data: Mapping[str, Any]) -> list[Workspace]:
    items = data["items"]
    ids = dict.fromkeys((*data["order"], *items))
    return [_decode(items[i]) for i in ids if i in items]


def _expect(found: Workspace | None, expect_rev: int | None) -> None:
    if expect_rev is not None and expect_rev != (found.rev if found else 0):
        raise Conflict(to_dict(found) if found else None)  # type: ignore[arg-type]


class WorkspaceStore:
    def __init__(
        self, paths: Paths, *, journal: Journal | None = None, clock: Clock | None = None
    ) -> None:
        self._clock = clock or SystemClock()
        self._journal = journal or Journal(paths.journal_dir, clock=self._clock)
        self._file = JsonStore(
            paths.state_dir / FILE, default=_default, clock=self._clock, check=_check
        )

    def list(self) -> list[Workspace]:
        return _listed(self._file.read())

    def get(self, id: str) -> Workspace:
        raw = self._file.read()["items"].get(id)
        if raw is None:
            raise NotFound(f"no workspace {id!r}")
        return _decode(raw)

    def save(
        self,
        id: str,
        name: str,
        root: Mapping[str, Any],
        expect_rev: int | None,
        *,
        device: str | None = None,
        checks: tree.Checks | None = None,
    ) -> Workspace:
        name, root = prepare(id, name, root, checks)
        saved: list[Workspace] = []

        def change(data: dict) -> dict:
            items = data["items"]
            old = _decode(items[id]) if id in items else None
            _expect(old, expect_rev)
            taken = name.casefold()
            if any(w.name.casefold() == taken for w in _listed(data) if w.id != id):
                raise Refused("bad_request", "name taken")
            if old is None and len(items) >= tree.LIMITS["workspaces"]:
                raise Refused("bad_request", f"at most {tree.LIMITS['workspaces']} workspaces")
            new = replace(
                old or Workspace(id, name),
                name=name,
                root=root,
                rev=(old.rev if old else 0) + 1,
                updated_at=iso(clock=self._clock),
            )
            saved.append(new)
            items[id] = to_dict(new)
            if old is None:
                data["order"] = [*(i for i in data["order"] if i != id), id]
            return data

        self._file.update(change)
        self._note(id, saved[0].rev, "save", device)
        return saved[0]

    def delete(self, id: str, expect_rev: int | None, *, device: str | None = None) -> None:
        gone: list[Workspace] = []

        def change(data: dict) -> dict:
            if id not in data["items"]:
                raise NotFound(f"no workspace {id!r}")
            old = _decode(data["items"].pop(id))
            _expect(old, expect_rev)
            gone.append(old)
            data["order"] = [i for i in data["order"] if i != id]
            return data

        self._file.update(change)
        self._note(id, gone[0].rev, "delete", device)

    def order(self, ids: Sequence[str], *, device: str | None = None) -> list[Workspace]:
        """The ids given first, then the rest as they were; unknown ids are skipped."""

        def change(data: dict) -> dict:
            held = [w.id for w in _listed(data)]
            first = [i for i in ids if i in data["items"]]
            data["order"] = list(dict.fromkeys((*first, *held)))
            return data

        written = self._file.update(change)
        self._note("", written["rev"], "order", device)
        return _listed(written)

    def _note(self, id: str, rev: int, op: str, device: str | None) -> None:
        data: dict[str, Any] = {"id": id, "rev": rev, "op": op}
        if device:
            data["device"] = device
        event = Event("workspace.changed", data, None, iso(clock=self._clock), "core")
        self._journal.append(event)
