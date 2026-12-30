"""Switching a running Claude's model through the /model picker, never through `/model NAME`."""

import pytest

from agentctl_core.harness.claude import models
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.errors import HarnessError, Refused
from agentctl_core.model.types import Agent, PaneText, TmuxLoc
from agentctl_core.tmux import server as tmux

REC = Agent(key="claude-demo", host="box1", kind="claude", tmux=TmuxLoc("actl.sock", pane_id="%0"))
RULE = "─" * 40
ROWS = ["Default (recommended)", "Opus 5.5", "Sonnet 5.5", "Haiku 5.5", "Opus 5.6"]
SESSION = "Enter to set as default · s to use this session only · Esc to cancel"


class ClaudePane:
    """A Claude Code TUI as far as the picker goes: it records every key."""

    def __init__(
        self, *, draft: str = "", hint: str = SESSION, opens: bool = True, asks: str | None = None
    ) -> None:
        self.state, self.focus, self.typed, self.draft = "idle", 2, [], draft
        self.hint, self.opens, self.chosen, self.default = hint, opens, None, None
        self.log = "● Ready."
        # asks not None: a conversation is behind it, so "Switch model?" follows `s`; its Yes
        # names `asks`, or the row when that is ""
        self.asks, self.offered, self.yes, self.says = asks, None, 0, "Set model to {} for this"

    def _idle(self) -> str:
        return f"{self.log}\n\n{RULE}\n❯ {self.draft}\n{RULE}\n  ⏵⏵ manual mode on\n"

    def capture(self, pane_id: str, *, lines: int = 200, ansi: bool = False) -> PaneText:
        if self.state == "dialog":
            labels = [f"Yes, switch to {self.offered}", "No, go back"]
            rows = [f"  {'❯' if i == self.yes else ' '} {i + 1}. {r}" for i, r in enumerate(labels)]
            text = "\n".join([self.log, "", RULE, "  Switch model?",
                              "  Your next response will be slower and use more tokens", "",
                              *rows,
                              "", "  enter to confirm · esc to cancel"])  # fmt: skip
        elif self.state == "picker":
            rows = [
                f"   {'❯' if i == self.focus else ' '} {i + 1}.  {label}{' ✔' if i == 0 else ''}"
                for i, label in enumerate(ROWS)
            ]
            text = "\n".join([RULE, "   Select model", "   Switch between Claude models.", "",
                              *rows, "", f"   {self.hint}"])  # fmt: skip
        else:
            text = self._idle()
        return PaneText(text=text, cols=80, rows=24)

    def send_text(self, pane_id: str, text: str) -> None:
        self.typed.append(text)
        self.draft += text

    def send_keys(self, pane_id: str, *keys: str) -> None:
        for key in keys:
            self.typed.append(key)
            self._press(key)

    def _press(self, key: str) -> None:
        if self.state == "idle" and key == "Enter" and self.draft == "/model":
            self.draft = ""
            self.state = "picker" if self.opens else "idle"
        elif self.state == "picker" and key in ("Up", "Down"):
            self.focus = max(0, min(len(ROWS) - 1, self.focus + (1 if key == "Down" else -1)))
        elif self.state == "picker" and key == "s" and self.asks is not None:
            self.state, self.offered, self.yes = "dialog", self.asks or ROWS[self.focus], 0
        elif self.state == "picker" and key == "s":
            self._set(ROWS[self.focus])
        elif self.state == "dialog" and key in ("Up", "Down"):
            self.yes = 1 if key == "Down" else 0
        elif self.state == "dialog" and key == "Enter":
            if self.yes:
                self.state = "picker"
            else:
                self._set(self.offered)
        elif self.state == "dialog" and key == "Escape":
            self.state = "picker"
        elif self.state == "picker" and key == "Enter":
            self.state, self.default = "idle", ROWS[self.focus]
        elif key == "Escape":
            self.state, self.draft = "idle", ""

    def _set(self, row: str) -> None:
        self.state, self.chosen = "idle", row
        self.log += f"\n  ⎿  {self.says.format(row)} session only"


@pytest.fixture
def use(monkeypatch):
    monkeypatch.setattr(models, "clock", FakeClock())

    def put(pane: ClaudePane) -> ClaudePane:
        monkeypatch.setattr(tmux, "server_for", lambda rec: pane)
        return pane

    return put


@pytest.mark.parametrize(
    ("model", "row"),
    [("haiku", "Haiku 5.5"), ("default", "Default (recommended)"), ("opus-5-6", "Opus 5.6"),
     ("claude-opus-5-6", "Opus 5.6"), ("Sonnet 5.5", "Sonnet 5.5")],
)  # fmt: skip
def test_walks_to_the_row_and_presses_s(use, model, row) -> None:
    pane = use(ClaudePane())
    models.switch_model(REC, model)
    assert pane.chosen == row and pane.default is None
    keys = [k for k in pane.typed if k != "/model"]
    assert keys.count("Enter") == 1 and keys[-1] == "s"  # the one Enter opens the picker
    assert not any(k.isdigit() for k in keys) and "/model " + model not in pane.typed


def test_an_alias_takes_its_own_row_not_a_newer_version(use) -> None:
    pane = use(ClaudePane())
    models.switch_model(REC, "opus")
    assert pane.chosen == "Opus 5.5"


def test_a_typed_draft_is_never_touched(use) -> None:
    pane = use(ClaudePane(draft="half typed"))
    with pytest.raises(Refused) as caught:
        models.switch_model(REC, "opus")
    assert caught.value.code == "busy" and pane.typed == []


def test_no_session_only_choice_means_unsupported_and_nothing_chosen(use) -> None:
    pane = use(ClaudePane(hint="Enter to confirm · Esc to exit"))
    with pytest.raises(Refused) as caught:
        models.switch_model(REC, "opus")
    assert caught.value.code == "unsupported"
    assert pane.state == "idle" and pane.chosen is None and pane.default is None
    assert "s" not in pane.typed


def test_a_model_the_picker_lacks_escapes(use) -> None:
    pane = use(ClaudePane())
    with pytest.raises(Refused) as caught:
        models.switch_model(REC, "fable")
    assert caught.value.code == "unsupported"
    assert pane.state == "idle" and pane.chosen is None and pane.default is None


def test_a_picker_that_never_opens_is_a_harness_error(use) -> None:
    pane = use(ClaudePane(opens=False))
    with pytest.raises(HarnessError):
        models.switch_model(REC, "opus")
    assert pane.chosen is None and pane.typed.count("Escape") <= 1


def test_no_confirmation_is_a_harness_error(use, monkeypatch) -> None:
    pane = use(ClaudePane())
    monkeypatch.setattr(pane, "_press", _silent_s(pane, pane._press))
    with pytest.raises(HarnessError):
        models.switch_model(REC, "haiku")


def _silent_s(pane, press):
    def wrapped(key: str) -> None:
        if pane.state == "picker" and key == "s":
            pane.state = "idle"  # closed, but no "Set model to"
            return
        press(key)

    return wrapped


def test_reading_the_picker() -> None:
    pane = ClaudePane()
    pane.state, pane.focus = "picker", 0
    rows, focus = models.picker(pane.capture("%0").text)
    assert rows == ROWS and focus == "Default (recommended)"
    assert models.picker("● Ready.\n❯ \n") is None
    assert models.draft(f"{RULE}\n❯ hello\n{RULE}\n") == "hello"
    assert models.draft("no box") is None


def test_switch_model_is_answered_yes_by_its_label(use) -> None:
    pane = use(ClaudePane(asks=""))
    models.switch_model(REC, "sonnet")
    assert pane.chosen == "Sonnet 5.5" and pane.default is None
    keys = [k for k in pane.typed if k != "/model"]
    assert keys[-2:] == ["s", "Enter"] and "Escape" not in keys
    assert not any(k.isdigit() for k in keys)


@pytest.mark.parametrize("model", ["haiku", "default"])
def test_the_yes_is_chosen_where_the_marker_is_seen(use, model) -> None:
    pane = use(ClaudePane(asks=""))
    pane.yes = 1  # the dialog opens on "No, go back"
    pane._press = _dialog_on_no(pane, pane._press)
    models.switch_model(REC, model)
    assert pane.chosen == models.picker(_picker_text())[0][0 if model == "default" else 3]
    assert pane.typed[-2:] == ["Up", "Enter"]


def _picker_text() -> str:
    pane = ClaudePane()
    pane.state = "picker"
    return pane.capture("%0").text


def _dialog_on_no(pane, press):
    def wrapped(key: str) -> None:
        was = pane.state
        press(key)
        if was == "picker" and pane.state == "dialog":
            pane.yes = 1

    return wrapped


def test_a_yes_for_another_model_escapes_and_fails(use) -> None:
    pane = use(ClaudePane(asks="Opus 5.5"))
    with pytest.raises(HarnessError):
        models.switch_model(REC, "sonnet")
    assert pane.state == "idle" and pane.chosen is None and pane.default is None
    assert "Enter" not in pane.typed[pane.typed.index("s") :]
    assert pane.typed[-2:] == ["Escape", "Escape"]


def test_another_confirmation_after_yes_fails(use) -> None:
    pane = use(ClaudePane(asks=""))
    pane.says = "Set model to {} for the next"
    with pytest.raises(HarnessError):
        models.switch_model(REC, "sonnet")


def test_an_old_switch_dialog_in_the_scrollback_is_not_this_one(use) -> None:
    pane = use(ClaudePane())
    pane.log = "  Switch model?\n  ⎿  Set model to Opus 5.5 for this session only\n● Ready."
    models.switch_model(REC, "haiku")
    assert pane.chosen == "Haiku 5.5" and "Escape" not in pane.typed
