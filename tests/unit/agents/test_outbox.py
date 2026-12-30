import os
import tempfile

import pytest

from agentctl_core.agents import outbox
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model import ids
from agentctl_core.model.types import Actor


def itself(rec) -> Actor:
    return Actor("cli", human=False, agent=ids.ref(rec.host, rec.key))


def refused(code, call):
    with pytest.raises(Refused) as caught:
        call()
    assert caught.value.code == code


def test_list_and_open(env, monkeypatch) -> None:
    rec = env.start()
    assert outbox.outbox_list(rec) == ()
    box = env.project / ".actl" / "outbox"
    (box / "sub").mkdir(parents=True)
    for name in ("good.txt", ".hidden", "big.bin"):
        (box / name).write_bytes(b"12345" if name == "big.bin" else b"abc")
    (box / "link").symlink_to(box / "good.txt")
    monkeypatch.setattr(outbox, "MAX_FILE", 4)
    assert [f.name for f in outbox.outbox_list(rec)] == ["good.txt"]
    chunks, size = outbox.outbox_open(rec, "good.txt")
    assert (b"".join(chunks), size) == (b"abc", 3)
    for name in ("../x", "link", "sub", ".hidden", "big.bin", "none", ""):
        with pytest.raises(NotFound):
            outbox.outbox_open(rec, name)
    for number in range(51):
        (box / f"n{number}").write_bytes(b"")
    assert len(outbox.outbox_list(rec)) == 50


def test_publish(env, tmp_path, monkeypatch) -> None:
    rec = env.start()
    (tmp_path / "temp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))
    (env.project / "r.txt").write_text("hi")
    done = outbox.outbox_publish("r.txt", actor=itself(rec))
    assert done == {"name": "r.txt", "bytes": 2, "rel": ".actl/outbox/r.txt"}
    assert outbox.outbox_publish("r.txt", actor=itself(rec))["name"] == "r-1.txt"
    assert any("agent.published" in line for line in env.journal())
    (tmp_path / "outside").write_text("no")
    (env.project / "way-out").symlink_to(tmp_path / "outside")
    for path in (str(tmp_path / "outside"), "way-out", ".actl/outbox/r.txt", "none", "."):
        refused("bad_request", lambda path=path: outbox.outbox_publish(path, actor=itself(rec)))
    (tmp_path / "temp" / "t").write_text("x")
    moved = outbox.outbox_publish(str(tmp_path / "temp" / "t"), actor=itself(rec), move=True)
    assert moved["name"] == "t" and not (tmp_path / "temp" / "t").exists()
    monkeypatch.setattr(outbox, "MAX_LIST", 3)
    refused("bad_request", lambda: outbox.outbox_publish("r.txt", actor=itself(rec)))


def test_who_publishes(env) -> None:
    rec, other = env.start(), env.start()
    (env.project / "r").write_text("hi")
    refused("bad_request", lambda: outbox.outbox_publish("r", actor=Actor("cli", human=True)))
    person = Actor("cli", human=True, agent=itself(rec).agent)
    assert outbox.outbox_publish("r", actor=person)["name"] == "r"
    viewer = Actor("web", role="viewer", agent=itself(other).agent)
    refused("viewer", lambda: outbox.outbox_publish("r", actor=viewer))
    assert os.path.isfile(env.project / "r")
