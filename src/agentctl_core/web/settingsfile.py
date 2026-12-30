"""The settings changed from the web page: <state>/settings.json, read and written.

The file holds `items: {owner: tables}`, the dotted name of a property giving its place in the
tables, so that the overlay every process makes over its configuration at start finds it. Only
properties of a registered server schema are read or written, and what decides how the server is
reached or who may sign in is changed in the config files alone.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Iterable, Mapping
from typing import Any

from agentctl_core.kernel.config import Config, merge
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.kernel.errors import bad_request as _bad
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore
from agentctl_core.model.types import Actor

# What may be changed here of the base's own settings. Anything else of "core" and "web" says how
# long a sign-in lasts or where the server listens.
BASE_WRITABLE = {
    "web": frozenset(
        {"web.threads", "web.body_timeout_s", "web.header_timeout_s", "web.sse_keepalive_s"}
    )
}
BASE = ("core", "web")
TYPES: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "boolean": (bool,),
    "integer": (int,),
    "number": (int, float),
    "object": (dict,),
    "array": (list, tuple),
}
MISSING = object()
_INNER = {"properties", "additionalProperties"}
DEPTH = 32  # how deep a saved value may nest


def file_only(points: Any) -> list[Any]:
    """The settings schemas, each property only the config files may change marked
    `"x-file-only": true`; the registered schemas are left as they are."""
    # A plugin that signs people in says with its settings who may: config files only.
    sign_in = {
        points.owner_of("core.login_providers", p.id) for p in points.items("core.login_providers")
    } - {"core"}
    found = []
    for schema in points.items("core.settings"):
        properties = schema.schema.get("properties", {})
        if schema.scope == "server" and (schema.owner in sign_in or schema.owner in BASE):
            open_ = BASE_WRITABLE.get(schema.owner, ()) if schema.owner in BASE else ()
            properties = {
                name: rule if name in open_ else {**rule, "x-file-only": True}
                for name, rule in properties.items()
            }
            marked = {**schema.schema, "properties": properties}
            found.append(dataclasses.replace(schema, schema=marked))
        else:
            found.append(schema)
    return found


def editable(schemas: Iterable[Any]) -> dict[str, set[str]]:
    """owner -> the server settings the page changes, of the schemas of file_only; every owner
    with a schema of any scope is named."""
    found: dict[str, set[str]] = {}
    for schema in schemas:
        names = found.setdefault(schema.owner, set())
        if schema.scope == "server":
            properties = schema.schema.get("properties", {})
            names |= {n for n, rule in properties.items() if not rule.get("x-file-only")}
    return found


def viewer_schemas(schemas: Iterable[Any]) -> list[Any]:
    """The schemas of file_only as a viewer may see them: what only the config file changes
    keeps no value of its own (a default, an enum or an example can name a path or a host)."""
    return [dataclasses.replace(s, schema=_bare(s.schema, hidden=False)) for s in schemas]


def _bare(rule: Any, *, hidden: bool) -> Any:
    if not isinstance(rule, Mapping):
        return rule
    hidden = hidden or bool(rule.get("x-file-only"))
    out = dict(rule)
    if hidden:
        for name in ("default", "enum", "const", "examples", "pattern"):
            out.pop(name, None)
    for name in ("default", "const"):  # an object's holds those of its inner properties
        if name in out:
            out[name] = _visible(out[name], rule)
    for name in ("enum", "examples"):
        if isinstance(out.get(name), (list, tuple)):
            out[name] = [_visible(item, rule) for item in out[name]]
    if isinstance(out.get("properties"), Mapping):
        inner = out["properties"].items()
        out["properties"] = {name: _bare(value, hidden=hidden) for name, value in inner}
    for name in ("items", "additionalProperties"):
        if name in out:
            out[name] = _bare(out[name], hidden=hidden)
    return out


def viewer_values(answer: Mapping[str, Any], schemas: Iterable[Any]) -> dict[str, Any]:
    """`Backend.settings()` for a viewer: without the values only the config file changes, inner
    ones too, and without anything no server schema describes."""
    rules = {s.owner: s.schema for s in schemas if s.scope == "server"}
    values = {}
    for owner, held in answer["values"].items():
        shown = _visible(held, rules[owner]) if owner in rules else MISSING
        if shown is not MISSING and shown:
            values[owner] = shown
    return {**answer, "values": values}


def _visible(value: Any, rule: Any) -> Any:
    if not isinstance(rule, Mapping):
        return value
    if rule.get("x-file-only"):
        return MISSING
    if isinstance(value, Mapping) and _INNER & rule.keys():
        found = {
            k: _visible(v, inner)
            for k, v in value.items()
            if (inner := _inner(rule, k)) is not None
        }
        return {k: v for k, v in found.items() if v is not MISSING}
    if isinstance(value, list) and "items" in rule:
        return [v for item in value if (v := _visible(item, rule["items"])) is not MISSING]
    return value


def _inner(rule: Mapping[str, Any], name: str) -> Mapping[str, Any] | None:
    """The rule of one key of an object; None when its schema does not name it."""
    found = rule.get("properties", {}).get(name, rule.get("additionalProperties"))
    return found if isinstance(found, Mapping) else None


def _marked(rule: Any) -> bool:
    """Whether a property, or anything inside it, is for the config file only."""
    if not isinstance(rule, Mapping):
        return False
    inside = (*rule.get("properties", {}).values(), rule.get("items"))
    return bool(rule.get("x-file-only")) or any(
        map(_marked, (*inside, rule.get("additionalProperties")))
    )


def left_to_file(name: str, value: Any, held: Any, saved: Any, rule: Any) -> Any:
    """`value` as a save stores it, MISSING for nothing: what only the config file changes stays
    with the file (or as `saved` before it got its mark), and is refused when it differs from
    `held`, what is in force. A list is replaced whole, so one that holds such a thing is too."""
    if not _marked(rule):
        return value
    if held is MISSING:
        held = rule.get("default", MISSING)  # what the page shows then
    if rule.get("x-file-only") or not isinstance(value, Mapping):
        if value not in (held, _masked(held, rule)):
            raise _bad(f"{name} can only be changed in the config file")
        return saved
    held, saved = (found if isinstance(found, Mapping) else {} for found in (held, saved))
    out = {}
    for key, item in value.items():
        now, before = held.get(key, MISSING), saved.get(key, MISSING)
        new = left_to_file(f"{name}.{key}", item, now, before, _inner(rule, key))
        if new is not MISSING:
            out[key] = new
    # not sent back: the page may not have shown it
    return {k: v for k, v in saved.items() if _marked(_inner(rule, k))} | out


class SettingsFile:
    def __init__(self, paths: Paths, config: Config, points: Any) -> None:
        self.store = JsonStore(paths.state_dir / "settings.json")
        self.config = config
        self.points = points

    def _schemas(self) -> dict[str, dict[str, Any]]:
        """owner -> the properties of its server schema, marked as file_only marks them."""
        return {
            s.owner: s.schema.get("properties", {})
            for s in file_only(self.points)
            if s.scope == "server"
        }

    def values(self) -> dict[str, Any]:
        return self._answer(self.store.read())

    def _answer(self, data: Mapping[str, Any]) -> dict[str, Any]:
        """What is in force at the next start, secrets only as `true` when one is set."""
        found: dict[str, dict[str, Any]] = {}
        for owner, properties in self._schemas().items():
            merged = merge(self._base(owner), _items(data, owner))
            named = {name: _walk(merged, name) for name in properties}
            shown = masked({k: v for k, v in named.items() if v is not MISSING}, properties)
            if shown:
                found[owner] = shown
        return {"rev": data["rev"], "values": found}

    def _base(self, owner: str) -> Mapping[str, Any]:
        return self.config if owner in BASE else self.config.section(f"plugins.{owner}")

    def save(
        self, owner: str, values: Mapping[str, Any], expect_rev: int | None, actor: Actor
    ) -> dict[str, Any]:
        if actor.agent is not None or actor.surface == "mcp":
            raise Refused("inside_agent", "an agent cannot change settings")
        if actor.role != "owner":
            raise Refused("viewer", "a viewer can only look")
        if not isinstance(values, Mapping):
            raise _bad("values must be an object")
        properties = self._schemas().get(owner)
        if properties is None:
            if any(s.owner == owner for s in self.points.items("core.settings")):
                raise _bad(f"the settings of {owner} are kept on each device")
            raise NotFound(f"no settings of {owner!r}")

        def change(data: dict[str, Any]) -> dict[str, Any]:
            items = data.get("items")
            items = items if isinstance(items, dict) else {}
            own = _items(data, owner)
            held = merge(self._base(owner), own)
            for name, value in values.items():
                if name not in properties:
                    raise _bad(f"unknown setting {name}")
                rule = properties[name]
                if rule.get("x-file-only"):
                    raise _bad(f"{name} can only be changed in the config file")
                saved = _walk(own, name)
                new = left_to_file(name, value, _walk(held, name), saved, rule)
                if new is not MISSING:
                    _check(name, new, rule)
                    _put(own, name, kept_secrets(new, saved, rule))
            return {**data, "items": {**items, owner: own}}

        return self._answer(self.store.update(change, expect_rev=expect_rev))

    def server_config(self) -> Config:
        """The configuration with the web server's own saved settings over it."""
        saved = _items(self.store.read(), "web")
        properties = self._schemas().get("web", {})
        over: dict[str, Any] = {}
        for name in BASE_WRITABLE["web"]:
            value = _walk(saved, name)
            if value is MISSING or name not in properties:
                continue
            try:
                _check(name, value, properties[name])
            except Refused:
                continue  # edited by hand: the configuration stays in force
            _put(over, name, value)
        return Config(merge(self.config, over), self.config.files)


def _items(data: Mapping[str, Any], owner: str) -> dict[str, Any]:
    items = data.get("items")
    found = items.get(owner) if isinstance(items, dict) else None
    return found if isinstance(found, dict) else {}


def _walk(tables: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        if not isinstance(tables, Mapping) or part not in tables:
            return MISSING
        tables = tables[part]
    return tables


def _put(tables: dict[str, Any], dotted: str, value: Any) -> None:
    *path, last = dotted.split(".")
    for part in path:
        if not isinstance(tables.get(part), dict):
            tables[part] = {}
        tables = tables[part]
    tables[last] = value


def masked(values: Mapping[str, Any], properties: Mapping[str, Any]) -> dict[str, Any]:
    """Values by property name as a page may see them: a set secret as `true`, an empty one left
    out, also inside objects. The fixture backend answers with this too."""
    shown = {}
    for name, value in values.items():
        answer = _masked(value, properties.get(name, {}))
        if answer is not MISSING:
            shown[name] = answer
    return shown


def kept_secrets(value: Any, old: Any, rule: Mapping[str, Any]) -> Any:
    """What a save stores: an object sent back without its secrets keeps the saved ones."""
    return _keep_secrets(value, old, rule)


def _masked(value: Any, rule: Mapping[str, Any]) -> Any:
    if rule.get("x-secret"):
        return True if value else MISSING
    if isinstance(value, Mapping) and "properties" in rule:
        inner = {key: _masked(item, rule["properties"].get(key, {})) for key, item in value.items()}
        return {key: item for key, item in inner.items() if item is not MISSING}
    if isinstance(value, list) and "items" in rule:
        return [m for item in value if (m := _masked(item, rule["items"])) is not MISSING]
    return value


def _keep_secrets(value: Any, old: Any, rule: Mapping[str, Any]) -> Any:
    """The page never holds a secret, so an object it sends back lacks the ones it kept."""
    if not isinstance(value, Mapping) or not isinstance(old, Mapping):
        return value
    out = dict(value)
    for key, inner in rule.get("properties", {}).items():
        if key in out:
            out[key] = _keep_secrets(out[key], old.get(key), inner)
        elif key in old and (inner.get("x-secret") or "properties" in inner):
            out[key] = old[key]
    return out


def _check(name: str, value: Any, rule: Mapping[str, Any], depth: int = 0) -> None:
    """The parts of a JSON schema the settings form uses. No message repeats the value."""
    if depth > DEPTH:
        raise _bad(f"{name} is nested too deep")
    kind = rule.get("type")
    wanted = TYPES.get(kind)
    if value is None or (
        wanted
        and (not isinstance(value, wanted) or (isinstance(value, bool) and bool not in wanted))
    ):
        raise _bad(f"{name} must be of type {kind}" if kind else f"{name} has no value")
    if isinstance(value, float) and not math.isfinite(value):
        raise _bad(f"{name} must be a finite number")
    if "enum" in rule and value not in rule["enum"]:
        raise _bad(f"{name} must be one of {', '.join(map(str, rule['enum']))}")
    bounded = "minimum" in rule or "maximum" in rule
    if bounded and (isinstance(value, bool) or not isinstance(value, (int, float))):
        raise _bad(f"{name} must be a number")
    if "minimum" in rule and value < rule["minimum"]:
        raise _bad(f"{name} must be at least {rule['minimum']}")
    if "maximum" in rule and value > rule["maximum"]:
        raise _bad(f"{name} must be at most {rule['maximum']}")
    if "maxLength" in rule and isinstance(value, str) and len(value) > rule["maxLength"]:
        raise _bad(f"{name} is longer than {rule['maxLength']} characters")
    _check_inside(name, value, rule, depth)


def _check_inside(name: str, value: Any, rule: Mapping[str, Any], depth: int) -> None:
    pairs: Iterable[tuple[str, Any, Mapping[str, Any]]] = ()
    if isinstance(value, Mapping):
        properties = rule.get("properties")
        if properties is not None and set(value) - set(properties):
            raise _bad(f"{name} has an unknown setting")
        pairs = [(f"{name}.{k}", v, (properties or {}).get(k, {})) for k, v in value.items()]
    elif isinstance(value, (list, tuple)):
        pairs = [(name, item, rule.get("items", {})) for item in value]
    for inner_name, item, inner in pairs:
        _check(inner_name, item, inner, depth + 1)
