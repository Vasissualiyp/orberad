"""Agents and what is done with them, with the rails that guard each action.

A function here may have the name of its module (`revive`, `search`): import from the
module (`from agentctl_core.agents.revive import forget`), not the module from here."""

from agentctl_core.agents.answer import answer
from agentctl_core.agents.attach import command as attach_command
from agentctl_core.agents.brief import brief
from agentctl_core.agents.choices import complete_dir, start_options
from agentctl_core.agents.duplicate import duplicate
from agentctl_core.agents.grep import grep
from agentctl_core.agents.handoff import handoff, handoff_preview
from agentctl_core.agents.lifecycle import continue_, delete, delete_dead, run, wait
from agentctl_core.agents.models import catalogue as model_catalogue
from agentctl_core.agents.models import set_model
from agentctl_core.agents.names import rename
from agentctl_core.agents.outbox import outbox_list, outbox_open, outbox_publish
from agentctl_core.agents.peek import peek
from agentctl_core.agents.records import cards, get, list_agents, set_user_fields
from agentctl_core.agents.revive import revive, revive_boot, revive_pending
from agentctl_core.agents.search import search
from agentctl_core.agents.send import send
from agentctl_core.agents.sessions import sessions
from agentctl_core.agents.start import start
from agentctl_core.agents.stop import kill
from agentctl_core.agents.uploads import upload, uploads_gc, uploads_list

__all__ = [
    "answer",
    "attach_command",
    "brief",
    "cards",
    "complete_dir",
    "continue_",
    "delete",
    "delete_dead",
    "duplicate",
    "get",
    "grep",
    "handoff",
    "handoff_preview",
    "kill",
    "list_agents",
    "model_catalogue",
    "outbox_list",
    "outbox_open",
    "outbox_publish",
    "peek",
    "rename",
    "revive",
    "revive_boot",
    "revive_pending",
    "run",
    "search",
    "send",
    "sessions",
    "set_model",
    "set_user_fields",
    "start",
    "start_options",
    "upload",
    "uploads_gc",
    "uploads_list",
    "wait",
]
