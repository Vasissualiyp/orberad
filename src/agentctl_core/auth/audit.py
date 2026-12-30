"""An append-only record of who did what, without secrets."""

from __future__ import annotations

import json
import os
import tempfile
import threading
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from agentctl_core.auth import private_dir
from agentctl_core.kernel import log, redact
from agentctl_core.kernel.clock import Clock, SystemClock, iso
from agentctl_core.kernel.store import JsonStore

if TYPE_CHECKING:
    from agentctl_core.kernel.paths import Paths
    from agentctl_core.model.types import Actor

TEXT_MAX = 200
ITEMS_MAX = 50
DEPTH_MAX = 4
SLACK = 500  # lines above max_lines before the file is rewritten
SECRET_KEYS = frozenset({"password", "passwd", "secret", "token", "code", "otp", "cookie"}) | {
    "recovery",
    "credential",
    "attempt",
}
HIDDEN = "‹redacted›"


def _text(value: object) -> str | None:
    if value is None:
        return None
    # Redact before cutting, so a cut cannot leave half a secret that no pattern knows.
    return redact.text(str(value))[:TEXT_MAX]


def _clean(value: Any, depth: int = 0) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if depth >= DEPTH_MAX:
        return "…"
    if isinstance(value, Mapping):
        return {
            _text(k): HIDDEN if str(k).lower() in SECRET_KEYS else _clean(v, depth + 1)
            for k, v in list(value.items())[:ITEMS_MAX]
        }
    if isinstance(value, (list, tuple)):
        return [_clean(v, depth + 1) for v in value[:ITEMS_MAX]]
    return _text(value)


class Audit:
    """<state>/auth/audit.jsonl, mode 0600."""

    def __init__(self, paths: Paths, *, clock: Clock | None = None, max_lines: int = 10000) -> None:
        self._clock = clock or SystemClock()
        self._max_lines = max_lines
        self._path = paths.auth_dir / "audit.jsonl"
        # Only its lock is used: the server and the command line append to the same file.
        self._locked = JsonStore(self._path, clock=self._clock).lock
        self._thread_lock = threading.Lock()
        self._size = -1  # the file size `_count` belongs to
        self._count = 0

    def write(
        self,
        action: str,
        *,
        result: str,
        actor: Actor | None = None,
        device_name: str | None = None,
        address: str | None = None,
        target: str | None = None,
        args: Mapping[str, Any] | None = None,
        error: str | None = None,
        code: str | None = None,
    ) -> None:
        """Append one line. Never raises: an action must not fail because its note did."""
        try:
            entry = {
                "ts": iso(self._clock.now()),
                "action": _text(action),
                "result": result,
                "surface": actor.surface if actor else None,
                "device": actor.device if actor else None,
                "device_name": _text(device_name),
                "address": _text(address),
                "target": _text(target),
                "args": None if args is None else _clean(args),
                "error": _text(error),
                "code": _text(code),
            }
            line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"), default=str)
            self._append((line + "\n").encode("utf-8", "replace"))
        except Exception as failure:
            log.get("auth").warning("cannot write the audit log: %s", failure)

    def _append(self, line: bytes) -> None:
        private_dir(self._path.parent)
        with self._thread_lock, self._locked():
            fd = os.open(self._path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.fchmod(fd, 0o600)
                before = os.fstat(fd).st_size
                if before != self._size:  # first write, or another process wrote
                    self._count = len(self._lines())
                os.write(fd, line)
                self._count += 1
                self._size = before + len(line)
            finally:
                os.close(fd)
            if self._count > self._max_lines + SLACK:
                self._rotate()

    def _lines(self) -> list[bytes]:
        try:
            # Split on newlines alone: a value may hold other line separators.
            return self._path.read_bytes().split(b"\n")[:-1]
        except FileNotFoundError:
            return []

    def _rotate(self) -> None:
        kept = self._lines()[-self._max_lines :]
        data = b"".join(line + b"\n" for line in kept)
        fd, temporary = tempfile.mkstemp(dir=self._path.parent, prefix=".audit-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self._path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        self._count, self._size = len(kept), len(data)

    def tail(self, n: int = 100) -> list[dict[str, Any]]:
        """The newest `n` readable lines, oldest first."""
        found: list[dict[str, Any]] = []
        for line in reversed(self._lines()):
            if len(found) >= n:
                break
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict):
                found.append(entry)
        return found[::-1]
