"""Agents and what is done with them, with the rails that guard each action.

A function here may have the name of its module (`revive`, `search`): import from the
module (`from orberad.agents.revive import forget`), not the module from here."""

from orberad.agents.answer import answer
from orberad.agents.attach import command as attach_command
from orberad.agents.brief import brief
from orberad.agents.choices import complete_dir, start_options
from orberad.agents.duplicate import duplicate
from orberad.agents.grep import grep
from orberad.agents.handoff import handoff, handoff_preview
from orberad.agents.lifecycle import continue_, delete, delete_dead, run, wait
from orberad.agents.models import catalogue as model_catalogue
from orberad.agents.models import set_model
from orberad.agents.names import rename
from orberad.agents.outbox import outbox_list, outbox_open, outbox_publish
from orberad.agents.peek import peek
from orberad.agents.records import cards, get, list_agents, set_user_fields
from orberad.agents.revive import revive, revive_boot, revive_pending
from orberad.agents.search import search
from orberad.agents.send import send
from orberad.agents.sessions import sessions
from orberad.agents.start import start
from orberad.agents.stop import kill
from orberad.agents.uploads import upload, uploads_gc, uploads_list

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
