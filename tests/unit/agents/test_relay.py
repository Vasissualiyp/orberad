"""Whether a request of another machine that says a person sent it is believed: the states, the
setting, the node's rule, what a refusal says and what `actl doctor` shows."""

from __future__ import annotations

import io
import json
import tomllib
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import agentctl_core
from agentctl_core.agents import rails, records
from agentctl_core.cli import exposure
from agentctl_core.hosts import node, ops, protocol, setup
from agentctl_core.kernel import config
from agentctl_core.kernel.contrib import NodeOp
from agentctl_core.kernel.errors import ConfigError, NotFound, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.model.types import Agent
from agentctl_core.testing import fakessh, plugins
from agentctl_core.testing.agents import make_context
from agentctl_core.web.settingsfile import SettingsFile

from .test_taps import SSH, fake_proc

NOT_SSH = ["no_proc", "namespace", "agent", "sshd_user", "tailscale", "none"]
CLAIM = {"surface": "web", "human": True, "agent": None, "role": "owner"}


def chain(*steps: tuple[str, int]) -> list[tuple[int, str, int, int]]:
    """(name, uid) from the request upwards, the last one a child of init."""
    last = len(steps) - 1
    return [(10 + n, name, uid, 1 if n == last else 11 + n) for n, (name, uid) in enumerate(steps)]


@pytest.mark.parametrize(
    ("steps", "state"),
    [
        ([("sh", 1000), ("sshd", 0)], "ssh"),
        ([("sh", 1000), ("sshd-session", 1000), ("sshd-session", 0), ("sshd", 0)], "ssh"),
        ([("sh", 1000), ("sshd", 1000)], "sshd_user"),
        ([("sh", 1000), ("sshd-session", 1000), ("init", 0)], "sshd_user"),
        ([("sh", 1000), ("tailscaled", 0)], "tailscale"),
        ([("sh", 1000), ("tailscaled", 0), ("sshd", 0)], "ssh"),
        ([("sh", 1000), ("tailscaled", 1000)], "none"),
        ([("sh", 1000), ("init", 0)], "none"),
        ([("sh", 1000), ("claude", 1000), ("sshd", 0)], "agent"),
        ([("sh", 1000)] * 30 + [("sshd", 0)], "none"),  # too far up to count as the way in
        ([("sh", 1000)] * 30 + [("codex", 1000)], "agent"),  # but an agent there is one
        ([("sh", 1000)] * 1100, "agent"),  # too long a chain to rule one out
    ],
)
def test_each_state_on_a_made_up_proc(tmp_path: Path, steps, state: str) -> None:
    proc = fake_proc(tmp_path, chain(*steps))
    assert rails.relay_state(10, proc=proc) == state
    assert rails.over_ssh(10, proc=proc) == (state == "ssh")


@pytest.mark.parametrize("title", ["sshd: alice@pts/0", "sshd-session: alice@notty"])
def test_a_process_title_of_sshd_is_no_harness(tmp_path: Path, title: str) -> None:
    proc = fake_proc(tmp_path, SSH)
    (proc / "11" / "cmdline").write_text(f"{title}\0")
    assert rails.relay_state(10, proc=proc) == "ssh"


def test_without_proc_and_in_a_user_namespace(tmp_path: Path) -> None:
    assert rails.relay_state(10, proc=tmp_path / "nothing") == "no_proc"
    assert rails.relay_state(10, proc=fake_proc(tmp_path / "a", SSH, "0 1000 1")) == "namespace"
    gone = fake_proc(tmp_path / "b", [(10, "sh", 1000, 99)])
    assert rails.relay_state(10, proc=gone) == "no_proc"  # what is above cannot be read


def setting(value: str = "true") -> None:
    path = Paths.from_env().config_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"[fleet]\naccept_relayed_people = {value}\n")


@pytest.mark.parametrize("state", ["ssh", *NOT_SSH])
def test_what_each_state_means_with_the_setting_off_and_on(state: str) -> None:
    assert rails.believed(state) == (state == "ssh")
    setting()
    assert rails.believed(state) == (state != "agent")


def test_the_setting_is_true_or_false() -> None:
    setting('"yes"')
    with pytest.raises(ConfigError, match="accept_relayed_people"):
        config.load(Paths.from_env())


def test_settings_json_has_no_say() -> None:
    paths = Paths.from_env()
    paths.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    named = {"accept_relayed_people": True, "fleet.accept_relayed_people": True}
    items = {owner: {"fleet": named, **named} for owner in ("fleet", "web", "agents", "core")}
    (paths.state_dir / "settings.json").write_text(json.dumps({"v": 1, "rev": 1, "items": items}))
    assert not rails.accepts_relayed() and not rails.believed("none")


def test_the_web_page_cannot_name_it() -> None:
    """What `POST /api/settings` calls, with every schema the program has."""
    booted = plugins.boot_with(())
    settings = SettingsFile(booted.paths, config.load(booted.paths), booted.points)
    person = SimpleNamespace(agent=None, surface="web", role="owner")
    owners = list(settings._schemas())
    assert owners
    for owner in owners:
        for name in ("accept_relayed_people", "fleet", "fleet.accept_relayed_people"):
            with pytest.raises(Refused, match="unknown setting"):
                settings.save(owner, {name: True}, None, person)
    with pytest.raises(NotFound):
        settings.save("fleet", {"accept_relayed_people": True}, None, person)


def test_no_schema_names_it() -> None:
    root = Path(agentctl_core.__file__).parent
    naming = {p.relative_to(root).as_posix() for p in root.rglob("*") if _names_it(p)}
    assert naming <= {"agents/rails.py", "kernel/config.py", "cli/exposure.py"}


def _names_it(path: Path) -> bool:
    if path.suffix not in (".py", ".js", ".json", ".toml") or "testing" in path.parts:
        return False
    return "accept_relayed_people" in path.read_text(encoding="utf-8")


@pytest.fixture
def world(tmp_path: Path):
    restore = records.use(make_context(tmp_path))
    node.register(
        [
            NodeOp("x.who", lambda p: protocol.actor_to(protocol.actor_from(p))),
            NodeOp("x.raw", lambda p: {"actor": p["actor"]}),
            NodeOp("x.person", _person),
            NodeOp("x.other", _other),
            NodeOp("x.check", _by_agent),
            NodeOp("x.ssh", lambda p: {"why": ops.SSH_CHECK.get()()}),
        ]
    )
    yield
    node.register([])
    restore()


def _person(payload):
    if not rails.person(protocol.actor_from(payload)):
        raise Refused("human_only", "only a person can do this")
    return {}


def _other(payload):
    raise Refused("busy", "not now")


def served(
    op: str, state: str, actor: dict = CLAIM, inside: str | None = None, **payload: str
) -> dict:
    out = io.BytesIO()
    body = protocol.request(op, {**payload, "actor": actor}, sender="box2")
    node.serve([op], io.BytesIO(body), out, inside=lambda: inside, relay=lambda: state)
    return json.loads(out.getvalue().decode().split(" ", 2)[2])


@pytest.mark.parametrize("state", NOT_SSH)
def test_a_person_of_another_machine_is_none_before_any_op(world, state: str) -> None:
    assert served("x.who", state)["result"]["human"] is False
    # also for an op that reads the payload itself; nothing else of the actor changes
    assert served("x.raw", state)["result"]["actor"] == {**CLAIM, "human": False}
    error = served("x.person", state)["error"]
    assert (error["code"], error["extra"]) == ("human_only", {"relay": state})
    assert error["text"] == rails.relay_refusal("box1", state)
    assert served("x.other", state)["error"]["text"] == "not now"
    assert served("x.ssh", state)["result"]["why"] == rails.relay_refusal("box1", state)


def test_who_came_over_ssh_stays_a_person(world) -> None:
    assert served("x.who", "ssh")["result"]["human"] is True
    assert served("x.person", "ssh")["ok"]
    assert served("x.ssh", "ssh")["result"]["why"] == ""


def test_with_the_setting_an_agent_stays_an_agent(world) -> None:
    setting()
    assert served("x.who", "none")["result"]["human"] is True
    assert served("x.ssh", "tailscale")["result"]["why"] == ""
    assert served("x.who", "agent")["result"]["human"] is False
    found = served("x.who", "none", inside="box1/memory-1")["result"]
    assert (found["human"], found["agent"]) == (False, "box1/memory-1")
    error = served("x.person", "none", inside="box1/memory-1")["error"]
    assert error["text"] == "only a person can do this"


@pytest.mark.parametrize("rows", ["results", "items"])
def test_each_agent_left_alone_says_why_too(world, rows: str) -> None:
    left = [
        {"code": "human_only", "why": "only a person can do this"},
        {"code": "alive", "why": "x"},
    ]
    node.register([NodeOp("x.many", lambda p: {rows: left})])
    found = served("x.many", "none")["result"][rows]
    assert [row["why"] for row in found] == [rails.relay_refusal("box1", "none"), "x"]


def test_who_never_said_person_keeps_the_bare_text(world) -> None:
    error = served("x.person", "none", {**CLAIM, "human": False})["error"]
    assert error["text"] == "only a person can do this" and error["extra"] == {}


SPAWNER = {"surface": "mcp", "human": False, "agent": "box2/claude-parent", "role": "owner"}


def _by_agent(payload):
    """What an agent may do only as the one that started another, or as itself."""
    rec = Agent("fake-a", "box1", "fake", spawned_by=SPAWNER["agent"], state=payload["state_of"])
    rails.check(protocol.actor_from(payload), payload["action"], rec, payload.get("since"))
    return {}


def by_agent(action: str, state: str, actor: dict = SPAWNER, **fields: str) -> dict:
    return served("x.check", state, actor, action=action, **{"state_of": "done", **fields})


BY_AGENT = [("kill", "done"), ("delete", "dead"), ("name", "done")]


@pytest.mark.parametrize("state", NOT_SSH)
@pytest.mark.parametrize(("action", "of"), BY_AGENT)
def test_a_stated_agent_is_not_believed_as_the_one_that_started_another(
    world, state: str, action: str, of: str
) -> None:
    error = by_agent(action, state, state_of=of)["error"]
    assert error["code"] == "inside_agent" and error["extra"]["relay"] == state
    assert error["text"] == rails.relay_refusal("box1", state, agent=True)
    assert "which agent sent this" in error["text"] and rails.RELAY_WHY[state] in error["text"]


@pytest.mark.parametrize(("action", "of"), BY_AGENT)
def test_a_stated_agent_is_believed_over_ssh_and_with_the_setting(
    world, action: str, of: str
) -> None:
    assert by_agent(action, "ssh", state_of=of)["ok"]
    setting()
    assert by_agent(action, "none", state_of=of)["ok"]
    assert not by_agent(action, "agent", state_of=of)["ok"]


def test_an_unseen_agent_is_an_unknown_one_and_nothing_else_changes(world) -> None:
    assert served("x.raw", "none", SPAWNER)["result"]["actor"] == {**SPAWNER, "agent": "unknown"}
    both = {**SPAWNER, "human": True}
    assert served("x.raw", "none", both)["result"]["actor"] == {**SPAWNER, "agent": "unknown"}
    # a "human" that is no true or false hides no agent
    odd = served("x.who", "none", {**SPAWNER, "human": "yes"})["result"]
    assert odd["agent"] in (None, "unknown") and odd["human"] is False
    for action in ("send", "mark", "read"):
        assert by_agent(action, "none")["ok"]
    # what no agent may do says so, and names no way out that would not help
    error = by_agent("answer", "none", since="t1")["error"]
    assert error["code"] == "inside_agent" and "relay" not in error["extra"]
    # an agent found here stays what it is, and a doubtful one can only look
    found = served("x.who", "none", SPAWNER, inside="box1/fake-b")["result"]
    assert found["agent"] == "box1/fake-b"
    assert served("x.who", "none", {**SPAWNER, "agent": "../x"})["result"]["role"] == "viewer"


def test_an_unseen_agent_has_the_reason_in_each_row(world) -> None:
    left = [{"code": "inside_agent", "why": "bare"}, {"code": "alive", "why": "x"}]
    node.register([NodeOp("x.many", lambda p: {"results": left})])
    found = served("x.many", "none", SPAWNER)["result"]["results"]
    assert [row["why"] for row in found] == [rails.relay_refusal("box1", "none", agent=True), "x"]


@pytest.mark.parametrize("state", NOT_SSH)
def test_the_text_of_each_state_names_the_way_out(state: str) -> None:
    said = rails.relay_refusal("box2", state)
    assert said.startswith("box2 cannot tell that a person sent this: ")
    assert rails.RELAY_WHY[state] in said and len(said) <= protocol.TEXT_MAX
    assert ("accept_relayed_people" in said) == (state != "agent")
    assert "/home" not in said


def doctor(monkeypatch: pytest.MonkeyPatch, state: str):
    monkeypatch.setattr(rails, "relay_state", lambda: state)
    return exposure.people(SimpleNamespace(config=config.load(Paths.from_env())))


@pytest.mark.parametrize("state", ["ssh", "none", "agent"])
def test_doctor_is_content(monkeypatch: pytest.MonkeyPatch, state: str) -> None:
    found = doctor(monkeypatch, state)
    assert found.status == "ok" and "root-owned sshd" in found.detail
    assert ("this was seen" in found.detail) == (state == "ssh")
    assert ("ssh box1 actl doctor" in found.detail) == (state != "ssh")


@pytest.mark.parametrize("state", ["no_proc", "namespace", "tailscale", "sshd_user"])
def test_doctor_warns_of_what_speaks_against_it(monkeypatch, state: str) -> None:
    found = doctor(monkeypatch, state)
    assert found.status == "warn" and rails.RELAY_WHY[state] in found.detail
    assert "accept_relayed_people" in found.fix
    assert ("through a root-owned sshd" in found.fix) == (state != "no_proc")


def test_doctor_warns_when_the_setting_is_on(monkeypatch) -> None:
    setting()
    found = doctor(monkeypatch, "ssh")
    assert found.status == "warn" and "answer prompts, kill and delete agents" in found.detail


def test_only_testing_knows_the_mark_of_the_stand_in_ssh(tmp_path: Path) -> None:
    root = Path(agentctl_core.__file__).parent
    knowing = [
        p
        for p in root.rglob("*.py")
        if "testing" not in p.parts and "relaymark" in p.read_text(encoding="utf-8").lower()
    ]
    assert knowing == []
    with zipfile.ZipFile(setup.build(tmp_path)) as archive:
        assert not [name for name in archive.namelist() if "testing" in name.split("/")]


def test_the_mark_is_not_in_the_wheel() -> None:
    """In a checkout only: an installed actl brings no module that answers "ssh"."""
    root = Path(__file__).parents[3]
    build = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["hatch"]
    left_out = build["build"]["targets"]["wheel"]["exclude"]
    assert fakessh.RELAY_MARK.relative_to(root).as_posix() in left_out
    assert (fakessh.RELAY_MARK / "sitecustomize.py").is_file()
