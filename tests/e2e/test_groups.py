"""Groups and projects: moving, the section headers, the Groups page."""

from __future__ import annotations

import re

from playwright.sync_api import expect

from agentctl_core.web.fixture import agent_refs

from .conftest import App, card, get, menu_item, mouse_drag, post, sheet, toast, wait_idle

REFS = agent_refs()


def group_of(page, ref: str) -> str | None:
    return get(page, "/api/groups")["assign"].get(ref, {}).get("group")


def head(page, gid: str):
    return page.locator(f'.sec-head[data-gid="{gid}"]')


def move_to(page, label: str) -> None:
    sheet(page).locator(".move-row").filter(has_text=label).click()


def test_moving_from_the_list(app: App) -> None:
    with app.page() as (page, _):
        ref = REFS["unseen"]
        card(page, ref).click(button="right")
        menu_item(page, "Move to group…").click()
        move_to(page, "docs")
        expect(toast(page, "Moved")).to_be_visible()
        wait_idle(page)
        assert group_of(page, ref) == "g-docs"
        toast(page, "Moved").get_by_role("button", name="Undo").click()
        wait_idle(page)
        assert group_of(page, ref) == "g-demo-project"

        mouse_drag(page, card(page, ref), head(page, "g-docs"))
        wait_idle(page)
        assert group_of(page, ref) == "g-docs"

        with page.expect_request(lambda r: "reorder" in (r.post_data or "")) as sent:
            box = head(page, "g-demo-project").bounding_box()
            grip = head(page, "g-docs").locator(".sec-grip")
            mouse_drag(page, grip, (box["x"] + 60, box["y"] + 4))
        assert sent.value.post_data_json["ids"] == ["g-docs", "g-demo-project"]
        expect(page.locator(".sec-name").first).to_have_text("docs")

        page.get_by_role("button", name="New agent in docs").click()
        page.wait_for_url(re.compile(r"/app/new\?group=g-docs$"))


def test_moving_two_into_a_new_group(app: App) -> None:
    with app.page() as (page, _):
        picks = [REFS["unseen"], REFS["limit"]]
        page.locator(".list-select").click()
        for ref in picks:
            card(page, ref).click()
        page.locator('.bulkbar [data-action="move"]').click()
        move_to(page, "New group…")
        sheet(page).get_by_label("Name of the new group").fill("release")
        sheet(page).get_by_label("Colour 4", exact=True).check()
        sheet(page).get_by_role("button", name="Create and move").click()
        expect(page.locator(".sec-name").filter(has_text="release")).to_be_visible()
        wait_idle(page)
        made = next(g for g in get(page, "/api/groups")["groups"] if g["name"] == "release")
        assert made["colour"] == 203
        assert [group_of(page, ref) for ref in picks] == [made["id"]] * 2
        expect(page.locator(".bulk-count")).to_have_text("0 selected")


def test_a_master_folds_its_project(app: App) -> None:
    with app.page() as (page, _):
        toggle = page.locator('.card-fold[data-project="p-demo-project"]')
        member = card(page, REFS["stream"])
        expect(member).to_be_visible()
        toggle.click()
        expect(member).to_have_count(0)
        wait_idle(page)
        projects = get(page, "/api/groups")["projects"]
        assert next(p for p in projects if p["id"] == "p-demo-project")["collapsed"] is True


def test_the_groups_page(app: App) -> None:
    with app.page() as (page, watch):
        watch.allow(r"status of 409 .*/api/groups")  # the stale rename below
        page.goto(app.url.rstrip("/") + "/app/groups")
        docs = page.locator('.grp-row[data-gid="g-docs"]')
        docs.locator(".grp-name").click()
        page.get_by_label("Name", exact=True).fill("manuals")
        page.keyboard.press("Enter")
        expect(docs.locator(".grp-name")).to_have_text("manuals")

        docs.get_by_role("button", name="+ Rule").click()
        docs.get_by_label("Value").fill("~/src/manuals")
        docs.get_by_role("button", name="Add rule").click()
        added = docs.get_by_role("button", name="Remove rule cwd_prefix: ~/src/manuals @*")
        added.click()
        expect(added).to_have_count(0)

        wait_idle(page)
        post(page, "/api/groups", {"op": "describe", "group": "g-docs", "description": "x"})
        docs.locator(".grp-name").click()
        page.get_by_label("Name", exact=True).fill("handbook")
        page.keyboard.press("Enter")
        expect(toast(page, "Changed elsewhere: reloaded")).to_be_visible()
        expect(docs.locator(".grp-about")).to_have_text("x")
        expect(docs.locator(".grp-name")).to_have_text("manuals")

        docs.get_by_role("button", name="Actions of manuals").click()
        menu_item(page, "Merge into…").click()
        sheet(page).get_by_role("button", name="Merge…").click()
        page.get_by_role("button", name="Merge", exact=True).click()
        expect(page.locator(".grp-row")).to_have_count(1)
