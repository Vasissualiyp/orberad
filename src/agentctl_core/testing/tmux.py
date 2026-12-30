"""A scripted stand-in for the tmux binary, and waiting helpers for tests."""

from __future__ import annotations

import re
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeVar

from agentctl_core.kernel.errors import TmuxError

if TYPE_CHECKING:
    from agentctl_core.tmux import TmuxServer

T = TypeVar("T")


@dataclass
class _Script:
    prefix: tuple[str, ...]
    results: list[tuple[int, str, str, BaseException | None]]


class FakeRunner:
    """Pass as `TmuxServer(..., runner=FakeRunner())`. Unscripted commands succeed, silently.

    A prefix is matched against the command without the program and its global options
    (`("send-keys", "-t")`), or against the whole argv. Results scripted again for one
    prefix are returned in turn, the last one repeating.
    """

    def __init__(self) -> None:
        self.calls: list[list[str]] = []  # whole argv of each call
        self.inputs: list[bytes | None] = []
        self.kwargs: list[dict[str, Any]] = []
        self._scripts: list[_Script] = []

    def script(
        self,
        *prefix: str,
        stdout: str = "",
        returncode: int = 0,
        stderr: str = "",
        raises: BaseException | None = None,
    ) -> None:
        result = (returncode, stdout, stderr, raises)
        for script in self._scripts:
            if script.prefix == prefix:
                script.results.append(result)
                return
        self._scripts.append(_Script(prefix, [result]))

    @property
    def commands(self) -> list[list[str]]:
        """Each call without the program and its global options."""
        return [_command(argv) for argv in self.calls]

    def __call__(self, argv: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess:
        argv = list(argv)
        self.calls.append(argv)
        self.inputs.append(kwargs.get("input"))
        self.kwargs.append(kwargs)
        matching = [
            s
            for s in self._scripts
            if tuple(argv[: len(s.prefix)]) == s.prefix
            or tuple(_command(argv)[: len(s.prefix)]) == s.prefix
        ]
        code, out, err, raises = 0, "", "", None
        if matching:
            results = max(matching, key=lambda s: len(s.prefix)).results
            code, out, err, raises = results.pop(0) if len(results) > 1 else results[0]
        if raises is not None:
            raise raises
        return subprocess.CompletedProcess(argv, code, out.encode(), err.encode())


def _command(argv: Sequence[str]) -> list[str]:
    rest = list(argv[1:])
    while rest and rest[0] in ("-S", "-u"):
        del rest[: 2 if rest[0] == "-S" else 1]
    return rest


def wait_for(predicate: Callable[[], T], timeout: float = 10.0, interval: float = 0.05) -> T:
    """Poll until `predicate()` is truthy and return that value; AssertionError on timeout."""
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() >= deadline:
            raise AssertionError(f"condition not met within {timeout} s")
        time.sleep(interval)


def wait_for_text(server: TmuxServer, pane_id: str, pattern: str, timeout: float = 10.0) -> str:
    """Wait until the pane's text matches the regular expression; returns the text."""
    last = ""

    def read() -> str:
        nonlocal last
        try:
            last = server.capture(pane_id).text
        except TmuxError as error:
            last = str(error)
            return ""
        return last if re.search(pattern, last) else ""

    try:
        return wait_for(read, timeout)
    except AssertionError:
        raise AssertionError(f"{pattern!r} not shown within {timeout} s; got:\n{last}") from None
