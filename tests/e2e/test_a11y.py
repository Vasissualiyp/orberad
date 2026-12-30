"""Names, focus, target sizes and contrast."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

from agentctl_core.testing import browser
from agentctl_core.web.fixture import agent_refs

from .conftest import App, by_rank, card, get, open_agent

INTERACTIVE = "a[href], button, input, textarea, summary, [tabindex='0']"

# the visible interactive elements with their name and size; a control inside its label is
# as big as the label
_AUDIT = """selector => [...document.querySelectorAll(selector)].filter(e => {
  const style = getComputedStyle(e);
  return e.getClientRects().length && style.visibility !== 'hidden' && !e.closest('.prose');
}).map(e => {
  const target = e.matches('input[type=checkbox], input[type=radio]') ? e.closest('label') : e;
  const box = target.getBoundingClientRect();
  const labelled = e.labels?.[0]?.textContent || '';
  const name = e.getAttribute('aria-label') || labelled || e.textContent || e.title || '';
  return {what: e.outerHTML.slice(0, 80), name: name.trim(), w: box.width, h: box.height};
})"""

# contrast of each element's text against what is painted behind it
_CONTRAST = """selector => {
  const canvas = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  const rgba = colour => {
    canvas.clearRect(0, 0, 1, 1);
    canvas.fillStyle = colour;
    canvas.fillRect(0, 0, 1, 1);
    const [r, g, b, a] = canvas.getImageData(0, 0, 1, 1).data;
    return [r, g, b, a / 255];
  };
  const over = (top, under) => top.slice(0, 3).map(
    (v, i) => v * top[3] + under[i] * (1 - top[3]));
  const light = c => {
    const [r, g, b] = c.map(v => v / 255).map(
      v => v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  return [...document.querySelectorAll(selector)].filter(e => e.getClientRects().length).map(e => {
    const chain = [];
    for (let n = e; n; n = n.parentElement) chain.unshift(getComputedStyle(n).backgroundColor);
    let back = [255, 255, 255];
    for (const colour of chain) back = over(rgba(colour), back);
    const text = over(rgba(getComputedStyle(e).color), back);
    const [a, b] = [light(text), light(back)].sort((x, y) => y - x);
    return {text: e.textContent.trim().slice(0, 30), ratio: (a + 0.05) / (b + 0.05)};
  });
}"""


def audit(page, smallest: float) -> None:
    found = page.evaluate(_AUDIT, INTERACTIVE)
    assert found
    assert [e["what"] for e in found if not e["name"]] == []
    small = [e for e in found if min(e["w"], e["h"]) < smallest - 0.5]
    assert small == []


@pytest.mark.parametrize(("size", "smallest"), [(browser.DESKTOP, 32), (browser.PHONE, 44)])
def test_every_control_has_a_name_and_room(app: App, size, smallest: int) -> None:
    with app.page(size=size) as (page, _):
        page.locator(".list").wait_for()
        if size == browser.PHONE:
            by_rank(page)
        page.locator(".card").first.wait_for()
        audit(page, smallest)
        # the way between the pages: the rail, or the slots of a phone's ribbon
        phone = size == browser.PHONE
        navigation = ".ribbon [data-slot]" if phone else ".rail .nav-item"
        found = page.evaluate(_AUDIT, navigation)
        assert len(found) >= (7 if phone else 3)
        assert all(e["name"] and min(e["w"], e["h"]) >= smallest - 0.5 for e in found), found
        open_agent(page, agent_refs()["stream"])
        page.locator("details.tool").first.wait_for()
        page.locator("[data-composer]").fill("x")
        audit(page, smallest)


def test_tab_reaches_the_composer_and_focus_is_visible(app: App) -> None:
    with app.page() as (page, _):
        open_agent(page, agent_refs()["marked"])
        page.locator(".turn").first.wait_for()
        page.locator("[data-composer]").fill("x")
        page.reload()
        page.locator(".turn").first.wait_for()
        order = []
        for _ in range(80):
            page.keyboard.press("Tab")
            where = page.evaluate(
                "() => { const e = document.activeElement;"
                " const s = getComputedStyle(e);"
                " const part = e.closest('.rail') ? 'rail' : e.closest('.pane-list') ? 'list'"
                "  : e.matches('[data-composer]') ? 'composer' : e.matches('[data-log]') ? 'turns'"
                "  : e.closest('.chat-head') ? 'header' : 'other';"
                " return [part, s.outlineStyle, parseFloat(s.outlineWidth)]; }"
            )
            assert where[1] != "none" and where[2] >= 2, where
            order.append(where[0])
            if where[0] == "composer":
                break
        assert order[-1] == "composer"
        first = [order.index(part) for part in ("rail", "list", "header", "turns", "composer")]
        assert first == sorted(first)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_state_words_and_quiet_text_can_be_read(app: App, theme: str) -> None:
    with app.page(theme=theme) as (page, _):
        by_rank(page)
        page.get_by_label("Show ended").check()
        fleet = get(page, "/api/fleet")
        assert {c["word"] for c in fleet["cards"]} >= {"dead", "limited", "needs_permission"}
        for c in fleet["cards"]:
            expect(card(page, c["ref"])).to_be_attached()
        results = page.evaluate(_CONTRAST, ".card .word, .card-facts, .card-age, .card-attention")
        for ref in (agent_refs()["permission"], agent_refs()["question"], agent_refs()["error"]):
            open_agent(page, ref)
            page.locator(".turn").first.wait_for()
            results += page.evaluate(
                _CONTRAST, ".pill, .chat-facts, .chat-banner, .marker span, .tool.done summary *"
            )
        assert [r for r in results if r["ratio"] < 4.5] == []


# every element that holds words of its own and can be used (a disabled control may be faint)
_WORDS = """() => {
  document.querySelectorAll('[data-words]').forEach(e => e.removeAttribute('data-words'));
  for (const e of document.querySelectorAll('body *')) {
    const own = [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    if (!own || e.closest(':disabled, [aria-disabled=true], [hidden], svg, option')) continue;
    if (e.closest('label')?.querySelector('input:disabled')) continue;
    const style = getComputedStyle(e);
    if (style.visibility === 'hidden' || Number(style.opacity) === 0) continue;
    const box = e.getBoundingClientRect();
    if (box.width > 1 && box.height > 1) e.setAttribute('data-words', '');
  }
}"""


def words(page, where: str) -> list[dict]:
    page.wait_for_function("() => window.__inflight === 0")
    # a view brings its own sheet
    page.wait_for_function(
        "() => [...document.querySelectorAll('link[rel=stylesheet]')].every(l => l.sheet)"
    )
    page.evaluate(_WORDS)
    found = page.evaluate(_CONTRAST, "[data-words]")
    assert found, where
    return [{**e, "where": where} for e in found if e["ratio"] < 4.5]


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("size", [browser.DESKTOP, browser.PHONE], ids=["wide", "phone"])
def test_the_words_of_the_main_pages_can_be_read(app: App, size, theme: str) -> None:
    phone = size == browser.PHONE
    with app.page(size=size, theme=theme) as (page, _):
        weak = []
        page.locator(".sec-needs:not(:empty)").first.wait_for()
        weak += words(page, "agents")
        for name in ("inbox", "new", "hosts", "settings", "plugins", "keys"):
            page.goto(f"{app.url.rstrip('/')}/app/{name}")
            page.locator("main h1, main h2, .page-title, .sheet-title").first.wait_for()
            weak += words(page, name)
        page.goto(f"{app.url.rstrip('/')}/app/agents")
        open_agent(page, agent_refs()["question"])
        page.locator(".turn").first.wait_for()
        weak += words(page, "chat")
        page.goto(f"{app.url.rstrip('/')}/app/agents")
        page.locator(".card").first.wait_for()
        if phone:
            page.locator(".ribbon [data-slot=more]").click()
            page.locator(".sheet[open] .more-pages").wait_for()
            weak += words(page, "more")
            page.locator(".sheet[open] .more-item", has_text="About").click()
        else:
            page.locator(".rail [aria-label=About]").click()
        page.locator("dialog[open] .about").wait_for()
        weak += words(page, "about")
        found = sorted({(e["where"], e["text"], round(e["ratio"], 2)) for e in weak})
        assert found == [], f"WEAK {found}"
