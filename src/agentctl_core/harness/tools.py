"""Tools in a conversation: their kinds, one-line summaries, diffs, and which hide their contents.
Harnesses name the same tools differently (Claude Code, Codex, opencode); the tables cover all."""

from __future__ import annotations

import difflib
import json
import re
import shlex
from dataclasses import dataclass
from typing import Any

from agentctl_core.kernel import redact

CAP_DIFF_LINES, CAP_TOOL = 200, 200_000

_BASH = re.compile(
    r"bash|shell|(exec|shell|run)_command|exec|local_shell|container\.exec|unified_exec"
)
_EDIT = re.compile(
    r"(multi|notebook)?edit|write|str_replace_(editor|based_edit_tool)|(apply_)?patch"
)
_SEARCH = re.compile(r"grep|glob|ripgrep|find|search|list|ls|codesearch")
_TODO = re.compile(r"todo_?write|todoread|update_plan")
_KINDS = (
    (_BASH, "bash"),
    (re.compile("execute"), "bash"),  # opencode runs code
    (re.compile("read|view|cat"), "read"),
    (_EDIT, "edit"),
    (_SEARCH, "search"),
    (re.compile("task|agent|subagent"), "agent"),
    (re.compile("webfetch|websearch"), "web"),
)
# the question tools of opencode, Claude Code and Codex, lower case
QUESTIONS = frozenset(
    {"question", "askuserquestion", "request_user_input", "request_user_input_async"}
)
# input keys that carry file contents
CONTENT = re.compile("content|(old|new)_?[sS]tring|text|edits|new_source|patch|input|diff")


@dataclass
class DraftTool:
    id: str
    name: str
    input: dict[str, Any]
    raw: str | None = None  # raw string input (codex custom tools)
    text: str | None = None  # full output text once the result arrived; None while running
    is_error: bool = False
    nbytes: int | None = None
    full_path: str = ""  # file holding the full output (claude persisted output)
    background: bool = False
    subagent: dict[str, Any] | None = None  # {"ref", "title"}


def tool_kind(name: str) -> str:
    low = (name or "").lower()
    if low.startswith("mcp__"):
        return "mcp"
    return next((kind for names, kind in _KINDS if names.fullmatch(low)), "other")


def _first_line(value: Any, n: int = 200) -> str:
    lines = (line.strip() for line in str(value or "").splitlines())
    return next((line[:n] for line in lines if line), "")


def _path_of(inp: dict[str, Any]) -> str:
    keys = ("file_path", "path", "filePath", "notebook_path", "filename", "file")
    return next((inp[k] for k in keys if isinstance(inp.get(k), str)), "")


def _command_of(inp: dict[str, Any]) -> str:
    command = inp.get("command", inp.get("cmd"))
    if isinstance(command, list):
        return shlex.join(str(part) for part in command)
    return command if isinstance(command, str) else ""


def codex_command(raw: str | None) -> str:
    """The shell command inside a codex `exec` input: `tools.exec_command({cmd: "..."})`."""
    found = re.search(r'\bcmd\s*:\s*("(?:[^"\\]|\\.)*")', raw or "")
    if not found:
        return ""
    try:
        return str(json.loads(found[1]))
    except ValueError:
        return found[1][1:-1]


def _patch(inp: dict[str, Any], raw: str | None) -> str:
    """The `*** Begin Patch` text among the raw input and the input values, or ""."""
    for value in (raw, *inp.values()):
        joined = "\n".join(map(str, value)) if isinstance(value, list) else value
        if isinstance(joined, str) and "*** Begin Patch" in joined:
            return joined[joined.index("*** Begin Patch") :]
    return ""


def _patch_files(patch: str) -> list[str]:
    return [
        f.strip() for f in re.findall(r"^\*\*\* (?:Update|Add|Delete) File: (.+)$", patch, re.M)
    ]


def _cut_lines(lines: list[str]) -> str:
    more = "\n…" if len(lines) > CAP_DIFF_LINES else ""
    return "\n".join(lines[:CAP_DIFF_LINES]) + more


def edit_diff(name: str, inp: dict, raw: str | None = None) -> tuple[str | None, int, int]:
    """(diff, lines added, lines removed) for edit-like tools; (None, 0, 0) for others."""
    low = (name or "").lower()
    patch = _patch(inp, raw)
    if patch:
        lines = patch.splitlines()
        added = sum(x.startswith("+") and not x.startswith("+++") for x in lines)
        removed = sum(x.startswith("-") and not x.startswith("---") for x in lines)
        return _cut_lines(lines), added, removed
    if not _EDIT.fullmatch(low):
        return None, 0, 0
    path = _path_of(inp)
    edits = inp.get("edits") if isinstance(inp.get("edits"), list) else [inp]
    olds, news = ("old_string", "oldString"), ("new_string", "newString")
    pairs = [
        tuple(e.get(a, e.get(b, "")) for a, b in (olds, news))
        for e in edits
        if isinstance(e, dict) and any(k in e for k in olds + news)
    ]
    if not pairs:
        body = inp.get("content" if low == "write" else "new_source")
        if not isinstance(body, str):
            return None, 0, 0
        count = len(body.splitlines())
        if low != "write":
            return None, count, 0
        head = ["--- /dev/null", f"+++ b/{path}", f"@@ -0,0 +1,{count} @@"]
        return _cut_lines(head + ["+" + x for x in body[:CAP_TOOL].splitlines()]), count, 0
    out, added, removed = [f"--- a/{path}", f"+++ b/{path}"], 0, 0
    for old, new in pairs:
        before, after = (str(s or "")[: CAP_TOOL // 2].splitlines() for s in (old, new))
        for line in list(difflib.unified_diff(before, after, lineterm="", n=2))[2:]:
            added += line.startswith("+")
            removed += line.startswith("-")
            out.append(line)
    return _cut_lines(out), added, removed


def _todo_summary(name: str, inp: dict) -> str:
    items = inp.get("todos", inp.get("plan"))
    items = [x for x in items if isinstance(x, dict)][:40] if isinstance(items, list) else []
    if not items:
        return name
    status = [str(x.get("status") or "").lower().replace("-", "_") for x in items]
    doing = next((x for x, s in zip(items, status, strict=True) if s == "in_progress"), {})
    title = str(doing.get("content") or doing.get("step") or doing.get("activeForm") or "")
    done = f"Todos {status.count('completed')}/{len(items)} done"
    return done + (f" · {title[:80]}" if title else "")


def tool_summary(name: str, inp: dict, raw: str | None = None) -> str:
    """One line per tool."""
    name = name or "tool"
    low = name.lower()
    path = _path_of(inp)
    patch = _patch(inp, raw)
    if patch:
        _, added, removed = edit_diff(name, inp, raw)
        files = ", ".join(_patch_files(patch)[:3]) or "patch"
        return f"apply_patch {files} (+{added} −{removed})"
    if _BASH.fullmatch(low):
        command = _command_of(inp) or codex_command(raw)
        if not command:
            return name
        shell = re.match(r"(?:\S*/)?(?:ba|z|da)?sh -l?c\s+(.*)$", command, re.S)
        return "$ " + _first_line(shell[1].strip("'\" ") if shell else command, 160)
    if low == "read":
        start, count = inp.get("offset"), inp.get("limit")
        if isinstance(count, int):
            first = start if isinstance(start, int) else 1
            return f"Read {path}:{first}-{first + count - 1}"
        return f"Read {path}" + (f":{start}-" if isinstance(start, int) else "")
    if _EDIT.fullmatch(low):
        _, added, removed = edit_diff(name, inp)
        return f"{'Write' if low == 'write' else 'Edit'} {path} (+{added} −{removed})"
    if low in ("list", "ls"):
        return f"List {path or inp.get('directory') or '.'}"
    if _SEARCH.fullmatch(low):
        pattern = inp.get("pattern") or inp.get("query") or inp.get("glob") or ""
        where = inp.get("path") or inp.get("directory") or ""
        return f'{name.capitalize()} "{pattern}"' + (f" in {where}" if where else "")
    if _TODO.fullmatch(low):
        return _todo_summary(name, inp)
    if low in QUESTIONS:
        asked = questions(inp)
        more = f" +{len(asked) - 1}" if len(asked) > 1 else ""
        return f"Question: {_first_line(asked[0], 120)}{more}" if asked else "Question"
    if low == "execute" and isinstance(inp.get("code"), str):
        return "Code: " + _first_line(inp["code"], 120)
    if low == "skill":
        return f"Skill {inp.get('name') or inp.get('skill') or ''}"
    if low in ("task", "agent", "subagent"):
        title = inp.get("description") or inp.get("subagent_type") or inp.get("agent")
        return f"Subagent: {title or _first_line(inp.get('prompt'), 80) or 'task'}"
    if low == "webfetch":
        url = re.match(r"\w+://([^/\s]+)", str(inp.get("url") or ""))
        return url[1] if url else "WebFetch"
    if low == "websearch":
        return f'Search "{inp.get("query", "")}"'
    mcp = re.match(r"mcp__(.+?)__(.+)$", name)
    return f"{mcp[1]}.{mcp[2]}" if mcp else name


def questions(inp: dict[str, Any]) -> list[str]:
    """The texts a question tool asks, in order."""
    asked = [q for q in inp.get("questions") or () if isinstance(q, dict)]
    texts = (q.get("question") or q.get("title") or q.get("header") for q in asked)
    return [str(text) for text in texts if text]


def tool(tid: Any, name: Any, inp: Any, raw: Any = None) -> DraftTool:
    if isinstance(inp, str):
        inp = {"input": inp}
    inp = inp if isinstance(inp, dict) else {}
    background = bool(inp.get("run_in_background")) or name == "Monitor"
    raw = raw if isinstance(raw, str) else None
    return DraftTool(str(tid or ""), str(name or "tool"), inp, raw, background=background)


def hidden(t: DraftTool) -> bool:
    """True when the tool's contents, diff and output must not be shown."""
    paths = [_path_of(t.input), *_patch_files(_patch(t.input, t.raw))]
    if _BASH.fullmatch(t.name.lower()):
        command = (_command_of(t.input) or codex_command(t.raw)).strip()
        if command in ("env", "printenv"):
            return True
        paths += re.split(r"[\s;|&<>()'\"`=]+", command)
    return any(redact.path_hidden(p) for p in paths if p and not p.startswith("-"))


def full_output(t: DraftTool, text: str | None = None, size: int | None = None) -> dict[str, Any]:
    """What tool_output returns for one call: its whole output, redacted, then cut at CAP_TOOL
    bytes. `text` and `size` stand in for the call's own when the output was kept in a file."""
    text = (t.text or "") if text is None else text
    if hidden(t):
        return {
            "text": redact.HIDDEN,
            "bytes": size or t.nbytes or len(text.encode()),
            "truncated": False,
        }
    data = redact.text(text).encode("utf-8", "replace")
    size = size if size is not None else t.nbytes or len(data)
    cut = data[:CAP_TOOL].decode("utf-8", "ignore")
    return {"text": cut, "bytes": size, "truncated": len(data) > CAP_TOOL or size > CAP_TOOL}
