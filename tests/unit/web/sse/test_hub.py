"""The hub over a scripted backend: opening, resuming, limits, sources and endings."""

import asyncio
import json
import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest

from agentctl_core.kernel.bus import Bus
from agentctl_core.kernel.config import View
from agentctl_core.kernel.contrib import SseEvent
from agentctl_core.kernel.corepoints import define_core_points
from agentctl_core.kernel.errors import NotFound, PointError
from agentctl_core.kernel.points import Points
from agentctl_core.kernel.services import Services
from agentctl_core.model.types import Card, Event, Fleet, Turn, TurnPage
from agentctl_core.web.http import HttpError
from agentctl_core.web.sse import Hub
from agentctl_core.web.sse.stream import QUEUE


class Backend:
    epoch = "5f3a9c"

    def __init__(self) -> None:
        self.cards: dict[str, Card] = {}
        self.turns: dict[str, list[Turn]] = {}
        self.rev = 1
        self.listeners: list = []
        self.broken = False
        self.add("box1/fake-a")

    def add(self, ref: str, **more) -> None:
        host, key = ref.split("/")
        card = Card(ref, host, key, key, "fake", "idle", "idle", "t0", **more)
        self.cards[ref] = card
        self.turns.setdefault(ref, [])

    def change(self, ref: str, *, tell: bool = True, **fields) -> None:
        self.cards[ref] = replace(self.cards[ref], **fields)
        self.rev += 1
        if tell:
            self.tell(ref)

    def say(self, ref: str, ident: str, text: str) -> None:
        kept = [t for t in self.turns[ref] if t.id != ident]
        self.turns[ref] = [*kept, Turn(ident, text=text)]

    def tell(self, ref: str) -> None:
        for listener in self.listeners:
            listener(Event("agent.changed", scope=ref))

    def subscribe(self, fn):
        self.listeners.append(fn)
        return lambda: self.listeners.remove(fn)

    def fleet(self, *, all: bool = False) -> Fleet:
        if self.broken:
            raise OSError("cannot read")
        return Fleet(tuple(self.cards.values()), rev=self.rev, epoch=self.epoch)

    def agent(self, ref: str):
        for card in self.cards.values():
            if ref in (card.ref, card.sid):
                return SimpleNamespace(card=card)
        raise NotFound(ref)

    def transcript(self, ref: str, *, since=None, limit=40, **_):
        if ref not in self.turns:
            raise NotFound(ref)
        turns = self.turns[ref]
        end = f"n{len(turns)}"
        if since is None:
            return TurnPage(tuple(turns[-limit:]), cursor=end)
        start = int(since[1:])
        # like a real transcript, the last turn may still grow: send it again
        return TurnPage(tuple(turns[max(0, min(start, len(turns) - 1)) :]), cursor=end)

    def now(self) -> float:
        return 1_900_000_000.0


class Sessions:
    def __init__(self) -> None:
        self.ok = True

    def valid(self, device: str) -> bool:
        return self.ok


def make_app(*events: SseEvent, keepalive: float = 15.0):
    points = Points()
    define_core_points(points)
    for item in events:
        points.contribute("core.sse_events", item, owner="sample")
    return SimpleNamespace(
        backend=Backend(),
        bus=Bus(),
        points=points,
        services=Services(),
        config=View({"web": {"sse_keepalive_s": keepalive}}),
        sessions=Sessions(),
        version="1.2",
        build="abcdef0123",
        log=logging.getLogger("test"),
    )


def parse(text: str) -> dict:
    fields = dict(line.split(": ", 1) for line in text.strip().split("\n") if ": " in line)
    if "data" in fields:
        fields["data"] = json.loads(fields["data"])
    return fields


class Client:
    def __init__(self, body) -> None:
        self.body = body

    async def raw(self, timeout: float = 5.0) -> str:
        return (await asyncio.wait_for(anext(self.body), timeout)).decode()

    async def next(self, event: str | None = None) -> dict:
        while True:
            frame = parse(await self.raw())
            if "event" in frame and event in (None, frame["event"]):
                return frame

    async def ended(self) -> list[dict]:
        """Every frame left until the stream ends."""
        found = []
        try:
            while True:
                found.append(parse(await self.raw()))
        except StopAsyncIteration:
            return found


async def connect(hub, *, device="d1", watch=(), tab="", every=False, **more) -> Client:
    stream = hub.reserve(device, tab=tab, every=every)
    opening = await asyncio.to_thread(hub.open, stream, list(watch), **more)
    return Client(hub.body(stream, opening))


def run(test, **options):
    app = make_app(*options.pop("events", ()), **options)

    async def main():
        hub = Hub(app)
        try:
            await test(hub, app)
        finally:
            hub.shutdown()
            app.bus.close()

    asyncio.run(main())


def test_opening_sequence():
    async def test(hub, app):
        app.backend.say("box1/fake-a", "1", "**hi**")
        client = await connect(hub, watch=["fake-a"], role="viewer")
        assert await client.raw() == "retry: 3000\n\n"
        hello, snapshot, turns = [await client.next() for _ in range(3)]
        assert hello["event"] == "hello" and "id" not in hello and "id" not in snapshot
        assert hello["data"] == {
            "epoch": "5f3a9c",
            "interface": "1.18",
            "version": "1.2",
            "license": "AGPL-3.0-or-later",
            "build": "abcdef0123",
            "device": {"id": "d1", "role": "viewer"},
            "server_time": "2030-03-17T17:46:40+00:00",
        }
        assert (
            snapshot["data"]["snapshot"] and snapshot["data"]["upsert"][0]["ref"] == "box1/fake-a"
        )
        assert turns["event"] == "turns" and turns["data"]["agent"] == "box1/fake-a"
        assert turns["data"]["turns"][0]["html"] == "<p><strong>hi</strong></p>"
        assert turns["id"] == "5f3a9c.0"

    run(test)


def test_an_unknown_agent_has_no_turns():
    async def test(hub, app):
        client = await connect(hub, watch=["box1/none"])
        assert (await client.next("turns"))["data"] == {
            "agent": "box1/none",
            "turns": [],
            "cursor": "",
        }

    run(test)


def test_same_snapshot_when_the_client_has_the_revision():
    async def test(hub, app):
        client = await connect(hub, have="5f3a9c.1")
        data = (await client.next("fleet"))["data"]
        assert data["same"] is True and data["upsert"] == []
        other = await connect(hub, have="000000.1")
        assert "same" not in (await other.next("fleet"))["data"]

    run(test)


def test_changes_are_coalesced_into_upserts_and_removes():
    async def test(hub, app):
        client = await connect(hub)
        await client.next("fleet")
        for title in ("one", "two", "three"):
            app.backend.change("box1/fake-a", title=title)
        data = (await client.next("fleet"))["data"]
        assert [c["title"] for c in data["upsert"]] == ["three"] and data["rev"] == 4
        assert not data["snapshot"]
        del app.backend.cards["box1/fake-a"]
        app.backend.tell("box1/fake-a")
        assert (await client.next("fleet"))["data"]["remove"] == ["box1/fake-a"]

    run(test)


def test_reconcile_heals_a_missed_change():
    async def test(hub, app):
        client = await connect(hub)
        await client.next("fleet")
        app.backend.change("box1/fake-a", tell=False, title="quiet")
        hub.reconcile()
        assert (await client.next("fleet"))["data"]["upsert"][0]["title"] == "quiet"

    run(test)


def test_a_failing_backend_is_told_once_and_recovers():
    async def test(hub, app):
        client = await connect(hub)
        await client.next("fleet")
        app.backend.broken = True
        hub.reconcile()
        hub.reconcile()
        app.backend.broken = False
        hub.reconcile()
        levels = [(await client.next("notice"))["data"]["level"] for _ in range(2)]
        assert levels == ["warn", "info"]

    run(test)


def test_subagents_only_with_all():
    async def test(hub, app):
        main = await connect(hub)
        every = await connect(hub, every=True)
        app.backend.add("box1/fake-sub", main=False)
        hub.reconcile()
        assert (await every.next("fleet"))["data"]["snapshot"]
        assert (await main.next("fleet"))["data"]["snapshot"]
        assert [c["ref"] for c in (await every.next("fleet"))["data"]["upsert"]] == [
            "box1/fake-sub"
        ]
        data = (await main.next("fleet"))["data"]
        assert data["upsert"] == [] and data["hidden_count"] == 1

    run(test)


def test_turns_go_to_watchers_only_and_are_not_repeated():
    async def test(hub, app):
        watcher = await connect(hub, watch=["box1/fake-a"])
        other = await connect(hub)
        await watcher.next("turns")
        app.backend.say("box1/fake-a", "1", "rep")
        hub.poll_turns()
        hub.poll_turns()
        app.backend.say("box1/fake-a", "1", "reply")
        app.backend.tell("box1/fake-a")
        texts = [(await watcher.next("turns"))["data"]["turns"][0]["text"] for _ in range(2)]
        assert texts == ["rep", "reply"]
        hub.drop_all()
        assert [f["event"] for f in await other.ended() if "event" in f] == ["hello", "fleet"]

    run(test)


def test_resume_replays_exactly_what_was_missed():
    async def test(hub, app):
        client = await connect(hub, watch=["box1/fake-a"], tab="t")
        last = (await client.next("turns"))["id"]
        await client.body.aclose()
        app.backend.change("box1/fake-a", title="while away")
        app.backend.say("box1/fake-a", "1", "missed")
        back = await connect(hub, watch=["box1/fake-a"], tab="t", last_id=last)
        await back.raw()
        frames = [await back.next(), await back.next()]
        assert sorted(f["event"] for f in frames) == ["fleet", "turns"]
        assert all(f["id"] > last for f in frames)
        hub.drop_all()
        assert [f for f in await back.ended() if f.get("event") == "turns"] == []

    run(test)


def test_resume_sends_the_newest_turns_of_an_agent_the_client_did_not_hold():
    async def test(hub, app):
        client = await connect(hub)
        last = (await client.next("fleet"))["id"]
        app.backend.say("box1/fake-a", "1", "old")
        back = await connect(hub, watch=["box1/fake-a"], last_id=last)
        data = (await back.next("turns"))["data"]
        assert data["reset"] is True and data["turns"][0]["text"] == "old"
        assert (data["first"], data["truncated_before"]) == ("", False)  # where history goes on

    run(test)


@pytest.mark.parametrize(
    ("last", "reason"),
    [("000000.0", "epoch"), ("junk", "epoch"), ("5f3a9c.99", "ring"), ("5f3a9c.-1", "epoch")],
)
def test_resume_that_cannot_be_done_resets(last, reason):
    async def test(hub, app):
        client = await connect(hub, last_id=last)
        assert (await client.next())["data"] == {"reason": reason}
        assert (await client.next())["event"] == "hello"
        assert (await client.next())["event"] == "fleet"

    run(test)


def test_the_ring_keeps_500_frames():
    async def test(hub, app):
        for number in range(600):
            hub.publish_threadsafe("notice", {"n": number})
        inside = await connect(hub, last_id="5f3a9c.100")
        first = await inside.next()
        assert first["event"] == "notice" and first["id"] == "5f3a9c.101"
        outside = await connect(hub, last_id="5f3a9c.99")
        assert (await outside.next())["data"] == {"reason": "ring"}

    run(test)


def test_stream_limits():
    async def test(hub, app):
        streams = [hub.reserve("d1") for _ in range(8)]
        with pytest.raises(HttpError) as refused:
            hub.reserve("d1")
        assert (refused.value.status, refused.value.code) == (429, "streams")
        hub.release(streams[0])
        hub.reserve("d1")
        for number in range(56):
            hub.reserve(f"e{number}")
        with pytest.raises(HttpError):
            hub.reserve("z")

    run(test)


def test_closing_frees_the_place_even_before_the_first_byte():
    async def test(hub, app):
        client = await connect(hub)
        assert hub.watched()
        await client.body.aclose()
        assert not hub.watched()

    run(test)


def test_a_slow_reader_is_ended():
    async def test(hub, app):
        client = await connect(hub)
        for _ in range(QUEUE + 5):
            hub.publish_threadsafe("notice", {})
        await asyncio.sleep(0)
        assert not hub.watched()
        frames = await client.ended()
        assert frames[-1]["data"] == {"level": "warn", "text": "too slow"}

    run(test)


def test_keepalive_ends_a_session_that_no_longer_holds():
    async def test(hub, app):
        client = await connect(hub)
        await client.next("fleet")
        assert await client.raw() == ": keepalive\n\n"
        app.sessions.ok = False
        frames = await client.ended()
        assert frames[-1] == {"event": "device", "data": {"id": "d1", "revoked": True}}
        assert not hub.watched()

    run(test, keepalive=0.02)


def test_a_revoked_device_gets_the_frame_and_the_end():
    async def test(hub, app):
        mine = await connect(hub, device="d1")
        other = await connect(hub, device="d2")
        for _ in range(2):  # the route and the journal both tell
            app.bus.publish(Event("device.revoked", {"id": "d1"}))
        app.bus.drain()
        frames = [f for f in await mine.ended() if f.get("event") == "device"]
        assert frames == [
            {"id": "5f3a9c.1", "event": "device", "data": {"id": "d1", "revoked": True}}
        ]
        hub.publish_threadsafe("notice", {})
        assert (await other.next("device"))["data"]["id"] == "d1"
        assert (await other.next())["event"] == "notice"

    run(test)


def test_a_note_reaches_only_its_devices_and_a_workspace_change_everyone():
    async def test(hub, app):
        mine = await connect(hub, device="d1")
        other = await connect(hub, device="d2")
        note = {"kind": "question", "title": "alice asked"}
        app.bus.publish(Event("notify.raised", {"note": note, "to": ["d1"]}))
        app.bus.publish(Event("workspace.changed", {"id": "w-1", "rev": 2, "op": "delete"}))
        app.bus.drain()
        # each event name has its own thread of the bus: which frame comes first is not told
        got = {}
        while len(got) < 2:
            frame = await mine.next()
            if frame["event"] in ("notify", "workspace"):
                got[frame["event"]] = frame["data"]
        assert got == {"notify": note, "workspace": {"id": "w-1", "rev": 2, "deleted": True}}
        hub.drop_all()  # after what is queued: everything the other one was ever sent
        seen = [frame.get("event") for frame in await other.ended()]
        assert "workspace" in seen and "notify" not in seen  # the note was not for it

    run(test)


def test_a_device_revoked_while_its_stream_opens_gets_the_frame_too():
    async def test(hub, app):
        read = app.backend.fleet

        def revoked_meanwhile(**more):
            app.bus.publish(Event("device.revoked", {"id": "d1"}))
            app.bus.drain()
            return read(**more)

        app.backend.fleet = revoked_meanwhile
        frames = await (await connect(hub)).ended()
        assert frames[-1]["data"] == {"id": "d1", "revoked": True}
        assert not hub.watched()

    run(test)


def test_settings_are_announced_once():
    async def test(hub, app):
        client = await connect(hub)
        for _ in range(2):
            app.bus.publish(Event("settings.changed", {"owner": "core", "rev": 3}))
        app.bus.publish(Event("settings.changed", {"owner": "core", "rev": 4}))
        app.bus.drain()
        revs = [(await client.next("settings"))["data"]["rev"] for _ in range(2)]
        assert revs == [3, 4]

    run(test)


def test_watch_replaces_the_set_of_one_tab():
    async def test(hub, app):
        app.backend.add("box1/fake-b")
        app.backend.say("box1/fake-b", "1", "b says")
        one = await connect(hub, tab="one", watch=["box1/fake-a"])
        two = await connect(hub, tab="two", watch=["box1/fake-a"])
        for client in (one, two):
            await client.next("turns")
        await asyncio.to_thread(hub.watch, "d1", ["box1/fake-b"], "one")
        assert (await one.next("turns"))["data"]["turns"][0]["text"] == "b says"
        app.backend.say("box1/fake-a", "1", "a says")
        app.backend.say("box1/fake-b", "2", "b again")
        hub.poll_turns()
        assert (await two.next("turns"))["data"]["agent"] == "box1/fake-a"
        assert (await one.next("turns"))["data"]["agent"] == "box1/fake-b"

    run(test)


def test_an_automatic_reconnect_keeps_the_watched_set_of_its_tab():
    async def test(hub, app):
        app.backend.add("box1/fake-b")
        client = await connect(hub, tab="one", watch=["box1/fake-a"])
        last = (await client.next("turns"))["id"]
        await asyncio.to_thread(hub.watch, "d1", ["box1/fake-b"], "one")
        await client.body.aclose()
        back = await connect(hub, tab="one", watch=["box1/fake-a"], last_id=last)
        app.backend.say("box1/fake-b", "1", "new")
        hub.poll_turns()
        assert (await back.next("turns"))["data"]["agent"] == "box1/fake-b"

    run(test)


def test_plugin_events():
    def project(event):
        return None if event.data.get("hide") else {"n": event.data["n"]}

    async def test(hub, app):
        client = await connect(hub, watch=["box1/fake-a"])
        other = await connect(hub)
        app.bus.publish(Event("sample.ping", {"n": 1, "hide": True}))
        app.bus.publish(Event("sample.ping", {"n": 2}))
        app.bus.drain()
        app.bus.publish(Event("sample.near", {}, scope="box1/fake-a"))
        app.bus.drain()
        hub.publish_threadsafe("notice", {})
        assert (await client.next("x.sample.ping"))["data"] == {"n": 2}
        assert (await client.next())["event"] == "x.sample.near"
        assert (await other.next("x.sample.ping"))["data"] == {"n": 2}
        assert (await other.next())["event"] == "notice"

    events = (
        SseEvent("sample.ping", project=project),
        SseEvent("sample.near", scope="watched"),
    )
    run(test, events=events)


def test_shutdown_ends_every_stream_without_a_frame():
    async def test(hub, app):
        clients = [await connect(hub), await connect(hub)]
        for client in clients:
            await client.next("fleet")
        hub.shutdown()
        for client in clients:
            assert await client.ended() == []
        assert not app.backend.listeners and not hub.watched()

    run(test)


def test_an_owner_event_reaches_owner_streams_only_also_on_a_resume():
    async def test(hub, app):
        owner = await connect(hub, device="d1", tab="o", role="owner")
        viewer = await connect(hub, device="d2", tab="v", role="viewer")
        last = (await viewer.next("fleet"))["id"]
        await viewer.body.aclose()
        app.bus.publish(Event("sample.lamp", {"on": True}))
        app.bus.publish(Event("sample.ping", {"n": 1}))
        app.bus.drain()
        got = {}  # each event has a subscriber of its own: they may come in either order
        while len(got) < 2:
            frame = await owner.next()
            if frame["event"].startswith("x.sample."):
                got[frame["event"]] = frame["data"]
        assert got == {"x.sample.lamp": {"on": True}, "x.sample.ping": {"n": 1}}
        back = await connect(hub, device="d2", tab="v", role="viewer", last_id=last)
        assert (await back.next("x.sample.ping"))["data"] == {"n": 1}
        hub.drop_all()
        assert [f for f in await back.ended() if f.get("event") == "x.sample.lamp"] == []

    events = (SseEvent("sample.lamp", role="owner"), SseEvent("sample.ping"))
    run(test, events=events)


def test_an_unknown_role_is_refused():
    points = Points()
    define_core_points(points)
    for role in ("admin", "", "Owner"):
        with pytest.raises(PointError, match="role"):
            points.contribute("core.sse_events", SseEvent("sample.x", role=role), owner="sample")
    with pytest.raises(PointError, match="role"):
        points.contribute("core.sse_events", SseEvent("agent.x", role="root"), owner="core")
