"""A terminal capture as readable text: paragraphs broken by the terminal are joined again.

A capture has hard line breaks, at the pane width or where a terminal program wrapped a
paragraph itself. Prose and list items are reflowed; lines whose layout means something (boxes,
diffs, tables, columns, indented code) stay as they are.
"""

from __future__ import annotations

import re

from agentctl_core.web.render.ansi import runs, span

MAX_LINES = 5000

Line = list  # of (chunk, classes)

_RULE = re.compile("[─━═-]{20,}")
_BOX = re.compile("[│┃┆┊╭╮╯╰┌┐└┘├┤┬┴┼─━═║╔╗╚╝▌▐█░▒▓]")
_BULLET = re.compile(r"\s*(?:[-*+•◦▪‣⎿⏺●○✓✗✔✘✻※›>»$#]\s|\d{1,3}[.)]\s|\[[ xX]\]\s)")
_DIFF = re.compile(r"\s*\d+\s*[+-]|[+-](?![-+ ]{2})\S|(?:@@ |diff --git|index [0-9a-f])")


def _lines(text: object) -> list[Line]:
    lines: list[Line] = [[]]
    for chunk, classes in runs(text):
        for number, part in enumerate(chunk.split("\n")):
            if number:
                lines.append([])
            if part:
                lines[-1].append((part, classes))
    return lines


def _plain(line: Line) -> str:
    return "".join(chunk for chunk, _ in line)


def _indent(text: str) -> int:
    return len(text) - len(text.lstrip(" "))


def _laid_out(text: str, base: int) -> bool:
    """A line that is never joined to its neighbours."""
    stripped = text.strip()
    return bool(
        _indent(text) >= base + 4
        or _BOX.search(text)
        or _DIFF.match(text)
        or stripped.startswith(("```", "~~~", "|"))
        or "\t" in text
        or "  " in stripped
    )


class _Capture:
    def __init__(self, lines: list[Line]) -> None:
        self.lines = lines
        self.plain = [_plain(line).rstrip() for line in lines]
        widths = sorted(len(p) for p in self.plain if p.strip())
        self.width = widths[-1] if widths else 0
        # several lines touching one column: that is the edge of the pane
        touching = sum(1 for w in widths if w >= self.width - 1)
        self.edge = touching >= 2 and self.width >= 40
        indents = [_indent(p) for p in self.plain if p.strip() and not _BOX.search(p)]
        counts: dict[int, int] = {}
        for indent in indents:
            counts[indent] = counts.get(indent, 0) + 1
        self.base = max(counts, key=counts.__getitem__) if counts else 0  # the prose indent
        self.bullet_text = {m.end() for p in self.plain if (m := _BULLET.match(p))}

    def keep(self, j: int) -> bool:
        text = self.plain[j]
        if not _laid_out(text, self.base):
            return False
        # text continuing a list item may be indented far without being code
        return _indent(text) not in self.bullet_text or _laid_out(text, 99)

    def code_head(self, j: int) -> bool:
        following = j + 1 < len(self.plain) and bool(self.plain[j + 1].strip())
        return self.plain[j].endswith((":", "{", "(", "[")) and following and self.keep(j + 1)

    def verbatim(self, j: int) -> bool:
        return self.keep(j) or self.code_head(j)

    def continues(self, i: int, first: int, bullet: int | None) -> bool | None:
        """Whether line i+1 belongs to the paragraph; True when it was cut at the pane edge."""
        j = i + 1
        if j >= len(self.lines) or not self.plain[j].strip():
            return None
        if self.verbatim(j) or _BULLET.match(self.plain[j]):
            return None
        previous, following = self.plain[i], self.plain[j]
        if self.edge and len(previous) >= self.width - 1:
            return True
        indent = _indent(following)
        wanted = bullet if bullet is not None else _indent(self.plain[first])
        long_enough = len(previous) >= 0.55 * max(self.width, 60)
        open_ended = not previous.endswith((":", ".", "!", "?"))
        soft = indent == wanted and (
            (long_enough and open_ended) or following.lstrip()[:1].islower()
        )
        return False if soft else None

    def paragraph(self, i: int) -> tuple[str, Line, int]:
        first = i
        match = _BULLET.match(self.plain[i])
        bullet = match.end() if match else None
        joined = list(self.lines[i])
        while (cut := self.continues(i, first, bullet)) is not None:
            raw = _plain(self.lines[i + 1])
            glued = cut and not self.plain[i].endswith(" ") and not raw.startswith(" ")
            if joined and not glued:
                joined.append((" ", joined[-1][1]))
            leading = True
            for text, classes in self.lines[i + 1]:
                chunk = text.lstrip() if leading else text
                leading = leading and not chunk
                if chunk:
                    joined.append((chunk, classes))
            i += 1
        return "li" if match else "p", joined, i + 1

    def blocks(self) -> list[tuple[str, list]]:
        """("p" | "li", one line) for prose, ("pre", lines) for laid-out text."""
        out: list[tuple[str, list]] = []
        i = 0
        while i < len(self.lines):
            if not self.plain[i].strip():
                i += 1
            elif self.verbatim(i):
                block = []
                while i < len(self.lines) and self.plain[i].strip() and self.verbatim(i):
                    block.append(self.lines[i])
                    i += 1
                out.append(("pre", block))
            else:
                kind, joined, i = self.paragraph(i)
                out.append((kind, joined))
        return out


def _without_input_box(lines: list[Line]) -> list[Line]:
    """A rule followed by a prompt is the program's input box and status line, not talk."""
    plain = [_plain(line).strip() for line in lines]
    for i in range(len(lines) - 1):
        if _RULE.fullmatch(plain[i]) and plain[i + 1][:1] in ("❯", ">"):
            return lines[:i]
    return lines


def screen(text: object) -> str:
    out = []
    for kind, body in _Capture(_without_input_box(_lines(text)[-MAX_LINES:])).blocks():
        if kind == "pre":
            if all(_RULE.fullmatch(_plain(line).strip()) for line in body):
                out.append("<hr>")
                continue
            rows = ("".join(span(*run) for run in line).rstrip() for line in body)
            out.append('<pre class="ansi">' + "\n".join(rows) + "</pre>")
            continue
        # runs of spaces in prose are terminal padding
        inner = "".join(span(re.sub(" {2,}", " ", c), k) for c, k in body).strip()
        out.append(f'<p class="li">{inner}</p>' if kind == "li" else f"<p>{inner}</p>")
    return '<div class="ansi scr">' + "".join(out) + "</div>"
