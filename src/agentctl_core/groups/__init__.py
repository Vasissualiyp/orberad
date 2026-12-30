"""Groups, projects and layout: one registry on the hub, one implementation of every operation."""

from agentctl_core.groups import lineage
from agentctl_core.groups.hub import apply, view
from agentctl_core.groups.join import StartResult, start
from agentctl_core.groups.rules import annotate

__all__ = ["StartResult", "annotate", "apply", "lineage", "start", "view"]
