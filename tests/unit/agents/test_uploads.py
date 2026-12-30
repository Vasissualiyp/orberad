import os
from pathlib import Path

import pytest

from agentctl_core.agents import uploads
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Actor

PERSON = Actor("cli", human=True)


def put(rec, name="a.txt", data=b"abc", batch=None, length=None):
    length = len(data) if length is None else length
    return uploads.upload(rec, name, iter([data]), length=length, batch=batch, actor=PERSON)


def refused(call, text=""):
    with pytest.raises(Refused) as caught:
        call()
    assert caught.value.code == "bad_request" and text in str(caught.value)


@pytest.mark.parametrize(
    ("given", "made"),
    [
        ("../x", "x"),
        (".hidden", "hidden"),
        ("con trol\x07", "con_trol"),
        ("a\u202etxt.exe", "atxt.exe"),
        ("", "file"),
        ("file", "file"),
    ],
)
def test_sanitize_name(given, made) -> None:
    assert uploads.sanitize_name(given) == made


def test_a_long_name_keeps_its_extension() -> None:
    name = uploads.sanitize_name("a" * 300 + ".tar")
    assert len(name) == 100 and name.endswith(".tar")
    assert uploads.sanitize_name("...", "blob") == "blob"


def test_a_batch_and_a_clash(env) -> None:
    rec = env.start()
    first = put(rec)
    second = put(rec, batch=first.dir)
    assert (first.name, second.name) == ("a.txt", "a-1.txt")
    assert first.rel == f".actl/uploads/{first.dir}/a.txt" and first.in_cwd
    assert (env.project / second.rel).read_bytes() == b"abc"
    assert first.mime == "text/plain"
    listed = uploads.uploads_list(rec)
    assert [f["name"] for f in listed[0]["files"]] == ["a-1.txt", "a.txt"]
    assert listed[0]["bytes"] == 6
    assert any("agent.uploaded" in line for line in env.journal())


def test_limits_and_partial_files(env, monkeypatch) -> None:
    rec = env.start()
    monkeypatch.setattr(uploads, "MAX_FILE", 5)
    monkeypatch.setattr(uploads, "MAX_MESSAGE", 8)
    refused(lambda: put(rec, data=b"123456"), "at most")
    first = put(rec, data=b"12345")
    refused(lambda: put(rec, data=b"1234", batch=first.dir), "a message may carry")
    refused(lambda: put(rec, "s", b"abcd", batch=first.dir, length=2), "larger than")
    refused(lambda: put(rec, "t", data=b"a", length=2), "incomplete")
    refused(lambda: put(rec, batch="../x"), "batch")
    monkeypatch.setattr(uploads, "QUOTA", 6)
    refused(lambda: put(rec, data=b"12"), f"oldest: {first.dir}")
    assert [p.name for p in env.project.glob(".actl/uploads/*/*")] == ["a.txt"]


def test_a_linked_directory_is_refused(env, tmp_path) -> None:
    rec = env.start()
    (tmp_path / "elsewhere").mkdir()
    (env.project / ".actl").symlink_to(tmp_path / "elsewhere")
    refused(lambda: put(rec), "plain directory")
    assert not any((tmp_path / "elsewhere").iterdir())


def test_old_batches_are_removed(env) -> None:
    rec = env.start()
    old, new = put(rec), put(rec)
    os.utime(Path(old.path).parent, (0, 0))
    assert uploads.uploads_gc(rec, older_than_s=3600, actor=PERSON) == [old.dir]
    assert [b["dir"] for b in uploads.uploads_list(rec)] == [new.dir]


def test_without_a_directory_files_go_to_the_state(env) -> None:
    rec = env.start()
    env.project.rmdir()
    done = put(rec)
    assert not done.in_cwd and done.rel == done.path
    assert done.path.startswith(str(env.ctx.paths.state_dir / "uploads" / rec.key))
    items = [{"rel": done.rel, "bytes": 3, "mime": done.mime}]
    assert done.rel in uploads.compose("", items, ref=rec)


def test_compose(env) -> None:
    rec, other = env.start(), env.start()
    done = put(rec, "p.png", b"x" * 12288)
    item = {"rel": done.rel, "bytes": done.bytes, "mime": done.mime}
    text = uploads.compose("look\n", [item], ref=rec)
    assert text.startswith("look\n\n[actl] attached files")
    assert f"- {done.rel} (12 KB, image/png)" in text
    assert uploads.compose("hi", []) == "hi"
    for rel in ("../x", f".actl/uploads/{done.dir}/..", "/etc/passwd", done.rel + "\nmore"):
        refused(lambda rel=rel: uploads.compose("", [{**item, "rel": rel}]))
    missing = {**item, "rel": done.rel.replace("p.png", "q.png")}
    refused(lambda: uploads.compose("", [missing], ref=rec))
    # the other agent shares the directory, so its own list holds the same files
    assert uploads.compose("", [item], ref=other)
