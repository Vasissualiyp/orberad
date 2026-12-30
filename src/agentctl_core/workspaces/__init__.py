"""Saved workspaces: one store on the machine `fleet.hub` names."""

from agentctl_core.workspaces.hub import delete, order, save
from agentctl_core.workspaces.hub import view as list

__all__ = ["delete", "list", "order", "save"]
