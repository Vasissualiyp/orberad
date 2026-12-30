from pathlib import Path

import pytest

from orberad.testing import agents, web


@pytest.fixture(params=["unset", "empty"])
def home(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A person's home with no ORBERAD_HOME: whatever a helper wrote by default would land in it."""
    folder = tmp_path / "person"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    for name in ("CONFIG", "DATA", "STATE", "CACHE"):
        monkeypatch.delenv(f"XDG_{name}_HOME", raising=False)
    if request.param == "empty":
        monkeypatch.setenv("ORBERAD_HOME", "")
    else:
        monkeypatch.delenv("ORBERAD_HOME")
    return folder


@pytest.mark.parametrize(
    "helper",
    [
        web.InProcessServer,
        web.ServerProcess,
        web.fake_context,
        lambda: agents.wait_state("box1/fake-000000000001", "idle", timeout=0),
    ],
    ids=["in-process", "process", "context", "wait-state"],
)
def test_a_helper_without_orberad_home_refuses_and_writes_nothing(home: Path, helper) -> None:
    with pytest.raises(RuntimeError, match="ORBERAD_HOME"):
        helper()
    assert list(home.iterdir()) == []
