"""The fake harness and the fake agent program, used by tests and demos."""

from __future__ import annotations

import dataclasses
import json
import os
import re
from collections.abc import Mapping
from typing import Any

from agentctl_core.harness import common, prompts
from agentctl_core.harness.claude import hooks, questions, submit
from agentctl_core.harness.fake import log
from agentctl_core.kernel import redact, selfcmd, text
from agentctl_core.kernel.errors import NotFound, Refused
from agentctl_core.model.types import (
    Agent,
    Answer,
    Launch,
    LaunchSpec,
    Option,
    PaneText,
    Patch,
    Permission,
    Question,
    Turn,
    TurnPage,
)

AGENT_MODULE = "agentctl_core.harness.fake.agent"
LOG_FILE = "fake.jsonl"
TEXT_CAP = 8000
CURSOR = re.compile(r"b(\d{1,18})")
PERMISSION_OPTIONS = (Option(1, "Yes"), Option(2, "Yes, always"), Option(3, "No"))


def _capped(value: Any, limit: int) -> str:
    """Display text, capped, that can always be written as UTF-8."""
    capped = text.cap(text.plain(value), limit)[0]
    return capped.encode("utf-8", "replace").decode("utf-8")


def _question(payload: Mapping[str, Any]) -> Question | None:
    """The question of an AskUserQuestion call, recorded as Claude's are."""
    found = questions.from_ask(payload.get("tool_input"))
    return None if found is None else dataclasses.replace(found, kind="fake")


def _turns(rows: list[log.Row]) -> list[tuple[int, dict[str, Any]]]:
    """(offset of the first row, newest row) of every turn, in the order the turns began."""
    found: dict[str, tuple[int, dict[str, Any]]] = {}
    for row in rows:
        start = found[row.data["id"]][0] if row.data["id"] in found else row.start
        found[row.data["id"]] = (start, row.data)
    return list(found.values())


def _page(
    rec: Agent, turns: list[tuple[int, dict[str, Any]]], cursor: int, **more: Any
) -> TurnPage:
    out = []
    for seq, (_, data) in enumerate(turns, 1):
        shown = redact.text(str(data.get("text", "")))
        out.append(
            Turn(
                id=data["id"],
                seq=seq,
                ts=str(data.get("ts", "")),
                role=str(data.get("role", "assistant")),
                text=shown[:TEXT_CAP],
                text_truncated=len(shown) > TEXT_CAP,
            )
        )
    first = f"b{turns[0][0]}" if turns else ""
    return TurnPage(
        tuple(out),
        cursor=f"b{cursor}",
        first=first,
        source="fake",
        kind=rec.kind,
        key=rec.key,
        **more,
    )


def _offset(cursor: str, boundaries: set[int]) -> int | None:
    """The byte offset of a cursor, or None when it does not fit this log."""
    match = CURSOR.fullmatch(cursor)
    offset = int(match[1]) if match else None
    return offset if offset in boundaries else None


def _newest(rec: Agent, rows: list[log.Row], end: int, limit: int, reset: bool) -> TurnPage:
    turns = _turns(rows)
    return _page(rec, turns[-limit:], end, truncated_before=len(turns) > limit, reset=reset)


def _since(rec: Agent, rows: list[log.Row], offset: int, end: int, limit: int) -> TurnPage:
    fresh = [row for row in rows if row.start >= offset]
    changed = _turns(fresh)
    more = len(changed) > limit
    if more:
        end = changed[limit][0]  # the next page starts with the first turn left out
        changed = changed[:limit]
    wanted = {data["id"] for _, data in changed}
    everything = _turns([row for row in rows if row.start < end])
    assistants = [data for _, data in everything if data.get("role") == "assistant"]
    if assistants and not assistants[-1].get("final"):
        wanted.add(assistants[-1]["id"])  # still open: send it again
    return _page(rec, [t for t in everything if t[1]["id"] in wanted], end, more=more)


def read_page(
    rec: Agent, path: str, cursor: str | None, limit: int, before: str | None
) -> TurnPage:
    try:
        rows, end = log.read(path)
    except OSError:
        if rec.state == "dead":
            raise NotFound("the agent has no conversation log") from None
        rows, end = [], 0  # a new agent that has not written its log yet
    limit = max(1, limit)
    boundaries = {0, end, *(row.start for row in rows)}
    wanted = before if before is not None else cursor
    if wanted is None:
        return _newest(rec, rows, end, limit, reset=False)
    offset = _offset(wanted, boundaries)
    if offset is None:
        return _newest(rec, rows, end, limit, reset=True)
    if before is None:
        return _since(rec, rows, offset, end, limit)
    older = [turn for turn in _turns(rows) if turn[0] < offset]
    return _page(rec, older[-limit:], offset, truncated_before=len(older) > limit)


class Fake:
    """A small terminal program that emits Claude Code shaped hooks."""

    id = "fake"
    label = "Fake agent"
    caps = frozenset({"hooks", "submit", "answer", "transcript", "questions"})

    def launch(self, spec: LaunchSpec) -> Launch:
        argv = selfcmd.module_argv(AGENT_MODULE, "--key", spec.key)
        argv += ["--hook", json.dumps(list(spec.hook_argv))]
        argv += ["--log", os.path.join(spec.run_dir, LOG_FILE)]
        argv += ["--work-s", str(spec.settings.get("work_s", 0.2))]
        if spec.mcp is not None:
            argv += ["--mcp", json.dumps(spec.mcp)]
        if spec.prompt:
            argv += ["--prompt", spec.prompt]
        return Launch(
            argv=tuple(argv),
            window_name=common.window_name("fake", spec.cwd),
        )

    def on_hook(
        self, event: str, payload: Mapping[str, Any], rec: Agent | None = None
    ) -> Patch | None:
        patch = hooks.map_event(event, payload, rec)
        if patch is None:
            return None
        extra: dict[str, Any] = {}
        if patch.state == "needs_permission":
            asked = patch.fields.get("attention", "")
            name, given = payload.get("tool_name"), payload.get("tool_input")
            extra["permission"] = Permission(
                text=asked,
                options=PERMISSION_OPTIONS,
                **prompts.approval(name, given, asked, "command"),
            )
        elif event == "PreToolUse" and patch.state == "waiting_input":
            question = _question(payload)
            if question is not None:
                extra["question"] = question
        return dataclasses.replace(patch, fields={**patch.fields, **extra}) if extra else patch

    def scrape(self, pane: PaneText, rec: Agent | None = None) -> Patch | None:
        return None

    def transcript(
        self, rec: Agent, cursor: str | None = None, limit: int = 40, *, before: str | None = None
    ) -> TurnPage:
        if rec.run_dir:
            path = os.path.join(rec.run_dir, LOG_FILE)
        elif rec.transcript_path:
            path = rec.transcript_path
        else:
            raise NotFound("the agent has no conversation log")
        return read_page(rec, path, cursor, limit, before)

    def answer(self, rec: Agent, answer: Answer) -> None:
        """A permission's number, or one line for each part of a question."""
        if rec.state == "needs_permission" or not rec.question:
            lines = [answer.choice or ""]
        else:
            given = {part.get("key"): part for part in answer.parts}
            lines = []
            for part in rec.question.parts:
                one = given.get(part.key) or {}
                lines.append(", ".join(map(str, one.get("values") or ())) or one.get("text") or "")
        if not all(lines):
            raise Refused("bad_request", "the answer is empty")
        for line in lines:
            submit.submit_to(rec, line, enters=1)

    def submit(self, rec: Agent, text: str) -> None:
        submit.submit_to(rec, text, enters=1)


HARNESS = Fake()
