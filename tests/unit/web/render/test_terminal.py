"""Terminal captures: colours as classes, everything else dropped, prose joined again."""

import re
import time

from agentctl_core.web import render


def spans(out: str) -> list[tuple[str, str]]:
    return re.findall(r'<span class="([^"]*)">([^<]*)</span>', out)


def test_colours_become_classes_never_styles():
    out = render.ansi("\x1b[1;31mred\x1b[0m plain \x1b[38;5;208morange\x1b[0m")
    assert spans(out) == [("ansi-b ansi-fg-1", "red"), ("ansi-fg-208", "orange")]
    assert " plain " in out and "style" not in out and "\x1b" not in out


def test_palettes():
    out = render.ansi(
        "\x1b[32mg\x1b[0m\x1b[91mr\x1b[0m\x1b[44mb\x1b[0m\x1b[104mc\x1b[0m"
        "\x1b[38;2;255;0;0mt\x1b[0m\x1b[48;2;0;255;0mu\x1b[0m\x1b[38:2::0:255:0mv\x1b[0m"
        "\x1b[38:5:21mw"
    )
    assert [c for c, _ in spans(out)] == [
        "ansi-fg-2",
        "ansi-fg-9",
        "ansi-bg-4",
        "ansi-bg-12",
        "ansi-fg-196",
        "ansi-bg-46",
        "ansi-fg-46",
        "ansi-fg-21",
    ]
    assert render.nearest_256(128, 128, 128) == 244 and render.nearest_256(255, 255, 255) == 231


def test_attributes_and_resets():
    assert spans(render.ansi("\x1b[1;2;3;4;7;9mx")) == [
        ("ansi-b ansi-dim ansi-i ansi-u ansi-rev ansi-s", "x")
    ]
    out = render.ansi("\x1b[1;31mA\x1b[22mB\x1b[44mC\x1b[39mD\x1b[49mE")
    assert [c for c, _ in spans(out)] == [
        "ansi-b ansi-fg-1",
        "ansi-fg-1",
        "ansi-fg-1 ansi-bg-4",
        "ansi-bg-4",
    ]
    assert out.endswith("E</pre>")
    assert spans(render.ansi("\x1b[38;5;300mx")) == [("ansi-fg-255", "x")]


def test_other_sequences_are_dropped():
    nasty = (
        "\x1b]8;;javascript:alert(1)\x07click\x1b]8;;\x07 \x1b]0;<script>\x07 \x1b[2J\x1b[H"
        " \x1bPdcs<script>\x1b\\ \x1b[31m<img src=x>\x1b[0m \x1b[999999999999m\x1b[;;;;m \x1b["
        " \x1b \x1b[38;5;99999mx\x1b[38;2;1m"
    )
    out = render.ansi(nasty)
    assert "javascript" not in out and "<script" not in out and "\x1b" not in out
    assert "click" in out and "&lt;img src=x&gt;" in out


def test_huge_and_unterminated_sequences_are_fast():
    started = time.monotonic()
    for text in (
        "\x1b]" + "a" * 100000,
        "\x1b[" + "1;" * 100000,
        "\x1b[31m" * 50000,
        "\x1b" * 100000,
        "a\x1b[0m" * 50000,
        " " * 100000 + "x",
        "word\n" * 60000,
    ):
        render.ansi(text)
        render.screen(text)
    assert time.monotonic() - started < 6
    assert render.ansi("a\r\nb\rc") == '<pre class="ansi">a\nb\nc</pre>'
    assert render.ansi(None) == '<pre class="ansi"></pre>'


CAPTURE = (
    "⏺ I changed the parser so that it no longer keeps the hard line breaks that come from the\n"
    "  terminal, and the conversation now flows into paragraphs that fit a narrow screen.\n"
    "\n"
    "  - first item that is long enough to be wrapped by the terminal at some column, so it\n"
    "    continues here\n"
    "  - second item\n"
    "\n"
    "  Here is the code:\n"
    "  def foo():\n"
    "      return 1\n"
    "\n"
    "╭──────────────╮\n"
    "│ > \x1b[1mprompt\x1b[0m     │\n"
    "╰──────────────╯\n"
)


def test_prose_is_joined_and_layout_kept():
    out = render.screen(CAPTURE)
    assert '<div class="ansi scr">' in out
    assert "come from the terminal, and the conversation now flows" in out
    assert '<p class="li">- first item that is long enough' in out
    assert "at some column, so it continues here</p>" in out
    assert '<p class="li">- second item</p>' in out and "<p>Here is the code:</p>" in out
    assert '<pre class="ansi">  def foo():\n      return 1</pre>' in out
    assert '│ &gt; <span class="ansi-b">prompt</span>     │' in out


def test_lines_cut_at_the_pane_edge_are_glued():
    words = ("alpha beta gamma delta " * 12).strip()
    lines = [words[i : i + 60] for i in range(0, len(words), 60)]
    out = render.screen("\n".join(lines) + "\n\nSecond paragraph.")
    assert f"<p>{words}</p>" in out and "<p>Second paragraph.</p>" in out


def test_diff_lines_stay_lines():
    out = render.screen("  12 -old\n  12 +new\n\x1b[32m+added\x1b[0m")
    assert out.count("<pre") == 1 and "  12 -old\n  12 +new\n" in out


def test_the_input_box_is_left_out_and_rules_are_rules():
    rule = "─" * 60
    text = f"Done.\n\n{rule}\nMore.\n\n{rule}\n❯ \n{rule}\n  status line"
    out = render.screen(text)
    assert "<p>Done.</p>" in out and "<hr>" in out and "More." in out
    assert "❯" not in out and "status line" not in out
