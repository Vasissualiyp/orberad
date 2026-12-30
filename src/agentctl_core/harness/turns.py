"""The conversation as every harness shows it: draft turns, tool summaries, caps, redaction and the
page that goes out. The screen page stands in when there is no conversation to read."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from agentctl_core.harness.tools import (
    CONTENT,
    DraftTool,
    edit_diff,
    hidden,
    tool_kind,
    tool_summary,
)
from agentctl_core.kernel import clock, redact
from agentctl_core.kernel.errors import NotFound, TmuxError
from agentctl_core.model.types import Agent, Option, Tool, ToolOutput, Turn, TurnPage
from agentctl_core.tmux import server as tmux

CAP_TEXT, CAP_THINK, CAP_INPUT, HEAD_LINES, TAIL_LINES = 8000, 400, 2048, 20, 5
CAP_PAGE, MAX_LIMIT = 256 * 1024, 200
SCREEN_LINES = 200
_LINE = 600  # characters of one output line
_HUGE = 2000  # characters of the text of a turn that alone is over the page cap


@dataclass
class Draft:
    id: str
    ts: str
    role: str  # model.turns.ROLES
    text: str = ""
    thinking: str = ""
    marker: str | None = None
    tools: list[DraftTool] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)  # model, tokens_out, source_row, reset_at
    start: int = 0  # position where the turn starts (byte offset or message seq)
    end: int = 0  # position after its last row
    touched: int = 0  # position after the last row that changed it (a tool result included)
    key: str = ""  # assembler-private (claude message id)


@dataclass
class RawPage:
    drafts: list[Draft]
    cursor: str
    first: str
    truncated_before: bool = False
    partial: bool = False
    more: bool = False
    reset: bool = False
    source: str = "transcript"


def iso(ts: Any) -> str:
    """ISO-8601 of ISO text or epoch seconds/milliseconds; "" when unknown."""
    if isinstance(ts, str) and not re.fullmatch(r"\d+(\.\d+)?", ts):
        ts = clock.parse(ts.replace("Z", "+00:00")) or None
    if ts in (None, ""):
        return ""
    try:
        value = float(ts)
        return clock.iso(value / 1000 if value > 1e11 else value)
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def blocks_text(content: Any) -> str:
    """The text of a message content that is a string or a list of blocks."""
    if isinstance(content, str):
        return content
    parts = []
    for block in content if isinstance(content, list) else []:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict):
            kind = block.get("type")
            if kind in ("text", "input_text", "output_text", "Text"):
                if isinstance(block.get("text"), str):
                    parts.append(block["text"])
            elif kind in ("image", "input_image", "image_url"):
                parts.append("[image]")
    return "\n".join(parts)


def _trim(inp: dict[str, Any]) -> dict[str, Any]:
    """The input as bounded values, at most CAP_INPUT bytes of JSON."""
    for cap in (600, 240, 80, 24):
        out = {}
        for key, value in inp.items():
            text = value if isinstance(value, str) else json.dumps(value, default=str)
            if isinstance(value, (int, float, type(None))) or len(text) <= cap:
                out[key] = value
            else:
                out[key] = text[:cap] + "…"
        if len(json.dumps(out, ensure_ascii=False, default=str).encode()) <= CAP_INPUT:
            return out
    return {str(key)[:80]: "…" for key in list(inp)[:12]}


def _output(t: DraftTool, ref: str, hide: bool) -> ToolOutput | None:
    if t.text is None:
        return None
    nbytes = t.nbytes if t.nbytes is not None else len(t.text.encode("utf-8", "replace"))
    if hide:
        return ToolOutput(redact.HIDDEN, "", 0, nbytes, t.is_error, ref)
    lines = redact.text(t.text).splitlines()  # whole text first: a key block spans head and tail
    long = len(lines) > HEAD_LINES + TAIL_LINES
    head, tail = (
        "\n".join(x if len(x) <= _LINE else x[:_LINE] + "…" for x in part)
        for part in (lines[:HEAD_LINES] if long else lines, lines[-TAIL_LINES:] if long else [])
    )
    return ToolOutput(head, tail, len(lines), nbytes, t.is_error, ref)


def _finish_tool(t: DraftTool, turn_id: str) -> Tool:
    hide = hidden(t)
    raw = None if t.raw is None else redact.text(t.raw)
    # redacted before anything is derived or cut, so no half of a secret survives a cap
    inp = redact.value(t.input)
    shown = inp or ({"input": raw} if raw else {})
    if hide:
        shown = {k: redact.HIDDEN if CONTENT.fullmatch(k) else v for k, v in shown.items()}
    output = _output(t, f"{turn_id}/{t.id}", hide)
    diff = None if hide else edit_diff(t.name, inp, raw)[0]
    subagent = redact.value(t.subagent)
    summary, kind = tool_summary(t.name, inp, raw), tool_kind(t.name)
    return Tool(t.id, t.name, kind, summary, _trim(shown), output, diff, t.background, subagent)


def finish(d: Draft, seq: int) -> Turn:
    """The draft as it goes out: capped and redacted."""
    text = redact.text(d.text)
    meta = {k: v for k, v in d.meta.items() if k not in ("cursor_start", "cursor_end")}
    return Turn(
        id=d.id,
        seq=seq,
        ts=d.ts,
        role=d.role,
        text=text[:CAP_TEXT],
        text_truncated=len(text) > CAP_TEXT,
        thinking=redact.text(d.thinking)[:CAP_THINK] or None,
        tools=tuple(_finish_tool(t, d.id) for t in d.tools),
        marker=d.marker,
        meta=redact.value(meta),
    )


def open_turn(drafts: Sequence[Draft]) -> Draft | None:
    """The newest assistant turn when nobody typed anything after it: it can still change."""
    for d in reversed(drafts):
        if d.role in ("user", "assistant"):
            return d if d.role == "assistant" else None
    return None


def live(rec: Agent, last: Turn | None) -> tuple[Turn, ...]:
    """The turn that says what the agent waits for right now, if it does."""
    options: tuple[Option, ...] = ()
    since, meta = "", {}
    if rec.state == "needs_permission":
        prefix, marker, since = "p", "permission_pending", rec.state_since
        text = (rec.permission.text if rec.permission else "") or rec.attention
        options = rec.permission.options if rec.permission else ()
    elif rec.state == "waiting_input":
        prefix, marker, text = "w", "waiting_input", rec.attention
        options = rec.question.parts[0].options if rec.question and rec.question.parts else ()
    elif rec.state == "limited" and not (last and last.marker == "limit"):
        prefix, marker = "l", "limit"
        text = (rec.limit.text if rec.limit else "") or rec.attention
        meta = {"reset_at": rec.limit.reset_at if rec.limit else None}
    else:
        return ()
    shown = tuple(
        replace(o, label=redact.text(o.label), description=redact.text(o.description))
        for o in options
    )
    turn = Turn(f"{prefix}:{rec.state_since}", ts=rec.state_since or clock.iso(), role="event")
    text = redact.text(text)[:CAP_TEXT]
    return (replace(turn, marker=marker, text=text, options=shown, expect_since=since, meta=meta),)


def _size(turns: Sequence[Turn]) -> int:
    data = [asdict(t) for t in turns]
    return len(json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str).encode())


def _shrink(turn: Turn) -> Turn:
    """A turn that alone is over the page cap: the start of its text and its tools' summaries."""
    tools = tuple(
        replace(t, input={}, diff=None, output=o and replace(o, head=o.head[:500], tail=""))
        for t in turn.tools
        for o in (t.output,)
    )
    return replace(turn, text=turn.text[:_HUGE], text_truncated=True, tools=tools)


def respond(
    rec: Agent,
    raw: RawPage,
    *,
    since: str | None,
    before: str | None,
    live_turns: bool = True,
) -> TurnPage:
    """Finish and number a page, fit it under CAP_PAGE and add the live turn to the newest page."""
    turns = [finish(d, i) for i, d in enumerate(raw.drafts, 1)]
    lo, hi = 0, len(turns)
    # A page that continues forward loses its newest turns, any other its oldest.
    forward = raw.more or (since is not None and not raw.reset)
    sizes = [_size([t]) for t in turns]
    total = sum(sizes)
    while hi - lo > 1 and total > CAP_PAGE:
        if forward:
            hi -= 1
            total -= sizes[hi]
        else:
            total -= sizes[lo]
            lo += 1
    cursor, first, truncated, more = raw.cursor, raw.first, raw.truncated_before, raw.more
    if hi < len(turns):
        cursor, more = raw.drafts[hi - 1].meta["cursor_end"], True
    if lo:
        first, truncated = raw.drafts[lo].meta["cursor_start"], True
    turns = turns[lo:hi]
    if len(turns) == 1 and total > CAP_PAGE:
        turns = [_shrink(turns[0])]
    if live_turns and before is None:
        turns += live(rec, turns[-1] if turns else None)
    numbered = tuple(replace(t, seq=i) for i, t in enumerate(turns, 1))
    page = TurnPage(numbered, cursor, first, truncated, raw.partial, more, raw.reset, raw.source)
    return replace(page, kind=rec.kind, key=rec.key)


def screen_page(rec: Agent, cursor: str | None = None, *, before: str | None = None) -> TurnPage:
    """One turn holding the screen; empty if `cursor` is still current or older turns are asked."""
    if rec.tmux is None or not rec.tmux.pane_id:
        raise NotFound("the agent has no pane")
    try:
        screen = tmux.server_for(rec).capture(rec.tmux.pane_id, lines=SCREEN_LINES).text
    except TmuxError as error:
        raise NotFound(f"the screen cannot be read: {error}") from None
    shown = redact.text(screen)
    cut = len(shown) > CAP_TEXT
    shown = shown[-CAP_TEXT:]  # the newest part is at the bottom
    current = "s" + hashlib.sha1(shown.encode("utf-8", "replace")).hexdigest()[:12]  # noqa: S324
    turns: tuple[Turn, ...] = ()
    if before is None and cursor != current:
        turn = Turn("screen", seq=1, ts=clock.iso(), role="event", marker="screen", text=shown)
        turns = (replace(turn, text_truncated=cut),)
    return TurnPage(turns, cursor=current, source="screen", kind=rec.kind, key=rec.key)


def clamp(limit: Any) -> int:
    """1..MAX_LIMIT, 40 on bad input."""
    try:
        return max(1, min(int(limit), MAX_LIMIT))
    except (TypeError, ValueError, OverflowError):
        return 40
