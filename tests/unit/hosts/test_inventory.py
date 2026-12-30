from pathlib import Path

import pytest

from agentctl_core.agents import records
from agentctl_core.hosts import inventory
from agentctl_core.kernel.config import Config
from agentctl_core.kernel.errors import NotFound
from agentctl_core.testing.agents import make_context


@pytest.fixture
def ctx(tmp_path: Path):
    context = make_context(tmp_path)
    restore = records.use(context)
    yield context
    restore()


def journal(ctx) -> str:
    return "".join(p.read_text() for p in sorted(ctx.paths.journal_dir.glob("*.jsonl")))


def of(*entries):
    return inventory.hosts(Config({"hosts": list(entries)}))


def test_own_host_first_with_its_display_fields(ctx) -> None:
    found = of({"name": "box2"}, {"name": "box1", "colour": 5, "group": "lab", "ssh": "-bad"})
    assert [h.name for h in found] == ["box1", "box2"]
    own, other = found
    assert own.local and not other.local
    assert (own.colour, own.group, own.ssh, own.error) == (5, "lab", "box1", None)


def test_defaults_ssh_is_the_name(ctx) -> None:
    conf = of({"name": "box2"})[1]
    assert (conf.ssh, conf.mode, conf.node, conf.timeout) == (
        "box2",
        "node",
        inventory.DEFAULT_NODE,
        20.0,
    )
    assert conf.interactive and conf.tmux and conf.error is None
    assert inventory.get("box2", Config({"hosts": [{"name": "box2"}]})) == conf
    with pytest.raises(NotFound):
        inventory.get("box9", Config({}))


def test_bad_name_skipped_and_journaled(ctx) -> None:
    found = of({"name": "a b"}, {"ssh": "box3"}, {"name": "-x"}, {"name": "box2"})
    assert [h.name for h in found] == ["box1", "box2"]
    assert journal(ctx).count("hosts.config") == 3
    of({"name": "a b"})  # said once
    assert journal(ctx).count("hosts.config") == 3


def test_duplicate_name_first_wins(ctx) -> None:
    found = of({"name": "box2", "group": "one"}, {"name": "box2", "group": "two"})
    assert [h.group for h in found[1:]] == ["one"]
    assert "listed twice" in journal(ctx)


@pytest.mark.parametrize("value", ["-oProxyCommand=x", "a b", "a;b", "$(x)", "a\nb", "a\n", 5])
def test_hostile_ssh_value_marks_entry_unusable(ctx, value) -> None:
    conf = of({"name": "box2", "ssh": value})[1]
    assert conf.error == "bad value of ssh"
    assert conf.ssh == "box2"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("node", []),
        ("node", ["x"] * 9),
        ("node", ["a\0b"]),
        ("node", "python3"),
        ("mode", "push"),
        ("colour", 256),
        ("colour", True),
        ("timeout", 0),
        ("timeout", 121),
        ("tmux_socket", "relative/sock"),
        ("tmux", "yes"),
    ],
)
def test_bad_node_list_mode_colour_timeout_marked(ctx, field, value) -> None:
    conf = of({"name": "box2", field: value})[1]
    assert conf.error == f"bad value of {field}"


def test_hosts_not_a_list_gives_own_host_only(ctx) -> None:
    for value in ({"name": "box2"}, "box2", [1]):
        assert [h.name for h in inventory.hosts(Config({"hosts": value}))] == ["box1"]
    assert "array of tables" in journal(ctx)


def test_defaults_come_from_the_context_config(tmp_path: Path) -> None:
    (tmp_path / "actl").mkdir()
    (tmp_path / "actl" / "config").mkdir()
    (tmp_path / "actl" / "config" / "config.toml").write_text('[[hosts]]\nname = "box3"\n')
    restore = records.use(make_context(tmp_path))
    try:
        assert [h.name for h in inventory.hosts()] == ["box1", "box3"]
        assert inventory.own() == "box1"
    finally:
        restore()
