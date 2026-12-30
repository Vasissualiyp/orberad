"""The sample extension in `tests/sample_ext/` uses only public points: fed in like any plugin,
it extends the program, and without it nothing of it remains."""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from agentctl_core import builtin
from agentctl_core.harness import registry
from agentctl_core.kernel.boot import Booted, boot
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.paths import Paths
from agentctl_core.mcp.identity import Caller
from agentctl_core.model.types import Actor
from agentctl_core.testing.web import ServerProcess, pair
from agentctl_core.tmux.server import default_server

TESTS = Path(__file__).resolve().parent.parent
ENTRIES = ("sample_ext.a:CONTRIBUTOR", "sample_ext.b:CONTRIBUTOR")


@pytest.fixture(autouse=True)
def importable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(TESTS))
    monkeypatch.setattr(registry, "_installed", {})


def booted(*, extra: Sequence[Any] = (), config: dict | None = None, env: dict | None = None):
    made = Config(config)
    contributors = builtin.contributors(config=made, env=env or {}, extra=extra)
    return boot(
        contributors, paths=Paths.from_env(), config=made, disabled=builtin.disabled_owners(made)
    )


def sample(letter: str) -> Any:
    return importlib.import_module(f"sample_ext.{letter}").CONTRIBUTOR


def shape(found: Booted) -> dict[str, list]:
    """What the registry holds, without the objects that differ from boot to boot."""
    items = found.points.items
    return {
        "routes": [(r.method, r.path, r.policy.role) for r in items("core.routes")],
        "fields": [f.id for f in items("core.card_fields")],
        "commands": [(c.name, c.target) for c in items("core.cli")],
        "tools": [t.name for t in items("core.mcp_tools")],
        "assets": [(a.owner, a.surface, a.entries) for a in items("core.assets")],
        "greetings": [(g.id, g.text) for g in items("sample-a.greetings")]
        if "sample-a.greetings" in found.points.defined()
        else [],
    }


def report(found: Booted) -> dict[str, tuple[str, str]]:
    return {e.id: (e.status, e.reason) for e in found.report}


def greet(found: Booted, name: str) -> str:
    return found.services.require("sample-a.greeter", ">=1,<2").greet(name)


def test_the_order_of_the_entries_does_not_matter() -> None:
    forward = booted(extra=[sample("a"), sample("b")])
    backward = booted(extra=[sample("b"), sample("a")])
    assert shape(forward) == shape(backward)
    assert report(forward) == report(backward)
    assert {status for status, _ in report(forward).values()} == {"ok"}
    found = shape(forward)
    assert ("GET", "/api/x/sample-a/hello", "viewer") in found["routes"]
    assert found["fields"] == ["sample-b"]
    assert [t for t in found["tools"] if t.startswith("sample-")] == ["sample-b_echo"]
    assert ("sample-b", "sample_ext.b:Command") in found["commands"]
    assert {"sample-a", "sample-b"} <= {owner for owner, _, _ in found["assets"]}
    assert greet(forward, "alice") == "hello from a, hello from b, alice"


def test_the_extension_of_an_extension_reaches_its_service() -> None:
    found = booted(extra=[sample("a"), sample("b")])
    tool = next(t for t in found.points.items("core.mcp_tools") if t.name == "sample-b_echo")
    answer = tool.handler({"text": "ping"}, Caller(Actor("mcp"), None, None))
    assert answer == {"text": "ping", "greeting": "hello from a, hello from b, mcp"}
    (card_field,) = found.points.items("core.card_fields")
    assert card_field.fn(type("Record", (), {"task": "abc"})()) == {"chars": 3}


def test_the_bundles_hold_their_entry_modules() -> None:
    found = booted(extra=[sample("a"), sample("b")])
    mine = [a for a in found.points.items("core.assets") if a.owner.startswith("sample-")]
    assert len(mine) == 2
    for bundle in mine:
        assert all(Path(bundle.directory, entry).is_file() for entry in bundle.entries)


def test_without_the_entries_nothing_of_it_is_there() -> None:
    found = shape(booted())
    assert "sample" not in json.dumps(found)
    assert booted().services.get("sample-a.greeter") is None


def test_the_environment_and_the_config_feed_it_alike() -> None:
    by_env = booted(env={"ACTL_CONTRIB": ",".join(ENTRIES)})
    by_config = booted(config={"plugins": {"extra": list(ENTRIES)}})
    assert shape(by_env) == shape(by_config) and report(by_env) == report(by_config)
    assert greet(by_env, "x") == "hello from a, hello from b, x"


def test_a_disabled_owner_takes_its_extenders_along() -> None:
    config = {"plugins": {"extra": list(ENTRIES), "disabled": ["sample-a"]}}
    found = booted(config=config)
    assert report(found)["sample-a"] == ("skipped", "disabled in config")
    assert report(found)["sample-b"] == ("skipped", "requires sample-a, which is disabled")
    assert shape(found) == shape(booted())


def test_a_failing_extension_takes_its_extenders_along() -> None:
    def fail(api: Any) -> None:
        raise RuntimeError("deliberately broken")

    broken = type(sample("a"))()
    broken.register = fail
    found = booted(extra=[broken, sample("b")])
    assert report(found)["sample-a"] == ("failed", "deliberately broken")
    assert report(found)["sample-b"] == ("skipped", "requires sample-a, which failed")
    assert shape(found) == shape(booted())


def test_an_entry_that_does_not_import_is_reported_and_the_rest_starts() -> None:
    found = booted(env={"ACTL_CONTRIB": f"sample_ext.nothing:X,{','.join(ENTRIES)}"})
    status, reason = report(found)["sample_ext.nothing:X"]
    assert status == "failed" and "sample_ext.nothing" in reason
    assert greet(found, "x") == "hello from a, hello from b, x"


# --- the program as a process ----------------------------------------------------------------


def environment(**values: str) -> dict[str, str]:
    path = os.pathsep.join(filter(None, [str(TESTS), os.environ.get("PYTHONPATH")]))
    return {**os.environ, "PYTHONPATH": path, **values}


def actl(*argv: str, env: dict[str, str], expect: int = 0) -> str:
    done = subprocess.run(
        [sys.executable, "-P", "-m", "agentctl_core", *argv],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == expect, done.stdout + done.stderr
    return done.stdout


def test_its_command_exists_only_with_it() -> None:
    with_it = environment(ACTL_CONTRIB=",".join(ENTRIES))
    said = actl("sample-b", "hello", "alice", "--json", env=with_it)
    assert json.loads(said) == {"text": "hello from a, hello from b, alice"}
    assert actl("sample-b", "hello", "alice", env=with_it).endswith(", alice\n")
    actl("sample-b", "hello", "alice", env=environment(), expect=2)


def test_doctor_lists_why_it_did_not_start(real_tmux_bin: str) -> None:
    paths = Paths.from_env()
    paths.config_dir.mkdir(parents=True)
    paths.config_file.write_text('[plugins]\ndisabled = ["sample-a"]\n')
    env = environment(ACTL_CONTRIB=",".join(ENTRIES))
    said = json.loads(actl("doctor", "--json", env=env))
    reasons = {entry["id"]: entry["reason"] for entry in said["boot"]}
    assert reasons["sample-a"] == "disabled in config"
    assert reasons["sample-b"] == "requires sample-a, which is disabled"


# --- the running server ----------------------------------------------------------------------


@pytest.fixture(params=["fixture", "real"])
def flags(request: pytest.FixtureRequest) -> Iterator[tuple[str, ...]]:
    """The arguments of a server with agents to show: made-up ones, or one real fake agent."""
    if request.param == "fixture":
        yield ("--fixture", "--clock", "manual")
        return
    request.getfixturevalue("real_tmux_bin")
    folder = request.getfixturevalue("tmp_path")
    actl("new", "-k", "fake", "-C", str(folder), "count to three", env=environment())
    yield ()
    default_server(Paths.from_env()).kill_server()


def ask_the_server(flags: Sequence[str], env: dict[str, str]) -> tuple[Any, dict, list[str]]:
    """Start a server; (the hello reply, the fleet, the ids of its boot report)."""
    with ServerProcess(*flags, env=env) as server:
        browser = pair(server.url, server.pair_link)
        hello = browser.get("/api/x/sample-a/hello?name=alice")
        fleet = browser.get("/api/fleet").json()
        running = json.loads((Paths.from_env().state_dir / "web.json").read_text())
    return hello, fleet, [entry["id"] for entry in running["boot"]]


def marked(fleet: dict) -> set[bool]:
    return {"sample-b" in card["x"] for card in fleet["cards"]}


@pytest.mark.parametrize("by", ["environment", "config"])
def test_the_server_serves_the_extension(by: str, flags: Sequence[str]) -> None:
    env = environment(ACTL_CONTRIB=",".join(ENTRIES))
    if by == "config":
        env = environment()
        paths = Paths.from_env()
        paths.config_dir.mkdir(parents=True)
        paths.config_file.write_text(f"[plugins]\nextra = {json.dumps(list(ENTRIES))}\n")
    hello, fleet, booted_ids = ask_the_server(flags, env)
    assert hello.status == 200
    assert hello.json() == {"text": "hello from a, hello from b, alice"}
    assert marked(fleet) == {True}
    assert {"sample-a", "sample-b"} <= set(booted_ids)


def test_the_server_without_the_extension_has_none_of_it(flags: Sequence[str]) -> None:
    hello, fleet, booted_ids = ask_the_server(flags, environment())
    assert hello.status == 404
    assert marked(fleet) == {False}
    assert not {"sample-a", "sample-b"} & set(booted_ids)
