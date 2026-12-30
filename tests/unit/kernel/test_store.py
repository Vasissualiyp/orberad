import json
import os
import stat
import subprocess
import sys
import threading

import pytest

from agentctl_core.kernel import store as store_module
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Conflict, StoreVersionError
from agentctl_core.kernel.store import JsonStore


def bump(data):
    return {**data, "n": data.get("n", 0) + 1}


@pytest.fixture
def path(tmp_path):
    return tmp_path / "sub" / "deeper" / "x.json"


def test_create_read_update_write(path):
    store = JsonStore(path, default=lambda: {"items": []})
    assert store.read() == {"items": [], "v": 1, "rev": 0}
    assert not path.exists()
    assert store.update(lambda d: {**d, "items": [(1, 2)]}) == {
        "items": [[1, 2]],
        "v": 1,
        "rev": 1,
    }
    assert store.write({"n": 5, "rev": 99, "v": 7}) == {"n": 5, "rev": 2, "v": 1}
    assert store.read() == {"n": 5, "rev": 2, "v": 1}


def test_fn_returning_none_writes_nothing(path):
    store = JsonStore(path)
    assert store.update(lambda d: None) == {"v": 1, "rev": 0}
    assert not path.exists()


def test_expect_rev(path):
    store = JsonStore(path)
    store.write({}, expect_rev=0)
    with pytest.raises(Conflict) as raised:
        store.update(lambda d: pytest.fail("fn must not run"), expect_rev=0)
    assert raised.value.current == 1


def test_modes(path):
    JsonStore(path).write({})
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    for directory in (path.parent, path.parent.parent):
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700


@pytest.mark.parametrize("content", [b"{half", b"[1]", b"\xff\xfe", b'{"rev":"a"}', b"[" * 100000])
def test_a_corrupt_file_is_moved_aside(path, content, monkeypatch):
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    seen = []
    monkeypatch.setattr(store_module, "on_corrupt", [lambda *a: 1 / 0, lambda *a: seen.append(a)])
    store = JsonStore(path, default=lambda: {"d": 1}, clock=FakeClock())
    assert store.read() == {"d": 1, "v": 1, "rev": 0}
    ((reported, moved, error),) = seen
    assert reported == path and moved.read_bytes() == content and error
    assert moved.name.startswith("x.json.corrupt-2030") and not path.exists()
    path.write_bytes(content)
    store.read()
    assert seen[1][1] != moved and moved.exists()


def test_an_object_its_check_refuses_counts_as_corrupt(path, monkeypatch):
    def check(data: dict) -> None:
        if not isinstance(data["items"], list):
            raise ValueError("items is not a list")

    seen = []
    monkeypatch.setattr(store_module, "on_corrupt", [lambda *a: seen.append(a)])
    store = JsonStore(path, default=lambda: {"items": []}, clock=FakeClock(), check=check)
    store.write({"items": [1]})
    assert store.read()["items"] == [1] and not seen
    for content in ('{"items": 3}', "{}"):
        path.write_text(content)
        assert store.read() == {"items": [], "v": 1, "rev": 0}
        assert seen[-1][1].read_text() == content and not path.exists()
    assert len(seen) == 2


def test_corrupt_callbacks_run_after_the_lock_is_released(path, monkeypatch):
    path.parent.mkdir(parents=True)
    path.write_text("nonsense")
    held = []
    monkeypatch.setattr(
        store_module, "on_corrupt", [lambda *a: held.append(dict(store_module._thread.held))]
    )
    JsonStore(path).update(bump)
    assert held == [{}]


def test_a_newer_version_is_refused(path):
    JsonStore(path, v=2).write({"a": 1})
    before = path.read_bytes()
    for action in (JsonStore(path).read, lambda: JsonStore(path).write({})):
        with pytest.raises(StoreVersionError):
            action()
    assert path.read_bytes() == before


def test_migrate_an_older_version(path):
    JsonStore(path).write({"old": 1})
    newer = JsonStore(path, v=3, migrate=lambda d, v: {"new": d["old"], "from": v})
    assert newer.read() == {"new": 1, "from": 1, "v": 3, "rev": 1}
    assert newer.update(bump)["v"] == 3
    assert JsonStore(path, v=3).read()["rev"] == 2


def test_unknown_keys_and_odd_strings_survive(path):
    path.parent.mkdir(parents=True)
    path.write_text('{"v":1,"rev":4,"extra":{"a":[1]}}')
    store = JsonStore(path)
    stored = store.update(lambda d: {**d, "name": "bad\udcff ünïcode"})
    assert stored["extra"] == {"a": [1]} and stored["rev"] == 5
    assert store.read()["name"] == "bad\udcff ünïcode"


def test_no_temporary_file_is_left(path, monkeypatch):
    store = JsonStore(path)
    store.write({"n": 1})

    def fail(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(store_module.json, "dump", fail)
    with pytest.raises(RuntimeError):
        store.update(bump)
    monkeypatch.undo()
    assert store.read()["n"] == 1
    assert sorted(p.name for p in path.parent.iterdir()) == [".x.json.lock", "x.json"]


def test_the_lock_is_reentrant(path):
    one, two = JsonStore(path), JsonStore(path)
    with one.lock(), two.lock():
        two.update(bump)
    assert one.read()["n"] == 1
    assert store_module._thread.held == {}


def test_remove(path):
    store = JsonStore(path)
    store.remove()
    store.write({})
    store.remove()
    store.remove()
    assert list(path.parent.iterdir()) == []


def test_threads_lose_no_update(path):
    def work():
        store = JsonStore(path)
        for _ in range(25):
            store.update(bump)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert JsonStore(path).read()["n"] == 200


def test_processes_lose_no_update(path):
    code = (
        "import sys; from agentctl_core.kernel.store import JsonStore\n"
        "s = JsonStore(sys.argv[1])\n"
        "for _ in range(50): s.update(lambda d: {**d, 'n': d.get('n', 0) + 1})\n"
    )
    procs = [
        subprocess.Popen([sys.executable, "-c", code, str(path)], env=dict(os.environ))
        for _ in range(4)
    ]
    assert [proc.wait(timeout=60) for proc in procs] == [0] * 4
    assert json.loads(path.read_text())["n"] == 200
