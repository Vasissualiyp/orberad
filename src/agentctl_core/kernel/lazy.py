"""Callables named by "package.module:attr" strings and imported when first used.

Built-ins contribute route handlers this way, so that booting a process imports none of them.
"""

from __future__ import annotations

import importlib
import threading
from collections.abc import Callable
from typing import Any


def resolve(target: str) -> Any:
    """The object "package.module:attr" names (attr may be dotted); ImportError naming it."""
    module, _, attribute = target.partition(":")
    if not module or not attribute:
        raise ImportError(f"not a 'module:attr' target: {target!r}")
    try:
        found = importlib.import_module(module)
        for part in attribute.split("."):
            found = getattr(found, part)
    except Exception as error:
        raise ImportError(f"cannot import {target}: {error}") from error
    return found


def lazy(target: str) -> Callable[..., Any]:
    """A callable that resolves `target` on its first call and calls it.

    It is a plain function even when the target is `async def`: call it and await the result.
    """
    lock = threading.RLock()
    found: list[Callable[..., Any]] = []

    def load() -> Callable[..., Any]:
        if not found:
            with lock:
                if not found:
                    obj = resolve(target)
                    if not callable(obj):
                        raise ImportError(f"{target} is not callable")
                    found.append(obj)
        return found[0]

    def call(*args: Any, **kwargs: Any) -> Any:
        return load()(*args, **kwargs)

    call.lazy_load = load  # type: ignore[attr-defined]  # for who must see the target's signature
    call.__name__ = call.__qualname__ = target
    return call
