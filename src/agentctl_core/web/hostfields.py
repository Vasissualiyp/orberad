"""What plugins add to the rows of the hosts board: the fields of `core.host_fields`.

`fn(conf, row)` runs once per content of a row (its age left out) and its result goes under
`row.x[<id>]`. A field that raises, takes longer than its budget or gives anything but a JSON
object is left out of that row and logged; the row itself is always shown.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from typing import Any

from agentctl_core.hosts import inventory
from agentctl_core.hosts.inventory import HostConf
from agentctl_core.kernel.contrib import HostField
from agentctl_core.kernel.errors import ActlError
from agentctl_core.model.codec import to_dict
from agentctl_core.model.types import HostRow

REMEMBER = 500  # rows whose fields are kept


def local_conf(name: str) -> HostConf:
    """The inventory's entry of a host, else a plain one of this machine."""
    try:
        return inventory.get(name)
    except ActlError:
        return HostConf(name, local=True)


def short(rows: Sequence[HostRow]) -> tuple[HostRow, ...]:
    """The rows without the text of an error, which may hold an address or what ssh printed: only
    the state it left. For viewers, and for the stream, whose frames every device shares."""
    return tuple(
        replace(row, error=str(row.x.get("status") or "down")) if row.error else row for row in rows
    )


class HostFields:
    def __init__(
        self, items: Iterable[HostField] = (), *, clock: Callable[[], float] = time.perf_counter
    ) -> None:
        self._items = tuple(items)
        self._clock = clock
        self._lock = threading.Lock()
        self._known: OrderedDict[tuple[str, str], dict[str, Any]] = OrderedDict()
        self._log = logging.getLogger("actl.web")

    def apply(self, rows: Sequence[HostRow], conf_of: Callable[[str], Any]) -> tuple[HostRow, ...]:
        """The rows with the fields of every item under `x`; `conf_of(name)` gives the HostConf."""
        if not self._items:
            return tuple(rows)
        return tuple(self._row(row, conf_of) for row in rows)

    def _row(self, row: HostRow, conf_of: Callable[[str], Any]) -> HostRow:
        signature = json.dumps(to_dict(replace(row, age_s=None)), sort_keys=True)
        key = (row.name, signature)
        with self._lock:
            found = self._known.get(key)
            if found is not None:
                self._known.move_to_end(key)
        if found is None:
            conf = conf_of(row.name)
            found = {}
            for item in self._items:  # not under the lock: this is a plugin's code
                value = self._value(item, conf, row)
                if value is not None and item.id not in row.x:
                    found[item.id] = value
            with self._lock:
                self._known[key] = found
                while len(self._known) > REMEMBER:
                    self._known.popitem(last=False)
        return replace(row, x={**row.x, **found}) if found else row

    def _value(self, item: HostField, conf: Any, row: HostRow) -> dict[str, Any] | None:
        started = self._clock()
        try:
            value = item.fn(conf, row)
            took = (self._clock() - started) * 1000
            if value is None:
                return None
            if not isinstance(value, dict):
                raise TypeError(f"not a dict: {type(value).__name__}")
            value = to_dict(value)
            json.dumps(value)
        except Exception:
            self._log.exception("host field %s failed for %s", item.id, row.name)
            return None
        if took > item.budget_ms:
            told = (item.id, row.name, took, item.budget_ms)
            self._log.warning("host field %s skipped for %s: %.0f ms of %d", *told)
            return None
        return value
