"""Safe HTML for rich text: with the renderer modules beside this one, the whole surface through
which text of agents can reach a page as markup."""

from agentctl_core.web.render.ansi import MAX_INPUT, ansi, clean, nearest_256
from agentctl_core.web.render.markdown import diff, markdown
from agentctl_core.web.render.screen import screen

__all__ = ["MAX_INPUT", "ansi", "clean", "diff", "markdown", "nearest_256", "screen"]
