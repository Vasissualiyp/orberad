"""The contributor list, the program entry and the installation of contributed harnesses."""

from __future__ import annotations

import importlib
import importlib.util
import json
import subprocess
import sys
import types
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from agentctl_core import builtin, entry
from agentctl_core.harness import registry
from agentctl_core.kernel.boot import Booted, boot
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import ConfigError, HarnessError
from agentctl_core.kernel.paths import Paths

# (module, class, id, owner) in the order of the contract
TABLE = [
    ("kernel.corepoints", "CorePoints", "core.points", "core"),
    ("harness.contrib", "Harnesses", "core.harnesses", "core"),
    ("hosts.contrib", "Hosts", "core.hosts", "core"),
    ("groups.contrib", "Groups", "core.groups", "core"),
    ("mcp.contrib", "Mcp", "core.mcp", "core"),
    ("auth.contrib", "Auth", "core.auth", "core"),
    ("cli.contrib", "Commands", "core.cli", "core"),
    ("timeline.contrib", "Timeline", "core.timeline", "core"),
    ("notify.contrib", "Notify", "core.notify", "core"),
    ("workspaces.contrib", "Workspaces", "core.workspaces", "core"),
    ("web.contrib", "WebCore", "core.web", "core"),
    ("web.routes.contrib", "ApiRoutes", "core.api", "core"),
    ("web.notes", "NotifyWeb", "core.notify-web", "core"),
    ("web.pages", "Pages", "core.pages", "core"),
    ("agents.contrib", "AgentsCore", "core.agents", "core"),
    ("web.fleetbackend", "RealFleetBackend", "core.backend", "core"),
    ("plugins.contrib", "PluginsCore", "core.plugins", "core"),
]
FIXTURE_ROW = ("web.fixture", "Fixture", "fixture", "fixture")


def stand_in(module: str, name: str, ident: str, owner: str) -> types.ModuleType:
    """A module with an empty contributor, for the parts that are not written yet."""

    def init(self: Any, **kwargs: Any) -> None:
        self.kwargs = kwargs

    body = {"id": ident, "owner": owner, "__init__": init, "register": lambda self, api: None}
    made = types.ModuleType(module)
    setattr(made, name, type(name, (), body))
    return made


@pytest.fixture(autouse=True)
def parts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Real contributor classes where they exist, stand-ins elsewhere."""
    for module, name, ident, owner in [*TABLE, FIXTURE_ROW]:
        full = f"agentctl_core.{module}"
        exists = importlib.util.find_spec(full) is not None
        if not exists or not hasattr(importlib.import_module(full), name):
            monkeypatch.setitem(sys.modules, full, stand_in(full, name, ident, owner))
    monkeypatch.setattr(registry, "_installed", {})


@pytest.fixture
def plugins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    (tmp_path / "sample_entries.py").write_text(
        "class P:\n"
        "    def __init__(self, id='p', owner='p'): self.id, self.owner = id, owner\n"
        "    def register(self, api): pass\n"
        "one = P('one', 'one')\n"
        "two = [P('two-a', 'two'), P('two-b', 'two')]\n"
        "def factory(): return (P('made', 'made'),)\n"
        "Klass = lambda: P('called', 'called')\n"
        "class Cls(P):\n"
        "    def __init__(self): super().__init__('cls', 'cls')\n"
        "stolen = P('mine', 'core')\n"
        "mixed = [P('ok-item', 'ok'), 7, P('x', 'Bad Owner')]\n"
        "class Odd(P):\n"
        "    requires = 'one'\n"
        "odd = Odd('odd', 'odd')\n"
        "class Raises:\n"
        "    @property\n"
        "    def id(self): raise RuntimeError('no id')\n"
        "raises = Raises()\n"
        "def explode(): raise RuntimeError('factory broke')\n"
    )
    (tmp_path / "sample_unimportable.py").write_text("raise RuntimeError('cannot load me')\n")
    (tmp_path / "sample_exits.py").write_text("raise SystemExit(3)\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    yield "sample_entries"
    for name in ("sample_entries", "sample_unimportable", "sample_exits"):
        sys.modules.pop(name, None)


def ids(found: Sequence[Any]) -> list[str]:
    return [c.id for c in found]


def extras(found: Sequence[Any]) -> list[Any]:
    return list(found[len(TABLE) :])


def make(**kwargs: Any) -> list[Any]:
    kwargs.setdefault("config", Config())
    kwargs.setdefault("env", {})
    return builtin.contributors(**kwargs)


def boot_report(found: Sequence[Any]) -> dict[str, tuple[str, str, str]]:
    """Boot only core.points and the extra contributors."""
    chosen = [found[0], *extras(found)]
    booted = boot(chosen, paths=Paths.from_env(), config=Config())
    return {e.id: (e.owner, e.status, e.reason) for e in booted.report[1:]}


def test_built_ins_in_order_with_unique_ids() -> None:
    found = make()
    assert [(c.id, c.owner) for c in found] == [(row[2], row[3]) for row in TABLE]
    assert [type(c).__name__ for c in found] == [row[1] for row in TABLE]
    assert len(set(ids(found))) == len(found)


def test_the_fixture_takes_the_place_of_the_real_backend() -> None:
    found = make(backend="fixture")
    real = [i for i in ids(make()) if i not in ("core.agents", "core.backend")]
    assert [i for i in ids(found) if i != "fixture"] == real
    assert (found[-2].id, found[-2].owner) == ("fixture", "fixture")
    with pytest.raises(ValueError):
        make(backend="other")


def test_the_fixture_arguments_are_passed_on(monkeypatch: pytest.MonkeyPatch) -> None:
    full = "agentctl_core.web.fixture"
    monkeypatch.setitem(sys.modules, full, stand_in(full, "Fixture", "fixture", "fixture"))
    found = make(backend="fixture", fixture={"seed": 3, "clock": "manual", "speed": 2.0})
    assert found[-2].kwargs == {"seed": 3, "clock": "manual", "speed": 2.0}


def test_extras_come_from_objects_then_config_then_environment(plugins: str) -> None:
    config = Config({"plugins": {"extra": [f"{plugins}:two", f"{plugins}:factory"]}})
    env = {"ACTL_CONTRIB": f" {plugins}:Klass , ,{plugins}:Cls"}
    direct = stand_in("m", "D", "direct", "direct").D()
    found = make(config=config, env=env, extra=[direct])
    assert ids(extras(found)) == ["direct", "two-a", "two-b", "made", "called", "cls"]
    assert extras(found)[0] is direct
    assert {status for _, status, _ in boot_report(found).values()} == {"ok"}


def test_no_extras_without_config_or_environment() -> None:
    assert extras(make(env={"ACTL_CONTRIB": ""})) == []


@pytest.mark.parametrize(
    ("entry_", "reason"),
    [
        ("sample_entries:missing", "cannot import"),
        ("no_such_module_x:one", "no_such_module_x"),
        ("sample_unimportable:one", "cannot load me"),
        ("sample_exits:one", "3"),
        ("nocolon", "module:attr"),
        ("sample_entries:explode", "factory broke"),
        ("sample_entries:raises", "no id"),
        ("sample_entries:stolen", "extra contributors may not use owner core"),
        ("sample_entries:odd", "requires must be"),
    ],
)
def test_a_bad_entry_is_a_failed_boot_entry(plugins: str, entry_: str, reason: str) -> None:
    found = make(env={"ACTL_CONTRIB": f"{entry_},{plugins}:one"})
    report = boot_report(found)
    owner, status, text = report[entry_]
    assert (owner, status) == ("unknown", "failed") and reason in text
    assert report["one"] == ("one", "ok", "")


def test_one_bad_item_of_a_list_leaves_the_others(plugins: str) -> None:
    report = boot_report(make(env={"ACTL_CONTRIB": f"{plugins}:mixed"}))
    assert report["ok-item"][1] == "ok"
    assert "not a contributor" in report[f"{plugins}:mixed#2"][2]
    assert "not a plugin id" in report[f"{plugins}:mixed#3"][2]


def test_a_python_extra_may_not_be_core() -> None:
    thief = stand_in("m", "T", "thief", "core").T()
    report = boot_report(make(extra=[thief, object()]))
    owner, status, reason = report["thief"]
    assert (owner, status) == ("unknown", "failed") and "may not use owner core" in reason
    assert report["object"][1] == "failed"


@pytest.mark.parametrize("key", ["extra", "disabled"])
def test_plugin_lists_in_config_must_be_arrays_of_strings(key: str) -> None:
    for value in ("sample", [1], {"a": "b"}):
        config = Config({"plugins": {key: value}})
        with pytest.raises(ConfigError, match=f"plugins.{key}"):
            make(config=config) if key == "extra" else builtin.disabled_owners(config)


def test_disabled_owners() -> None:
    assert builtin.disabled_owners(Config()) == ()
    config = Config({"plugins": {"disabled": ["a", "b"]}})
    assert builtin.disabled_owners(config) == ("a", "b")


def test_light_contributors_import_no_third_party_module() -> None:
    code = (
        "import sys; from agentctl_core import builtin; "
        "from agentctl_core.kernel.config import Config; "
        "builtin.light_contributors(config=Config({}, ()), env={}); "
        "bad = [m for m in ('starlette', 'uvicorn', 'cryptography', 'fido2', 'segno', "
        "'textual') if m in sys.modules]; print(bad)"
    )
    out = subprocess.run(
        [sys.executable, "-P", "-c", code], capture_output=True, text=True, check=True
    ).stdout
    assert out.strip() == "[]"


# --- harness installation -------------------------------------------------------------------


def test_the_built_in_harness_objects_may_be_installed_again() -> None:
    own = [registry.get("claude"), registry.get("fake")]
    registry.install(own)
    registry.install(own)
    assert registry.kinds() == ("claude", "fake", "codex", "opencode")


def test_the_same_installed_object_may_be_installed_again() -> None:
    extra = types.SimpleNamespace(id="other")
    registry.install([extra, extra])
    registry.install([registry.get("claude"), extra])
    assert registry.kinds() == ("claude", "fake", "codex", "opencode", "other")
    for kind in ("claude", "other"):
        with pytest.raises(HarnessError):
            registry.install([types.SimpleNamespace(id="new"), types.SimpleNamespace(id=kind)])
    assert registry.kinds() == ("claude", "fake", "codex", "opencode", "other")


# --- the program entry ----------------------------------------------------------------------


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    """Stand-ins for the command line's two entry points; records what reaches them."""
    seen: list[tuple[str, Any]] = []

    def run(argv: list[str], booted: Booted) -> int:
        seen.append(("run", (argv, booted)))
        return 7

    def version(*, as_json: bool) -> int:
        seen.append(("version", as_json))
        return 0

    for name, attributes in (("main", {"run": run}), ("version", {"run": version})):
        made = types.ModuleType(f"agentctl_core.cli.{name}")
        made.__dict__.update(attributes)
        monkeypatch.setitem(sys.modules, made.__name__, made)
        package = importlib.import_module("agentctl_core.cli")
        monkeypatch.setattr(package, name, made, raising=False)
    return seen


def only_points(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Boot core.points alone, and record how the list was asked for."""
    asked: list[dict[str, Any]] = []
    real = builtin.contributors

    def contributors(**kwargs: Any) -> list[Any]:
        asked.append(kwargs)
        found = real(**kwargs)
        return [found[0], *extras(found)]

    monkeypatch.setattr(builtin, "contributors", contributors)
    return asked


def test_a_command_boots_and_reaches_the_command_line(
    cli: list, monkeypatch: pytest.MonkeyPatch, isolated: Path, plugins: str
) -> None:
    asked = only_points(monkeypatch)
    (isolated / "config").mkdir(parents=True)
    (isolated / "config" / "config.toml").write_text('[plugins]\ndisabled = ["one"]\n')
    monkeypatch.setenv("ACTL_CONTRIB", f"{plugins}:one")
    assert entry.main(["ls", "--json"]) == 7
    ((_, (argv, booted)),) = cli
    assert argv == ["ls", "--json"] and asked[0]["env"]["ACTL_CONTRIB"]
    assert [(e.id, e.reason) for e in booted.report[1:]] == [("one", "disabled in config")]


@pytest.mark.parametrize("argv", [["--version"], ["--json", "--version"]])
def test_the_version_boots_nothing(cli: list, monkeypatch: Any, argv: list[str]) -> None:
    monkeypatch.setattr(builtin, "contributors", lambda **kwargs: pytest.fail("booted"))
    assert entry.main(argv) == 0
    assert cli == [("version", "--json" in argv)]


def test_version_as_an_argument_of_a_command_is_left_alone(
    cli: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    only_points(monkeypatch)
    assert entry.main(["send", "ref", "--", "--version"]) == 7
    assert cli[0][0] == "run"


def test_the_hook_boots_nothing_and_ignores_a_broken_config(
    monkeypatch: pytest.MonkeyPatch, isolated: Path
) -> None:
    (isolated / "config").mkdir(parents=True)
    (isolated / "config" / "config.toml").write_text("not [ toml")
    monkeypatch.setattr(builtin, "contributors", lambda **kwargs: pytest.fail("booted"))
    assert entry.main(["hook", "claude", "Stop"]) == 0


@pytest.mark.parametrize("as_json", [False, True])
def test_a_broken_config_is_one_line_and_exit_2(
    isolated: Path, capsys: pytest.CaptureFixture, as_json: bool
) -> None:
    (isolated / "config").mkdir(parents=True)
    (isolated / "config" / "config.toml").write_text("not [ toml")
    assert entry.main(["ls", "--json"] if as_json else ["ls"]) == 2
    out, err = capsys.readouterr()
    assert out == "" and err.count("\n") == 1 and "config.toml" in err
    if as_json:
        assert json.loads(err)["code"] == "config"
    else:
        assert err.startswith("actl: ")


CHATTY = """
import subprocess, sys
from agentctl_core import entry
from agentctl_core.hosts import node
from agentctl_core.mcp import server

def chatty(*streams):
    print("chatter from a plugin")
    subprocess.run(["echo", "chatter from a program"], check=True)
    streams[-1].write(b"the protocol\\n")
    return 0

node.serve = server.main = chatty
sys.exit(entry.main(sys.argv[1:]))
"""


@pytest.mark.parametrize("argv", [["mcp"], ["node", "call", "info"]])
def test_only_the_protocol_reaches_stdout(isolated: Path, argv: list[str]) -> None:
    done = subprocess.run(
        [sys.executable, "-c", CHATTY, *argv], capture_output=True, timeout=30, check=True
    )
    assert done.stdout == b"the protocol\n"
    assert b"chatter from a plugin" in done.stderr and b"chatter from a program" in done.stderr
