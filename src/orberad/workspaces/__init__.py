"""Saved workspaces: one store on the machine `fleet.hub` names."""

from orberad.workspaces.hub import delete, order, save
from orberad.workspaces.hub import view as list

__all__ = ["delete", "list", "order", "save"]
