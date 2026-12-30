from pathlib import Path

from agentctl_core.web import pages
from agentctl_core.web.render.ansi import runs, stylesheet

CSS = Path(pages.__file__).parent / "static" / "css" / "ansi.css"


def test_the_stylesheet_is_the_generated_one_and_is_served() -> None:
    assert CSS.read_text(encoding="utf-8") == stylesheet()
    assert "ansi" in pages.APP_CSS


def test_every_class_the_renderer_emits_has_a_rule() -> None:
    every = "".join(f"\x1b[38;5;{n};48;5;{n}mx\x1b[0m" for n in range(256))
    every += "\x1b[1;2;3;4;7;9my\x1b[38;2;10;200;90mz"
    emitted = {name for _, classes in runs(every) for name in classes.split()}
    sheet = stylesheet()
    assert len(emitted) > 512
    assert not [name for name in emitted if f".{name} {{" not in sheet and f".{name}." not in sheet]
