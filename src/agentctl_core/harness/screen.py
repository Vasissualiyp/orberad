"""Reading a harness's terminal: its menus, limit and login texts, and answering a menu safely."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping
from dataclasses import KW_ONLY, dataclass, replace
from typing import Any

from agentctl_core.kernel.clock import Clock
from agentctl_core.kernel.errors import HarnessError, Refused, TmuxError
from agentctl_core.kernel.text import strip_ansi
from agentctl_core.model.types import Limit

MARKERS = "❯›▸→>"
MARGIN = 2  # columns a dialog keeps free on the right when it wraps a label

_MARK = f"[{MARKERS}]"
_ENTRY = re.compile(rf"^\s*(?P<mark>{_MARK})?\s*(?P<n>\d{{1,2}})[.)]\s+(?P<label>\S.*?)\s*$")
_ROW = re.compile(rf"^\s*(?P<mark>{_MARK})?\s*(?P<label>Submit|Next|Cancel)\s*$")
_MARKED = re.compile(rf"^\s*{_MARK}\s+(?=\S)")
_CHECKBOX = re.compile(r"^\[(?P<tick>[ xX✓✔*])\]\s*")
_PROMPT_LINE = re.compile(r"^\s*[❯›](\s|$)")
_RULE = re.compile(r"^\s*[─━═╌-]{3,}\s*$")
_HINT = re.compile(r"enter to select|↑/↓|esc to cancel|tab/arrow keys", re.I)
_TAB_ROW = re.compile(r"\bSubmit\s*(?:→\s*)?$")
_BARS = re.compile(r"^(\s*)[│┃]|[│┃]\s*$")
_CHROME = re.compile(
    r"^[\s─━│┃╭╮╰╯❯›>⏵⏸·•▀▄█▁▔╹╻▌▐]*$|^\s*⏵⏵|^\s*\? for shortcuts"
    r"|^[\s┃]*(?:Build|Plan|General|Explore)\s·\s.*(?:·\s*\w+)?$|.*ctrl\+p commands"
    r"|.*\d(?:\.\d+)?\s*tok/s\s*$|^\s*tok/s\s*$|.*shift\+tab (?:agents|switch)"
    r"|^\s*(?:…|~)?/\S*:\S+\s+\d[\d.]*[KM]? \(\d+%\).*$|^\s*[⊙●]\s*\d+ (?:MCP|plugins?)"
)
_RECAP = re.compile(r"(?:^|(?<=\s))※\s*recap:.*?(?=\n\s*\n|\n\s*[✻✽✶*⏺●❯>]|\Z)", re.S)

_RATE = r"rate[ _-]?limit(?:ed| reached| exceeded)|rate_limit_exceeded"
LIMITED: Mapping[str, str] = {
    "claude": r"you'?ve hit your (?:session|weekly|usage|opus|sonnet|fable)? ?limit"
    r"|usage limit reached|limit reached\s*[∙·]\s*resets"
    r"|new messages wait for your usage limit to reset|you'?re out of usage credits"
    r"|api error:?\s*429|rate_limit_error",
    "codex": r"you'?ve hit your usage limit|usage limit reached|usage_limit_exceeded|" + _RATE,
    "opencode": r"usage limit|insufficient[ _]quota|exceeded your current quota|" + _RATE,
}
AUTH: Mapping[str, str] = {
    "claude": r"/login\b|invalid api key|oauth token (?:has )?(?:expired|been revoked)"
    r"|authentication[_ ]error|api error:?\s*401|credentials? (?:have |has )?expired",
    "codex": r"not logged in|codex login\b|log ?in again"
    r"|(?:access|refresh) token (?:could not be refreshed|(?:has )?(?:expired|been revoked))"
    r"|token_expired|401 unauthorized|authentication required",
    "opencode": r"opencode auth login|invalid api key"
    r"|api key (?:is )?(?:invalid|missing|expired)|401 unauthorized|unauthorized"
    r"|credentials? (?:not found|expired)|authentication failed",
}
_RESET_AT = re.compile(r"(?:resets?|try again) (?:at )?(\d{1,2}(?::\d{2})?\s*[ap]m)", re.I)
_RESET_IN = re.compile(r"try again in (\d+)\s*(hours?|hrs?|h|minutes?|mins?|m)\b", re.I)
_MENU_TEXT = re.compile(
    r"^\s*[❯›]\s*\d+[.)]|enter to select|esc to cancel|\(y/n\)|\[y/N\]", re.I | re.M
)
_SPINNER = re.compile(
    r"esc to interr|ctrl\+c to interr|(?:thinking|working|compacting)…|^\s*\S\s+\w+…\s*\(\d",
    re.I | re.M,
)


@dataclass(frozen=True)
class Entry:
    n: int | None  # displayed number, None in an unnumbered menu
    label: str  # as displayed, whitespace collapsed, without marker and checkbox
    focused: bool = False
    checked: bool | None = None  # None: no checkbox
    description: str = ""


@dataclass(frozen=True)
class Menu:
    entries: tuple[Entry, ...]
    title: str = ""
    tabs: tuple[str, ...] = ()
    hint: str = ""

    def focus(self) -> int | None:
        return next((i for i, e in enumerate(self.entries) if e.focused), None)

    def find(self, label: str, n: int | None = None) -> int | None:
        """The entry shown with this label (and number, when given)."""
        found = (i for i, e in enumerate(self.entries) if same_label(e.label, label))
        return next((i for i in found if n in (None, self.entries[i].n)), None)

    def same(self, other: Menu) -> bool:
        """The same dialog: same title and labels (focus and ticks may differ)."""
        return (self.title, self.labels()) == (other.title, other.labels())

    def labels(self) -> tuple[str, ...]:
        return tuple(e.label for e in self.entries)


def same_label(a: str, b: str) -> bool:
    return " ".join(a.split()) == " ".join(b.split())


def _lines(text: str) -> list[str]:
    """ANSI and box bars removed, trailing blank lines dropped; indentation is kept."""
    lines = [_BARS.sub(r"\1 ", line).rstrip() for line in strip_ansi(text).split("\n")]
    while lines and not lines[-1]:
        lines.pop()
    return lines


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _entry(number: int | None, mark: str | None, label: str) -> Entry:
    box = _CHECKBOX.match(label)
    checked = None if box is None else box["tick"] != " "
    label = label[box.end() :] if box else label
    return Entry(number, " ".join(label.split()), focused=bool(mark), checked=checked)


def _numbered(lines: list[str], width: int) -> tuple[int, int, list[Entry]] | None:
    """(first line, last line, entries) of the lowest block of consecutively numbered entries.
    An indented line goes to the label above it when its first word did not fit on that line in
    `width` columns less MARGIN (0: unknown), otherwise to the description."""
    found = None
    block: list[Entry] = []
    first = last = column = count = 0
    label_end = -1  # the line the last label ends on
    for i, line in enumerate([*lines, "end"]):
        match = None if _HINT.search(line) else _ENTRY.match(line)
        number = int(match["n"]) if match else 0
        row = _ROW.match(line) if block else None
        if block and number == count + 1:
            block.append(_entry(number, match["mark"], match["label"]))
            count, last, label_end = number, i, i
        elif row:
            block.append(_entry(None, row["mark"], row["label"]))
            last = label_end = i
        elif block and (not line or _RULE.match(line)):
            continue
        elif block and _indent(line) >= column + 3 and not _HINT.search(line):
            words = line.split()
            fits = len(lines[i - 1]) + 1 + len(words[0]) <= width - MARGIN
            if label_end == i - 1 and width and not fits:
                block[-1] = replace(block[-1], label=" ".join((block[-1].label, *words)))
                label_end = i
            else:
                text = " ".join(filter(None, (block[-1].description, line.strip())))
                block[-1] = replace(block[-1], description=text)
            last = i
        else:
            if count >= 2:
                found = (first, last, block)
            block, count = [], 0
            if number == 1:
                block, count = [_entry(1, match["mark"], match["label"])], 1
                first = last = label_end = i
                column = match.start("n")
    return found


def _unnumbered(lines: list[str]) -> tuple[int, int, list[Entry]] | None:
    """A short list with one marked line, the others aligned with its text (a trust dialog)."""

    def aligned(i: int, column: int) -> bool:
        line = lines[i]
        return bool(line) and _indent(line) == column and not _HINT.search(line)

    for i in range(len(lines) - 1, -1, -1):
        marked = _MARKED.match(lines[i])
        if not marked or _ENTRY.match(lines[i]):
            continue
        column, first, last = marked.end(), i, i
        while first > 0 and aligned(first - 1, column):
            first -= 1
        while last + 1 < len(lines) and aligned(last + 1, column):
            last += 1
        block = lines[first : last + 1]
        if not 2 <= len(block) <= 9 or any(len(line.strip()) > 80 for line in block):
            continue
        if any(line.strip()[0] in MARKERS for j, line in enumerate(block, first) if j != i):
            continue
        near = [line for line in lines[last + 1 : last + 4] if line]
        if (near and not _HINT.search(near[0])) or (not near and any(lines[last + 1 :])):
            continue
        entries = [
            _entry(None, "❯" if j == i else None, lines[j][column:]) for j in range(first, last + 1)
        ]
        return first, last, entries
    return None


def _heading(lines: list[str], first: int) -> tuple[str, tuple[str, ...]]:
    """(title, tab row) above the entry at line `first`."""
    title: list[str] = []
    for i in range(first - 1, -1, -1):
        line = lines[i]
        if _TAB_ROW.search(line):
            break
        if not line or _CHROME.match(line) or _HINT.search(line) or _RULE.match(line):
            if title:
                break
            continue
        title.insert(0, line.strip())
        if len(title) == 3:
            break
    for line in reversed(lines[max(0, first - 12) : first]):
        fields = [f for f in re.split(r"\s{2,}", line.strip()) if f not in ("←", "→", "")]
        if _TAB_ROW.search(line) and len(fields) >= 2:
            return " ".join(title)[:300], tuple(fields)
    return " ".join(title)[:300], ()


def read_menu(text: str, *, last: int = 40, width: int | None = None) -> Menu | None:
    """The menu at the bottom of the screen, or None. `width` (the pane's) joins wrapped labels."""
    lines = _lines(text)[-last:]
    found = _numbered(lines, width or 0)
    hint = ""
    if found:
        first, end, entries = found
        below = [line for line in lines[end + 1 :] if line]
        hint = next((line.strip() for line in below[:3] if _HINT.search(line)), "")
        # a prompt box below means the list is history; prose lists have no marker and no hint
        history = any(_PROMPT_LINE.match(line) for line in below)
        if history or (not hint and not any(e.focused for e in entries)):
            found = None
    if not found:
        found = _unnumbered(lines)
        if not found:
            return None
        first, end, entries = found
        hint = next((line.strip() for line in lines[end + 1 : end + 4] if _HINT.search(line)), "")
    title, tabs = _heading(lines, first)
    return Menu(tuple(entries), title=title, tabs=tabs, hint=hint)


def tail(text: str, n: int = 8) -> str:
    return "\n".join([line for line in _lines(text) if line][-n:])


def attention_line(text: str) -> str:
    """One line saying what the screen is about: its last three lines that are not chrome."""
    lines = _RECAP.sub("", strip_ansi(text)).split("\n")
    kept = [s.strip() for s in lines if s.strip() and not _CHROME.match(s) and not _HINT.search(s)]
    return " ".join(" ".join(kept[-3:]).split())[:200]


def reset_hint(tail: str, now: float) -> float | None:
    """Epoch of the reset a limit message names (its next occurrence, local time)."""
    found = _RESET_AT.search(tail)
    if found:
        clock = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*([ap])m", found[1].lower())
        if clock:
            hour = int(clock[1]) % 12 + (12 if clock[3] == "p" else 0)
            day = time.localtime(now)
            moment = (day.tm_year, day.tm_mon, day.tm_mday, hour, int(clock[2] or 0), 0, 0, 0, -1)
            epoch = time.mktime(moment)
            return (
                epoch if epoch > now else time.mktime((*moment[:2], day.tm_mday + 1, *moment[3:]))
            )
    found = _RESET_IN.search(tail)
    if found:
        return now + int(found[1]) * (3600 if found[2].lower().startswith("h") else 60)
    return None


def limit_of(kind: str, text: str, now: float) -> Limit | None:
    """The usage limit named in the last lines; an older message further up is not current."""
    last = tail(text)
    pattern = LIMITED.get(kind)
    if not pattern or not re.search(pattern, last, re.I):
        return None
    return Limit(text=attention_line(last), reset_at=reset_hint(last, now))


def auth_error(kind: str, text: str) -> bool:
    pattern = AUTH.get(kind)
    return bool(pattern and re.search(pattern, tail(text), re.I))


def idle_prompt(text: str, kind: str = "claude") -> bool:
    """The input box is on screen and no menu is: the harness waits for the person."""
    last = "\n".join(_lines(text)[-16:])
    box = r"^\s{0,2}›(?!\s*\d+[.)])" if kind == "codex" else r"^\s{0,2}❯"
    if not re.search(box, last, re.M) or _MENU_TEXT.search(last):
        return False
    return read_menu(last) is None


def spinner(text: str, kind: str = "claude") -> bool:
    last = "\n".join(_lines(text)[-16:])
    if kind == "codex" and re.search(r"working\s*\(", last, re.I):
        return True
    return bool(_SPINNER.search(last))


@dataclass
class Driver:
    """Answers a menu on a pane the safe way. Every wait uses `clock.sleep`."""

    server: Any
    pane_id: str
    _: KW_ONLY
    clock: Clock
    pause: float = 0.08
    settle: float = 0.3
    tries: int = 4
    lines: int = 60

    def _read(self) -> Menu | None:
        shown = self.server.capture(self.pane_id, lines=self.lines)
        return read_menu(shown.text, last=self.lines, width=shown.cols)

    def menu(self, want: Callable[[Menu], bool] | None = None) -> Menu:
        for attempt in range(self.tries):
            if attempt:
                self.clock.sleep(self.settle)
            found = self._read()
            if found and (want is None or want(found)):
                return found
        raise Refused("stale", "the agent's screen does not show this menu any more")

    def move_to(
        self, label: str, want: Callable[[Menu], bool] | None = None, n: int | None = None
    ) -> Menu:
        menu = self.menu(want)
        target, focus = menu.find(label, n), menu.focus()
        if target is None:
            raise Refused("stale", f"{label!r} is not on the screen")
        if focus is None:
            raise HarnessError("cannot see which entry is selected")
        for _ in range(abs(target - focus)):
            self.press("Down" if target > focus else "Up")
            self.clock.sleep(self.pause)
        for attempt in range(self.tries):
            if attempt:
                self.clock.sleep(self.settle)
            menu = self.menu(want)
            if menu.focus() == menu.find(label, n):
                return menu
        raise Refused("stale", "the selection did not move; nothing was chosen")

    def choose(
        self, label: str, want: Callable[[Menu], bool] | None = None, n: int | None = None
    ) -> Menu:
        """Enter on the entry once the marker is seen on it; returns the menu it was chosen in."""
        menu = self.move_to(label, want, n)
        self.press("Enter")
        return menu

    def set_ticks(self, wanted: set[str], want: Callable[[Menu], bool]) -> Menu:
        def differs(e: Entry) -> bool:
            return e.checked is not None and e.checked != any(
                same_label(e.label, w) for w in wanted
            )

        menu = self.menu(want)
        boxes = [e.label for e in menu.entries if e.checked is not None]
        if not all(any(same_label(w, label) for label in boxes) for w in wanted):
            raise Refused("stale", "a choice is not on the screen")
        for entry in [e for e in menu.entries if differs(e)]:
            self.move_to(entry.label, want)
            self.press("Enter")
            self.clock.sleep(self.settle)
        try:
            return self.menu(lambda m: want(m) and not any(differs(e) for e in m.entries))
        except Refused:
            raise HarnessError("the ticks did not land; nothing was submitted") from None

    def type_text(self, text: str) -> None:
        self.clock.sleep(self.settle)  # the input row redraws first
        self.server.send_text(self.pane_id, text)

    def press(self, *keys: str) -> None:
        self.server.send_keys(self.pane_id, *keys)

    def gone(self, answered: Menu, timeout: float = 3.0) -> bool:
        """True when, within timeout, the screen no longer shows the menu that was answered; another
        dialog (the next prompt, the next tab) or no pane at all counts as gone. Nothing is ever
        pressed again."""
        deadline = self.clock.monotonic() + timeout
        while True:
            try:
                menu = self._read()
            except TmuxError:
                if self.server.pane(self.pane_id) is not None:
                    raise
                return True  # the answer ended the program
            if menu is None or not menu.same(answered):
                return True
            if self.clock.monotonic() >= deadline:
                return False
            self.clock.sleep(self.settle)
