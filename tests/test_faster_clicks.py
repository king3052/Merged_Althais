"""Clicks in the console answer at once, on a server made slow on purpose; and every fix a clinic asks for reaches the team."""
import datetime as dt
import os
import time
import uuid

import pytest

import agent_loop as al
import auth
from tests.test_agent_loop import _client, _org
from tests.test_agent_rollout_ui import server  # noqa: F401

SHOTS = os.environ.get("FAST_SHOTS", "")
SLOW = 0.8


def _clinic(monkeypatch, test=True):
    email = f"fc-{uuid.uuid4().hex[:8]}@example.test"
    c = _client(email, "Fc " + uuid.uuid4().hex[:6], "admin")
    if test:
        monkeypatch.setenv("BILLING_SANDBOX_ORGS", _org(email))
    return c, _org(email)


def test_every_request_from_a_clinic_is_emailed(monkeypatch):
    import ops_alerts
    from clinic_program import dispatch, findings, tebra_look as tl
    c, org = _clinic(monkeypatch, test=False)
    sent = []
    monkeypatch.setenv("ALERT_EMAIL", "team@example.test")
    monkeypatch.setattr(auth, "send_email", lambda to, subject, body, *a, **k: sent.append((to, subject, body)) or True)
    with auth.SessionLocal() as db:
        al.scope(db, org)
        res = {k: {"rows": 50, "hits": 7, "oldest": 9} for k in ("no_show", "no_phone", "not_closed")}
        findings.save_run(db, org, tl.found(res, dt.date(2026, 12, 29), False), scope=set())
    ids = [f["id"] for f in c.get("/api/program/findings").json()["findings"]]
    assert len(ids) == 3
    for i in ids:
        assert c.post(f"/api/program/findings/{i}/decide", json={"decision": "confirmed"}).status_code == 200
    assert not sent                                                      # confirming alone tells nobody
    for i in ids:
        assert c.post(f"/api/program/findings/{i}/dispatch").status_code == 200
    assert len(sent) == 3 and all(org in s[1] for s in sent)
    assert any("7 patients didn&#x27;t show up" in s[2] for s in sent) and all("/admin/watching" in s[2] and "Cloud Run" not in s[2] for s in sent)
    # a fault that repeats is still held back
    assert ops_alerts.notify("Payment pull failed", org) and not ops_alerts.notify("Payment pull failed", org)


def test_a_look_no_browser_picked_up_ends(monkeypatch):
    from clinic_program import openemr
    c, org = _clinic(monkeypatch)
    jid = c.post("/api/program/records/look", json={"base": "http://localhost:8300"}).json()["id"]
    assert c.get("/api/program/records").json()["look"]["status"] == "approved"
    with auth.SessionLocal() as db:
        al.scope(db, org)
        db.get(openemr.EhrJob, jid).updated_at = al._now() - dt.timedelta(minutes=4)
        db.commit()
    look = c.get("/api/program/records").json()["look"]
    assert look["status"] == "stopped" and "No browser" in look["why"]
    assert c.post("/api/program/records/look", json={"base": "http://localhost:8300"}).json()["id"] != jid


def test_clicks_do_not_wait_for_the_server(server, monkeypatch):  # noqa: F811
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright
    c, org = _clinic(monkeypatch)
    c.post("/api/program/demo")                                          # billing findings too, so the stages differ
    c.post("/api/program/tebra/look")
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1280, "height": 900})
        ctx.add_cookies([{"name": k, "value": v, "url": server} for k, v in c.cookies.items()])
        pg, errors, calls = ctx.new_page(), [], []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(server + "/ops#findings")
        pg.locator("#pg-body .pg-f").first.wait_for()
        pg.wait_for_timeout(600)

        def slow(route):
            calls.append(route.request.method + " " + route.request.url.split("/api/")[-1])
            time.sleep(SLOW)
            route.continue_()
        ctx.route("**/api/program**", slow)

        # a stage: no trip to the server, the page stays where it is
        pg.evaluate("document.querySelector('.main').scrollTop = 200")
        calls.clear()
        t = time.perf_counter()
        pg.evaluate("OpsProgram.stage('booking')")
        assert pg.locator("#pg-fixh").inner_text().startswith("What to fix: booking") and time.perf_counter() - t < 0.3
        assert not calls and pg.evaluate("document.querySelector('.main').scrollTop") == 200
        assert pg.locator("#pg-body .pg-f").count() == 3
        card = pg.locator(".pg-f", has_text="7 patients didn't show up")
        card.locator("summary").click()

        # confirming: the card changes as soon as the answer is saved, stays put and stays open
        y = card.bounding_box()["y"]
        card.get_by_role("button", name="Confirm").click()
        card.get_by_text("Confirmed by").wait_for()
        pg.wait_for_timeout(int(SLOW * 4000))
        assert abs(card.bounding_box()["y"] - y) < 2 and card.locator("details").evaluate("d => d.open")
        assert "26" in pg.locator(".head .lead").inner_text() or "to look at" in pg.locator(".head .lead").inner_text()

        # "Not a problem" takes the card away, and asks why first
        other = pg.locator(".pg-f", has_text="5 patients cancelled")
        other.get_by_role("button", name="Not a problem").click()
        other.get_by_role("button", name="Save").click()
        pg.get_by_text("Say why, so Althais learns").wait_for()
        other.locator("input").fill("We call them the same day")
        other.get_by_role("button", name="Save").click()
        other.wait_for(state="detached")

        # another page: its title at once, then the page
        t = time.perf_counter()
        pg.evaluate("location.hash = 'approvals'")
        pg.wait_for_function("document.querySelector('#view h1') && document.querySelector('#view h1').textContent === 'Approvals'", timeout=400)
        if SHOTS:
            pg.wait_for_timeout(350)
            pg.screenshot(path=SHOTS + "/wait.png")
        pg.wait_for_function("!document.querySelector('#view').inert")
        # and back: the whole page as it was, at once, not clickable until the fresh one is in
        pg.evaluate("location.hash = 'findings'")
        pg.wait_for_function("document.querySelectorAll('#pg-body .pg-f').length > 0", timeout=400)
        assert pg.evaluate("document.querySelector('#view').inert")
        pg.wait_for_function("!document.querySelector('#view').inert")
        assert pg.locator("#pg-teb").get_by_text("It found 84 things").is_visible()          # in the first paint, not popping in later
        if SHOTS:
            pg.screenshot(path=SHOTS + "/back.png")

        # quick clicks through several pages end on the last one, clickable
        for h in ("approvals", "employees", "command", "findings"):
            pg.evaluate(f"location.hash = '{h}'")
        pg.wait_for_function("!document.querySelector('#view').inert")
        pg.wait_for_timeout(int(SLOW * 3000))
        assert pg.locator("#view h1").inner_text() == "Findings" and not pg.evaluate("document.querySelector('#view').inert")

        # a page that can't load says so and isn't left frozen
        ctx.unroute("**/api/program**")
        ctx.route("**/api/program", lambda r: r.fulfill(status=500, content_type="application/json", body='{"error":"Try again."}'))
        pg.evaluate("location.hash = 'approvals'")
        pg.wait_for_function("!document.querySelector('#view').inert")
        pg.evaluate("location.hash = 'findings'")
        pg.get_by_text("Try again.").wait_for()
        assert not pg.evaluate("document.querySelector('#view').inert") and not errors, errors
        b.close()
