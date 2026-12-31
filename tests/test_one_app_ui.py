"""The console reads as one app: every page has the same header in the same place, its title is the name you clicked, no link is dead, and the
path (Watch, Findings, Approvals, Agents) shows where the work stands as a person confirms and approves it."""
import re
import uuid

import pytest

import auth
from tests.test_agent_loop import _client, _org
from tests.test_agent_rollout_ui import server  # noqa: F401

pytest.importorskip("playwright.sync_api")
HEAD = "() => { const h = document.querySelector('#view h1'); if (!h) return null; const r = h.getBoundingClientRect(), s = getComputedStyle(h); return [h.innerText.split('\\n')[0], Math.round(r.left), Math.round(r.top), s.fontSize, s.fontWeight] }"


def _open(p, server, c, w=1366, h=860):  # noqa: F811
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": w, "height": h})
    ctx.add_cookies([{"name": k, "value": v, "url": server} for k, v in c.cookies.items()])
    pg, errors = ctx.new_page(), []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("dialog", lambda d: d.accept())
    return b, pg, errors


def _clinic(monkeypatch, role="admin", demo=True):
    tag = uuid.uuid4().hex[:6]
    name = f"One App {tag}"
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", name)
    c = _client(f"a-{tag}@example.test", name, "admin")
    if demo:
        assert c.post("/api/program/demo?dataset=office").status_code == 200
    return tag, name, c if role == "admin" else _client(f"b-{tag}@example.test", name, role)


@pytest.mark.parametrize("role", ["admin", "front_desk"])
def test_every_page_has_the_same_header_and_no_link_is_dead(server, monkeypatch, role):  # noqa: F811
    from playwright.sync_api import sync_playwright
    tag, name, c = _clinic(monkeypatch, role)
    with sync_playwright() as p:
        b, pg, errors = _open(p, server, c)
        pg.goto(server + "/ops")
        pg.wait_for_selector("#nav a")
        menu = pg.evaluate("[...document.querySelectorAll('#nav a')].map(a => [a.hash.slice(1), a.title])")
        assert [k for k, _ in menu] == (["command", "employees", "environments", "datasets", "modelengine", "library", "connections", "network", "apps", "inference", "training", "evals", "operations", "ask", "reports"] if role == "admin" else
                                        ["command", "employees", "autofill"])
        assert role != "admin" or pg.locator("#nav .sec").all_inner_texts() == ["Project", "Deployments", "Runs", "Analysis"]
        assert pg.locator("#acctmenu a[href='#settings']").count() == 1                              # Settings is under the person's initials
        alias = pg.evaluate("ALIAS")
        titles, todo, seen, server_links = dict(menu), [k for k, _ in menu] + ["settings"], {}, set()
        while todo:                                                   # every page reachable by a link, from any page
            k = todo.pop(0)
            k = alias.get(k, k)
            if k in seen:
                continue
            pg.evaluate("k => { document.querySelector('#view').innerHTML = ''; location.hash === '#' + k ? route() : location.hash = k }", k)
            pg.wait_for_selector("#view h1, #view .whole", timeout=15000)
            early = pg.evaluate(HEAD)                                 # the title may be up before the page is
            pg.wait_for_function("!document.querySelector('#view').inert")
            assert not early or k == "command" or early[1:3] == pg.evaluate(HEAD)[1:3], (k, early)              # and doesn't move when it comes in
            seen[k] = pg.evaluate(HEAD)
            assert not pg.locator("#view .empty.err").count(), (k, pg.locator("#view .empty.err").first.inner_text())
            for h in pg.evaluate("[...document.querySelectorAll('#view a[href]')].map(a => a.getAttribute('href'))"):
                if h.startswith("#"):
                    if re.fullmatch(r"#[a-z-]+", h):
                        todo.append(h[1:])
                elif h.startswith("/"):
                    server_links.add(h)
        for h in sorted(server_links):
            assert c.get(h).status_code < 400, h
        shown = {k: v for k, v in seen.items() if v}
        assert len(shown) >= (25 if role == "admin" else 5), sorted(shown)
        assert {(v[1], v[3], v[4]) for v in shown.values()} == {(232, "24px", "600")}, shown
        assert {v[2] for k, v in shown.items() if k in titles and k not in ("ask", "command")} == {106}                                       # menu pages; Ask and Models are chats that fill the page
        assert len({v[2] for k, v in shown.items() if k not in titles}) <= 2 and all(v[2] == 106 for k, v in shown.items() if k not in titles), shown   # with a way back
        for k, t in titles.items():
            assert k in ("command", "ask", "modelengine") or shown[k][0] == t, (k, shown[k], t)                              # the title is the name you clicked
        names = pg.evaluate("TITLES")
        assert {k: v[0] for k, v in shown.items() if k not in ("command",) and v[0] != names[k]} == {}
        assert pg.locator("nav.path").count() == 0 or role == "admin"
        assert not errors, errors
        b.close()


def test_the_path_follows_the_work_and_a_confirmed_card_stays_put(server, monkeypatch):  # noqa: F811
    from playwright.sync_api import sync_playwright
    import agent_loop as al
    from clinic_program import openemr
    from sqlalchemy import select
    tag, name, c = _clinic(monkeypatch)
    org = _org(f"a-{tag}@example.test")
    path = lambda pg: [x.strip() for x in pg.locator("nav.path small").all_inner_texts()]     # noqa: E731
    with sync_playwright() as p:
        b, pg, errors = _open(p, server, c)
        pg.goto(server + "/ops#findings")
        pg.wait_for_selector("nav.path")
        assert re.fullmatch(r"Day \d+ of 14", path(pg)[0]) and path(pg)[1:] == ["6 to look at", "Nothing waiting", "Nothing run yet"]
        assert pg.locator("nav.path [aria-current=step] b").inner_text() == "Findings"
        first = pg.locator(".pg-f").first
        fid = first.get_attribute("id")
        first.get_by_role("button", name="Confirm").click()
        pg.get_by_role("button", name="Check the next day's appointments").wait_for()
        assert pg.locator(".pg-f").first.get_attribute("id") == fid                             # it didn't jump to the bottom
        assert path(pg)[1] == "5 to look at"
        pg.get_by_role("button", name="Check the next day's appointments").click()
        pg.get_by_role("button", name="Approve 8 appointments").wait_for()
        assert path(pg)[2] == "8 waiting for a yes" and pg.locator("#nav a[href='#reports'] .badge").inner_text() == "13"
        pg.locator("nav.path a[href='#approvals']").click()                                     # the same work, on the page named for it
        pg.locator("h1", has_text="Approvals").wait_for()
        pg.get_by_role("button", name="Approve 8 appointments").click()
        pg.wait_for_function("() => /Working: 0 of 8/.test(document.querySelector('nav.path').innerText)")
        assert path(pg)[2] == "Nothing waiting" and pg.locator("#nav a[href='#reports'] .badge").inner_text() == "5"
        with al.tenant(org) as db:
            for i, r in enumerate(db.scalars(select(openemr.EhrJob).where(openemr.EhrJob.org_key == org).order_by(openemr.EhrJob.id))):
                r.status, r.escalation = ("stopped", "The payer says this coverage has ended.") if i == 3 else ("done", "")
            db.commit()
        pg.wait_for_function("() => /7 done, 1 needs a person/.test(document.querySelector('nav.path').innerText)", timeout=10000)      # by itself
        pg.locator("nav.path a[href='#employees']").click()
        pg.locator(".tp-as a", has_text="Insurance check").click()
        pg.locator(".tp-ah2 h2", has_text="Insurance check").wait_for()
        pg.get_by_role("button", name="Executions").click()
        pg.get_by_text("Latest work").wait_for()
        assert "7 checked, 1 need a person" in pg.locator("#pg-ehr").inner_text()
        assert not errors, errors
        b.close()


def test_your_account_and_people_are_in_the_app(server, monkeypatch):  # noqa: F811
    from playwright.sync_api import sync_playwright
    tag, name, c = _clinic(monkeypatch, demo=False)
    monkeypatch.setattr(auth, "send_email", lambda *a, **k: False)                               # email isn't set up: the password is shown once
    new = f"new-{tag}@example.test"
    with auth.SessionLocal() as db:
        me = db.query(auth.User).filter_by(email=f"a-{tag}@example.test").one()
        me.password_hash = auth.hash_password("Old-harbor-lantern-42")
        db.commit()
    with sync_playwright() as p:
        b, pg, errors = _open(p, server, c)
        pg.goto(server + "/ops#people")
        pg.get_by_placeholder("Name").fill("Bo <b>Desk</b>")
        pg.get_by_placeholder("Work email").fill(new)
        pg.get_by_role("button", name="Add", exact=True).click()
        pg.locator(".pp-m code").wait_for()
        temp = pg.locator(".pp-m code").inner_text()
        assert "Bo <b>Desk</b> is added" in pg.locator(".pp-m").inner_text()
        with auth.SessionLocal() as db:
            u = db.query(auth.User).filter_by(email=new).one()
            assert u.role == "front_desk" and u.organization == name and auth.verify_password(temp, u.password_hash)
        pg.get_by_label("Role for Bo <b>Desk</b>").select_option("biller")
        pg.locator(".toast", has_text="is now Billing").wait_for()
        assert pg.locator("select[disabled]").count() == 1                                      # not your own role
        row = pg.locator(".pp-r", has_text=new)
        row.get_by_text("Change", exact=True).click()
        row.get_by_role("button", name="Pause their sign-in").click()
        pg.locator(".pp-r", has_text="paused").wait_for()
        row.get_by_text("Change", exact=True).click()
        row.get_by_role("button", name="Remove from the clinic").click()
        pg.get_by_text("1 person", exact=True).wait_for()
        with auth.SessionLocal() as db:
            assert db.query(auth.User).filter_by(email=new).count() == 0
        pg.goto(server + "/ops#account")
        boxes = pg.locator(".pp-f input[type=password]")
        for i, v in enumerate(("Old-harbor-lantern-42", "New-harbor-lantern-43", "New-harbor-lantern-43x")):
            boxes.nth(i).fill(v)
        pg.get_by_role("button", name="Change password").click()
        pg.locator(".toast", has_text="aren’t the same").wait_for()
        boxes.nth(2).fill("New-harbor-lantern-43")
        pg.get_by_role("button", name="Change password").click()
        pg.locator(".toast", has_text="Password changed").wait_for()
        with auth.SessionLocal() as db:
            assert auth.verify_password("New-harbor-lantern-43", db.query(auth.User).filter_by(email=f"a-{tag}@example.test").one().password_hash)
        assert not errors, errors
        b.close()


def test_trial_matching_gives_up_after_one_retry(server, monkeypatch):  # noqa: F811
    """It used to call itself again on every failure: leaving the page while it loaded froze the browser tab, and an outage meant endless requests."""
    from playwright.sync_api import sync_playwright
    tag, name, c = _clinic(monkeypatch, demo=False)
    with sync_playwright() as p:
        b, pg, errors = _open(p, server, c)
        asked = []
        pg.route("**/api/trials/summary*", lambda r: (asked.append(r.request.url), r.fulfill(status=500, body="{}")))
        pg.goto(server + "/trials")
        pg.wait_for_timeout(1500)
        assert len(asked) == 2 and "Error 500" in pg.locator("#panelInfo").inner_text(), asked
        pg.unroute("**/api/trials/summary*")
        pg.goto(server + "/ops")
        pg.wait_for_selector("#view h1")
        for k in ("trials", "autofill", "trials", "findings", "trials", "vbc") * 3:             # quicker than the page can load
            pg.evaluate("k => { location.hash = k }", k)
            pg.wait_for_timeout(150)
        pg.wait_for_function("() => document.querySelector('#view h1').innerText.startsWith('Value')", timeout=8000)
        assert not errors, errors
        b.close()
