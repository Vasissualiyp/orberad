"""A fake tmux server whose one pane shows a menu and reacts to keys like a harness dialog."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from agentctl_core.model.types import PaneText
from agentctl_core.testing.agents import FakeTmux

STYLES = ("claude", "codex", "trust")
HINT = "Enter to select · ↑/↓ to navigate · Esc to cancel"
BOXES = {"[ ] ": False, "[✔] ": True}
UNNUMBERED = ("Submit", "Next")  # rows of a checkbox menu that have no number


@dataclass
class _Entry:
    label: str
    checked: bool | None = None  # None: no checkbox


def _entry(text: str) -> _Entry:
    for box, checked in BOXES.items():
        if text.startswith(box):
            return _Entry(text[len(box) :], checked)
    return _Entry(text)


class MenuPane(FakeTmux):
    """`menus` are shown one after another; each is a list of labels, and a label that starts
    with "[ ] " or "[✔] " is a checkbox. Up and Down move the marker, Enter toggles a checkbox
    or chooses an entry (`on_choose(label)`, then the next menu), Right goes to the next menu.
    `stuck` names a checkbox that never toggles. When no menu is left, the pane shows what a
    FakeTmux would; a screen queued in `screens` comes before the menu (a late redraw).
    """

    def __init__(
        self,
        *menus: Sequence[str],
        style: str = "claude",
        titles: Sequence[str] = (),
        on_choose: Callable[[str], None] | None = None,
        stuck: str | None = None,
        socket: Path = Path("actl-fake.sock"),
    ) -> None:
        super().__init__(socket)
        if style not in STYLES:
            raise ValueError(f"no menu style {style!r}")
        self.style, self.on_choose, self.stuck = style, on_choose, stuck
        self.menus = [[_entry(label) for label in menu] for menu in menus]
        self.titles = list(titles)
        self.position, self.focus = 0, 0

    @property
    def entries(self) -> list[_Entry]:
        """The entries of the menu on screen; empty when there is none."""
        return self.menus[self.position] if self.position < len(self.menus) else []

    def render(self) -> str:
        boxes = any(e.checked is not None for e in self.entries)
        marker = "›" if self.style == "codex" else "❯"
        lines = self.titles[self.position : self.position + 1]
        number = 0
        for index, entry in enumerate(self.entries):
            text = entry.label
            if entry.checked is not None:
                text = f"[{'✔' if entry.checked else ' '}] {text}"
            if self.style != "trust" and not (boxes and entry.label in UNNUMBERED):
                number += 1
                text = f"{number}. {text}"
            lines.append(f"{marker if index == self.focus else ' '} {text}")
        if self.style != "codex":
            lines += ["", HINT]
        return "\n".join(lines)

    def capture(self, pane_id: str, *, lines: int = 200, ansi: bool = False) -> PaneText:
        queued = bool(self.screens.get(pane_id))  # read before the capture takes it
        shown = super().capture(pane_id, lines=lines, ansi=ansi)
        if queued:
            return shown
        return PaneText(self.render(), ansi=ansi, pane_id=pane_id) if self.entries else shown

    def send_keys(self, pane_id: str, *keys: str) -> None:
        super().send_keys(pane_id, *keys)
        for key in keys:
            self._press(key)

    def _press(self, key: str) -> None:
        if not self.entries:
            return
        if key in ("Up", "Down"):
            step = 1 if key == "Down" else -1
            self.focus = min(max(self.focus + step, 0), len(self.entries) - 1)
        elif key == "Right":
            self._next()
        elif key == "Enter":
            entry = self.entries[self.focus]
            if entry.checked is None:
                self._next()
                if self.on_choose:
                    self.on_choose(entry.label)
            elif entry.label != self.stuck:
                entry.checked = not entry.checked

    def _next(self) -> None:
        self.position, self.focus = self.position + 1, 0
