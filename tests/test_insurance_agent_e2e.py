"""End to end: the office-work clinic -> a confirmed insurance-check finding -> 8 approved appointments -> the real
extension, in Chromium, reads each chart, asks the made-up payer portal, and writes the answer on the appointment. It
stops on ended coverage, an unknown member and a locked field, and never replaces a note someone already wrote."""
import json
import re
import tempfile
import time
import uuid

from tests.test_ehr_agent_e2e import _extension_copy, server  # noqa: F401  (the live-server fixture)


def test_the_agent_checks_insurance_and_hands_over_what_it_should(server, monkeypatch):  # noqa: F811
    from playwright.sync_api import sync_playwright
    import agent_loop as al
    import auth
    from opsintel import observe as oob
    from tests.fake_openemr import FakeOpenEMR
    from tests.test_agent_loop import _client, _org

    emr = FakeOpenEMR().start()
    base = f"http://127.0.0.1:{emr.port}"
    emr.notes[900002] = "Wheelchair access needed"
    emr.locked_notes.add(900008)
    tag = uuid.uuid4().hex[:6]
    email = f"ins-{tag}@example.test"
    admin = _client(email, f"Insurance Clinic {tag}", "admin")
    org = _org(email)
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", org)
    host = server.split("://")[1]
    assert admin.post("/api/program/demo?dataset=office", headers={"host": host}).status_code == 200
    with auth.SessionLocal() as db:
        al.scope(db, org)
        sites = oob.sites_of(oob.policy(db, org))
        assert {s["match"] for s in sites} == {"localhost:8300", host + "/static/mock-emr"}
        oob.update_policy(db, org, {"sites": sites + [{"match": f"127.0.0.1:{emr.port}", "app": "openemr"}]}, email)
        inv, key = oob.create_invite(db, org, "Front desk", email, server)
        db.commit()
    f = next(x for x in admin.get("/api/program/findings").json()["findings"] if x["ehr_workflow"] == "openemr_insurance_check")
    admin.post(f"/api/program/findings/{f['id']}/decide", json={"decision": "confirmed", "note": ""})
    jobs = admin.post(f"/api/program/findings/{f['id']}/ehr-fix", json={"base": base}, headers={"host": host}).json()["jobs"]
    assert len(jobs) == 8

    ext = _extension_copy("http://127.0.0.1/*")
    sent = []
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(tempfile.mkdtemp(), channel="chromium", headless=True,
                                                   args=[f"--disable-extensions-except={ext}", f"--load-extension={ext}"])
        ctx.on("request", lambda r: sent.append((r.url, r.post_data or "")))
        sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=30000)
        time.sleep(1.5)                                                 # installing opens the options page by itself: let that finish
        ctx.new_page().goto(f"{base}/interface/login/login.php?auto=1")
        opt = ctx.new_page()
        opt.goto(f"chrome-extension://{sw.url.split('/')[2]}/options.html")
        assert opt.evaluate("([s, k]) => chrome.runtime.sendMessage({t: 'enroll', server: s, key: k})", [server, key])["ok"]
        opt.evaluate("() => chrome.runtime.sendMessage({t: 'agent_toggle', on: true})")
        assert admin.post("/api/program/ehr-jobs/approve", json={"ids": [j["id"] for j in jobs]}).json()["approved"] == 8
        seen, deadline = set(), time.time() + 280
        while time.time() < deadline:
            now = {j["id"]: j for j in admin.get("/api/program/ehr-jobs").json()["jobs"]}
            if all(j["status"] in ("done", "stopped") for j in now.values()):
                break
            for pg in ctx.pages:
                try:
                    seen.add(pg.evaluate("() => (document.getElementById('__althais_agent_banner') || {}).innerText || ''"))
                except Exception:                                       # noqa: BLE001  (mid-navigation)
                    pass
            opt.evaluate("() => chrome.runtime.sendMessage({t: 'agent_poll'})")
            time.sleep(1)
        ctx.close()
    emr.stop()

    end = [now[j["id"]] for j in jobs]
    assert [j["status"] for j in end] == ["done", "done", "done", "stopped", "done", "done", "stopped", "stopped"], [(j["visit"], j["status"], j["escalation"]) for j in end]
    assert "ended" in end[3]["escalation"] and "can't find" in end[6]["escalation"] and "locked" in end[7]["escalation"]
    for eid in (900001, 900003, 900005, 900006):
        assert re.fullmatch(r"Insurance checked [\d/]+: active, copay \$\d+", emr.notes[eid]), emr.notes[eid]
    assert re.fullmatch(r"Wheelchair access needed \| Insurance checked [\d/]+: active, copay \$\d+", emr.notes[900002])
    assert emr.notes[900004] == emr.notes[900007] == emr.notes[900008] == ""
    # the member ID and date of birth stay in the browser: not in the banner, an address, or anything sent to Althais
    text = " ".join(seen) + json.dumps(end) + " ".join(u + d for u, d in sent)
    assert "Read the payer's answer" in " ".join(seen)
    assert not re.search(r"ZZ[A-Z]{2}\d{5}", text) and "1960-" not in text
