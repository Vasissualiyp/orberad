import os

import pytest

from agentctl_core.agents import choices
from agentctl_core.kernel.errors import Refused


def test_frecency_decays_and_drops_missing(env, tmp_path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    for _ in range(3):
        choices.remember(str(old))
    env.clock.advance(30 * 86400)
    choices.remember(str(new))
    choices.remember(str(tmp_path / "gone"))
    assert [r["path"] for r in choices.frecent()] == [str(new), str(old)]
    assert choices.frecent(1)[0]["host"] == "box1"


def test_the_list_is_capped(env, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(choices, "MAX_PATHS", 2)
    for name in "abc":
        (tmp_path / name).mkdir()
        choices.remember(str(tmp_path / name))
    assert len(choices.frecent()) == 2
    assert str(tmp_path / "c") in [r["path"] for r in choices.frecent()]


def test_complete_dir(env) -> None:
    home = os.environ["HOME"]
    for name in ("src", "sync", ".secret", "docs"):
        os.mkdir(f"{home}/{name}")
    open(f"{home}/sfile", "w").close()
    found = choices.complete_dir("~/s")
    assert (found.dir, found.prefix, found.entries, found.exists) == (
        "~/",
        "s",
        ("src", "sync"),
        True,
    )
    assert choices.complete_dir("~").entries == ("docs", "src", "sync")
    assert choices.complete_dir("~/.").entries == (".secret",)
    assert choices.complete_dir("~/nothing/x").exists is False
    with pytest.raises(Refused):
        choices.complete_dir("relative/x")


def test_start_options(env, tmp_path) -> None:
    env.start(tmux_session="actl-1")
    choices.remember(str(tmp_path))
    options = choices.start_options(kind="fake")
    assert options.defaults == {"kind": "fake", "host": "box1", "cwd": str(tmp_path)}
    assert [k.id for k in options.kinds if k.default] == ["fake"]
    assert options.tmux_sessions == ("actl-1",) and options.next_session == "actl-2"
