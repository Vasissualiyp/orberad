"""Markdown and unified diffs as safe HTML, escape first.

Every character of the input goes through `esc`; the only tags are fixed literals here; the only
attribute values taken from input are an http(s) `href` (escaped) and a language class that
matches a strict pattern. Work is bounded: long lines are not parsed, nesting has a limit.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from agentctl_core.web.render.ansi import clean, esc

MAX_LINE = 4000  # longer lines are only escaped: this bounds the work of every pattern
MAX_DEPTH = 6  # nested lists
MAX_NESTING = 3  # quotes and inline markup
MAX_ROWS = 500
MAX_COLUMNS = 50

_LANGUAGE = re.compile(r"[A-Za-z0-9_+#.-]{1,30}")
_INLINE = re.compile(
    r"(?P<link>\[(?P<lt>[^\]\n]{1,300})\]\((?P<lu>[^\s()]{1,2000})\))"
    r"|(?P<auto>https?://[^\s<>()\[\]\"'`*\x00]{1,2000})"
    r"|(?P<bold>\*\*(?P<bt>[^\n*][^\n]{0,500}?)\*\*)"
    r"|(?P<strike>~~(?P<st>[^\n~][^\n]{0,500}?)~~)"
    r"|(?P<em>(?<![\w*])\*(?P<et>[^\s*][^\n*]{0,500}?)\*(?![\w*]))"
    r"|(?P<und>(?<!\w)_(?P<ut>[^\s_][^\n_]{0,500}?)_(?!\w))"
)
_EMPHASIS = (
    ("bold", "bt", "strong"),
    ("strike", "st", "del"),
    ("em", "et", "em"),
    ("und", "ut", "em"),
)
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})[ \t]*([^\s`]*)(?:\s[^`]*)?$")
_HEADING = re.compile(r" {0,3}(#{1,6})\s(.*)$")
_RULE = re.compile(r" {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_ITEM = re.compile(r"(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$")
_QUOTE = re.compile(r" {0,3}>\s?(.*)$")
_SEPARATOR = re.compile(r":?-+:?")
_HUNK = re.compile(r"@@ -\d{1,9}(?:,(\d{1,9}))? \+\d{1,9}(?:,(\d{1,9}))? @@")
_META = (
    "diff ",
    "index ",
    "--- ",
    "+++ ",
    "new file",
    "deleted file",
    "similarity",
    "rename ",
    "Binary ",
    "\\",
)


def _match(pattern: re.Pattern[str], line: str) -> re.Match[str] | None:
    return pattern.match(line) if len(line) <= MAX_LINE else None


def _safe_url(url: str) -> bool:
    """Absolute http(s) without a user part or backslashes. A NUL stands for a code span."""
    if "\\" in url or "\x00" in url or any(c.isspace() for c in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    netloc = parts.netloc
    return parts.scheme.lower() in ("http", "https") and bool(netloc) and "@" not in netloc


def _link(url: str, label: str) -> str:
    return f'<a href="{esc(url)}" rel="noopener noreferrer nofollow" target="_blank">{label}</a>'


def inline(text: str, depth: int = 0, in_link: bool = False) -> str:
    """One line: code spans first, so that markup may wrap them and never reaches inside."""
    if len(text) > MAX_LINE:
        return esc(text)
    codes: list[str] = []
    out: list[str] = []
    position = 0
    while position < len(text):
        tick = text.find("`", position)
        out.append(text[position : len(text) if tick < 0 else tick])
        if tick < 0:
            break
        run = len(text) - tick - len(text[tick:].lstrip("`"))
        close = text.find("`" * run, tick + run)
        while close >= 0 and text[close + run : close + run + 1] == "`":
            close = text.find("`" * run, close + run + 1)
        if close < 0:
            out.append(text[tick : tick + run])
            position = tick + run
        else:
            out.append(f"\x00{len(codes)}\x00")  # NUL cannot be in cleaned input
            codes.append("<code>" + esc(text[tick + run : close]) + "</code>")
            position = close + run
    result = _spans("".join(out), depth, in_link)
    return re.sub("\x00(\\d+)\x00", lambda m: codes[int(m[1])], result) if codes else result


def _spans(text: str, depth: int, in_link: bool) -> str:
    out: list[str] = []
    position = 0
    for match in _INLINE.finditer(text):
        out.append(esc(text[position : match.start()]))
        position = match.end()
        out.append(_span(match, depth, in_link))
    out.append(esc(text[position:]))
    return "".join(out)


def _span(match: re.Match[str], depth: int, in_link: bool) -> str:
    if match["link"] and not in_link:
        deeper = depth < MAX_NESTING
        label = inline(match["lt"], depth + 1, True) if deeper else esc(match["lt"])
        return _link(match["lu"], label) if _safe_url(match["lu"]) else label
    if match["auto"] and not in_link:
        url = match["auto"].rstrip(".,;:!?")
        trail = match["auto"][len(url) :]
        return (_link(url, esc(url)) if _safe_url(url) else esc(url)) + esc(trail)
    if depth < MAX_NESTING:
        for group, inner, tag in _EMPHASIS:
            if match[group]:
                return f"<{tag}>{inline(match[inner], depth + 1, in_link)}</{tag}>"
    return esc(match[0])


def _cells(line: str) -> list[str]:
    line = line.strip().removeprefix("|").removesuffix("|")
    return [c.strip() for c in line.split("|", MAX_COLUMNS)[:MAX_COLUMNS]]


def _table_starts(lines: list[str], i: int) -> bool:
    if "|" not in lines[i] or i + 1 >= len(lines):
        return False
    below = lines[i + 1]
    if len(below) > MAX_LINE or "-" not in below:
        return False
    return all(_SEPARATOR.fullmatch(cell) for cell in _cells(below))


def _starts_block(lines: list[str], i: int) -> bool:
    patterns = (_FENCE, _HEADING, _RULE, _ITEM, _QUOTE)
    return any(_match(p, lines[i]) for p in patterns) or _table_starts(lines, i)


def _fence(lines: list[str], i: int, match: re.Match[str]) -> tuple[str, int]:
    fence, language = match[1], match[2]
    body = []
    i += 1
    while i < len(lines):
        stripped = lines[i].strip()
        if len(stripped) >= len(fence) and set(stripped) == {fence[0]}:
            break
        body.append(lines[i])
        i += 1
    known = language and _LANGUAGE.fullmatch(language)
    classes = f' class="language-{language}"' if known else ""
    code = esc("\n".join(body))
    return f"<pre><code{classes}>{code}</code></pre>", i + 1


def _quote(lines: list[str], i: int, depth: int) -> tuple[str, int]:
    inner = []
    while i < len(lines) and (match := _match(_QUOTE, lines[i])):
        inner.append(match[1])
        i += 1
    body = _blocks(inner, depth + 1) if depth < MAX_NESTING else esc("\n".join(inner))
    return f"<blockquote>{body}</blockquote>", i


def _table(lines: list[str], i: int) -> tuple[str, int]:
    head = _cells(lines[i])
    i += 2
    rows = []
    while i < len(lines) and lines[i].strip() and "|" in lines[i]:
        if len(rows) < MAX_ROWS:
            rows.append(_cells(lines[i]))
        i += 1
    out = ["<table><thead><tr>"]
    out += [f"<th>{inline(cell)}</th>" for cell in head]
    out.append("</tr></thead><tbody>")
    for row in rows:
        fitted = (row + [""] * len(head))[: len(head)]
        out.append("<tr>" + "".join(f"<td>{inline(cell)}</td>" for cell in fitted) + "</tr>")
    out.append("</tbody></table>")
    return "".join(out), i


def _list(lines: list[str], i: int) -> tuple[str, int]:
    items: list[tuple[int, bool, list[str]]] = []  # indent, ordered, lines of text
    while i < len(lines):
        match = _match(_ITEM, lines[i])
        if match:
            items.append((len(match[1].expandtabs(4)), match[2][0].isdigit(), [match[3]]))
        elif lines[i].strip() and lines[i][:1] in " \t" and items:
            items[-1][2].append(lines[i].strip())
        else:
            break
        i += 1
    out: list[str] = []
    stack: list[tuple[int, str]] = []  # (indent, tag)
    for indent, ordered, parts in items:
        tag = "ol" if ordered else "ul"
        while stack and indent < stack[-1][0]:
            out.append(f"</li></{stack.pop()[1]}>")
        if stack and indent == stack[-1][0]:
            out.append("</li>")
        elif not stack or (indent > stack[-1][0] and len(stack) < MAX_DEPTH):
            out.append(f"<{tag}>")
            stack.append((indent, tag))
        else:
            out.append("</li>")
        out.append("<li>" + inline(" ".join(parts)))
    while stack:
        out.append(f"</li></{stack.pop()[1]}>")
    return "".join(out), i


def _block(lines: list[str], i: int, depth: int) -> tuple[str, int]:
    line = lines[i]
    if match := _match(_FENCE, line):
        return _fence(lines, i, match)
    if match := _match(_HEADING, line):
        level = len(match[1])
        title = match[2].strip().rstrip("#").rstrip()
        return f"<h{level}>{inline(title)}</h{level}>", i + 1
    if _match(_RULE, line):
        return "<hr>", i + 1
    if _match(_QUOTE, line):
        return _quote(lines, i, depth)
    if _table_starts(lines, i):
        return _table(lines, i)
    if _match(_ITEM, line):
        return _list(lines, i)
    paragraph = [line]
    i += 1
    while i < len(lines) and lines[i].strip() and not _starts_block(lines, i):
        paragraph.append(lines[i])
        i += 1
    return "<p>" + "<br>".join(inline(p.strip()) for p in paragraph) + "</p>", i


def _blocks(lines: list[str], depth: int) -> str:
    out = []
    i = 0
    while i < len(lines):
        if not lines[i].strip():
            i += 1
            continue
        html, i = _block(lines, i, depth)
        out.append(html)
    return "".join(out)


def markdown(text: object) -> str:
    return _blocks(clean(text).split("\n"), 0)


def render_markdown(text: str) -> str:
    """Markdown as safe HTML, as core shows messages: the stable name for plugins."""
    return markdown(text)


def diff(text: object) -> str:
    """A unified diff as a `pre` with one classed span per line."""
    lines = clean(text).split("\n")
    if lines and not lines[-1]:
        lines.pop()
    out = []
    old = new = 0  # lines left in the current hunk
    for line in lines:
        first = line[:1]
        if old > 0 or new > 0:
            if first == "+":
                kind, new = "add", new - 1
            elif first == "-":
                kind, old = "del", old - 1
            elif first == "\\":
                kind = "meta"
            else:
                kind, old, new = "ctx", old - 1, new - 1
        elif hunk := _HUNK.match(line):
            kind = "hunk"
            old, new = (int(n) if n is not None else 1 for n in hunk.groups())
        elif line.startswith(_META):
            kind = "meta"
        elif line.startswith("@@"):
            kind = "hunk"
        else:
            kind = {"+": "add", "-": "del"}.get(first, "ctx")
        out.append(f'<span class="diff-{kind}">{esc(line)}</span>')
    return '<pre class="diff">' + "\n".join(out) + "</pre>"
