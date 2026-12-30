"""Projects of the fixture's world, for what joins an agent to one outside a group operation."""

from __future__ import annotations

from typing import Any

from agentctl_core.groups import projects
from agentctl_core.groups.ops import State
from agentctl_core.groups.projects import MEMBERS_MAX
from agentctl_core.kernel.errors import NotFound
from agentctl_core.model.types import Project, Registry

__all__ = ["MEMBERS_MAX", "ProjectOps"]


class ProjectOps:
    """Mixed into FixtureBackend, which holds the world."""

    def project_of(self, pid: Any) -> Project:
        project = self.world.projects.get(pid) if isinstance(pid, str) else None
        if project is None:
            raise NotFound(f"no project {pid!r}")
        return project

    def drop_project(self, pid: str) -> None:
        del self.world.projects[pid]
        self.removed_projects.add(pid)
        self.world.layout.pop(pid, None)

    def take_out(self, members: list[str], keep: str | None = None) -> None:
        """Remove `members` from every project but `keep`."""
        self._put_projects(*projects.take_out(self.registry(), members, keep))

    def join(self, project: Project, members: list[str]) -> None:
        self._put_projects(*projects.join(self.registry(), project.id, members))

    def _put_projects(self, registry: Registry, gone: tuple[str, ...]) -> None:
        self.put_state(State(registry, {**self.state().gone, **dict.fromkeys(gone)}))
