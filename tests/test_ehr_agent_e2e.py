"""End to end: Althais (live server) -> a confirmed AETNA finding -> EHR fix jobs a person approves -> the real Ops
Observer extension, in Chromium, opens each visit's fee sheet in an OpenEMR stand-in (tests/fake_openemr.py), adds
modifier 25, reads it back, saves, re-opens and checks; and stops on the locked (billed) visit and on a popup."""
import json
import shutil
import socket
import tempfile
import threading
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture(scope="module")
def server():
    import uvicorn
    import main
    port = _free_port()
    cfg = uvicorn.Config(main.app, host="127.0.0.1", port=port, log_level="warning")
    srv = uvicorn.Server(cfg)
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True


def _extension_copy(host_pattern):
    d = Path(tempfile.mkdtemp()) / "ext"
    shutil.copytree(ROOT / "extension-observe", d, ignore=shutil.ignore_patterns("node_modules", "src", "*.md"))
    m = json.loads((d / "manifest.json").read_text())
    m["host_permissions"] = [host_pattern, host_pattern.replace("http:", "https:")]   # stands in for the person granting the site in the popup
    (d / "manifest.json").write_text(json.dumps(m))
    return d


def test_the_agent_fixes_visits_in_the_ehr_and_stops_on_a_locked_visit_and_a_popup(server, monkeypatch):
    from playwright.sync_api import sync_playwright
    import auth
    import agent_loop as al
    from clinic_program import openemr
    from opsintel import observe as oob
    from tests.fake_openemr import FakeOpenEMR
    from tests.test_agent_loop import _client, _org

    _, _, to_fix, locked = openemr.demo_claims()
    emr = FakeOpenEMR().start()
    base = f"http://127.0.0.1:{emr.port}"

    tag = uuid.uuid4().hex[:6]
    email = f"ehr-{tag}@example.test"
    admin = _client(email, f"EHR Clinic {tag}", "admin")
    org = _org(email)
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", org)
    r = admin.post("/api/program/demo?dataset=openemr")
    assert r.status_code == 200, r.text
    with auth.SessionLocal() as db:
        al.scope(db, org)
        oob.update_policy(db, org, {"sites": [{"match": f"127.0.0.1:{emr.port}", "app": "openemr"}]}, email)
        inv, key = oob.create_invite(db, org, "Billing desk", email, server)
        db.commit()

    fs = admin.get("/api/program/findings").json()["findings"]
    aetna = next(f for f in fs if f["finding_type"] == "denial_pattern" and "AETNA" in f["title"] and "99214" in f["title"])
    assert aetna["evidence"]["claims"] >= 5
    assert admin.post(f"/api/program/findings/{aetna['id']}/ehr-fix", json={"base": base}).status_code == 400   # not confirmed yet
    admin.post(f"/api/program/findings/{aetna['id']}/decide", json={"decision": "confirmed", "note": "billing lead agrees"})
    bad = admin.post(f"/api/program/findings/{aetna['id']}/ehr-fix", json={"base": "https://ehr.realclinic.com"})
    assert bad.status_code == 400 and "test system" in bad.json()["error"]
    jobs = admin.post(f"/api/program/findings/{aetna['id']}/ehr-fix", json={"base": base, "limit": 5}).json()["jobs"]
    assert len(jobs) == 5 and [j["claim_id"] for j in jobs][2] == locked and all(j["status"] == "waiting" for j in jobs)
    # a popup on the fourth visit (a real modal in the page): the agent must stop there too
    emr.popup_visits.add(int(jobs[3]["visit"]))

    ext = _extension_copy(f"http://127.0.0.1/*")
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(tempfile.mkdtemp(), channel="chromium", headless=True,
                                                   args=[f"--disable-extensions-except={ext}", f"--load-extension={ext}"])
        sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=30000)
        time.sleep(1.5)                                                 # installing opens the options page by itself: let that finish
        ext_id = sw.url.split("/")[2]
        page = ctx.new_page()
        page.goto(f"{base}/interface/login/login.php?auto=1")               # signed in to the EHR in this browser
        opt = ctx.new_page()
        opt.goto(f"chrome-extension://{ext_id}/options.html")
        res = opt.evaluate("([s, k]) => chrome.runtime.sendMessage({t: 'enroll', server: s, key: k})", [server, key])
        assert res["ok"], res
        # nothing runs before approval, even with agents on
        opt.evaluate("() => chrome.runtime.sendMessage({t: 'agent_toggle', on: true})")
        time.sleep(6)
        assert all(j["status"] == "waiting" for j in admin.get("/api/program/ehr-jobs").json()["jobs"])
        assert admin.post("/api/program/ehr-jobs/approve", json={"ids": [j["id"] for j in jobs]}).json()["approved"] == 5
        deadline = time.time() + 150
        while time.time() < deadline:
            now = {j["id"]: j for j in admin.get("/api/program/ehr-jobs").json()["jobs"]}
            if all(now[j["id"]]["status"] in ("done", "stopped") for j in jobs):
                break
            opt.evaluate("() => chrome.runtime.sendMessage({t: 'agent_poll'})")
            time.sleep(2)
        banner = None
        for pg in ctx.pages:
            if "fee_sheet" in pg.url:
                banner = pg.evaluate("() => (document.getElementById('__althais_agent_banner') || {}).innerText || ''")
        ctx.close()

    final = [now[j["id"]] for j in jobs]
    assert [j["status"] for j in final] == ["done", "done", "stopped", "stopped", "done"], [(j["status"], j["escalation"]) for j in final]
    assert "locked" in final[2]["escalation"] and "popup" in final[3]["escalation"].lower()
    for j in (final[0], final[1], final[4]):
        lines = emr.lines[int(j["visit"])]
        assert next(l for l in lines if l["code"] == "99214")["mod"] == "25"
        assert [s["outcome"] for s in j["log"]][-2:] == ["opened", "verified"]
    assert next(l for l in emr.lines[int(final[2]["visit"])] if l["code"] == "99214")["mod"] == ""          # locked: untouched
    assert next(l for l in emr.lines[int(final[3]["visit"])] if l["code"] == "99214")["mod"] == ""          # popup: untouched
    assert banner and "ALTHAIS AGENT" in banner
    with auth.SessionLocal() as db:
        al.scope(db, org)
        acts = [a.action for a in db.query(al.AgentAudit).filter(al.AgentAudit.org_key == org)]
        assert acts.count("program_ehr_job_approved") == 5 and acts.count("program_ehr_job_done") == 3 and acts.count("program_ehr_job_stopped") == 2
    emr.stop()
