"""The writes beside agents and groups: workspaces and settings."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from agentctl_core.kernel.errors import Conflict, NotFound
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import Actor, Workspace
from agentctl_core.web.fixture.views import api, bad, owner_only
from agentctl_core.web.settingsfile import MISSING, kept_secrets, left_to_file

_IDENT = re.compile(r"[A-Za-z0-9_.-]{1,64}")


class Writes:
    """Mixed into FixtureBackend, which holds the world."""

    # -- workspaces and settings

    @api
    def workspace_save(
        self,
        id: str,
        name: str,
        root: Mapping[str, Any],
        expect_rev: int | None,
        actor: Actor,
    ) -> Workspace:
        owner_only(actor)
        if not isinstance(id, str) or not _IDENT.fullmatch(id):
            raise bad("not a workspace id")
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise bad("name must be a text of 1 to 80 characters")
        if not isinstance(root, Mapping) or root.get("type") not in ("split", "panel"):
            raise bad("root must be a split or a panel")
        old = self.world.workspaces.get(id)
        if expect_rev is not None and expect_rev != (old.rev if old else 0):
            raise Conflict(to_dict(old) if old else None)
        current = old.rev if old else 0
        saved = Workspace(id, name, current + 1, dict(root), self.stamp())
        self.world.workspaces[id] = saved
        self.bump()
        data = {"id": id, "rev": saved.rev, "op": "save", "device": actor.device}
        self.emit("workspace.changed", data)
        return saved

    @api
    def workspace_delete(self, id: str, expect_rev: int | None, actor: Actor) -> None:
        owner_only(actor)
        old = self.world.workspaces.get(id)
        if old is None:
            raise NotFound(f"no workspace {id!r}")
        if expect_rev is not None and expect_rev != old.rev:
            raise Conflict(to_dict(old))
        del self.world.workspaces[id]
        self.bump()
        data = {"id": id, "rev": old.rev, "op": "delete", "device": actor.device}
        self.emit("workspace.changed", data)

    @api
    def workspace_order(self, ids: Sequence[str], actor: Actor) -> tuple[Workspace, ...]:
        owner_only(actor)
        held = self.world.workspaces
        first = [i for i in dict.fromkeys(ids) if i in held]
        self.world.workspaces = {i: held[i] for i in (*first, *held)}
        self.bump()
        data = {"id": "", "rev": self.rev, "op": "order", "device": actor.device}
        self.emit("workspace.changed", data)
        return tuple(self.world.workspaces.values())

    @api
    def settings_save(
        self, owner: str, values: Mapping[str, Any], expect_rev: int | None, actor: Actor
    ) -> dict[str, Any]:
        owner_only(actor)
        if not isinstance(values, Mapping):
            raise bad("values must be an object")
        properties = self.schema_properties(owner)
        if properties is None:
            raise NotFound(f"no settings of {owner!r}")
        if expect_rev is not None and expect_rev != self.settings_rev:
            raise Conflict(self.settings_rev)
        held, kept = self.world.settings.get(owner, {}), {}
        for name, value in values.items():
            if name not in properties:
                raise bad(f"unknown setting {name}")
            # a plugin's own mark; what the server marks of the base's is changeable here
            if properties[name].get("x-file-only"):
                raise bad(f"{name} can only be changed in the config file")
            now = held.get(name, MISSING)
            new = left_to_file(name, value, now, now, properties[name])
            if new is not MISSING:
                _check(name, new, properties[name])
                kept[name] = kept_secrets(new, now, properties[name])
        self.world.settings[owner] = {**held, **kept}
        self.settings_rev += 1
        self.bump()
        self.emit("settings.changed", {"owner": owner, "rev": self.settings_rev})
        return self.all_settings()

    def schema_properties(self, owner: str) -> dict[str, Any] | None:
        found = [s.schema.get("properties", {}) for s in self.schemas if s.owner == owner]
        return {k: v for p in found for k, v in p.items()} if found else None


_TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "boolean": (bool,),
    "integer": (int,),
    "number": (int, float),
    "object": (dict,),
    "array": (list, tuple),
}


def _check(name: str, value: Any, rule: Mapping[str, Any]) -> None:
    """The parts of a JSON schema the settings form uses: type, enum and bounds."""
    kind = rule.get("type")
    wanted = _TYPES.get(kind)
    if wanted and (
        not isinstance(value, wanted) or (isinstance(value, bool) and bool not in wanted)
    ):
        raise bad(f"{name} must be of type {kind}")
    if "enum" in rule and value not in rule["enum"]:
        raise bad(f"{name} must be one of {', '.join(map(str, rule['enum']))}")
    if "minimum" in rule and value < rule["minimum"]:
        raise bad(f"{name} must be at least {rule['minimum']}")
    if "maximum" in rule and value > rule["maximum"]:
        raise bad(f"{name} must be at most {rule['maximum']}")
