"""Loggers under "actl" whose messages pass through redaction. Surfaces add the handlers."""

from __future__ import annotations

import logging
import os
import traceback

from agentctl_core.kernel import redact

_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
}


class _Redact(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # a wrong format string must not lose the line
            message = f"{record.msg} {record.args!r}"
        record.msg, record.args = redact.text(message), ()
        if record.exc_info and record.exc_info[0] is not None:
            formatted = "".join(traceback.format_exception(*record.exc_info))
            record.exc_text = redact.text(formatted.rstrip("\n"))
        if record.stack_info:
            record.stack_info = redact.text(record.stack_info)
        return True


_FILTER = _Redact()


def get(name: str) -> logging.Logger:
    """The logger "actl.<name>", at the level of ACTL_LOG."""
    root = logging.getLogger("actl")
    level = _LEVELS.get(os.environ.get("ACTL_LOG", "").strip().lower())
    if level is not None:
        root.setLevel(level)
    elif root.level == logging.NOTSET:
        root.setLevel(logging.WARNING)
    if name != "actl" and not name.startswith("actl."):
        name = f"actl.{name}"
    logger = logging.getLogger(name)
    logger.addFilter(_FILTER)  # adding the same filter twice is a no-op
    return logger
