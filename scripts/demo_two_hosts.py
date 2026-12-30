"""The steps of scripts/demo-two-hosts, over the two machines of `testing.twohosts`."""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from orberad.testing import twohosts

POLL_S = 0.1
WAIT_S = 20.0
AWAY_S = 3.0  # a command must not wait longer than this for a machine that is away


def until(what: str, look: Callable[[], Any]) -> Any:
    deadline = time.monotonic() + WAIT_S
    while not (found := look()):
        if time.monotonic() >= deadline:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(POLL_S)
    return found


def check(holds: object, why: str) -> None:
    if not holds:
        raise AssertionError(why)


class Demo:
    def __init__(self, th: twohosts.TwoHosts) -> None:
        self.th = th
        self.lead = self.worker = ""

    def cards(self, *args: str) -> list[dict[str, Any]]:
        return self.th.json("ls", "-a", *args)["cards"]

    def text(self, *args: str, on: str = "box1") -> str:
        done = self.th.orberad(*args, on=on)
        check(done.returncode == 0, f"orberad {' '.join(args)}: {done.stderr.strip()}")
        return done.stdout

    def tool(self, name: str, arguments: dict[str, Any]) -> None:
        """Have the lead call one of its fleet tools."""
        self.text("send", self.lead, f"/tool {name} {json.dumps(arguments)}")

    def in_lab(self) -> bool:
        cards = self.th.json("group", "show", "lab")["cards"]
        return self.worker in [card["ref"] for card in cards]

    def both_machines(self) -> str:
        rows = self.th.json("hosts", "--fresh")["hosts"]
        found = {row["name"]: row["x"]["status"] for row in rows}
        check(found == {"box1": "local", "box2": "ok"}, f"the machines are {found}")
        return "box1 is this one, box2 answers"

    def start_the_lead(self) -> str:
        work = self.th.root / "work"
        work.mkdir()
        card = self.th.json("new", "-k", "fake", "-C", str(work), "--name", "lead")["card"]
        self.lead = card["ref"]
        states = lambda: {c["ref"]: c["state"] for c in self.cards()}  # noqa: E731
        until("the lead to be idle", lambda: states().get(self.lead) == "idle")
        return self.lead

    def spawn_a_worker(self) -> str:
        spec = {"prompt": "count", "host": "box2", "kind": "fake", "cwd": "~"}
        self.tool("fleet_spawn", {**spec, "join_project": "demo"})
        self.worker = until("the worker", lambda: self.cards("--host", "box2"))[0]["ref"]

        def joined() -> bool:
            projects = self.th.json("group", "ls")["projects"]
            return any(
                p["name"] == "demo" and p["master"] == self.lead and self.worker in p["members"]
                for p in projects
            )

        until("the worker in project demo", joined)
        return f"{self.worker} in project demo, its master is the lead"

    def send_a_message(self) -> str:
        self.tool("fleet_send", {"ref": self.worker, "text": "hello from lead"})

        def answered() -> bool:
            pane = self.th.json("peek", self.worker)["text"]
            return "hello from lead" in pane and "reply: [orberad-message" in pane

        until("the reply", answered)
        return "the worker read it and replied"

    def group_the_worker(self) -> str:
        names = lambda on: [g["name"] for g in self.th.json("group", "ls", on=on)["groups"]]  # noqa: E731
        self.tool("fleet_group", {"op": "new", "args": {"name": "lab"}})
        until("group lab", lambda: "lab" in names("box1"))
        self.tool("fleet_group", {"op": "set", "args": {"ids": [self.worker], "group": "g-lab"}})
        until("the worker in lab", self.in_lab)
        check("lab" in names("box2"), "box2 does not see the group")  # and keeps a copy
        return "lab holds the worker, box2 sees it too"

    def end_the_worker(self) -> str:
        self.tool("fleet_kill", {"ref": self.worker})
        until(
            "the worker to end",
            lambda: any(
                c["ref"] == self.worker and c["state"] == "dead"
                for c in self.cards("--host", "box2")
            ),
        )
        return "ended (lead may end only its own workers)"

    def box2_away(self) -> str:
        self.th.set_down("box2", True)
        began = time.monotonic()
        rows = self.th.json("hosts", "--fresh")["hosts"]
        took = time.monotonic() - began
        status = {row["name"]: row["x"]["status"] for row in rows}["box2"]
        check(status == "unreachable", f"box2 is {status}")
        check(took < AWAY_S, f"orberad hosts took {took:.1f} s")
        began = time.monotonic()
        listed = self.text("ls", "-a")
        listing = time.monotonic() - began
        check(listing < AWAY_S, f"orberad ls took {listing:.1f} s")
        check("(stale)" in listed, f"orberad ls marks nothing as stale:\n{listed}")
        return f"unreachable after {took:.1f} s; its agents are still listed, marked (stale)"

    def box1_away(self) -> str:
        self.th.set_down("box2", False)
        # take the worker out of lab, so that the move of step 9 shows
        self.text("group", "set", "--auto", self.worker)
        check(not self.in_lab(), "the worker is still in lab")
        self.th.set_down("box1", True)
        said = self.text("group", "set", "lab", self.worker, on="box2").strip()
        check(said.startswith("queued:"), f"box2 said: {said}")
        return "box1 holds the groups; box2 keeps the move"

    def box1_back(self) -> str:
        self.th.set_down("box1", False)
        said = self.text("group", "sync", on="box2").strip()
        check(said == "sent 1 kept moves", f"box2 said: {said}")
        check(self.in_lab(), "the worker is not in lab on box1")
        return "the move arrived: lab holds the worker"


STEPS = (
    ("box1 sees box2 over ssh", Demo.both_machines),
    ("start a lead on box1", Demo.start_the_lead),
    ("the lead starts a worker on box2", Demo.spawn_a_worker),
    ("the lead sends the worker a message", Demo.send_a_message),
    ("the lead puts the worker into group lab", Demo.group_the_worker),
    ("the lead ends the worker", Demo.end_the_worker),
    ("box2 goes away", Demo.box2_away),
    ("box1 goes away; on box2, move the worker into lab", Demo.box1_away),
    ("box1 comes back; box2 sends the kept move", Demo.box1_back),
)


def main(root: Path) -> int:
    began = time.monotonic()
    th = twohosts.make(root)
    demo = Demo(th)
    try:
        for number, (what, step) in enumerate(STEPS, 1):
            started = time.monotonic()
            try:
                result = step(demo)
            except Exception as error:
                print(f"demo-two-hosts: step {number} failed: {error}", file=sys.stderr)
                return 1
            took = time.monotonic() - started
            print(f"[{number}/{len(STEPS)}] {what}  {result}  {took:.1f} s", flush=True)
    finally:
        th.stop()
    took = time.monotonic() - began
    print(f"ok: {len(STEPS)} steps in {took:.0f} s; files are left in {th.root}")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
