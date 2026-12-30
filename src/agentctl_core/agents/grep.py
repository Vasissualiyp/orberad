"""Search the content of past sessions: what people and models said, redacted before it is
searched. ripgrep, when there, only narrows which files are read."""

from __future__ import annotations

import contextlib
import re
import shutil
import sqlite3
import subprocess
import time
from collections.abc import Iterator
from typing import Any

from agentctl_core.agents import records, sessions
from agentctl_core.harness.claude import transcript as claude
from agentctl_core.harness.codex import transcript as codex
from agentctl_core.harness.opencode import store
from agentctl_core.kernel import redact
from agentctl_core.kernel.errors import HarnessError, Refused

SCAN_FILES, FILE_BYTES, SECONDS, CHUNK = 3000, 16 * 1024 * 1024, 8, 400


def snippet(text: str, at: int) -> str:
    return " ".join(text[max(0, at - 60) : at + 140].split())[:160]


def _narrow(paths: list[str], pattern: str, regex: bool, deadline: float) -> list[str]:
    """The paths that can hold a match, as far as ripgrep can tell from the raw JSON."""
    # quotes, backslashes and line anchors mean something else in raw JSON
    if not shutil.which("rg") or any(c in pattern for c in ('^$\\"\n' if regex else '\\"\n')):
        return paths
    argv = ["rg", "-l", "-i", "--no-messages", "--no-ignore", "--hidden"]
    argv += ["-e", pattern] if regex else ["-F", "-e", pattern]
    hits = set()
    for start in range(0, len(paths), CHUNK):
        chunk = paths[start : start + CHUNK]
        try:
            left = max(0.1, deadline - time.monotonic())
            done = subprocess.run(
                [*argv, "--", *chunk], capture_output=True, text=True, timeout=left, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            return paths
        if done.returncode not in (0, 1):  # e.g. a regex ripgrep does not know
            return paths
        hits.update(done.stdout.splitlines())
    return [p for p in paths if p in hits]


def _said(kind: str, path: str, deadline: float) -> Iterator[tuple[str, str, str]]:
    """(time, role, text) of what was said in one session file, up to the budget."""
    host, read = records.context().host, 0
    if kind == "claude":
        parse, assembler = claude.parse_row, claude.ClaudeAssembler(path, host)
    else:
        parse, assembler = codex.parse_row, codex.CodexAssembler()
    with open(path, "rb") as handle:
        for line in handle:
            read += len(line)
            if read > FILE_BYTES or time.monotonic() > deadline:
                break
            if (row := parse(line)) is not None:
                assembler.feed(row, read - len(line), read)
    for draft in assembler.finish():
        if draft.role in ("user", "assistant"):
            yield draft.ts, draft.role, draft.text


def _opencode(cutoff: float, deadline: float) -> Iterator[tuple[str, str, str, str]]:
    """(session, time, role, text) of opencode's messages, newest first."""
    query = (
        "SELECT * FROM session_message WHERE type IN ('user', 'assistant') AND time_updated >= ? "
        "ORDER BY time_created DESC"
    )
    quiet = contextlib.suppress(sqlite3.Error, HarnessError, OSError)
    with quiet, contextlib.closing(sessions.opencode_db()) as db:
        for row in db.execute(query, (int(cutoff * 1000),)):
            if time.monotonic() > deadline:
                return
            ts = store._stamp(row["time_created"])
            yield row["session_id"], ts, row["type"], store._said(db, row)


def grep(
    pattern: str,
    *,
    days: int = 30,
    kind: str | None = None,
    limit: int = 200,
    regex: bool = False,
) -> tuple[dict[str, Any], ...]:
    if not pattern or len(pattern) > 200:
        raise Refused("bad_request", "a pattern has 1 to 200 characters")
    try:
        wanted = re.compile(pattern if regex else re.escape(pattern), re.IGNORECASE)
    except re.error as error:
        raise Refused("bad_request", f"bad regular expression: {error}") from None
    deadline = time.monotonic() + SECONDS
    cutoff = time.time() - days * 86400  # against file times
    hits: list[dict[str, Any]] = []

    def add(where: tuple[str, str, str], ts: str, role: str, text: str) -> None:
        text = redact.text(text)
        if found := wanted.search(text):
            kind, sid, path = where
            hit = {"kind": kind, "session_id": sid, "path": path, "ts": ts, "role": role}
            hits.append(hit | {"snippet": snippet(text, found.start())})

    found = sorted(
        (
            (mtime, name, path)
            for name in ("claude", "codex")
            if kind in (None, name)
            for mtime, _, path in sessions.files(name)
            if mtime >= cutoff
        ),
        reverse=True,
    )[:SCAN_FILES]
    kinds = {path: name for _, name, path in found}
    for path in _narrow(list(kinds), pattern, regex, deadline):
        if len(hits) >= limit or time.monotonic() > deadline:
            break
        name = kinds[path]
        with contextlib.suppress(OSError):
            for said in reversed(list(_said(name, path, deadline))):
                add((name, sessions.session_id(name, path), path), *said)
    if kind in (None, "opencode"):
        for sid, *said in _opencode(cutoff, deadline):
            if len(hits) >= limit:
                break
            add(("opencode", sid, ""), *said)
    hits.sort(key=lambda h: h["ts"], reverse=True)
    return tuple(hits[: max(0, limit)])
