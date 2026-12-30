"""The built-in kinds of notification, and how urgently each kind is delivered."""

from __future__ import annotations

from agentctl_core.kernel.contrib import NotifyKind

KINDS = (
    NotifyKind("permission", "Needs permission"),
    NotifyKind("question", "Asked a question"),
    NotifyKind("error", "Hit an error"),
    NotifyKind("done", "Finished"),
    NotifyKind("handoff", "Handoff finished"),
    NotifyKind("limited", "Hit a usage limit", default=False),
    NotifyKind("device", "New device paired"),
    NotifyKind("test", "Test"),
)

# What follows the agent's label in the title of a note about an agent.
PHRASES = {
    "permission": "needs permission",
    "question": "asked a question",
    "error": "hit an error",
    "done": "finished",
    "handoff": "handoff finished",
    "limited": "hit a usage limit",
}

# A card entering this word raises a note of this kind ("handoff" replaces "done" after one).
RAISING = {
    "needs_permission": "permission",
    "waiting_input": "question",
    "error": "error",
    "done": "done",
    "limited": "limited",
}

# Kinds that hold an agent up.
BLOCKING = frozenset({"permission", "question", "error"})

# kind -> (seconds a push service keeps the message, RFC 8030 urgency)
DELIVERY = {
    "permission": (1800, "high"),
    "question": (3600, "high"),
    "error": (3600, "high"),
    "done": (7200, "normal"),
    "handoff": (7200, "low"),
    "limited": (3600, "normal"),
    "device": (3600, "normal"),
    "test": (300, "high"),
}

# The buttons of a notification; none of them answers a prompt.
ACTIONS = {
    "question": ("open", "reply"),
    "done": ("open", "seen", "mute"),
    "handoff": ("open", "seen", "mute"),
}


def delivery(kind: str) -> tuple[int, str]:
    """(TTL, urgency) of a kind; a plugin's kind is an ordinary one."""
    return DELIVERY.get(kind, (3600, "normal"))


def actions(kind: str) -> list[str]:
    return list(ACTIONS.get(kind, ("open",)))
