"""The tap and the ssh check: what they are and what they refuse."""

from __future__ import annotations

import copy
import dataclasses
import pickle
from pathlib import Path

import pytest

from agentctl_core.agents import rails, taps
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Answer


def tap() -> taps.Tap:
    return taps.mint("sample-chat.owner", "box1/abc", "0" * 64, Answer(), lambda: True)


@pytest.mark.parametrize("make", [copy.copy, copy.deepcopy, pickle.dumps])
def test_a_tap_cannot_be_copied_or_pickled(make) -> None:
    with pytest.raises(TypeError):
        make(tap())


def test_a_tap_is_used_once_and_by_identity() -> None:
    one = tap()
    assert repr(one) == "<Tap>" and not dataclasses.is_dataclass(one)
    with pytest.raises(TypeError):
        one.ref = "box1/other"
    taps.take(one)
    for again in (one, object(), None):
        with pytest.raises(Refused):
            taps.take(again)
    taps.done(one)
    assert one not in rails.TAPS


def fake_proc(tmp_path: Path, chain: list[tuple[int, str, int, int]], uid_map="0 0 4294967295"):
    """(pid, name, uid, parent) entries of a /proc."""
    (tmp_path / "self").mkdir(parents=True, exist_ok=True)
    (tmp_path / "self" / "uid_map").write_text(f"  {uid_map}\n")
    for pid, name, uid, parent in chain:
        (tmp_path / str(pid)).mkdir(exist_ok=True)
        text = f"Name:\t{name}\nPPid:\t{parent}\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n"
        (tmp_path / str(pid) / "status").write_text(text)
        (tmp_path / str(pid) / "cmdline").write_text(f"{name}\0")
    return tmp_path


SSH = [(10, "sh", 1000, 11), (11, "sshd-session", 1000, 12), (12, "sshd", 0, 1)]


def test_over_ssh_needs_a_root_owned_sshd_above(tmp_path: Path) -> None:
    assert rails.over_ssh(10, proc=fake_proc(tmp_path / "a", SSH))
    mine = [(10, "sh", 1000, 11), (11, "sshd", 1000, 1)]  # anybody can call a program sshd
    assert not rails.over_ssh(10, proc=fake_proc(tmp_path / "b", mine))
    other = [(10, "sh", 1000, 11), (11, "init", 0, 1)]
    assert not rails.over_ssh(10, proc=fake_proc(tmp_path / "c", other))
    deep = [(pid, "sh", 1000, pid + 1) for pid in range(10, 40)] + [(40, "sshd", 0, 1)]
    assert not rails.over_ssh(10, proc=fake_proc(tmp_path / "d", deep))
    assert not rails.over_ssh(10, proc=tmp_path / "nothing")


def test_an_agent_in_a_login_shell_did_not_come_over_ssh(tmp_path: Path) -> None:
    """Also behind more processes than `inside_agent` looks through."""
    sh = [(pid, "sh", 1000, pid + 1) for pid in range(10, 20)]
    login = [(21, "bash", 1000, 22), (22, "sshd-session", 1000, 23), (23, "sshd", 0, 1)]
    proc = fake_proc(tmp_path / "a", [*sh, (20, "claude", 1000, 21), *login])
    assert rails.inside_agent({}, 10, proc=proc) is None
    assert not rails.over_ssh(10, proc=proc)
    assert rails.over_ssh(10, proc=fake_proc(tmp_path / "b", [*sh, (20, "sh", 1000, 21), *login]))


def test_over_ssh_does_not_believe_a_user_namespace(tmp_path: Path) -> None:
    proc = fake_proc(tmp_path, SSH, uid_map="0 1000 1")
    assert not rails.over_ssh(10, proc=proc)
