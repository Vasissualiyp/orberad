"""The file of saved workspaces."""

from __future__ import annotations

import json
import stat
import threading
from pathlib import Path

import pytest

from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import Conflict, NotFound, Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.workspaces.store import FILE, WorkspaceStore

ROOT = {"type": "panel", "id": "p-panel001", "panel": "list", "state": {}}


@pytest.fixture
def paths(tmp_path: Path) -> Paths:
    return Paths.from_env({"ACTL_HOME": str(tmp_path / "home")})


@pytest.fixture
def store(paths: Paths) -> WorkspaceStore:
    return WorkspaceStore(paths, clock=FakeClock())


def lines(paths: Paths) -> list[dict]:
    found = []
    for path in sorted(paths.journal_dir.glob("*.jsonl")):
        found += [json.loads(line) for line in path.read_text().splitlines()]
    return [line["data"] for line in found if line["name"] == "workspace.changed"]


def test_create_read_and_change(store: WorkspaceStore, paths: Paths) -> None:
    first = store.save("main", "  My   desk ", ROOT, 0, device="d1")
    assert (first.name, first.rev, first.root) == ("My desk", 1, ROOT) and first.updated_at
    second = store.save("two", "Two", {}, None)
    assert store.list() == [first, second] and store.get("two") == second
    changed = store.save("main", "Desk", ROOT, 1)
    assert changed.rev == 2 and [w.id for w in store.list()] == ["main", "two"]
    with pytest.raises(NotFound):
        store.get("none")
    assert lines(paths)[0] == {"id": "main", "rev": 1, "op": "save", "device": "d1"}
    assert stat.S_IMODE((paths.state_dir / FILE).stat().st_mode) == 0o600
    data = json.loads((paths.state_dir / FILE).read_text())
    assert set(data) == {"v", "rev", "order", "items"} and data["rev"] == 3


def test_a_stale_revision_carries_the_current_workspace(store: WorkspaceStore) -> None:
    store.save("w", "W", ROOT, None)
    with pytest.raises(Conflict) as caught:
        store.save("w", "W", ROOT, 0)
    assert caught.value.current["rev"] == 1 and caught.value.current["id"] == "w"
    with pytest.raises(Conflict) as caught:
        store.save("new", "N", ROOT, 3)
    assert caught.value.current is None
    with pytest.raises(Conflict):
        store.delete("w", 9)


@pytest.mark.parametrize("ident", ["order", "delete", "", "a b", "x" * 65, 3])
def test_bad_ids_and_names(store: WorkspaceStore, ident: object) -> None:
    with pytest.raises(Refused, match="not a workspace id"):
        store.save(ident, "N", ROOT, None)  # type: ignore[arg-type]
    for name in ("", "  ", "n" * 81, 5):
        with pytest.raises(Refused, match="name must be"):
            store.save("ok", name, ROOT, None)  # type: ignore[arg-type]


def test_name_taken_and_the_caps(store: WorkspaceStore) -> None:
    store.save("w0", "Straße", ROOT, None)
    with pytest.raises(Refused, match="name taken"):
        store.save("w1", "STRASSE", ROOT, None)
    for number in range(1, 30):
        store.save(f"w{number}", f"N{number}", ROOT, None)
    with pytest.raises(Refused, match="at most 30 workspaces"):
        store.save("w30", "N30", ROOT, None)
    store.save("w3", "Still allowed", ROOT, None)


def test_too_large(store: WorkspaceStore) -> None:
    def node(number: int) -> dict:
        state = {"t": "x" * 16000}
        return {**ROOT, "id": f"p-panel{number:03}", "state": state}

    root = node(0)
    for number in range(1, 5):
        root = {"type": "split", "dir": "h", "ratio": 0.5, "a": root, "b": node(number)}
    with pytest.raises(Refused) as caught:
        store.save("w", "W", root, None)
    assert caught.value.code == "too_large" and store.list() == []


def test_order_and_delete(store: WorkspaceStore, paths: Paths) -> None:
    for ident in ("a", "b", "c"):
        store.save(ident, ident, ROOT, None)
    assert [w.id for w in store.order(["c", "nothing", "c"])] == ["c", "a", "b"]
    assert [w.rev for w in store.list()] == [1, 1, 1]
    assert lines(paths)[-1] == {"id": "", "rev": 4, "op": "order"}
    store.delete("a", 1, device="d1")
    assert [w.id for w in store.list()] == ["c", "b"]
    assert lines(paths)[-1] == {"id": "a", "rev": 1, "op": "delete", "device": "d1"}
    with pytest.raises(NotFound):
        store.delete("a", None)


@pytest.mark.parametrize(
    "content",
    ["{nonsense", '{"order": 1, "items": {}}', '{"order": [], "items": {"a": {"id": "b"}}}'],
)
def test_a_corrupt_file_is_renamed_and_the_store_starts_empty(
    store: WorkspaceStore, paths: Paths, content: str
) -> None:
    paths.state_dir.mkdir(parents=True)
    (paths.state_dir / FILE).write_text(content)
    assert store.list() == []
    [moved] = paths.state_dir.glob(f"{FILE}.corrupt-*")  # as every store of the program
    assert moved.read_text() == content and moved.name == f"{FILE}.corrupt-20300317T174640Z"
    store.save("w", "W", ROOT, None)
    assert [w.id for w in store.list()] == ["w"]


def test_two_writers_of_one_revision_give_one_conflict(store: WorkspaceStore) -> None:
    store.save("w", "W", ROOT, None)
    start, results = threading.Barrier(2), []

    def write() -> None:
        start.wait(5)
        try:
            results.append(store.save("w", "W", ROOT, 1).rev)
        except Conflict:
            results.append("conflict")

    threads = [threading.Thread(target=write) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert sorted(results, key=str) == [2, "conflict"]
