"""The declared types can be built, survive the codec and match docs/interfaces.md."""

from __future__ import annotations

import ast
import collections.abc
import dataclasses
import re
import types
import typing
from pathlib import Path
from typing import Any

import pytest

from agentctl_core import INTERFACE_VERSION
from agentctl_core.auth import types as auth_types
from agentctl_core.harness.base import CAPS, Harness
from agentctl_core.kernel import contrib, errors
from agentctl_core.kernel import types as kernel_types
from agentctl_core.model import actions, agent, fleet, history, lifecycle, turns
from agentctl_core.model import types as model_types
from agentctl_core.model.codec import from_dict, to_dict
from agentctl_core.web import backend as web_backend

ROOT = Path(__file__).resolve().parent.parent
MODEL_MODULES = (kernel_types, agent, turns, actions, fleet, history, lifecycle)
DOC = (ROOT / "docs" / "interfaces.md").read_text(encoding="utf-8")


def dataclasses_of(module: types.ModuleType) -> list[type]:
    return [
        obj
        for obj in vars(module).values()
        if isinstance(obj, type)
        and dataclasses.is_dataclass(obj)
        and obj.__module__ == module.__name__
    ]


def sample(hint: Any) -> Any:
    """A value for a required field, derived from its type hint."""
    origin, args = typing.get_origin(hint), typing.get_args(hint)
    if hint is Any:
        return "any"
    if hint in (str, int, float, bool):
        return {str: "text", int: 1, float: 1.5, bool: True}[hint]
    if origin in (typing.Union, types.UnionType):
        return sample(next(a for a in args if a is not type(None)))
    if origin is collections.abc.Callable:
        return lambda *a, **k: None
    if origin is tuple:
        if args[-1] is Ellipsis:
            return (sample(args[0]),)
        return tuple(sample(a) for a in args)
    if origin is list:
        return [sample(args[0])]
    if origin in (dict, collections.abc.Mapping):
        return {"k": sample(args[1])}
    if dataclasses.is_dataclass(hint):
        return build(hint)
    raise AssertionError(f"no sample for {hint}")


def build(cls: type) -> Any:
    hints = typing.get_type_hints(cls)
    required = [
        f.name
        for f in dataclasses.fields(cls)
        if f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING
    ]
    return cls(**{name: sample(hints[name]) for name in required})


@pytest.mark.parametrize(
    "cls",
    [cls for module in (*MODEL_MODULES, auth_types, web_backend) for cls in dataclasses_of(module)],
    ids=lambda cls: cls.__name__,
)
def test_json_round_trip(cls: type) -> None:
    value = build(cls)
    assert from_dict(cls, to_dict(value)) == value


def test_model_types_reexports_every_declared_name() -> None:
    for module in MODEL_MODULES:
        path = Path(module.__file__).relative_to(ROOT).as_posix()
        names = declared_names(declarations()[path])
        assert names, path
        for name in names:
            assert name in model_types.__all__, name
            assert getattr(model_types, name) is getattr(module, name), name


@pytest.mark.parametrize("cls", dataclasses_of(contrib), ids=lambda cls: cls.__name__)
def test_contribution_types_can_be_built(cls: type) -> None:
    assert isinstance(build(cls), cls)


def test_names_are_unique() -> None:
    for names in (
        model_types.STATES,
        model_types.USER_FIELDS,
        model_types.STORE_FIELDS,
        [point[0] for point in contrib.CORE_POINTS],
    ):
        assert len(set(names)) == len(names)


def test_field_lists_name_real_fields() -> None:
    declared = {f.name for f in dataclasses.fields(model_types.Agent)}
    assert set(model_types.USER_FIELDS) | set(model_types.STORE_FIELDS) <= declared


def test_point_keys_name_real_fields() -> None:
    for name, item_type, key in contrib.CORE_POINTS:
        assert name.startswith("core.")
        if item_type is None:
            continue
        declared = {f.name for f in dataclasses.fields(item_type)}
        assert set((key,) if isinstance(key, str) else key or ()) <= declared, name


def test_refusal_codes_map_to_status_and_exit_code() -> None:
    assert errors.REFUSED_CODES
    for code, pair in errors.REFUSED_CODES.items():
        assert len(pair) == 2 and all(type(n) is int for n in pair), code


def test_errors_carry_their_details() -> None:
    refused = errors.Refused("stale", "moved on", state="done")
    assert (refused.code, str(refused), refused.extra) == ("stale", "moved on", {"state": "done"})
    assert str(errors.ConfigError("c.toml", None, "bad")) == "c.toml:?: bad"
    assert str(errors.Denied("bad_code")) == "not allowed"
    assert errors.RateLimited(3).retry_after == 3
    assert errors.Conflict(4).current == 4
    assert errors.Ambiguous("two", ("a", "b")).candidates == ("a", "b")


def test_protocols() -> None:
    for protocol in (Harness, auth_types.LoginProvider, contrib.Contributor, contrib.Transport):
        assert getattr(protocol, "_is_protocol", False), protocol.__name__
    assert {"hooks", "submit"} <= CAPS


def test_interface_version_is_the_documented_one() -> None:
    assert f"Interface version **{INTERFACE_VERSION}**" in DOC


def declarations() -> dict[str, str]:
    """Path -> source of every `# file:` block of the contract, in document order."""
    found: dict[str, str] = {}
    pattern = re.compile(r"^```python\n# file: (\S+)([^\n]*)\n(.*?)^```$", re.M | re.S)
    for path, note, body in pattern.findall(DOC):
        if "[planned]" in note and not (ROOT / path).exists():
            continue
        found[path] = found.get(path, "") + body + "\n"
    return found


def declared_names(source: str) -> list[str]:
    """Classes and constants a block declares."""
    found = []
    for node in ast.parse(source).body:
        if isinstance(node, ast.ClassDef):
            found.append(node.name)
        elif isinstance(node, ast.Assign) and node.targets[0].id != "__all__":
            found.append(node.targets[0].id)
    return found


# Files whose functions have bodies: the contract declares their signatures.
SIGNATURES_ONLY = {"src/agentctl_core/web/http.py"}


def statements(source: str, *, bodies: bool = True) -> list[str]:
    """The code without comments, layout, docstring wrapping and import order."""
    tree = ast.parse(source)
    if not bodies:
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                node.body = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            node.value = " ".join(node.value.split())
    return [ast.dump(n) for n in tree.body if not is_import(n)]


def is_import(node: ast.stmt) -> bool:
    """An import, or a TYPE_CHECKING block that holds nothing else."""
    if isinstance(node, ast.If) and isinstance(node.test, ast.Name):
        return (
            node.test.id == "TYPE_CHECKING" and all(map(is_import, node.body)) and not node.orelse
        )
    return isinstance(node, (ast.Import, ast.ImportFrom))


@pytest.mark.parametrize("path", sorted(declarations()))
def test_declarations_match_the_contract(path: str) -> None:
    source = (ROOT / path).read_text(encoding="utf-8")
    bodies = path not in SIGNATURES_ONLY
    assert statements(source, bodies=bodies) == statements(declarations()[path], bodies=bodies)


def test_the_contract_declares_files() -> None:
    assert len(declarations()) >= 10
    assert set(declarations()) >= SIGNATURES_ONLY


@pytest.mark.parametrize(
    ("other", "same"),
    [
        ("def f(a: int) -> str: return str(a)", True),
        ("def f(a: str) -> str: ...", False),
        ("def f(a: int, b: int = 0) -> str: ...", False),
        ("def g(a: int) -> str: ...", False),
    ],
)
def test_comparing_signatures_only(other: str, same: bool) -> None:
    declared = statements("def f(a: int) -> str: ...", bodies=False)
    assert (statements(other, bodies=False) == declared) is same
