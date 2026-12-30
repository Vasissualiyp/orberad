"""The fake agent's turn log: one JSON row per turn change, written by it, read by its harness."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Row:
    start: int  # byte offset of the line
    end: int  # byte offset after its newline
    data: dict[str, Any]


def append(path: str, row: dict[str, Any]) -> None:
    line = (json.dumps(row, ensure_ascii=True) + "\n").encode("ascii")
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "ab") as handle:
        handle.write(line)


def read(path: str) -> tuple[list[Row], int]:
    """(rows, end offset) of the complete lines; a half-written one waits. OSError if unreadable."""
    with open(path, "rb") as handle:
        content = handle.read()
    rows: list[Row] = []
    start = 0
    while (newline := content.find(b"\n", start)) >= 0:
        try:
            data = json.loads(content[start:newline])
        except (ValueError, RecursionError):
            data = None
        if isinstance(data, dict) and isinstance(data.get("id"), str):
            rows.append(Row(start, newline + 1, data))
        start = newline + 1
    return rows, start
