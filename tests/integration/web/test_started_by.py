"""A start from the web is a person's: with the mark of a click or a key the record says so, and
without it nothing at all is started (contract 8.4)."""

from __future__ import annotations

from pathlib import Path

import pytest

from orberad.kernel.paths import Paths
from orberad.testing import plugins
from orberad.testing.web import ServerProcess, pair
from orberad.tmux.server import default_server

REFUSAL = {"error": "this needs a click or a key press", "code": "human_only"}


@pytest.fixture
def home(real_tmux_bin: str, tmp_path: Path) -> Path:
    return plugins.home_with([], tmp_path / "orberad")


def everything(home: Path, cards: list) -> tuple:
    """What a start would leave behind: cards, records, run directories and tmux panes."""
    paths = Paths.from_env({"ORBERAD_HOME": str(home)})
    files = [p.name for folder in ("records", "run") for p in (paths.state_dir / folder).glob("*")]
    return cards, files, list(default_server(paths).panes())


def test_only_a_marked_start_starts_anything(home: Path, tmp_path: Path) -> None:
    body = {"kind": "fake", "cwd": str(tmp_path), "prompt": "hello"}
    with ServerProcess(env={"ORBERAD_HOME": str(home)}) as server:
        owner = pair(server.url, server.pair_link)

        def cards() -> list:
            return owner.get("/api/fleet?all=1").json()["cards"]

        before = everything(home, cards())
        for more, headers in (({}, {}), ({"via": "script"}, {}), ({}, {"x-orberad-via": "api"})):
            refused = owner.post("/api/new", body | more, headers)
            assert (refused.status, refused.json()) == (403, REFUSAL), (more, headers)
        assert everything(home, cards()) == before
        assert before[0] == [] and before[2] == []

        for more, headers in (({"via": "click"}, {}), ({}, {"x-orberad-via": "key"})):
            made = owner.post("/api/new", body | more, headers)
            assert made.status == 200, made.body
            card = made.json()["card"]
            assert card["started_by"] == "person"
            record = owner.get(f"/api/agents/{card['ref']}").json()["record"]
            assert record["started_by"] == "person"
        _, files, panes = everything(home, cards())
        assert len(cards()) == 2 and len(panes) == 2 and files
