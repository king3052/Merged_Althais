"""Adding people on Watch your clinic, in a real browser: pick from the clinic's staff, the role fills in, or type someone who isn't listed."""
import os
import uuid

import pytest

import auth
from tests.test_agent_loop import _client, _org
from tests.test_agent_rollout_ui import server  # noqa: F401

pytest.importorskip("playwright.sync_api")
SHOTS = os.environ.get("PICKER_SHOTS", "")


def test_pick_staff_type_someone_else_and_open_the_link(server, monkeypatch):  # noqa: F811
    from playwright.sync_api import sync_playwright
    tag = uuid.uuid4().hex[:6]
    name = f"Picker Clinic {tag}"
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", name)
    c = _client(f"own-{tag}@example.test", name, "admin")
    org = _org(f"own-{tag}@example.test")
    with auth.SessionLocal() as db:
        for i, (n, r) in enumerate((("Bo O'Desk", "front_desk"), ("Kim <b>Bill</b>", "biller"))):
            db.add(auth.User(email=f"s{i}-{tag}@example.test", password_hash="x", full_name=n, organization=org, role=r, claims_submitted=0, onboarding_complete=1, active=1, email_verified=1))
        db.commit()
    c.post("/api/program/demo?dataset=office")                      # a test clinic that is being watched
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1280, "height": 900})
        ctx.add_cookies([{"name": k, "value": v, "url": server} for k, v in c.cookies.items()])
        pg, errors = ctx.new_page(), []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(server + "/ops#program")
        who = pg.get_by_label("Person")
        who.first.wait_for()
        assert [x.strip() for x in who.first.locator("option").all_inner_texts()] == ["Choose a person", "Bo O'Desk", "Kim <b>Bill</b>", "Pat Test", "Someone not listed…"]
        assert not pg.get_by_label("Name").first.is_visible()
        pg.get_by_role("button", name="Make their links").click()
        pg.get_by_text("Choose at least one person.").wait_for()
        who.first.select_option(label="Kim <b>Bill</b>")
        assert pg.get_by_label("Role", exact=True).first.input_value() == "biller"            # their role fills in
        pg.get_by_role("button", name="Add another").click()
        who.nth(1).select_option(label="Kim <b>Bill</b>")
        pg.get_by_role("button", name="Make their links").click()
        pg.get_by_text("The same person is on the list twice.").wait_for()
        who.nth(1).select_option("new")
        pg.get_by_label("Name").nth(1).fill("Temp Worker")
        assert pg.get_by_label("Role", exact=True).nth(1).input_value() == "front_desk"       # not the last person's role
        if SHOTS:
            pg.screenshot(path=SHOTS + "/picker.png")
        pg.get_by_role("button", name="Make their links").click()
        links = pg.locator(".sg-links")
        links.wait_for()
        assert "Kim <b>Bill</b>" in links.inner_text() and "Temp Worker" in links.inner_text()
        if SHOTS:
            pg.screenshot(path=SHOTS + "/links.png")
        with ctx.expect_page() as opened:
            links.get_by_role("button", name="Open on this computer").first.click()
        new = opened.value
        new.wait_for_load_state()
        assert "/observer#ALT1." in new.url and new.evaluate("[...document.querySelectorAll('input,textarea')].some(x => x.value.startsWith('ALT1.'))")
        pg.locator(".sg-add summary").first.click()
        assert "Kim <b>Bill</b>" not in who.first.locator("option").all_inner_texts()         # has a link now
        pg.set_viewport_size({"width": 390, "height": 844})
        assert pg.evaluate("document.querySelector('.main').scrollWidth-document.querySelector('.main').clientWidth") <= 0
        assert not errors, errors
        b.close()
