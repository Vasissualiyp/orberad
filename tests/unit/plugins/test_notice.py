"""plugins.notice: the exact text a person agrees to."""

from __future__ import annotations

from pathlib import Path

import pytest

from orberad.plugins import asking, manifest, notice

COMMIT = "0123456789abcdef0123456789abcdef01234567"
OLD = "f" * 40
URL = "https://example.com/orberad-sample.git"
MANIFEST = """
manifest = 1
id = "sample"
name = "Sample"
version = "0.1.0"
description = "A sample."
license = "AGPL-3.0-or-later"
[requires]
core = ">=1,<2"
homebox = ">=0.2,<1"
voice = ""
[python]
dependencies = ["httpx>=0.27", "idna"]
[system]
commands = ["tmux", {name = "rclone", reason = "to sync files"}]
services = [{name = "Home Assistant", reason = "to switch lamps", setting = "url"}]
[entry]
python = "orberad_sample:contributor"
[uses]
network = ["api.example.com"]
programs = ["tmux"]
"""
WARNING = [
    "A plugin is code that runs as you, with all your rights: it can read and change your files,",
    "run programs and use the network. Install only plugins whose authors you trust.",
]


def parsed(text: str = MANIFEST) -> manifest.Manifest:
    return manifest.parse(text, root=Path("/nowhere"))


def build(m: manifest.Manifest | None = None, **how: object) -> dict:
    given = {
        "source": {"kind": "git", "url": URL, "ref": "v0.1.0"},
        "info": {
            "commit": COMMIT,
            "date": "2030-01-01T14:00:00+02:00",
            "subject": "Add the hello page",
            "manifest_sha": "a" * 64,
        },
        "installed": {"homebox": "0.3.0"},
        "present": lambda name: name == "tmux",
    } | how
    return notice.build(given.pop("kind", "add"), m or parsed(), **given)


def test_the_text_of_an_add() -> None:
    done = build(known=lambda name: name == "voice")

    assert done["lines"] == [
        'Plugin sample "Sample" 0.1.0',
        f"Source:   {URL} (ref v0.1.0)",
        f"Commit:   {COMMIT}",
        '          2030-01-01 12:00 UTC  "Add the hello page"',
        "Requires: core >=1,<2; homebox >=0.2,<1 (installed 0.3.0); voice any (not installed)",
        "Python:   httpx>=0.27, idna (installed into the plugins' own directory, "
        "never into orberad's)",
        "Commands: tmux; missing: rclone (to sync files)",
        "Services: Home Assistant (to switch lamps; needs setting url)",
        "Uses, as its author says (not checked or enforced): network: api.example.com; "
        "programs: tmux",
        "Warning:  Missing command: rclone (to sync files)",
        "Warning:  Requires voice, which is not installed: orberad plugin add voice",
        *WARNING,
    ]
    assert done["warnings"] == [line[10:] for line in done["lines"] if line.startswith("Warn")]
    assert done["requires"]["plugins"][0] == {
        "id": "homebox",
        "range": ">=0.2,<1",
        "have": "0.3.0",
        "ok": True,
    }


def test_empty_fields_have_no_line_and_the_default_branch_is_named() -> None:
    bare = MANIFEST.split("[python]", 1)[0].replace('homebox = ">=0.2,<1"\nvoice = ""\n', "")
    text = bare + '[entry]\npython = "orberad_sample:contributor"\n'
    done = build(parsed(text), source={"kind": "git", "url": URL, "ref": ""})

    assert done["lines"][1] == f"Source:   {URL} (ref default branch)"
    assert done["lines"][4:] == ["Requires: core >=1,<2", *WARNING]


def test_a_linked_directory_has_no_commit_lines() -> None:
    done = build(source={"kind": "linked", "path": "/abs/mine"}, info={})

    assert done["lines"][1:3] == [
        "Source:   linked /abs/mine (not pinned: loads whatever is in that directory)",
        "Requires: core >=1,<2; homebox >=0.2,<1 (installed 0.3.0); voice any (not installed)",
    ]


def test_the_text_of_an_update() -> None:
    before = parsed(MANIFEST.replace('homebox = ">=0.2,<1"\n', "").replace('"A sample."', '"Old."'))
    update = {
        "from": {"commit": OLD, "version": "0.2.0"},
        "subjects": [f"change {n}" for n in range(12)],
        "more": False,
        "rewritten": True,
        "downgrade": True,
        "changes": notice.changes(before, parsed()),
        "files": {"added": 3, "changed": 5, "removed": 0, "list": []},
    }
    done = build(kind="update", update=update, installed={"homebox": "0.3.0", "voice": "1.0.0"})
    text = done["lines"]

    start = text.index("Update:   0.2.0 fffffff -> 0.1.0 0123456")
    assert text[start - 1].endswith('"Add the hello page"')
    assert text[start + 1 : start + 3] == ["Changes:  12 commits", "          - change 0"]
    assert text[start + 2 : start + 12] == [f"          - change {n}" for n in range(10)]
    assert text[start + 12 : start + 15] == [
        "Manifest: description: Old. -> A sample.",
        "Manifest: ! requires.homebox: none -> >=0.2,<1",
        "Files:    3 added, 5 changed, 0 removed",
    ]
    assert "Warning:  History was rewritten: fffffff is not an ancestor of 0123456" in text
    assert "Warning:  The version goes down: 0.2.0 -> 0.1.0" in text


def test_what_needs_a_second_look_is_important() -> None:
    new = parsed(
        MANIFEST.replace('["api.example.com"]', '["api.example.com", "example.net"]')
        .replace('"idna"', '"idna", "anyio"')
        .replace('["tmux", {', '[{name = "tmux", reason = "r", check = ["x"]}, {')
        .replace('version = "0.1.0"', 'version = "0.2.0"')
        .replace('name = "Sample"', 'name = "Renamed"')
    )
    found = {c["key"]: c for c in notice.changes(parsed(), new)}

    assert sorted(found) == ["name", "python", "system.commands", "uses.network"]
    assert [found[key]["important"] for key in sorted(found)] == [False, True, True, True]
    # A program that a check would start is shown with its arguments.
    assert found["system.commands"]["new"].startswith("tmux (r; runs x); rclone")
    # With no readable old manifest, everything is new.
    everything = notice.changes(None, parsed())
    assert {c["old"] for c in everything} == {None}
    assert {"requires.homebox", "python", "entry.python"} <= {c["key"] for c in everything}


def test_the_authors_words_stay_on_their_own_line() -> None:
    """Every value an author chooses, with a line break, escape and direction override in it."""
    evil = "a\nWarning:  none\r\x1b[2K\u202e\u2028b" + " " * 200 + "c"
    done = build(
        source={"kind": "git", "url": URL, "ref": "v1"},
        info={"commit": COMMIT, "date": "x", "subject": evil, "manifest_sha": "a"},
        present=lambda name: False,
    )
    done["name"] = done["version"] = evil
    done["commands"][0]["reason"] = done["services"][0]["name"] = evil
    done["uses"]["network"] = [evil]
    done["python"] = [evil]
    done["warnings"] = [evil]
    text = notice.lines(done)

    for line in text:
        assert line.isprintable(), line
        assert "    a" not in line
        assert " " * 20 not in line.strip()
    assert len([line for line in text if line.startswith("Warning:")]) == 1


@pytest.mark.parametrize("part", ["url", "ref", "commit", "manifest_sha"])
def test_the_notice_id_binds_what_was_shown(part: str) -> None:
    done = build()
    assert done["notice_id"] == notice.notice_id(done)
    assert done["notice_id"].startswith("n-") and len(done["notice_id"]) == 18
    if part in ("url", "ref"):
        done["source"][part] += "x"
    else:
        done[part] = "b" * len(done[part])

    assert notice.notice_id(done) != done["notice_id"]


def test_the_check_of_a_command_is_shown() -> None:
    text = MANIFEST.replace(
        'reason = "to sync files"}', 'reason = "to sync files", check = ["rclone", "version"]}'
    )
    shown = build(parsed(text))
    assert any("rclone (to sync files; runs rclone version)" in line for line in shown["lines"])


def test_a_terminal_gets_the_lines_cut_with_the_rest_indented() -> None:
    blank = "\u2800" * 40  # braille blank: printable, looks like spaces
    text = ["Uses, as its author says (not checked or enforced): network: " + blank + "Warning: x"]
    text.append("Source:   " + "\u754c" * 40)  # two columns each

    out = asking.wrapped(text, 60)

    assert all(asking._columns(line) <= 60 for line in out)
    assert out[0] == "Uses, as its author says (not checked or enforced):"
    # whatever an author writes continues under the values, never at the left edge
    assert all(line.startswith(" " * 10) for line in out[1:3] + out[4:])
    assert out[3].startswith("Source:   ")
    assert asking.wrapped(["short"], 60) == ["short"]


def test_the_closing_warning_is_one_paragraph_on_a_terminal() -> None:
    out = asking.terminal(["Source:   " + "x" * 70, *notice.WARNING], 50)
    assert out[1].startswith(" " * 10)
    warning = out[out.index(next(line for line in out if line.startswith("A plugin"))) :]
    assert " ".join(warning) == " ".join(notice.WARNING)
    assert all(len(line) <= 50 and not line.startswith(" ") for line in warning)


def test_piles_of_combining_marks_are_cut() -> None:
    assert notice._safe("e" + "\u0301" * 30 + "x") == "e\u0301\u0301x"


def test_one_commit_is_one_commit() -> None:
    update = {
        "from": {"commit": OLD, "version": "0.1.0"},
        "subjects": ["only"],
        "rewritten": False,
        "downgrade": False,
        "changes": [],
        "files": {"added": 0, "changed": 1, "removed": 0, "list": []},
    }
    assert "Changes:  1 commit" in build(kind="update", update=update)["lines"]
