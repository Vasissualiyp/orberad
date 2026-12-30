"""The conversations of the fixture's agents, and how one is paged.

A row is a turn and the number of the change that last touched it. A page cursor names the newest
change the reader has seen, so a turn that grows is sent again under the same id.
"""

from __future__ import annotations

import random
import re
from collections.abc import Sequence
from dataclasses import replace

from agentctl_core.kernel.clock import iso, parse
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model.types import Agent, Tool, ToolOutput, Turn, TurnPage
from agentctl_core.web.fixture import clean
from agentctl_core.web.fixture.data import HOSTILE, KEYS, LONG_LINE, sentence

LONG_TURNS = 300
TEXT_CAP = 8000
MAX_LIMIT = 200
FULL_LOG = "\n".join(f"line {i}: ok" for i in range(1, 121))
DIFF = """--- a/src/app.py
+++ b/src/app.py
@@ -1,4 +1,5 @@
 def total(rows):
-    return sum(rows)
+    paid = [row for row in rows if row > 0]
+    return sum(paid)

"""


class Rows:
    """The conversation of one agent: turns in order, each with the change that last wrote it."""

    def __init__(self, turns: Sequence[Turn] = ()) -> None:
        self.turns: list[Turn] = list(turns)
        self.mods: list[int] = [0] * len(self.turns)

    def put(self, turn: Turn, mod: int) -> None:
        """Append, or replace the turn of the same id."""
        for i in range(len(self.turns) - 1, -1, -1):
            if self.turns[i].id == turn.id:
                self.turns[i], self.mods[i] = turn, mod
                return
        self.turns.append(turn)
        self.mods.append(mod)

    def next_id(self) -> str:
        return f"t{len(self.turns) + 1:04d}"


def page(
    rows: Rows,
    *,
    mark: str,
    since: str | None,
    before: str | None,
    around: str | None,
    limit: int,
    top: int,
) -> TurnPage:
    """One page; `mark` names this conversation and `top` is the newest change anywhere."""
    limit = max(1, min(limit, MAX_LIMIT))
    total = len(rows.turns)
    if around is not None:
        at = next((i for i, t in enumerate(rows.turns) if t.id == around), None)
        if at is None:
            raise NotFound(f"no turn {around!r}")
        lo = max(0, min(at - limit // 2, total - limit))
        return _onwards(rows, lo, limit, mark, top)
    if before is not None:
        end = _cursor(before, mark, "b", total)
        if end is None:
            return _newest(rows, mark, limit, top, reset=True)
        return _cut(rows, range(max(0, end - limit), end), mark, top)
    if since is None:
        return _newest(rows, mark, limit, top, reset=False)
    after = _cursor(since, mark, "a", total)
    if after is not None:
        return _onwards(rows, after, limit, mark, top)
    seen = _cursor(since, mark, "", top)
    if seen is None:
        return _newest(rows, mark, limit, top, reset=True)
    changed = sorted((mod, i) for i, mod in enumerate(rows.mods) if mod > seen)
    more = len(changed) > limit
    if more:
        changed = changed[:limit]
    cursor = changed[-1][0] if more else top
    picked = sorted(i for _, i in changed)
    turns = tuple(rows.turns[i] for i in picked)
    return TurnPage(turns, cursor=f"{mark}.{cursor}", more=more, source="fake")


def _cursor(text: str, mark: str, prefix: str, top: int) -> int | None:
    """The number in a cursor of this conversation, or None when it does not fit."""
    match = re.fullmatch(rf"{re.escape(mark)}\.{prefix}(\d{{1,12}})", text)
    if match is None or int(match[1]) > top:
        return None
    return int(match[1])


def _onwards(rows: Rows, start: int, limit: int, mark: str, top: int) -> TurnPage:
    """The turns from a position on. One that does not reach the newest names where to go on."""
    end = min(len(rows.turns), start + limit)
    page = _cut(rows, range(start, end), mark, top)
    return page if end == len(rows.turns) else replace(page, cursor=f"{mark}.a{end}", more=True)


def _newest(rows: Rows, mark: str, limit: int, top: int, *, reset: bool) -> TurnPage:
    total = len(rows.turns)
    return _cut(rows, range(max(0, total - limit), total), mark, top, reset=reset)


def _cut(rows: Rows, span: range, mark: str, top: int, *, reset: bool = False) -> TurnPage:
    turns = tuple(rows.turns[i] for i in span)
    return TurnPage(
        turns,
        cursor=f"{mark}.{top}",
        first=f"{mark}.b{span.start}" if turns else "",
        truncated_before=span.start > 0,
        reset=reset,
        source="fake",
    )


def build(rec: Agent, rng: random.Random, t0: float, hostile: bool = True) -> Rows:
    """The conversation an agent has had by `t0`."""
    if rec.key == KEYS["long"]:
        turns = _long(rng)
    else:
        turns = _opening(rec, rng)
        special = _SPECIAL if hostile else {**_SPECIAL, **_CLEAN}
        turns += special.get(rec.key, _plain if hostile else _plain_clean)(rec, rng)
    start = parse(rec.state_since) - 3 * len(turns)
    return Rows(
        [
            _stamp(turn, i, start + 3 * i + rng.uniform(0, 1) if start < t0 else t0)
            for i, turn in enumerate(turns, 1)
        ]
    )


def _stamp(turn: dict, number: int, at: float) -> Turn:
    return Turn(id=f"t{number:04d}", seq=number, ts=iso(at), **turn)


def _say(role: str, text: str, **more) -> dict:
    return {"role": role, "text": text, **more}


def _mark(marker: str, text: str, **more) -> dict:
    return {"role": "event", "text": text, "marker": marker, **more}


def _tool(number: int, name: str, kind: str, summary: str, **more) -> Tool:
    return Tool(f"tool-{number}", name, kind, summary, **more)


def _output(text: str, *, error: bool = False, full_ref: str = "") -> ToolOutput:
    lines = text.splitlines()
    return ToolOutput(
        head="\n".join(lines[:20]),
        tail="\n".join(lines[-5:]) if len(lines) > 20 else "",
        lines=len(lines),
        bytes=len(text.encode()),
        is_error=error,
        full_ref=full_ref,
    )


def _opening(rec: Agent, rng: random.Random) -> list[dict]:
    return [
        _say("user", rec.task or sentence(rng)),
        _say(
            "assistant",
            f"I will look at the code first. {sentence(rng)}.",
            thinking=f"The request is about {sentence(rng).lower()}.",
            tools=(
                _tool(
                    1,
                    "Read",
                    "read",
                    "Read src/app.py",
                    input={"path": "src/app.py"},
                    output=_output("def total(rows):\n    return sum(rows)\n"),
                ),
                _tool(
                    2,
                    "Grep",
                    "search",
                    "Search for total(",
                    input={"pattern": "total\\("},
                    output=_output("src/app.py:1:def total(rows):"),
                ),
            ),
        ),
    ]


def _plain(rec: Agent, rng: random.Random) -> list[dict]:
    return [_say("assistant", f"{sentence(rng)}: done.\n\n- one\n- two\n\n```\nactl ls\n```")]


def _tools(rec: Agent, rng: random.Random, log: str = FULL_LOG) -> list[dict]:
    """The stream agent: every kind of tool row, a diff and a command still running."""
    return [
        _say(
            "assistant",
            "Editing and running the tests.",
            tools=(
                _tool(3, "Edit", "edit", "Edit src/app.py (+2 -1)", diff=DIFF),
                _tool(
                    4,
                    "Bash",
                    "bash",
                    "$ pytest -q",
                    input={"command": "pytest -q"},
                    output=_output(log, full_ref="tool-4"),
                ),
                _tool(5, "WebFetch", "web", "Fetch https://example.com/docs"),
                _tool(
                    6,
                    "Agent",
                    "agent",
                    "Ask a helper to read the tests",
                    subagent={"ref": f"box1/{KEYS['subagent']}", "title": "Read the tests"},
                ),
                _tool(7, "lookup", "mcp", "lookup docs", output=_output("no match", error=True)),
                _tool(8, "Todo", "other", "Update the plan"),
                _tool(9, "Bash", "bash", "$ sleep 600", background=True),
            ),
        )
    ]


def _permission(rec: Agent, rng: random.Random) -> list[dict]:
    prompt = rec.permission.text
    return [
        _say(
            "assistant",
            "I need to run the tests.",
            tools=(_tool(3, "Bash", "bash", "$ pytest -q", input={"command": "pytest -q"}),),
        ),
        _mark("permission_pending", prompt, options=rec.permission.options),
    ]


def _question(rec: Agent, rng: random.Random) -> list[dict]:
    part = rec.question.parts[0]
    return [
        _say("assistant", "I have a question before going on."),
        _mark("waiting_input", part.text, options=part.options),
    ]


def _limit(rec: Agent, rng: random.Random) -> list[dict]:
    return [_say("assistant", "Halfway through."), _mark("limit", rec.limit.text)]


def _error(rec: Agent, rng: random.Random) -> list[dict]:
    return [_say("system", "Request refused"), _mark("api_error", rec.attention)]


# A line with the colours a capture can hold: the 16 named ones, the 256 and a truecolour.
COLOURS = (
    "".join(f"\x1b[{c}m{c}\x1b[0m " for c in (*range(30, 38), *range(90, 98)))
    + "\n"
    + "".join(f"\x1b[{c}m {c} \x1b[0m" for c in (*range(40, 48), *range(100, 108)))
    + "\n\x1b[38;5;208morange\x1b[0m \x1b[48;2;30;90;160;38;5;231mtruecolour\x1b[0m"
    + " \x1b[1mbold\x1b[0m \x1b[2mdim\x1b[0m \x1b[4;9munderline\x1b[0m \x1b[7mreverse\x1b[0m"
)


def _background(
    rec: Agent,
    rng: random.Random,
    screen: Sequence[str] = (*(f"$ step {i}" for i in range(3)), COLOURS),
) -> list[dict]:
    """Every marker that an agent at rest can show."""
    return [
        _mark("compact", "Conversation compacted"),
        _mark("queued", "A message is queued"),
        _mark("interrupted", "Interrupted by the user"),
        _mark("screen", "\n".join(screen)),
        _mark("background_started", "Watching the build"),
        _mark("background_done", "A shell finished"),
        _say("tool", "watch: build ok"),
        _say("assistant", f"{sentence(rng)}. The monitor is still running."),
    ]


def _overlong(rec: Agent, rng: random.Random) -> list[dict]:
    words = " ".join(sentence(rng) for _ in range(900))
    return [
        _say("assistant", words[:TEXT_CAP], text_truncated=True),
        _say("assistant", "| name | value |\n| --- | --- |\n| alpha | 1 |\n\n" + "a" * 300),
    ]


def _hostile(rec: Agent, rng: random.Random) -> list[dict]:
    text = "\n\n".join(HOSTILE)
    log = f"{HOSTILE[0]}\n{LONG_LINE}\n"
    return [
        _say("user", text),
        _say(
            "assistant",
            f"{text}\n\n```html\n{HOSTILE[1]}\n```",
            tools=(
                _tool(
                    3,
                    HOSTILE[0],
                    "other",
                    HOSTILE[1],
                    input={"html": HOSTILE[1]},
                    output=_output(log, full_ref="tool-3"),
                ),
            ),
        ),
        _say("assistant", LONG_LINE[:TEXT_CAP], text_truncated=True),
    ]


def _long(rng: random.Random) -> list[dict]:
    return [
        _say("user" if i % 2 == 0 else "assistant", f"{i + 1}. {sentence(rng)}")
        for i in range(LONG_TURNS)
    ]


def _plain_clean(rec: Agent, rng: random.Random) -> list[dict]:
    return [_say("assistant", f"{sentence(rng)}: done.\n\n{clean.PLAIN}")]


def _background_clean(rec: Agent, rng: random.Random) -> list[dict]:
    return _background(rec, rng, (*clean.STEPS, clean.COLOURS))


def _tools_clean(rec: Agent, rng: random.Random) -> list[dict]:
    return _tools(rec, rng, clean.FULL_LOG)


def _report(rec: Agent, rng: random.Random) -> list[dict]:
    return [
        _say("assistant", clean.REPORT, text_truncated=True),
        _say("assistant", clean.TABLE),
    ]


def _templates(rec: Agent, rng: random.Random) -> list[dict]:
    """In the place of the hostile conversation: the same turns and tool."""
    output = _output(clean.LOG, full_ref="tool-3")
    tool = _tool(
        3, clean.TOOL_NAME, "other", clean.TOOL_SUMMARY, input=clean.TOOL_INPUT, output=output
    )
    return [
        _say("user", clean.ASK),
        _say("assistant", clean.ANSWER, tools=(tool,)),
        _say("assistant", clean.NOTES, text_truncated=True),
    ]


_SPECIAL = {
    KEYS["stream"]: _tools,
    KEYS["permission"]: _permission,
    KEYS["question"]: _question,
    KEYS["multiselect"]: _question,
    KEYS["form"]: _question,
    KEYS["limit"]: _limit,
    KEYS["error"]: _error,
    KEYS["background"]: _background,
    KEYS["unseen"]: _overlong,
    KEYS["hostile"]: _hostile,
}


_CLEAN = {
    KEYS["stream"]: _tools_clean,
    KEYS["background"]: _background_clean,
    KEYS["unseen"]: _report,
    KEYS["hostile"]: _templates,
}


def full_outputs(rec_key: str, hostile: bool = True) -> dict[str, str]:
    """The whole text behind each `full_ref` of that agent's tools."""
    if rec_key == KEYS["stream"]:
        return {"tool-4": FULL_LOG if hostile else clean.FULL_LOG}
    if rec_key == KEYS["hostile"]:
        return {"tool-3": f"{HOSTILE[0]}\n{LONG_LINE}\n" if hostile else clean.LOG}
    return {}
