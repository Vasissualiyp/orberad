"""Escaping and cleaning of untrusted text, and terminal colour codes as CSS classes.

Only SGR is interpreted; every other escape sequence (cursor moves, window titles, hyperlinks,
device strings) is dropped. Styles become classes, never `style` attributes.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator

MAX_INPUT = 400_000

# Control characters but newline and tab, bidirectional overrides and lone surrogates.
_CTRL = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\ud800-\udfff]"
)
_ESC = re.compile(
    r"\x1b(?:\[([0-?]{0,200})[ -/]{0,10}([@-~])"
    r"|\][^\x07\x1b]{0,2000}(?:\x07|\x1b\\)?"
    r"|[P^_X][^\x1b]{0,2000}(?:\x1b\\)?"
    r"|[()*+\-./][ -~]?|[@-Z\\-_]|.)",
    re.S,
)
_CUBE = (0, 95, 135, 175, 215, 255)
_ATTRIBUTES = {1: "ansi-b", 2: "ansi-dim", 3: "ansi-i", 4: "ansi-u", 7: "ansi-rev", 9: "ansi-s"}
_OFF = {22: (1, 2), 23: (3,), 24: (4,), 27: (7,), 29: (9,)}

State = dict  # {"attr": frozenset, "fg": int, "bg": int}


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def _raw(text: object) -> str:
    """Text capped, with one kind of newline; escape sequences kept."""
    text = "" if text is None else str(text)
    return text[:MAX_INPUT].replace("\r\n", "\n").replace("\r", "\n")


def clean(text: object) -> str:
    """Capped text without control characters and bidirectional overrides."""
    return _CTRL.sub("", _raw(text))


def nearest_256(r: int, g: int, b: int) -> int:
    """The closest xterm-256 index of a truecolour value (colour cube and greys)."""
    ri, gi, bi = (min(range(6), key=lambda i: abs(_CUBE[i] - v)) for v in (r, g, b))
    average = (r + g + b) / 3
    grey = min(range(24), key=lambda i: abs(8 + 10 * i - average))
    cube_error = sum((a - _CUBE[i]) ** 2 for a, i in ((r, ri), (g, gi), (b, bi)))
    grey_error = sum((a - (8 + 10 * grey)) ** 2 for a in (r, g, b))
    return 232 + grey if grey_error < cube_error else 16 + 36 * ri + 6 * gi + bi


def _codes(params: str) -> list[int]:
    codes: list[int] = []
    for group in params.split(";") if params else ["0"]:
        parts = group.split(":")
        numbers = [int(x) if x.isdigit() else 0 for x in parts]
        if len(parts) > 1 and numbers[0] in (38, 48):
            # ITU form 38:2::r:g:b (the colour space may be empty) or 38:5:n
            if numbers[1] == 2 and len(numbers) >= 5:
                codes += [numbers[0], 2, *numbers[-3:]]
            elif numbers[1] == 5 and len(numbers) >= 3:
                codes += numbers[:3]
        else:
            codes += numbers
    return codes


def _sgr(state: State, params: str) -> None:
    codes = _codes(params)
    i = 0
    while i < len(codes):
        c = codes[i]
        if c == 0:
            state.clear()
        elif c in _ATTRIBUTES:
            state["attr"] = state.get("attr", frozenset()) | {c}
        elif c in _OFF:
            state["attr"] = state.get("attr", frozenset()) - set(_OFF[c])
        elif 30 <= c <= 37 or 90 <= c <= 97:
            state["fg"] = c - 30 if c < 40 else c - 82
        elif 40 <= c <= 47 or 100 <= c <= 107:
            state["bg"] = c - 40 if c < 50 else c - 92
        elif c in (39, 49):
            state.pop("fg" if c == 39 else "bg", None)
        elif c in (38, 48):
            key = "fg" if c == 38 else "bg"
            if i + 2 < len(codes) and codes[i + 1] == 5:
                state[key] = max(0, min(255, codes[i + 2]))
                i += 2
            elif i + 4 < len(codes) and codes[i + 1] == 2:
                state[key] = nearest_256(*(max(0, min(255, v)) for v in codes[i + 2 : i + 5]))
                i += 4
        i += 1


def _classes(state: State) -> str:
    found = [_ATTRIBUTES[a] for a in sorted(state.get("attr", ()))]
    found += [f"ansi-{key}-{int(state[key])}" for key in ("fg", "bg") if key in state]
    return " ".join(found)


def runs(text: object) -> Iterator[tuple[str, str]]:
    """(clean chunk, classes) pieces of a terminal capture; SGR state carries across lines."""
    text = _raw(text)
    state: State = {}
    position = 0
    for match in _ESC.finditer(text):
        chunk = _CTRL.sub("", text[position : match.start()])
        if chunk:
            yield chunk, _classes(state)
        position = match.end()
        if match.group(2) == "m":
            _sgr(state, match.group(1) or "")
    chunk = _CTRL.sub("", text[position:])
    if chunk:
        yield chunk, _classes(state)


def span(chunk: str, classes: str) -> str:
    return f'<span class="{classes}">{esc(chunk)}</span>' if classes else esc(chunk)


def ansi(text: object) -> str:
    """A terminal capture as it is, with its colours as classes."""
    return '<pre class="ansi">' + "".join(span(*run) for run in runs(text)) + "</pre>"


def _rgb(index: int) -> str:
    """The xterm colour of an index from 16 to 255."""
    if index >= 232:
        level = 8 + 10 * (index - 232)
        return f"#{level:02x}{level:02x}{level:02x}"
    cube = index - 16
    return "#" + "".join(f"{_CUBE[cube // step % 6]:02x}" for step in (36, 6, 1))


def _rules(index: int) -> str:
    """The foreground and the background rule of one colour, on one line."""
    found = []
    for key, prop in (("fg", "color"), ("bg", "background-color")):
        value = f"var(--ansi-{key}-{index})" if index < 16 else _rgb(index)
        found.append(f".ansi-{key}-{index} {{ --cell-{key}: {value}; {prop}: {value}; }}")
    return " ".join(found)


def stylesheet() -> str:
    """static/css/ansi.css: a test keeps the file equal to this. The 16 named colours are
    variables that the file sets per theme; the others are the terminal's own values."""
    lines = ["/* The colour classes of captured screens. Written by render.ansi.stylesheet(). */"]
    for selector, fore, back in _THEMES:
        lines += ["", f"{selector} {{"]
        for key, colours in (("fg", fore.split()), ("bg", back.split())):
            named = [f"--ansi-{key}-{n}: {colour};" for n, colour in enumerate(colours)]
            lines += ["  " + " ".join(named[at : at + 4]) for at in range(0, 16, 4)]
        lines += ["}"]
    lines += ["", *(_rules(index) for index in range(256)), ""]
    return "\n".join([*lines, *_STYLES.splitlines()]) + "\n"


# Selector, the 16 foregrounds and the 16 backgrounds. Foregrounds are readable on the page,
# backgrounds are tints that the page's text and the foregrounds stay readable on.
_THEMES = (
    (
        ":root,\n[data-theme='light']",
        "#1b1f24 #b4232c #1a7337 #7d5700 #0b57d0 #7b3fd1 #0a6b7d #57606a "
        "#656d76 #c9252d #187a3a #855300 #1462d9 #9b35b8 #07707c #3d444d",
        "#c3c8cf #ffc9c9 #bfe8c6 #f5e3a1 #c6dafc #e3d0fb #bde8ee #e4e7eb "
        "#d4d8de #ffdcdc #d5f2da #faeec0 #dbe8fe #eee2fd #d3f1f5 #f1f3f5",
    ),
    (
        "[data-theme='dark']",
        "#8b949e #ff7b72 #56d364 #e3b341 #79b8ff #c9a0ff #56d4dd #c9d1d9 "
        "#9aa4b1 #ffa198 #7ee787 #f2cc60 #a5d1ff #dbc0ff #8ce8ef #f0f6fc",
        "#05070a #5c1f22 #17452a #4d3a0c #173a69 #3f2a66 #0f454d #3a424d "
        "#30363d #76292d #1f5c37 #654d10 #1f4d8a #54398a #155b66 #4b5563",
    ),
)

_STYLES = """
.ansi-b {
  font-weight: 700;
}

.ansi-dim {
  opacity: 0.65;
}

.ansi-i {
  font-style: italic;
}

.ansi-u {
  text-decoration: underline;
}

.ansi-s {
  text-decoration: line-through;
}

.ansi-u.ansi-s {
  text-decoration: underline line-through;
}

.ansi-rev {
  color: var(--cell-bg, var(--surface));
  background-color: var(--cell-fg, var(--text));
}"""
