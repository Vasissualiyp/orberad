"""The generated world of the fixture: agents, hosts, groups and everything beside transcripts.

The set of agents, states and features is fixed, so that tests can name them. The seed changes only
texts and, by a few seconds, times.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field, replace
from typing import Any

from agentctl_core.kernel.clock import iso
from agentctl_core.model import ids
from agentctl_core.model.types import (
    Agent,
    Group,
    LayoutEntry,
    Limit,
    Mark,
    Option,
    Permission,
    Project,
    Question,
    QuestionPart,
    Session,
    TimelineEvent,
    TmuxLoc,
    Workspace,
)
from agentctl_core.web.backend import ModelInfo
from agentctl_core.web.fixture import clean
from agentctl_core.web.fixture.events import timeline

HOME = "/home/alice"
SRC = f"{HOME}/src"
LOCAL = "box1"
EMPTY_SEED = -1

# name -> (colour, is up, is stale, error text)
HOSTS: dict[str, tuple[int, bool, bool, str | None]] = {
    "box1": (39, True, False, None),
    "box2": (141, True, False, None),
    "box3": (208, False, True, "host did not answer in 5 s"),
}

# name -> how the hosts board shows it: (group, number, kind, mode, interactive)
BOARD: dict[str, tuple[str, str, str, str, bool]] = {
    "box1": ("Desk", "1", "desktop", "node", True),
    "box2": ("Servers", "2", "server", "node", True),
    "box3": ("Servers", "3", "server", "agentless", False),
}

HOSTILE = (
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    "[x](javascript:alert(1))",
    "\u202egnp.exe",
    "\x1b[31mred\x1b[0m",
)
LONG_LINE = "x" * 20_000

VERBS = ("Tidy", "Speed up", "Check", "Refactor", "Document", "Test", "Simplify", "Review")
NOUNS = (
    "the parser",
    "the date filter",
    "the cache",
    "the release notes",
    "the error paths",
    "the list view",
    "the index",
    "the upload form",
)

# (number, kind, host, state, age in s, directory under src, what it is for, more record fields)
_AGENTS: tuple[tuple[int, str, str, str, float, str, str, dict[str, Any]], ...] = (
    (1, "claude", "box1", "working", 90, "demo-project", "stream", {}),
    (2, "claude", "box1", "needs_permission", 240, "demo-project", "permission", {"pinned": True}),
    (3, "codex", "box1", "waiting_input", 400, "docs", "question", {}),
    (4, "opencode", "box2", "waiting_input", 560, "sample-app", "multiselect", {}),
    (5, "claude", "box2", "waiting_input", 720, "sample-app", "form", {}),
    (6, "codex", "box1", "limited", 900, "demo-project", "limit", {}),
    (7, "opencode", "box2", "error", 1100, "sample-app", "error", {}),
    (8, "claude", "box1", "done", 1300, "docs", "background", {}),
    (9, "claude", "box1", "dead", 7200, "demo-project", "dead", {}),
    (10, "claude", "box1", "done", 1500, "demo-project", "unseen", {}),
    (11, "codex", "box1", "idle", 3600, "demo-project", "handoff", {}),
    (12, "fake", "box1", "idle", 2400, "docs", "marked", {}),
    (13, "claude", "box1", "working", 150, "demo-project", "parent", {}),
    (14, "claude", "box1", "working", 170, "demo-project", "subagent", {"parent": "claude-fx13"}),
    (15, "claude", "box1", "done", 190, "demo-project", "subagent2", {"parent": "claude-fx13"}),
    (16, "claude", "box3", "working", 5400, "sample-app", "stale", {}),
    (17, "claude", "box1", "done", 2000, "demo-project", "hostile", {}),
    (18, "claude", "box1", "idle", 4800, "docs", "long", {}),
    (19, "fake", "box1", "done", 3000, "sample-app", "plugin", {}),
)


def key_of(number: int, kind: str) -> str:
    return f"{kind}-fx{number:02d}"


KEYS = {purpose: key_of(n, k) for n, k, *_, purpose, _ in _AGENTS}
REFS = {purpose: f"{host}/{key_of(n, k)}" for n, k, host, *_, purpose, _ in _AGENTS}


@dataclass
class World:
    """Everything the fixture holds that a write may change."""

    records: dict[str, Agent] = field(default_factory=dict)
    groups: dict[str, Group] = field(default_factory=dict)
    assign: dict[str, str] = field(default_factory=dict)  # ref -> group id
    projects: dict[str, Project] = field(default_factory=dict)
    layout: dict[str, LayoutEntry] = field(default_factory=dict)
    past: list[Session] = field(default_factory=list)  # conversations no record holds
    outbox: dict[str, dict[str, bytes]] = field(default_factory=dict)  # ref -> name -> content
    workspaces: dict[str, Workspace] = field(default_factory=dict)
    settings: dict[str, dict[str, Any]] = field(default_factory=dict)
    timeline: list[TimelineEvent] = field(default_factory=list)


def ref_of(rec: Agent) -> str:
    return f"{rec.host}/{rec.key}"


def build(seed: int, t0: float, hostile: bool = True) -> World:
    """The world as it is at `t0`; only hosts for seed -1. Not `hostile`: the same world with
    ordinary texts, for people to look at."""
    world = World()
    if seed == EMPTY_SEED:
        return world
    rng = random.Random(seed)  # noqa: S311 - made-up data
    for number, kind, host, state, age, folder, purpose, more in _AGENTS:
        rec = _record(rng, t0, (number, kind, host, state, age, folder))
        rec = replace(rec, **more, **_special(rec, purpose, rng, t0))
        if purpose == "hostile" and not hostile:
            rec = replace(
                rec,
                task=clean.TASK,
                last_prompt=clean.TASK,
                last_output=clean.OUTPUT,
                summary=clean.SUMMARY,
            )
        world.records[rec.key] = rec
    _groups(world)
    _extras(world, rng, t0)
    if not hostile:
        world.outbox[f"box1/{KEYS['background']}"]["build.log"] = clean.BUILD_LOG
    return world


def sentence(rng: random.Random) -> str:
    return f"{rng.choice(VERBS)} {rng.choice(NOUNS)}"


def _record(rng: random.Random, t0: float, row: tuple) -> Agent:
    number, kind, host, state, age, folder = row
    key = key_of(number, kind)
    since = t0 - age - rng.uniform(0, 20)
    task = sentence(rng)
    return Agent(
        key=key,
        host=host,
        kind=kind,
        rev=1,
        state=state,
        state_since=iso(since),
        source="fixture",
        session_id=f"session-{number:02d}",
        tmux=TmuxLoc(socket="/nonexistent/fixture.sock", pane_id=f"%{number}"),
        cwd=f"{SRC}/{folder}",
        project=folder,
        branch="main",
        model={"claude": "opus", "codex": "gpt-5", "opencode": "open-1", "fake": "fake-1"}[kind],
        task=task,
        last_prompt=task,
        last_output=f"{sentence(rng)}: done.",
        started_at=iso(since - 600),
        last_event_at=iso(since),
        last_user_at=iso(since - 60),
    )


def _options(*labels: str) -> tuple[Option, ...]:
    return tuple(Option(n, label, value=label) for n, label in enumerate(labels, 1))


def _choice(key: str, text: str, labels: tuple[str, ...], **more: Any) -> QuestionPart:
    return QuestionPart(key=key, text=text, options=_options(*labels), **more)


def _special(rec: Agent, purpose: str, rng: random.Random, t0: float) -> dict[str, Any]:
    """The record fields that make an agent show one particular feature."""
    fields: dict[str, Any] = {}
    if purpose == "permission":
        prompt = "Run `pytest -q` in demo-project?"
        fields["attention"] = prompt
        yes = ("Yes", "Yes, and don't ask again", "No")
        fields["permission"] = Permission(prompt, _options(*yes))
    elif purpose == "question":
        text = "Which file format should the sample use?"
        part = _choice("q0", text, ("JSON", "CSV"), title="Format")
        fields["attention"], fields["question"] = text, Question("fake", (part,), id="q-single")
    elif purpose == "multiselect":
        text = "Which checks should run?"
        part = _choice("q0", text, ("lint", "types", "tests"), title="Checks", multi=True)
        fields["attention"], fields["question"] = text, Question("form", (part,), id="q-multi")
    elif purpose == "form":
        parts = (
            _choice("q0", "Which release channel?", ("stable", "beta"), title="Channel"),
            QuestionPart(key="q1", text="Name of the release?", kind="text", title="Name"),
            QuestionPart(key="q2", text="How many retries?", kind="number", required=False),
        )
        fields["attention"] = "Which release channel?"
        fields["question"] = Question("claude", parts, id="q-form", title="Release")
    elif purpose == "limit":
        fields["limit"] = Limit("Usage limit reached", reset_at=t0 + 3600, window="5h")
        fields["attention"] = "Usage limit reached"
    elif purpose == "error":
        fields["error_kind"] = "auth"
        fields["attention"] = "The login expired; run the harness and sign in again."
    elif purpose == "background":
        fields["background"] = "3 monitors · 1 shell"
    elif purpose == "unseen":
        fields["summary"] = f"{sentence(rng)} is ready for review"
    elif purpose == "marked":
        fields["mark"] = Mark("done", rec.state_since, rec.state, rec.state_since)
        fields["label"] = "release checklist"
    elif purpose == "parent":
        fields["name"] = "lead"
    elif purpose in ("subagent", "subagent2"):
        fields["spawned_by"] = f"{rec.host}/claude-fx13"
    elif purpose == "hostile":
        fields["task"] = fields["last_prompt"] = " ".join(HOSTILE[:3])
        fields["last_output"] = " ".join(HOSTILE)[:800]
        fields["summary"] = HOSTILE[0]
        fields["seen_at"] = None
    elif purpose == "plugin":
        fields["x"] = {"sample": {"tickets": 3, "note": sentence(rng)}}
        fields["seen_at"] = iso(t0 - 100)
    return fields


def _groups(world: World) -> None:
    for gid, name, colour, order in (
        ("g-demo-project", "demo-project", 39, 1),
        ("g-docs", "docs", 141, 2),
    ):
        rule = {"type": "cwd_prefix", "host": "*", "value": f"~/src/{name}"}
        world.groups[gid] = Group(
            gid,
            name,
            colour,
            order,
            description=f"Work on {name}",
            keywords=(name,),
            rules=(rule,),
        )
    for rec in world.records.values():
        if rec.project in ("demo-project", "docs"):
            world.assign[ref_of(rec)] = f"g-{rec.project}"
    demo = tuple(f"box1/{KEYS[p]}" for p in ("parent", "subagent", "subagent2", "stream"))
    docs = tuple(f"box1/{KEYS[p]}" for p in ("background", "marked"))
    world.projects["p-demo-project"] = Project(
        "p-demo-project", "demo-project", "g-demo-project", demo, master=demo[0]
    )
    world.projects["p-docs"] = Project("p-docs", "docs", "g-docs", docs)
    world.layout = {
        "g-demo-project": LayoutEntry(0.0, 0.0, 160.0, by="web"),
        "g-docs": LayoutEntry(420.0, 80.0, 120.0, by="web"),
    }


def _extras(world: World, rng: random.Random, t0: float) -> None:
    _handoff(world, KEYS["handoff"], KEYS["unseen"])
    world.past = [
        Session(kind, host, f"session-past-{n}", f"{SRC}/{folder}", title, iso(t0 - n * 86400))
        for n, (kind, host, folder, title) in enumerate(PAST, 1)
    ]
    note = f"# Report\n\n{sentence(rng)}.\n".encode()
    world.outbox = {
        f"box1/{KEYS['unseen']}": {"report.md": note, "results.csv": b"name,value\nalice,1\n"},
        f"box1/{KEYS['background']}": {"build.log": b"build ok\n" * 40},
    }
    world.workspaces = {
        w.id: w
        for w in (
            Workspace("w-main", "Main", 1, _split(_panel("list"), _panel("chat")), iso(t0 - 900)),
            Workspace(
                "w-review",
                "Review",
                1,
                _split(_panel("chat", "stream"), _panel("chat", "unseen"), "v"),
                iso(t0 - 800),
            ),
            Workspace(
                "w-plugin",
                "Plugins",
                1,
                _split(_panel("chat", "stream"), _missing()),
                iso(t0 - 700),
            ),
        )
    }
    world.settings = {
        "core": {"web.session.idle_days": 7, "web.session.absolute_days": 90},
        "fixture": {"greeting": "hello", "limit": 5, "verbose": False},
    }
    pair = (REFS["stream"], REFS["parent"])
    world.timeline = timeline(
        list(world.records.values()), world.assign, rng, t0, sentence, pair=pair
    )


def _handoff(world: World, giver: str, taker: str) -> None:
    old, new = world.records[giver], world.records[taker]
    link = {"sid": ids.sid(old.host, giver), "id": "ho-1", "kind": old.kind}
    world.records[taker] = replace(new, handoff_from={"ref": ref_of(old), **link})
    link = {"sid": ids.sid(new.host, taker), "id": "ho-1", "kind": new.kind}
    world.records[giver] = replace(old, handoff_to=({"ref": ref_of(new), **link},))


# (kind, host, directory under src, title) of past sessions, newest first
PAST = (
    ("claude", "box1", "demo-project", "Trace a slow start"),
    ("codex", "box1", "docs", "Rewrite the install page"),
    ("claude", "box2", "sample-app", "Add a health endpoint"),
)


def _panel(panel: str, purpose: str = "") -> dict[str, Any]:
    state = {"ref": f"box1/{KEYS[purpose]}"} if purpose else {}
    pid = f"p-{panel}{purpose or 'one'}"[:14]  # as the server takes it
    return {"type": "panel", "id": pid, "panel": panel, "state": state}


def _missing() -> dict[str, Any]:
    """A panel of a plugin that is not installed."""
    return {"type": "panel", "id": "p-missing1", "panel": "x-missing", "state": {"kept": 1}}


def _split(a: dict[str, Any], b: dict[str, Any], direction: str = "h") -> dict[str, Any]:
    return {"type": "split", "dir": direction, "ratio": 0.5, "a": a, "b": b}


KIND_LABELS = {"claude": "Claude Code", "codex": "Codex", "opencode": "OpenCode", "fake": "Fake"}
KIND_CAPS = {
    "claude": ("answer", "models", "questions", "resume"),
    "codex": ("answer", "models", "questions", "resume"),
    "opencode": ("answer", "models", "questions"),
    "fake": ("answer", "questions"),
}


def _models(provider: str, *names: str, denied: str = "") -> tuple[ModelInfo, ...]:
    return tuple(
        ModelInfo(n, n.title(), provider, default=i == 0, denied=n == denied)
        for i, n in enumerate(names)
    )


MODELS: dict[str, tuple[ModelInfo, ...]] = {
    "claude": _models("anthropic", "opus", "sonnet", "haiku"),
    "codex": _models("openai", "gpt-5", "gpt-5-mini"),
    "opencode": _models("open", "open-1", "open-1-pro", denied="open-1-pro"),
    "fake": _models("fixture", "fake-1"),
}

# The directories every host of the fixture has.
DIRS: dict[str, tuple[str, ...]] = {
    "/": ("home",),
    "/home": ("alice",),
    HOME: ("src",),
    SRC: ("demo-project", "docs", "sample-app"),
    f"{SRC}/demo-project": ("src", "tests"),
    f"{SRC}/demo-project/src": (),
    f"{SRC}/demo-project/tests": (),
    f"{SRC}/docs": (),
    f"{SRC}/sample-app": ("web",),
    f"{SRC}/sample-app/web": (),
}


def hex_colour(colour: int) -> str:
    """The RGB of an xterm-256 colour of the cube or the grey ramp."""
    if colour >= 232:
        grey = 8 + (colour - 232) * 10
        return f"#{grey:02x}{grey:02x}{grey:02x}"
    levels = (0, 95, 135, 175, 215, 255)
    index = max(colour - 16, 0)
    return "#" + "".join(f"{levels[index // step % 6]:02x}" for step in (36, 6, 1))
