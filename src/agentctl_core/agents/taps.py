"""A tap: one person's choice in a chat of their own, allowed to answer one prompt once.

Only `auth.channels` (and the node, for a tap another machine checked) mints one. It is known by
its identity: a copy, a pickle or an object that looks like one is nothing.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any, NoReturn

from agentctl_core.agents import rails
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.types import Answer

_lock = threading.Lock()


class Tap:
    __slots__ = ("answer", "channel", "digest", "ref", "still")

    def __init__(self, **values: Any) -> None:
        for name, value in values.items():
            object.__setattr__(self, name, value)

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        raise TypeError("a tap cannot be changed")

    def __reduce_ex__(self, protocol: Any) -> NoReturn:  # what copy, deepcopy and pickle use
        raise TypeError("a tap cannot be copied")

    def __repr__(self) -> str:
        return "<Tap>"


def mint(channel: str, ref: str, digest: str, answer: Answer, still: Callable[[], bool]) -> Tap:
    """A tap for `answer` to what `digest` names, of the agent `ref` ("host/key"). `still` reads
    afresh whether the chat may still answer."""
    tap = Tap(channel=channel, ref=ref, digest=digest, answer=answer, still=still)
    with _lock:
        rails.TAPS[tap] = False
    return tap


def take(tap: object) -> None:
    """Its one use: Refused for a second one and for what is no tap. Who minted it ends it."""
    with _lock:
        if type(tap) is not Tap or rails.TAPS.get(tap, True):
            raise Refused("human_only", "only a person can do this")
        rails.TAPS[tap] = True


def done(tap: Tap) -> None:
    with _lock:
        rails.TAPS.pop(tap, None)
