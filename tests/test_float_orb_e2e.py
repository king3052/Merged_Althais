"""The floating orb, in Chromium with the real extension: on a page a staff member has open while the agent works through eight
appointments in its own tab. It shows what the agent is really doing, can be dragged, opened, hidden, and never gets in the way."""
import json
import os
import tempfile
import time
import uuid
import zipfile
from io import BytesIO
from pathlib import Path

from tests.test_ehr_agent_e2e import _extension_copy, server  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
SHOTS = os.environ.get("ORB_SHOTS", "")
READ = """() => { const h = document.getElementById('__althais_float'); if (!h) return null; const r = h.shadowRoot, b = r.querySelector('.w'), o = r.querySelector('.o').getBoundingClientRect();
  return { cls: b.className, label: r.querySelector('.o').getAttribute('aria-label'), pill: r.querySelector('.p').innerText, card: r.querySelector('.c').hidden ? '' : r.querySelector('.c').innerText, x: o.left, y: o.top, n: document.querySelectorAll('#__althais_float').length } }"""


def test_the_console_and_the_extension_draw_the_same_orb_and_the_download_has_every_file():
    from opsintel import observe_api
    assert (ROOT / "static/ops/althais-orb.js").read_bytes() == (ROOT / "extension-observe/althais-orb.js").read_bytes()
    bg = (ROOT / "extension-observe/background.js").read_text()
    from fastapi.testclient import TestClient
    import main
    r = TestClient(main.app).get("/observer/download")
    names = {n.rsplit("/", 1)[-1] for n in zipfile.ZipFile(BytesIO(r.content)).namelist()} if r.status_code == 200 else set(observe_api.EXT_FILES)
    for f in ("agent.js", "althais-orb.js", "float.js", "content.js", "redact.js"):
        assert f in names and f in observe_api.EXT_FILES and f'"{f}"' in bg, f


def test_the_orb_follows_the_agent_and_stays_out_of_its_way(server, monkeypatch):  # noqa: F811
    from playwright.sync_api import sync_playwright
    import agent_loop as al
    import auth
    from opsintel import models as om, observe as oob
    from sqlalchemy import select
    from tests.fake_openemr import FakeOpenEMR
    from tests.test_agent_loop import _client, _org
    emr = FakeOpenEMR().start()
    base = f"http://127.0.0.1:{emr.port}"
    tag = uuid.uuid4().hex[:6]
    email = f"orb-{tag}@example.test"
    admin = _client(email, f"Orb Clinic {tag}", "admin")
    org = _org(email)
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", org)
    host = server.split("://")[1]
    assert admin.post("/api/program/demo?dataset=office", headers={"host": host}).status_code == 200
    with auth.SessionLocal() as db:
        al.scope(db, org)
        oob.update_policy(db, org, {"sites": oob.sites_of(oob.policy(db, org)) + [{"match": f"127.0.0.1:{emr.port}", "app": "openemr"}]}, email)
        inv, key = oob.create_invite(db, org, "Front desk", email, server)
        db.commit()
    f = next(x for x in admin.get("/api/program/findings").json()["findings"] if x["ehr_workflow"] == "openemr_insurance_check")
    admin.post(f"/api/program/findings/{f['id']}/decide", json={"decision": "confirmed", "note": ""})
    jobs = admin.post(f"/api/program/findings/{f['id']}/ehr-fix", json={"base": base}, headers={"host": host}).json()["jobs"]

    ext = _extension_copy("http://127.0.0.1/*")
    (ext / "float.js").write_text((ext / "float.js").read_text().replace('mode: "closed"', 'mode: "open"'))      # so this test can look inside
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(tempfile.mkdtemp(), channel="chromium", headless=True, viewport={"width": 1200, "height": 800},
                                                   args=[f"--disable-extensions-except={ext}", f"--load-extension={ext}"])
        errors = []
        sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=30000)
        time.sleep(1.5)                                                                          # installing opens this page by itself: let that finish first
        staff = ctx.new_page()
        staff.on("pageerror", lambda e: errors.append(str(e)))
        staff.goto(f"{base}/interface/login/login.php?auto=1")
        opt = ctx.new_page()
        opt.goto(f"chrome-extension://{sw.url.split('/')[2]}/options.html")
        ask = lambda m: opt.evaluate("m => chrome.runtime.sendMessage(m)", m)                       # noqa: E731
        assert ask({"t": "enroll", "server": server, "key": key})["ok"]
        staff.reload()
        staff.wait_for_timeout(800)
        assert staff.evaluate(READ) is None                                                      # someone who is only observed gets no orb
        ask({"t": "agent_toggle", "on": True})                                                   # a page that's already open gets it at once
        staff.wait_for_function("() => document.getElementById('__althais_float')", timeout=10000)
        s = staff.evaluate(READ)
        assert "watching" in s["cls"] and s["pill"].startswith("Ready") and s["x"] > 1000 and s["y"] > 600      # bottom right

        # drag it over the page: it follows, and stays there after a reload and in other tabs
        staff.bring_to_front()
        staff.mouse.move(s["x"] + 38, s["y"] + 38); staff.mouse.down(); staff.mouse.move(400, 300, steps=8); staff.mouse.move(140, 420, steps=8); staff.mouse.up()
        d = staff.evaluate(READ)
        assert abs(d["x"] - 102) < 4 and abs(d["y"] - 382) < 4 and d["card"] == "", d              # a drag isn't a click
        staff.reload(); staff.wait_for_function("() => document.getElementById('__althais_float')")
        again = staff.evaluate(READ)
        assert abs(again["x"] - d["x"]) < 3 and abs(again["y"] - d["y"]) < 3 and again["n"] == 1
        staff.mouse.move(again["x"] + 38, again["y"] + 38); staff.mouse.down(); staff.mouse.move(-400, 5000, steps=5); staff.mouse.up()
        off = staff.evaluate(READ)
        assert 0 <= off["x"] <= 20 and off["y"] < 800 - 76                                       # it can't be lost off the edge
        staff.mouse.move(off["x"] + 38, off["y"] + 38); staff.mouse.down(); staff.mouse.move(600, 500, steps=5); staff.mouse.up()     # in the middle, where the agent works

        assert admin.post("/api/program/ehr-jobs/approve", json={"ids": [j["id"] for j in jobs]}).json()["approved"] == 8
        seen, steps, shot, deadline = [], set(), set(), time.time() + 280
        while time.time() < deadline:
            now = {j["id"]: j for j in admin.get("/api/program/ehr-jobs").json()["jobs"]}
            s = staff.evaluate(READ)
            state = s["cls"].split()[-1]
            if not seen or seen[-1] != state:
                seen.append(state)
            if state == "working":
                steps.add(s["pill"])
            if SHOTS and state not in shot:
                shot.add(state)
                for pg in ctx.pages:
                    if "127.0.0.1" in pg.url and pg is not staff:
                        try:
                            pg.screenshot(path=f"{SHOTS}/{state}.png")
                        except Exception:                                                        # noqa: BLE001
                            shot.discard(state)
            if all(j["status"] in ("done", "stopped") for j in now.values()) and "need" in s["pill"] and "done," in s["pill"]:
                break
            time.sleep(.35)
        end = [now[j["id"]]["status"] for j in jobs]
        assert end == ["done", "done", "done", "stopped", "done", "done", "stopped", "done"], [(j["visit"], j["escalation"]) for j in now.values()]
        assert seen[0] in ("watching", "working") and seen.count("working") >= 6 and "done" in seen and seen[-1] == "needs", seen
        assert any("9:00 AM appointment: " in x for x in steps) and len(steps) > 20
        assert "6 done, 2 need a person" in s["pill"]

        # open it: every appointment, why two stopped; then "Got it"
        staff.bring_to_front()
        at = staff.evaluate(READ)
        staff.mouse.click(at["x"] + 38, at["y"] + 38)
        card = staff.evaluate(READ)["card"]
        assert card.count("AM") == 8 and "coverage has ended" in card and "can't find this member" in card and f"Approved by {email}" in card
        if SHOTS:
            staff.wait_for_timeout(600); staff.screenshot(path=SHOTS + "/card.png")
        press = lambda t: staff.evaluate("t => [...document.getElementById('__althais_float').shadowRoot.querySelectorAll('button')].find(b => b.textContent === t).click()", t)      # noqa: E731
        press("Got it"); staff.wait_for_timeout(500)
        s = staff.evaluate(READ)
        assert "watching" in s["cls"] and s["pill"].startswith("Ready")
        # the keyboard does everything the mouse does
        staff.evaluate("() => document.getElementById('__althais_float').shadowRoot.querySelector('.o').focus()")
        staff.keyboard.press("ArrowLeft"); assert staff.evaluate(READ)["x"] < s["x"] - 15
        staff.keyboard.press("Enter"); assert "Hide" in staff.evaluate(READ)["card"]
        press("Hide"); staff.wait_for_timeout(500)
        assert staff.evaluate(READ) is None and ask({"t": "agent_state"})["orb"] is False
        ask({"t": "float_show", "on": True}); staff.wait_for_timeout(500)
        assert staff.evaluate(READ) is not None
        ask({"t": "agent_toggle", "on": False}); staff.wait_for_timeout(500)
        assert staff.evaluate(READ) is None                                                      # agents off: nothing to show
        ask({"t": "flush"})
        assert not errors, errors
        ctx.close()
    emr.stop()
    with al.tenant(org) as db:                                                                   # dragging and clicking the orb isn't clinic work
        evs = [e for e in db.scalars(select(om.OpsObsEvent).where(om.OpsObsEvent.org_key == org)).all() if e.host.startswith("127.0.0.1")]
        agents = [e for e in evs if "add_edit_event" in e.page or "eligibility" in e.page or "/patient_file/" in e.page]
        assert not agents, sorted({(e.page, e.action, e.label) for e in agents})                 # only the agent opened these: its work is never counted as staff work
        assert evs                                                                               # the page itself was observed (the demo's sample events are on other hosts)
        assert not [e for e in evs if e.action in ("click", "field_focus", "field_change")], sorted({(e.host, e.page, e.action, e.label, e.field_kind, str(e.ts)[:19]) for e in evs if e.action in ("click", "field_focus", "field_change")})[:12]
        assert "althais_float" not in json.dumps([[str(getattr(e, c.name)) for c in e.__table__.columns] for e in evs])
