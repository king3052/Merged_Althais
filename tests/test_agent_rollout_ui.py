"""The biller's and Althais's pages in a real browser: shadow, sign-off, prepare, mark sent, pause; no script errors."""
import os
import socket
import threading
import time

import pytest

from tests.test_agent_rollout import _clinic, _stage, _many
from tests.test_agent_loop import _up

pytest.importorskip("playwright.sync_api")
SHOTS = os.environ.get("ROLLOUT_SHOTS", "")


@pytest.fixture(scope="module")
def server():
    import uvicorn
    import main
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    srv = uvicorn.Server(uvicorn.Config(main.app, host="127.0.0.1", port=port, log_level="error", lifespan="off"))
    threading.Thread(target=srv.run, daemon=True).start()
    while not srv.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True


def test_a_biller_works_a_fix_from_proposal_to_sent(server, monkeypatch):
    from playwright.sync_api import expect, sync_playwright
    import auth
    monkeypatch.delenv("BILLING_SANDBOX_ORGS", raising=False)
    c, org = _clinic()
    ps = _up(c, _many(3)).json()["proposals"]
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1100, "height": 900})
        ctx.add_cookies([{"name": k, "value": v, "url": server} for k, v in c.cookies.items()])
        pg, errors = ctx.new_page(), []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("dialog", lambda d: d.accept("Duplicate visit" if d.type == "prompt" else ""))
        shot = lambda n: SHOTS and pg.screenshot(path=f"{SHOTS}/{n}.png", full_page=True)   # noqa: E731
        # embedded in the app shell in real use; a direct visit redirects there
        pg.route("**/agent-review", lambda r: r.fulfill(body=c.get("/agent-review").text, content_type="text/html"))
        pg.goto(server + "/agent-review")
        expect(pg.locator("#ro")).to_contain_text("Shadow mode")
        expect(pg.locator("#testbar")).to_be_hidden()                    # a real clinic never sees the test-mode bar
        one = pg.locator(f"#p{ps[0]['id']}")
        one.get_by_role("button", name="Approve", exact=True).click()
        expect(one).to_contain_text("Check the visit note, then tick the box.")
        shot("1-shadow")
        _stage(org, "pilot")
        pg.reload()
        for q in ps[:2]:
            card = pg.locator(f"#p{q['id']}")
            card.get_by_role("checkbox").check()
            card.get_by_role("button", name="Approve", exact=True).click()
            expect(card).to_have_count(0)
        pg.locator("#rtab").click()
        expect(pg.locator("#rtab")).to_contain_text("(2)")
        card = pg.locator(f"#p{ps[0]['id']}")
        expect(card).to_contain_text("Add modifier 25 to 99213.")
        shot("2-ready")
        with pg.expect_download() as d:
            card.get_by_text("Download the claim file").click()
        assert open(d.value.path()).read().startswith("ISA*")
        card.get_by_role("button", name="I sent it").click()
        expect(card).to_have_count(0)
        pg.locator(f"#p{ps[1]['id']}").get_by_role("button", name="Not sending").click()
        expect(pg.locator("#out")).to_contain_text("Nothing ready")
        pg.get_by_role("button", name="Ledger").click()
        expect(pg.locator("#out")).to_contain_text("1 waiting on the payer")
        pg.get_by_role("button", name="Pause the agents").click()
        expect(pg.locator("#ro")).to_contain_text("Agents paused")
        shot("3-paused")
        import os
        assert pg.context.request.post(server + "/admin/login", form={"username": os.environ.get("ADMIN_USERNAME", "admin"), "password": os.environ["ADMIN_PASSWORD"]}).ok
        from urllib.parse import quote
        import main
        monkeypatch.setattr(main, "current_admin", lambda r: True)
        pg.goto(server + "/admin#clinics/" + quote(org, safe=""))
        row = pg.locator("#rollbox")
        expect(row).to_be_visible(timeout=60000)                             # reads every clinic the other tests made
        expect(row).to_contain_text("paused by the clinic")
        row.get_by_role("button", name="Turn agents back on").click()
        expect(row.locator(".pill.red")).to_have_count(0)
        if SHOTS:
            row.screenshot(path=f"{SHOTS}/4-admin.png")
        pg.set_viewport_size({"width": 390, "height": 800})
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        assert not errors, errors
        b.close()
