"""One conversation: reading it."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from orberad.testing import browser
from orberad.web.fixture import agent_refs

from .conftest import App, card, get, open_agent, phone_page, post, step, turn_ids


@pytest.mark.parametrize("engine", ["chromium", "firefox", "webkit"])
def test_turns_show_the_servers_html(app: App, engine: str) -> None:
    with app.page(engine) as (page, _):
        ref = agent_refs()["long"]
        open_agent(page, ref)
        page.locator(".turn.assistant .prose").first.wait_for()
        turns = get(page, f"/api/agents/{ref}/transcript")["turns"]
        shown = turn_ids(page)
        assert shown == [t["id"] for t in turns]
        assert page.locator(".turn .prose").count() > 0
        assert page.locator(".turn.user .bubble").count() > 0
        expect(page.locator(".placeholder", has_text="Pick an agent")).to_be_hidden()


def test_tool_rows_open_and_code_is_in_blocks(app: App) -> None:
    with app.page() as (page, _):
        open_agent(page, agent_refs()["stream"])
        tool = page.locator("details.tool").filter(has_text="Ran").first
        tool.locator("summary").click()
        expect(tool.locator("pre").first).to_be_visible()


def test_hostile_text_is_shown_as_text(app: App) -> None:
    with app.page() as (page, _):
        dialogs = []
        page.on("dialog", lambda dialog: (dialogs.append(dialog), dialog.dismiss()))
        open_agent(page, agent_refs()["hostile"])
        log = page.locator("[data-log]")
        expect(log).to_contain_text("<script>alert(1)</script>")
        expect(log).to_contain_text("<img src=x onerror")
        assert page.locator(".turns script, .turns img, .turns iframe").count() == 0
        assert page.locator('.turns a[href^="javascript:" i]').count() == 0
        width = page.evaluate("() => [document.documentElement.scrollWidth, innerWidth]")
        assert width[0] <= width[1]
        assert dialogs == []


def test_older_turns_load_on_the_way_up(app: App) -> None:
    with app.page() as (page, _):
        ref = agent_refs()["long"]
        open_agent(page, ref)
        page.locator(".turn").first.wait_for()
        before = len(turn_ids(page))
        page.locator("[data-log]").evaluate("e => (e.scrollTop = 0)")
        page.wait_for_function(
            "n => document.querySelectorAll('.turns > [data-turn]').length > n", arg=before
        )
        ids = turn_ids(page)
        assert len(ids) == len(set(ids))
        # the reader stays where they were, not thrown to either end
        assert page.locator("[data-log]").evaluate("e => e.scrollTop") > 0


@pytest.mark.parametrize("size", [browser.DESKTOP, browser.PHONE], ids=["desktop", "phone"])
def test_every_agent_opens_by_its_address(app: App, size) -> None:
    with app.page(size=size) as (page, _):
        for card_ in get(page, "/api/fleet?all=1")["cards"]:
            page.goto(app.url + "app/agents/" + card_["ref"])
            name = card_.get("name") or card_["title"]
            expect(page.locator(".chat-title")).to_have_text(name)
            if card_.get("host_stale"):  # nothing is asked of a machine that is offline
                offline = f"{card_['host']} is offline: the conversation shows once it is back."
                expect(page.locator("[data-log]")).to_contain_text(offline)
            else:
                page.locator(".turn").first.wait_for()
            expect(page.locator(".toast")).to_have_count(0)


def test_a_chat_opens_without_a_list(app: App) -> None:
    with app.page() as (page, _):
        page.evaluate("() => localStorage.setItem('orberad.layout', '[{\"type\": \"chat\"}]')")
        page.goto(app.url + "app/agents/" + agent_refs()["marked"])
        page.locator(".turn").first.wait_for()
        expect(page.locator(".pill")).to_be_visible()
        expect(page.locator(".list")).to_have_count(0)


def test_load_earlier_is_there_only_while_something_is_earlier(app: App) -> None:
    with app.page() as (page, _):
        older = page.locator(".older")
        open_agent(page, agent_refs()["marked"])
        page.locator(".turn").first.wait_for()
        expect(older).to_be_hidden()
        open_agent(page, agent_refs()["long"])
        page.locator(".turn").first.wait_for()
        expect(older).to_be_visible()
        log = page.locator("[data-log]")
        for _ in range(20):
            count = len(turn_ids(page))
            log.evaluate("e => (e.scrollTop = 0)")
            page.wait_for_function(
                "n => document.querySelectorAll('.turns > [data-turn]').length > n"
                " || document.querySelector('.older').hidden",
                arg=count,
            )
            if older.is_hidden():
                break
        assert len(turn_ids(page)) == 300
        expect(older).to_be_hidden()


def test_an_unknown_agent_says_so(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow(r"404")
        page.goto(app.url + "app/agents/box1/claude-nothing")
        expect(page.locator(".placeholder", has_text="not found")).to_be_visible()


def test_a_quick_walk_through_the_list_leaves_room_for_a_message(app: App) -> None:
    with app.page() as (page, _):
        page.locator(".card").first.wait_for()
        refs = page.eval_on_selector_all(".card", "n => n.map(e => e.dataset.ref)")
        answers: list[tuple[str, int]] = []
        page.on(
            "response",
            lambda r: (
                r.request.method == "POST"
                and answers.append((r.url.removeprefix(app.url), r.status))
            ),
        )
        for number in range(40):
            card(page, refs[number % len(refs)]).click()
            page.wait_for_timeout(350)  # the pace of a person, which is what is tested
        open_agent(page, agent_refs()["marked"])
        page.locator(".turn").first.wait_for()
        box = page.locator("[data-composer]")
        box.fill("still there?")
        box.press("Enter")
        expect(page.locator(".turn.user").last).to_contain_text("still there?")
        step(page, seconds=10)
        expect(page.locator(".turn.assistant").last).to_contain_text("reply: still there?")
        assert not [a for a in answers if a[1] >= 400]
        assert 30 <= len([a for a in answers if a[0] == "api/watch"]) <= 42


def until(page, condition) -> None:
    """Wait for something that only this process sees; the page's events arrive meanwhile."""
    for _ in range(300):
        if condition():
            return
        page.wait_for_timeout(20)
    raise AssertionError("it did not happen in time")


def painted(page) -> None:
    page.evaluate(
        "() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))"
    )


def chat(page, name: str, *args) -> None:
    """Call a method of the open chat's keyboard handle, as its keys and palette words do."""
    page.evaluate(
        """async ([name, args]) => {
          const url = performance.getEntriesByType('resource').map((e) => e.name)
            .find((n) => n.endsWith('/kernel/panes.js'));
          const { panes } = await import(url);
          panes().find((p) => p.scope === 'chat').handle[name](...args);
        }""",
        [name, list(args)],
    )


def test_a_permission_prompt_is_confirmed_in_the_chat(app: App) -> None:
    with app.page() as (page, _):
        open_agent(page, agent_refs()["permission"])
        banner = page.locator(".chat-banner")
        banner.get_by_role("button", name="1 · Yes").click()
        dialog = page.get_by_role("dialog")
        expect(dialog).to_be_visible()
        page.keyboard.press("Escape")
        expect(dialog).to_have_count(0)
        expect(page.locator(".pill")).to_have_text("Needs permission")
        banner.get_by_role("button", name="1 · Yes").click()
        dialog.get_by_role("button", name="Confirm").click()
        expect(page.locator(".pill")).not_to_have_text("Needs permission")
        expect(banner).to_be_hidden()


def test_a_question_of_several_parts_is_sent_at_once(app: App) -> None:
    with app.page() as (page, _):
        open_agent(page, agent_refs()["form"])
        banner = page.locator(".chat-banner")
        banner.get_by_role("radio", name="beta").check(timeout=3000)
        banner.get_by_label("Your answer").first.fill("demo")
        with page.expect_request("**/answer") as sent:
            banner.get_by_role("button", name="Send answer").click()
        assert len(sent.value.post_data_json["parts"]) >= 2


def test_banners_say_what_stands_in_the_way(app: App) -> None:
    with app.page() as (page, _):
        refs = agent_refs()
        banner = page.locator(".chat-banner")
        open_agent(page, refs["limit"])
        expect(banner).to_contain_text(re.compile(r"resets \d\d:\d\d"))
        expect(banner.get_by_role("button", name=re.compile("^Continue "))).to_be_visible()
        open_agent(page, refs["stale"])
        expect(banner).to_contain_text("box3 does not answer")
        open_agent(page, refs["handoff"])
        banner.get_by_role("link").click()
        page.wait_for_url(re.compile(re.escape(refs["unseen"]) + "$"))
        page.goto(app.url + "app/agents/" + refs["dead"])
        expect(banner).to_contain_text("Ended")
        expect(banner.get_by_role("button", name="Revive")).to_be_visible()
        open_agent(page, refs["marked"])
        expect(banner).to_be_hidden()


def test_earlier_and_new_turns_do_not_move_the_reader(app: App) -> None:
    top_of = """e => {
      const top = e.getBoundingClientRect().top;
      const first = [...e.querySelectorAll('[data-turn]')]
        .find((n) => n.getBoundingClientRect().bottom > top + 1);
      return [first.dataset.turn, first.getBoundingClientRect().top - top];
    }"""
    offset = """([id]) => {
      const log = document.querySelector('[data-log]');
      const node = log.querySelector(`[data-turn="${id}"]`);
      return node.getBoundingClientRect().top - log.getBoundingClientRect().top;
    }"""
    with app.page() as (page, _):
        open_agent(page, agent_refs()["long"])
        page.locator(".turn").first.wait_for()
        log = page.locator("[data-log]")
        for _ in range(2):
            count = len(turn_ids(page))
            held = []
            page.route("**/transcript?*before=*", lambda r, _, held=held: held.append(r))
            log.evaluate("e => (e.scrollTop = 0)")
            until(page, lambda held=held: held)
            painted(page)
            turn, before = log.evaluate(top_of)
            held[0].continue_()
            page.unroute("**/transcript?*before=*")
            page.wait_for_function(
                "n => document.querySelectorAll('.turns > [data-turn]').length > n", arg=count
            )
            painted(page)
            assert abs(page.evaluate(offset, [turn]) - before) <= 2
        # an answer arriving below leaves the reader where they are and says so
        turn, before = log.evaluate(top_of)
        post(page, f"/api/agents/{agent_refs()['long']}/send", {"text": "one more"})
        expect(page.locator(".new-pill")).to_contain_text("new")
        step(page, seconds=10)
        expect(page.locator(".turns")).to_contain_text("reply: one more")
        assert abs(page.evaluate(offset, [turn]) - before) <= 2
        page.locator(".new-pill").click()
        expect(page.locator(".turn", has_text="reply: one more")).to_be_in_viewport()


def test_the_screen_tab(app: App) -> None:
    with app.page() as (page, _):
        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        ref = agent_refs()["question"]
        open_agent(page, ref)
        page.get_by_role("tab", name="Screen").click()
        page.wait_for_url(re.compile("/screen$"))
        screen = page.locator(".screen")
        expect(screen).to_contain_text("$ codex")
        expect(page.locator(".screen-info")).to_contain_text("120×40")
        page.get_by_role("button", name="Fit to screen").click()
        expect(page.locator(".screen-info")).to_contain_text("not fitted: attached client")
        page.get_by_role("button", name="Fit to screen").click()
        page.get_by_role("button", name="Copy").click()
        expect(page.locator(".toast")).to_contain_text("Screen copied")
        assert "$ codex" in page.evaluate("() => navigator.clipboard.readText()")
        chat(page, "cycleTab")
        expect(page.get_by_role("tab", name="History")).to_have_attribute("aria-selected", "true")
        chat(page, "cycleTab")
        expect(page.get_by_role("tab", name="Conversation")).to_have_attribute(
            "aria-selected", "true"
        )
        page.wait_for_url(re.compile(re.escape(ref) + "$"))
        page.goto(app.url + "app/agents/" + ref + "/screen")
        expect(screen).to_contain_text("$ codex")


def test_the_model_is_switched_from_the_header(app: App) -> None:
    with app.page() as (page, _):
        open_agent(page, agent_refs()["stream"])
        chip = page.locator(".model-chip")
        chip.click()
        sheet_ = page.locator(".sheet[open]")
        sheet_.get_by_label("Search models").fill("son")
        expect(sheet_.locator(".model-row")).to_have_count(1)
        sheet_.get_by_role("radio").check()
        sheet_.get_by_role("button", name="Switch").click()
        expect(sheet_).to_have_count(0)
        expect(chip).to_contain_text("sonnet")


def test_find_marks_the_matches_and_steps_through_them(app: App) -> None:
    with app.page() as (page, _):
        open_agent(page, agent_refs()["stream"])
        page.locator(".turn").first.wait_for()
        chat(page, "find", "the")
        count = page.locator(".find-count")
        expect(count).to_have_text(re.compile(r"^(\d+) of \1$"))
        total = int(count.inner_text().split()[-1])
        assert page.evaluate("() => CSS.highlights.get('orberad-find').size") == total
        chat(page, "findNext", 1)
        expect(count).to_have_text(f"1 of {total}")
        page.get_by_label("Find in conversation").press("Escape")
        expect(page.locator(".find")).to_be_hidden()
        assert page.evaluate("() => CSS.highlights.get('orberad-find').size") == 0


def test_a_subagent_opens_read_only_over_the_chat(app: App) -> None:
    with app.page() as (page, _):
        open_agent(page, agent_refs()["stream"])
        page.get_by_role("button", name="Open conversation").click()
        sheet_ = page.locator(".sheet[open]")
        sheet_.locator(".turn").first.wait_for()
        expect(sheet_.locator("[data-composer]")).to_have_count(0)
        page.keyboard.press("Escape")
        expect(sheet_).to_have_count(0)


def test_a_finished_agent_is_seen_after_a_moment_even_if_first_refused(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow(r"429")
        ref = agent_refs()["unseen"]
        tries = []

        def refuse_once(route) -> None:
            tries.append(route)
            if len(tries) == 1:
                route.fulfill(
                    status=429,
                    headers={"retry-after": "1"},
                    json={"error": "too many", "code": "rate_limited"},
                )
            else:
                route.continue_()

        page.route("**/seen", refuse_once)
        open_agent(page, ref)
        until(page, lambda: len(tries) > 1)
        expect(page.locator(".pill")).not_to_have_text("Done")
        assert len(tries) == 2


def test_the_phone_header_says_how_and_where(app: App) -> None:
    with phone_page(app) as (page, _):
        open_agent(page, agent_refs()["stream"])
        expect(page.locator(".chat-head .pill")).to_have_text("Working")
        expect(page.locator(".fact-place")).to_have_text("demo-project")
        expect(page.locator(".fact-sid")).to_be_hidden()
        expect(page.locator(".model-chip")).to_be_hidden()
        page.get_by_role("button", name="Agent actions").click()
        expect(page.get_by_role("menuitem", name="Switch model…")).to_be_visible()
        page.keyboard.press("Escape")
        page.get_by_role("tab", name="Screen").click()
        expect(page.locator(".screen")).to_contain_text("$ claude")
        assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")


def test_a_message_another_agent_sent_says_who_sent_it_above_its_text(app: App) -> None:
    refs = agent_refs()
    with app.page() as (page, _):
        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        ref = refs["long"]
        open_agent(page, ref)
        stamped = f"[orberad-message from={refs['stream']} hop=1/3]\nCheck the parser\nthen stop"
        post(page, f"/api/agents/{ref}/send", {"text": stamped})
        post(
            page, f"/api/agents/{ref}/send", {"text": "[orberad-message from=unknown hop=2/3]\nHi"}
        )
        mine = page.locator(".turn.user")
        first = mine.filter(has_text="Check the parser")
        expect(first.locator(".stamp")).to_have_text(re.compile(r"^from \S"))
        expect(first.locator(".stamp")).to_have_attribute("title", re.compile("Hop 1 of 3"))
        expect(first.locator(".bubble")).to_have_text("Check the parser\nthen stop")
        expect(first).not_to_contain_text("orberad-message")
        expect(mine.filter(has_text="Hi").locator(".stamp")).to_have_text("from an unknown sender")
        # a line like it later in a message is the person's text
        post(page, f"/api/agents/{ref}/send", {"text": f"see this:\n{stamped}"})
        later = mine.filter(has_text="see this:")
        expect(later.locator(".stamp")).to_have_count(0)
        expect(later.locator(".bubble")).to_contain_text("orberad-message")
