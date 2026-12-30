from agentctl_core.testing.menus import HINT, MenuPane


def screen(pane: MenuPane) -> str:
    return pane.capture("%0").text


def test_keys_move_the_marker_and_choose() -> None:
    chosen: list[str] = []
    pane = MenuPane(["Yes", "Always", "No"], ["Submit answers", "Cancel"], on_choose=chosen.append)
    assert screen(pane) == f"❯ 1. Yes\n  2. Always\n  3. No\n\n{HINT}"
    pane.send_keys("%0", "Up")
    assert pane.focus == 0
    pane.send_keys("%0", "Down", "Down", "Down", "Up")
    assert "❯ 2. Always" in screen(pane)
    pane.send_keys("%0", "Enter")
    assert chosen == ["Always"] and "❯ 1. Submit answers" in screen(pane)
    pane.send_keys("%0", "Enter")
    assert screen(pane) == "" and pane.keys[-1] == ("Enter",)


def test_checkboxes_toggle_and_right_moves_on() -> None:
    pane = MenuPane(["[ ] Apple", "[ ] Pear", "Submit"], stuck="Pear", titles=["Fruits"])
    pane.send_keys("%0", "Enter", "Down", "Enter")
    assert screen(pane).startswith("Fruits\n  1. [✔] Apple\n❯ 2. [ ] Pear\n  Submit")
    pane.send_keys("%0", "Right")
    pane.screen = "idle"
    assert screen(pane) == "idle"


def test_styles_queued_screens_and_text() -> None:
    codex = MenuPane(["Yes, proceed (y)", "No (esc)"], style="codex")
    assert screen(codex) == "› 1. Yes, proceed (y)\n  2. No (esc)"
    trust = MenuPane(["No, exit", "Yes, I trust this folder"], style="trust")
    trust.screens["%0"] = ["old"]
    assert screen(trust) == "old"
    assert screen(trust).startswith("❯ No, exit\n  Yes, I trust this folder\n")
    trust.send_text("%0", "hello")
    assert trust.sent == [("%0", "hello")]
