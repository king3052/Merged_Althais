"""Observation, Phase 1 (docs/AUTONOMOUS_PLATFORM_PLAN.md): enrollment, policy, ingestion, redaction, isolation."""
import datetime as dt
import io
import json
import shutil
import subprocess
import uuid
import zipfile

import pytest
from sqlalchemy import select

from opsintel import observe as ob


def _client(email, org, role):
    from fastapi.testclient import TestClient
    import auth
    import main
    with auth.SessionLocal() as s:
        if not s.scalar(select(auth.User).where(auth.User.email == email)):
            s.add(auth.User(email=email, password_hash=auth.hash_password("violet maple harbor 42"), full_name="Pat Test", organization=org,
                            role=role, claims_submitted=0, onboarding_complete=1, active=1, email_verified=1))
            s.commit()
    c = TestClient(main.app)
    c.post("/login", data={"email": email, "password": "violet maple harbor 42"})
    return c


@pytest.fixture(scope="module")
def org():
    admin = _client("obs-admin@example.test", "Observed Freight Co", "admin")
    biller = _client("obs-biller@example.test", "Observed Freight Co", "biller")
    viewer = _client("obs-viewer@example.test", "Observed Freight Co", "viewer")
    other = _client("obs-other@example.test", "Another Freight Co", "admin")
    r = admin.put("/api/ops/observe/policy", json={"sites": [{"match": "https://tms.example.test/app/", "app": "FreightDesk TMS"},
                                                             {"match": "mail.example.test", "app": "Relay Mail"}]})
    assert r.status_code == 200, r.text
    return admin, biller, viewer, other


def _device(admin, label="Dana, dispatch"):
    from fastapi.testclient import TestClient
    import main
    key = admin.post("/api/ops/observe/invites", json={"label": label}).json()["key"]
    d = TestClient(main.app)
    r = d.post("/api/observe/enroll", json={"key": key, "consent": True, "client": "browser", "version": "0.1.0"})
    assert r.status_code == 200, r.text
    d.headers["authorization"] = "Bearer " + r.json()["token"]
    return d, key, r.json()


def _ev(action="click", url="https://tms.example.test/app/shipments/48213?q=x", **kw):
    e = {"event_id": uuid.uuid4().hex, "ts": dt.datetime.now(dt.timezone.utc).isoformat(), "action": action, "url": url,
         "source": "browser", "session_id": "s1", "label": "Save shipment"}
    e.update(kw)
    return e


def test_enrollment_is_single_use_and_needs_consent(org):
    from fastapi.testclient import TestClient
    import main
    admin, *_ = org
    key = admin.post("/api/ops/observe/invites", json={"label": "Sam"}).json()["key"]
    anon = TestClient(main.app)
    assert anon.post("/api/observe/enroll", json={"key": key}).status_code == 400                     # no consent
    r = anon.post("/api/observe/enroll", json={"key": key, "consent": True})
    assert r.status_code == 200 and r.json()["pid"].startswith("emp-") and r.json()["observing"]
    assert r.json()["policy"]["healthcare_mode"] is True                                               # the safe default
    assert anon.post("/api/observe/enroll", json={"key": key, "consent": True}).status_code == 400     # used
    assert anon.post("/api/observe/enroll", json={"key": "ALT1.garbage", "consent": True}).status_code == 400
    assert anon.get("/api/observe/state").status_code == 401


def test_expired_invite_is_refused(org):
    from fastapi.testclient import TestClient
    import auth
    import main
    from opsintel import models as m
    admin, *_ = org
    r = admin.post("/api/ops/observe/invites", json={"label": "Late"}).json()
    with auth.SessionLocal() as s:
        s.get(m.OpsObsInvite, r["id"]).expires_at = m.now() - dt.timedelta(minutes=1)
        s.commit()
    assert TestClient(main.app).post("/api/observe/enroll", json={"key": r["key"], "consent": True}).status_code == 400


def test_events_are_stored_redacted_and_deduplicated(org):
    admin, biller, *_ = org
    admin.put("/api/ops/observe/policy", json={"healthcare_mode": False})   # a freight app: general redaction rules
    d, _, st = _device(admin)
    evs = [_ev(), _ev("field_change", label="Contact jane.doe@acme.test or 614-555-0199", field_kind="text", meta={"keys": 12, "pasted": True, "value": "SECRET"}),
           _ev("navigate", url="https://mail.example.test/inbox/9f8e7d6c5b4a39281706f5e4d3c2b1a0"),
           _ev("click", url="https://evil.example.test/x"),                    # not approved
           _ev("click", url="https://tms.example.test/other"),                 # approved host, wrong path
           _ev("field_focus", label="Password"),                               # sensitive label
           _ev("field_change", label="Card", field_kind="cc"),
           _ev("click", ts="2001-01-01T00:00:00Z"),                            # too old
           {"event_id": "x", "action": "click"}]
    r = d.post("/api/observe/events", json={"events": evs})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["accepted"] == 3
    assert out["rejected"] == {"unapproved_site": 2, "sensitive": 2, "bad_time": 1, "malformed": 1}
    again = d.post("/api/observe/events", json={"events": evs[:3]}).json()
    assert again["accepted"] == 0 and again["duplicate"] == 3

    page = biller.get("/api/ops/observe").json()
    rows = {e["action"]: e for e in page["recent"] if e["pid"] == st["pid"]}
    assert rows["click"]["page"] == "/app/shipments/:id" and rows["click"]["app"] == "FreightDesk TMS"
    assert rows["navigate"]["page"] == "/inbox/:id" and rows["navigate"]["app"] == "Relay Mail"
    fc = rows["field_change"]
    assert "@" not in fc["label"] and "555" not in fc["label"] and "[email]" in fc["label"]
    assert fc["meta"] == {"keys": 12, "pasted": True}                                                # unknown keys dropped
    assert page["totals"]["events"] >= 3 and not page["invites"] and all(not e["label"] for e in page["enrollments"])   # biller: no names
    admin.put("/api/ops/observe/policy", json={"healthcare_mode": True})


def test_healthcare_mode_keeps_only_interface_words(org):
    """In healthcare mode a label is kept only if it's an interface word, and a path segment only if it's a route word:
    a patient's name on a schedule row, in a heading or in a path never reaches the server's table."""
    admin, biller, *_ = org
    before = admin.get("/api/ops/observe").json()["policy"]["sites"]
    admin.put("/api/ops/observe/policy", json={"healthcare_mode": True,
                                                "sites": before + [{"match": "ehr.example.test", "app": "Mock EHR"}]})
    d, _, st = _device(admin, "HC test")
    evs = [_ev("click", label="Jane Doe", url="https://ehr.example.test/patients/jane-doe/chart/48213"),
           _ev("click", label="Save", url="https://ehr.example.test/claims/77881"),
           _ev("task_start", label="Chart: Maria Lopez", field_kind="form", url="https://ehr.example.test/denials"),
           _ev("field_focus", label="Member ID", field_kind="text", url="https://ehr.example.test/denials")]
    out = d.post("/api/observe/events", json={"events": evs}).json()
    assert out["accepted"] == 4
    rows = [e for e in biller.get("/api/ops/observe").json()["recent"] if e["pid"] == st["pid"]]
    blob = repr(rows).lower()
    assert "jane" not in blob and "doe" not in blob and "maria" not in blob and "lopez" not in blob
    pages = {e["page"] for e in rows}
    assert "/patients/:x/chart/:id" in pages and "/claims/:id" in pages
    assert {e["label"] for e in rows} == {"", "save", "member id"}
    admin.put("/api/ops/observe/policy", json={"sites": before})


def test_capture_switches_and_pauses_stop_collection(org):
    admin, *_ = org
    d, _, st = _device(admin, "Pause test")
    admin.put("/api/ops/observe/policy", json={"capture": {"clipboard": False}})
    assert d.post("/api/observe/events", json={"events": [_ev("copy")]}).json()["rejected"] == {"not_captured": 1}
    admin.put("/api/ops/observe/policy", json={"capture": {"clipboard": True}})

    assert d.post("/api/observe/self/pause").json()["observing"] is False
    assert d.post("/api/observe/events", json={"events": [_ev()]}).json()["accepted"] == 0
    eid = next(e["id"] for e in admin.get("/api/ops/observe").json()["enrollments"] if e["pid"] == st["pid"])
    assert admin.post(f"/api/ops/observe/enrollments/{eid}/resume").status_code == 409             # only the employee resumes their own pause
    assert d.post("/api/observe/self/resume").json()["observing"] is True

    admin.put("/api/ops/observe/policy", json={"status": "paused"})
    r = d.post("/api/observe/events", json={"events": [_ev()]}).json()
    assert r["accepted"] == 0 and r["state"]["org_status"] == "paused"
    admin.put("/api/ops/observe/policy", json={"status": "active"})
    assert d.post("/api/observe/events", json={"events": [_ev()]}).json()["accepted"] == 1

    assert admin.post(f"/api/ops/observe/enrollments/{eid}/revoke").status_code == 200
    assert d.post("/api/observe/events", json={"events": [_ev()]}).status_code == 401


def test_roles_and_isolation(org):
    admin, biller, viewer, other = org
    assert viewer.get("/api/ops/observe").status_code == 403
    assert biller.put("/api/ops/observe/policy", json={"status": "paused"}).status_code == 403
    assert biller.post("/api/ops/observe/invites", json={"label": "x"}).status_code == 403
    assert admin.put("/api/ops/observe/policy", json={"sites": [{"match": "javascript:alert(1)"}]}).status_code == 400

    d, _, _ = _device(admin, "Isolation")
    d.post("/api/observe/events", json={"events": [_ev()]})
    theirs = other.get("/api/ops/observe").json()
    assert theirs["totals"]["events"] == 0 and theirs["enrollments"] == [] and theirs["policy"]["sites"] == []
    eid = admin.get("/api/ops/observe").json()["enrollments"][0]["id"]
    assert other.post(f"/api/ops/observe/enrollments/{eid}/pause").status_code == 404
    # A token for one org can't be pointed at another: the org inside it is checked against the token's hash.
    token = d.headers["authorization"][7:]
    forged = "obs1." + ob._b64("another freight co") + "." + token.split(".", 2)[2]
    d.headers["authorization"] = "Bearer " + forged
    assert d.post("/api/observe/events", json={"events": [_ev()]}).status_code == 401


def test_batch_limits(org):
    admin, *_ = org
    d, _, _ = _device(admin, "Limits")
    assert d.post("/api/observe/events", json={"events": [_ev() for _ in range(ob.MAX_BATCH + 1)]}).status_code == 400
    assert d.post("/api/observe/events", json={"nope": 1}).status_code == 400


def test_retention_purge_and_delete(org):
    import auth
    from opsintel import models as m
    admin, *_ = org
    with auth.SessionLocal() as s:
        org_key = s.scalar(select(m.OpsObsPolicy.org_key).where(m.OpsObsPolicy.sites.like("%FreightDesk%")))
        s.add(m.OpsObsEvent(org_key=org_key, event_id="old-" + uuid.uuid4().hex[:12], enrollment_id=0, pid="emp-old", session_id="s",
                            ts=m.now() - dt.timedelta(days=400), action="click"))
        s.commit()
    before = admin.get("/api/ops/observe").json()           # the page purges past retention (90 days by default)
    assert all(e["pid"] != "emp-old" for e in before["recent"])
    n = admin.post("/api/ops/observe/events/delete").json()["deleted"]
    assert n == before["totals"]["events"] and admin.get("/api/ops/observe").json()["totals"]["events"] == 0


def test_redaction_rules():
    assert ob.scrub("Call 614-555-0199 or (614) 555 0199") == "Call [phone] or [phone]"
    assert ob.scrub("card 4111 1111 1111 1111, ssn 123-45-6789") == "card [card], ssn [ssn]"
    assert ob.scrub("PO 55821 for acme") == "PO [number] for acme"
    assert ob.scrub("DOB 4/12/1961", healthcare=True) == "DOB [date]"
    assert ob.page_template("/shipments/48213/edit?x=1#y") == "/shipments/:id/edit"
    assert ob.page_template("/u/3f2a9c1e-77b0-4c2d-9a51-0b1c2d3e4f50/settings") == "/u/:id/settings"
    assert ob._norm_match("HTTPS://Tms.Example.com:8443/app/?x=1") == "tms.example.com:8443/app"
    p = ob.default_policy("o")
    p.sites = json.dumps([{"match": "localhost:8000/synthetic/freight/tms", "app": "TMS"}, {"match": "localhost:8000", "app": "All"}])
    assert ob.site_for(p, "localhost:8000", "/synthetic/freight/tms/new")["app"] == "TMS"
    assert ob.site_for(p, "localhost:8000", "/synthetic/freight/tmsx")["app"] == "All"
    assert ob.site_for(p, "localhost:9000", "/") is None


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_extension_redaction_matches_server():
    """The extension's compiled redact.js applies the same rules before anything leaves the browser."""
    cases = ["Contact jane.doe@acme.test", "614-555-0199", "4111 1111 1111 1111", "123-45-6789", "PO 55821", "tok_8f7e6d5c4b3a2f1e0d9c8b7a6"]
    js = ("require('./extension-observe/redact.js');const R=globalThis.AlthaisRedact;"
          f"console.log(JSON.stringify({{s:{json.dumps(cases)}.map(x=>R.scrub(x)),u:R.cleanUrl('https://x.test/a/48213/b?q=1#z'),"
          "site:R.siteFor([{match:'localhost:8000/synthetic/freight',app:'F'}],'http://localhost:8000/synthetic/freight/tms'),"
          "pat:R.pattern('localhost:8000/synthetic/freight'),origins:R.origins('localhost:8000/x'),sens:R.sensitive('Password')}))")
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)
    assert out["s"] == [ob.scrub(c) for c in cases]
    assert out["u"] == "https://x.test/a/:id/b" and out["site"]["app"] == "F" and out["sens"] is True
    assert out["pat"] == "*://localhost/synthetic/freight*" and out["origins"] == ["http://localhost/*", "https://localhost/*"]


def test_extension_download_and_freight_app(org):
    admin, biller, viewer, _ = org
    r = biller.get("/ops/observe/althais-observer.zip")
    assert r.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert "althais-observer/manifest.json" in names and "althais-observer/content.js" in names and not any("/src/" in n for n in names)
    man = json.loads(zipfile.ZipFile(io.BytesIO(r.content)).read("althais-observer/manifest.json"))
    assert man["manifest_version"] == 3 and not man.get("host_permissions") and "<all_urls>" not in json.dumps(man)

    for p in ("mail", "tms", "rates"):
        page = biller.get(f"/synthetic/freight/{p}")
        assert page.status_code == 200 and "SYNTHETIC" in page.text
    from fastapi.testclient import TestClient
    import main
    assert TestClient(main.app).post("/synthetic/freight/api/shipments", json={}).status_code == 401
    req = biller.get("/synthetic/freight/api/requests").json()["requests"][0]
    from opsintel import freight_app as fa
    q = fa.quote(req["customer"], req["origin"], req["destination"])
    s = biller.post("/synthetic/freight/api/shipments", json={**req, "rate": q["rate"], "request_id": req["id"]}).json()["shipment"]
    assert s["id"].startswith("SHP-") and s["contract_rate"] == q["rate"]


def test_a_single_page_screen_opened_and_left_within_a_second_is_recorded():
    """A single-page EHR changes screen from its own click handler (history.pushState, no event). The content script looks
    again right after the click, so a tab opened and left in under a second still shows up as a navigation."""
    from pathlib import Path
    from playwright.sync_api import sync_playwright
    root = Path(__file__).resolve().parent.parent / "extension-observe"
    html = ("<!doctype html><title>Chart</title><h1>Claim</h1><a id=notes href='/patients/7/claims/9/notes'>Notes</a>"
            "<script>document.getElementById('notes').onclick=function(ev){ev.preventDefault();history.pushState({},'',this.href);"
            "document.querySelector('h1').textContent='Notes'};</script>")
    stub = """window.__sent=[];window.chrome={runtime:{sendMessage:function(m){if(m.t==='hello')return Promise.resolve({observing:true,
      policy:{sites:[{match:'ehr.example.test',app:'ehr'}],capture:{navigation:true,clicks:true,fields:true,forms:true,clipboard:true},healthcare_mode:true}});
      window.__sent.push(m);return Promise.resolve({})},onMessage:{addListener:function(){}}}};"""
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.route("https://ehr.example.test/**", lambda r: r.fulfill(status=200, content_type="text/html", body=html))
        pg.goto("https://ehr.example.test/patients/7/claims/9")
        pg.evaluate(stub)
        pg.add_script_tag(content=(root / "redact.js").read_text())
        pg.add_script_tag(content=(root / "content.js").read_text())
        pg.wait_for_timeout(150)
        pg.click("#notes")
        pg.wait_for_timeout(300)                         # well under the once-a-second check
        navs = [m["ev"]["url"] for m in pg.evaluate("window.__sent") if m.get("t") == "ev" and m["ev"]["action"] == "navigate"]
        b.close()
    assert len(navs) == 2 and navs[1].endswith("/notes") and navs[0] != navs[1]
