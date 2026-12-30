"""`actl web serve --fixture` is for people to look at; `--hostile`, which the test helpers add,
is the set that tries to break a page."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from agentctl_core.testing.web import ServerProcess, pair
from agentctl_core.web.fixture import data

HOSTILE = (*data.HOSTILE, "<script", "onerror", "javascript:", "\u202e", "x" * 40)
FILLER = ("lorem", "a" * 40, "line 1: ok", "$ step 0")


def texts(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from texts(key)
            yield from texts(item)
    elif isinstance(value, list):
        for item in value:
            yield from texts(item)


def everything(server: ServerProcess) -> tuple[str, list[tuple[str, str]]]:
    """All that the pages can read of the agents, and the agents with their states."""
    session = pair(server.url, server.pair_link)

    def get(path: str) -> Any:
        answer = session.get(path)
        assert answer.status == 200, (path, answer.status)
        return answer.json()

    fleet = get("/api/fleet?all=1")
    cards = fleet["cards"]
    found = [fleet, get("/api/sessions?limit=200"), get("/api/history?limit=1000")]
    found.append(get("/api/history/lanes"))
    for card in cards:
        ref = card["ref"]
        page = get(f"/api/agents/{ref}/transcript?limit=200")
        found += [get(f"/api/agents/{ref}"), page]
        for turn in page["turns"]:
            for tool in turn.get("tools") or ():
                full = (tool.get("output") or {}).get("full_ref")
                if full:
                    found.append(get(f"/api/agents/{ref}/tool?ref={full}"))
        if card["word"] != "dead":
            found.append(get(f"/api/agents/{ref}/screen?lines=5000&ansi=1"))
        for file in get(f"/api/agents/{ref}/outbox")["files"]:
            found.append(session.get(f"/api/agents/{ref}/outbox/{file['name']}").body.decode())
    for word in ("the", "alert", "templates"):
        found.append(get(f"/api/search?q={word}&limit=200"))
    agents = sorted((card["ref"], card["word"]) for card in cards)
    return "\n".join(texts(found)), agents


def test_the_set_for_people_has_the_same_agents_and_no_hostile_text() -> None:
    args = ("--fixture", "--clock", "manual")
    with ServerProcess(*args, clean=True) as server:
        assert "--hostile" not in server.process.args
        clean, agents = everything(server)
    with ServerProcess(*args) as server:
        assert "--hostile" in server.process.args
        hostile, same = everything(server)
    assert agents == same and len(agents) > 15
    lowered = clean.lower()
    assert [text for text in (*HOSTILE, *FILLER) if text.lower() in lowered] == []
    assert [text for text in data.HOSTILE if text not in hostile] == []
    assert "x" * 40 in hostile
