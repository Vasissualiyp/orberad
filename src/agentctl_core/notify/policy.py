"""What one device wants to hear, and when: its settings, its quiet hours and the rate limits."""

from __future__ import annotations

import copy
import re
import threading
from collections import deque
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from agentctl_core.kernel.clock import parse
from agentctl_core.notify.kinds import BLOCKING

DEFAULTS: dict[str, Any] = {
    "kinds": {},
    "show_text": False,
    "quiet": None,
    "muted_until": None,
    "channels": {"webpush": True, "page": True},
}
MIN_GAP_S = 20.0
BURST, BURST_WINDOW_S = 30, 600.0
MEMORY = 5000  # keys kept; the oldest are dropped
_SWITCHES = 100  # kinds or channels a device may set
_HHMM = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d\Z")
_OFFSET = re.compile(r"([+-])(0\d|1[0-4]):([0-5]\d)\Z")


def normalise(settings: Any) -> dict[str, Any]:
    """The settings with known keys and right types only; anything else is the default."""
    out = copy.deepcopy(DEFAULTS)
    if not isinstance(settings, dict):
        return out
    out["kinds"] = _switches(settings.get("kinds"))
    out["channels"].update(_switches(settings.get("channels")))
    if isinstance(settings.get("show_text"), bool):
        out["show_text"] = settings["show_text"]
    out["quiet"] = _quiet(settings.get("quiet"))
    muted = settings.get("muted_until")
    if isinstance(muted, str) and parse(muted) > 0:
        out["muted_until"] = muted
    return out


def _switches(value: Any) -> dict[str, bool]:
    if not isinstance(value, dict):
        return {}
    found = {
        k: v
        for k, v in value.items()
        if isinstance(k, str) and 0 < len(k) <= 64 and isinstance(v, bool)
    }
    return dict(list(found.items())[:_SWITCHES])


def _quiet(value: Any) -> dict[str, str] | None:
    if not isinstance(value, dict):
        return None
    start, end, tz = value.get("from"), value.get("to"), value.get("tz")
    if not all(isinstance(v, str) for v in (start, end, tz)):
        return None
    if not _HHMM.match(start) or not _HHMM.match(end) or _zone(tz) is None:
        return None
    return {"from": start, "to": end, "tz": tz}


def _zone(name: str) -> tzinfo | None:
    """An IANA zone by name, or a fixed offset "+HH:MM"; None when neither."""
    fixed = _OFFSET.match(name)
    if fixed:
        offset = timedelta(hours=int(fixed[2]), minutes=int(fixed[3]))
        return timezone(-offset if fixed[1] == "-" else offset)
    if not name or len(name) > 64:
        return None
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):
        return None


def kind_on(settings: dict[str, Any], kind: str, default: bool) -> bool:
    return bool(settings.get("kinds", {}).get(kind, default))


def in_quiet(quiet: dict[str, str] | None, now: float) -> bool:
    """Inside the quiet hours of the device's own clock; they may wrap past midnight."""
    quiet = _quiet(quiet)
    if quiet is None or quiet["from"] == quiet["to"]:
        return False
    at = datetime.fromtimestamp(now, UTC).astimezone(_zone(quiet["tz"])).strftime("%H:%M")
    start, end = quiet["from"], quiet["to"]
    return start <= at < end if start < end else at >= start or at < end


class Gate:
    """The checks a note passes for one device, and the memory they need."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen: dict[tuple, None] = {}  # (device, ref, kind, since)
        self._last: dict[tuple[str, str], tuple[str, float]] = {}  # (device, ref) -> (kind, at)
        self._burst: dict[str, deque[float]] = {}

    def check(
        self,
        note: dict[str, Any],
        device: str,
        settings: dict[str, Any],
        *,
        now: float,
        default_on: bool,
    ) -> str | None:
        """None when the note may go to the device, else why not."""
        kind, ref = note["kind"], note.get("ref")
        if kind != "test":
            if not kind_on(settings, kind, default_on):
                return "kind_off"
            if parse(settings.get("muted_until")) > now:
                return "muted"
            if in_quiet(settings.get("quiet"), now):
                return "quiet"
        with self._lock:
            if _key(note, device) in self._seen:
                return "duplicate"
            last = self._last.get((device, ref)) if ref else None
            if last and now - last[1] < MIN_GAP_S and _held_back(kind, last[0]):
                return "too_soon"
            recent = self._burst.get(device, ())
            if sum(1 for at in recent if now - at < BURST_WINDOW_S) >= BURST:
                return "burst"
        return None

    def sent(self, note: dict[str, Any], device: str, *, now: float) -> None:
        ref = note.get("ref")
        with self._lock:
            _remember(self._seen, _key(note, device), None)
            if ref:
                _remember(self._last, (device, ref), (note["kind"], now))
            times = self._burst.pop(device, None)
            times = deque(maxlen=BURST) if times is None else times
            times.append(now)
            _remember(self._burst, device, times)


def _held_back(kind: str, last: str) -> bool:
    """Within the gap a note waits out: the same kind again, or one more note of a kind that
    does not hold the agent up after another such. A prompt, and what follows one, pass."""
    return kind == last or not (kind in BLOCKING or last in BLOCKING)


def _key(note: dict[str, Any], device: str) -> tuple:
    # A note without a state of its own (a test, a request) is only itself.
    return device, note.get("ref"), note["kind"], note.get("since") or note["id"]


def _remember(memory: dict, key: Any, value: Any) -> None:
    memory.pop(key, None)
    memory[key] = value
    while len(memory) > MEMORY:
        del memory[next(iter(memory))]
