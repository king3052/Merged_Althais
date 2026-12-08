"""Workflow observation on the server (observe.py, observe_mining.py): the second check, consent and pairing, ingest,
one clinic only, the maps and hours, validation, handoff to a teammate, deletion and retention."""
import datetime as dt
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import agent_loop as al
import observe as ob
import observe_mining as om

PW = "violet maple harbor 42"


@pytest.fixture(scope="module")
def app():
    import main
    return main.app


def _admin(org_name=None, role="admin"):
    import auth
    import billing_activation as ba
    email = f"obs-{uuid.uuid4().hex[:8]}@example.test"
    with auth.SessionLocal() as s:
        s.add(auth.User(email=email, password_hash=auth.hash_password(PW), full_name="Obs Admin", organization=org_name or f"Obs Clinic {email}",
                        role=role, claims_submitted=0, onboarding_complete=1, active=1, email_verified=1))
        s.commit()
        return email, ba.org_of(s.scalar(select(auth.User).where(auth.User.email == email)))


def _client(app, email):
    c = TestClient(app)
    assert c.post("/login", data={"email": email, "password": PW}).status_code in (200, 303)
    return c


@pytest.fixture
def clinic(app, monkeypatch):
    email, org = _admin()
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", org)            # test mode: the synthetic *.test sites are allowed
    c = _client(app, email)
    r = c.put("/api/observe/settings", json={"domains": ob.DEMO_SITES, "enabled": True})
    assert r.status_code == 200, r.text
    return c, email, org, r.json()["settings"]


def _paired(app, c):
    sid = c.post("/api/observe/staff", json={"name": "Pat Biller", "consentDate": "2026-12-01", "consentNote": "signed form on file"}).json()["id"]
    code = c.post(f"/api/observe/staff/{sid}/pair").json()["code"]
    anon = TestClient(app)
    tok = anon.post("/api/observe/pair", json={"code": code}).json()["token"]
    assert anon.post("/api/observe/pair", json={"code": code}).status_code == 400          # a code works once
    return sid, tok, anon


def _ev(clinic_id, **o):
    e = {"clinic_id": clinic_id, "user_hash": "a" * 32, "session_id": "b" * 32, "ts": 1765212345678, "type": "click",
         "screen_sig": "payer.test/claim-status | claim status", "app": "payer_portal",
         "element": {"role": "button", "label": "search", "fieldType": None, "pos": "main:1>form:1>button:1"}}
    e.update(o)
    return e


def test_the_server_checks_every_event_again(clinic):
    c, email, org, doc = clinic
    v = ob.vocab(doc)
    assert ob.check_event(_ev(doc["clinic_id"]), doc, v) == ""
    el = lambda **o: _ev(doc["clinic_id"], element=dict(_ev(doc["clinic_id"])["element"], **o))   # noqa: E731
    bad = {
        "fields": _ev(doc["clinic_id"], title="Roe, Jane"),
        "clinic": _ev("someone-else"),
        "site": _ev(doc["clinic_id"], screen_sig="evil.test/claim-status"),
        "path": _ev(doc["clinic_id"], screen_sig="payer.test/claim-status/W123456789"),
        "screen name": _ev(doc["clinic_id"], screen_sig="payer.test/claim-status | results for roe, jane"),
        "label": el(label="open jane roe's chart"),
        "pos": el(pos="div#mrn-004512"),
        "element": el(value="W123456789"),
        "ids": _ev(doc["clinic_id"], user_hash="jane.roe@clinic.example"),
    }
    for want, e in bad.items():
        assert ob.check_event(e, doc, v) == want, want
    # the same lists as the extension: one source
    import subprocess
    words = json.loads(subprocess.run(["node", "-e", "console.log(JSON.stringify(require('./observer/src/sanitize.js').LABELS))"],
                                      capture_output=True, text=True, check=True).stdout)
    assert words == ob.LABELS


def test_consent_pairing_and_ingest(app, clinic):
    c, email, org, doc = clinic
    sid, tok, anon = _paired(app, c)
    h = {"Authorization": "Bearer " + tok}
    assert anon.get("/api/observe/policy", headers=h).json() == {"recording_allowed": True, "domains": ["ehr.test", "clearinghouse.test", "payer.test"],
                                                                "window_start": "", "window_end": ""}
    good = [_ev(doc["clinic_id"], ts=1765212345678 + i) for i in range(5)]
    assert anon.post("/api/observe/ingest", headers=h, json={"events": good}).json() == {"ok": True, "stored": 5}
    # one bad event: the whole batch is refused and nothing of it is stored or echoed
    r = anon.post("/api/observe/ingest", headers=h, json={"events": good + [_ev(doc["clinic_id"], screen_sig="payer.test/claim-status/W123456789")]})
    assert r.status_code == 422 and "W123456789" not in r.text
    assert anon.post("/api/observe/ingest", headers=h, json={"events": good, "page": "x"}).status_code == 400
    assert anon.post("/api/observe/ingest", headers={"Authorization": "Bearer obs_nope"}, json={"events": good}).status_code == 401
    assert c.get("/api/observe").json()["steps"] == 5
    # the clinic switches observation off: browsers are told, and nothing more is taken
    c.put("/api/observe/settings", json={"enabled": False})
    assert anon.get("/api/observe/policy", headers=h).json()["recording_allowed"] is False
    assert anon.post("/api/observe/ingest", headers=h, json={"events": good}).status_code == 403
    c.put("/api/observe/settings", json={"enabled": True})
    # withdrawing a person's consent revokes their browser and deletes what they recorded
    assert c.delete(f"/api/observe/staff/{sid}").json() == {"deletedSteps": 5}
    assert anon.post("/api/observe/ingest", headers=h, json={"events": good}).status_code == 401
    with al.tenant(org) as db:
        kinds = [a.action for a in db.scalars(select(al.AgentAudit).where(al.AgentAudit.org_key == org))]
    assert {"observe_consent_recorded", "observe_device_paired", "observe_batch_refused", "observe_staff_revoked"} <= set(kinds)


def test_one_clinic_only(app, clinic):
    c, email, org, doc = clinic
    sid, tok, anon = _paired(app, c)
    anon.post("/api/observe/ingest", headers={"Authorization": "Bearer " + tok}, json={"events": [_ev(doc["clinic_id"])]})
    other_email, other = _admin()
    o = _client(app, other_email)
    assert o.get("/api/observe").json()["steps"] == 0 and o.get("/api/observe/map").json()["steps"] == 0
    assert o.post(f"/api/observe/staff/{sid}/pair").status_code == 400                 # another clinic's person
    assert o.delete(f"/api/observe/staff/{sid}").status_code == 404
    # a browser paired to one clinic can't write as another: its events must carry its own clinic's id
    assert anon.post("/api/observe/ingest", headers={"Authorization": "Bearer " + tok}, json={"events": [_ev("someone-else")]}).status_code == 422


def test_billers_see_admins_configure(app, clinic):
    c, email, org, doc = clinic
    import auth
    biller = f"bill-{uuid.uuid4().hex[:6]}@example.test"
    with auth.SessionLocal() as s:
        u = s.scalar(select(auth.User).where(auth.User.email == email))
        s.add(auth.User(email=biller, password_hash=auth.hash_password(PW), full_name="B", organization=u.organization, role="biller",
                        claims_submitted=0, onboarding_complete=1, active=1, email_verified=1))
        s.commit()
    b = _client(app, biller)
    assert b.get("/api/observe/map").status_code == 200 and "staff" not in b.get("/api/observe").json()
    for call in (lambda: b.put("/api/observe/settings", json={"enabled": False}), lambda: b.post("/api/observe/staff", json={"name": "x", "consentDate": "2026-12-01"}),
                 lambda: b.request("DELETE", "/api/observe/data", json={"confirm": "DELETE"}), lambda: b.get("/api/observe/extension.zip")):
        assert call().status_code == 403
    assert b.get("/observe").status_code == 200


def test_sites_must_be_single_hosts_and_real_clinics_need_https(app):
    email, org = _admin()
    c = _client(app, email)                                    # not in test mode
    assert c.put("/api/observe/settings", json={"domains": [{"host": "ehr.test", "app": "ehr"}]}).status_code == 400
    assert c.put("/api/observe/settings", json={"domains": [{"host": "*.payer.com", "app": "payer_portal"}]}).status_code == 400
    r = c.put("/api/observe/settings", json={"domains": [{"host": "ehr.example.com", "app": "ehr"}], "retention_days": 400})
    assert r.status_code == 200 and r.json()["settings"]["retention_days"] == 90
    z = c.get("/api/observe/extension.zip")
    import io
    import zipfile
    m = json.loads(zipfile.ZipFile(io.BytesIO(z.content)).read("manifest.json"))
    assert m["content_scripts"][0]["matches"] == ["https://ehr.example.com/*"] and m["permissions"] == ["storage", "alarms"]


def test_mining_the_made_up_recording():
    evs = ob.demo_events("x-clinic")
    flows = om.workflows(om.sessions(evs))
    assert [w["kind"] for w in flows][:2] == ["denial_follow_up", "eligibility"]
    d = flows[0]
    assert d["runs"] >= 80 and d["people"] == 3 and d["daysObserved"] == 5 and d["variants"] >= 2   # some runs skip a screen
    assert 5 < d["hoursPerWeek"] < 30 and 4 < d["medianMinutes"] < 15
    assert {"fieldType": "member_id", "share": 1.0} in d["rekeyed"]                           # copied in the EHR, typed in 2 other systems
    assert d["screens"][0] == "ehr.test/denials | denial worklist" and d["apps"] == ["ehr", "payer_portal", "clearinghouse"]
    assert "runs over 5 days observed" in d["arithmetic"]
    m = om.screen_map(om.sessions(evs))
    assert {"from": "ehr.test/denials | denial worklist", "to": "ehr.test/patients/:x/claims/:x"} in [{k: e[k] for k in ("from", "to")} for e in m["edges"]]


def test_validate_then_hand_off_to_a_teammate(app, clinic):
    c, email, org, doc = clinic
    with al.tenant(org) as db:                                  # the clinic's payment files: denials the teammate can fix
        al.reset_demo(db, org, email)
    assert c.post("/api/observe/demo").json()["steps"] > 1000
    ov = c.get("/api/observe/map").json()
    w = ov["workflows"][0]
    assert w["kind"] == "denial_follow_up" and w["dollars"]["dollarsPerWeek"] > 0 and w["staffCostPerWeek"] == pytest.approx(w["hoursPerWeek"] * 25, rel=0.01)
    assert w["teammates"] == [{"key": "denials", "name": "Denials"}, {"key": "followup", "name": "Follow-up"}]
    assert c.post(f"/api/observe/workflows/{w['key']}/handoff", json={"teammate": "denials"}).status_code == 400   # confirm first
    assert c.post(f"/api/observe/workflows/{w['key']}/validate", json={"verdict": "yes"}).json() == {"ok": True}
    assert c.post(f"/api/observe/workflows/{w['key']}/handoff", json={"teammate": "presend"}).status_code == 400   # not this kind of work
    r = c.post(f"/api/observe/workflows/{w['key']}/handoff", json={"teammate": "denials"}).json()
    assert r["ok"] and r["openProposals"] >= 1 and r["baselineHours"] == w["hoursPerWeek"]
    w2 = next(x for x in c.get("/api/observe/map").json()["workflows"] if x["key"] == w["key"])
    assert w2["validated"] and w2["handoff"]["teammate"] == "denials" and w2["handoff"]["baselineHours"] == w["hoursPerWeek"]
    elig = next(x for x in ov["workflows"] if x["kind"] == "eligibility")
    assert elig["teammates"] == [] and elig["dollars"] is None


def test_delete_everything_and_retention(app, clinic):
    c, email, org, doc = clinic
    c.post("/api/observe/demo")
    assert c.request("DELETE", "/api/observe/data", json={}).status_code == 400
    n = c.request("DELETE", "/api/observe/data", json={"confirm": "DELETE"}).json()["deletedSteps"]
    assert n > 1000 and c.get("/api/observe").json()["steps"] == 0
    c.post("/api/observe/demo")
    assert ob.purge_all(now=dt.datetime.utcnow() + dt.timedelta(days=31)) >= n                 # past 30 days: gone
    assert c.get("/api/observe").json()["steps"] == 0


def test_the_demo_is_test_mode_only(app):
    email, org = _admin()
    assert _client(app, email).post("/api/observe/demo").status_code == 403


def test_leak_check_is_test_mode_only_and_counts_only(app, clinic):
    c, email, org, doc = clinic
    c.post("/api/observe/demo")
    r = c.post("/api/observe/leak-check", json={"terms": ["Jane Roe", "W123456789", "denial worklist", "mrn"]}).json()
    assert r["found"] == {"denial worklist": r["found"]["denial worklist"]} and r["steps"] > 1000   # a screen name, not an identifier
    other_email, other = _admin()
    assert _client(app, other_email).post("/api/observe/leak-check", json={"terms": ["x"]}).status_code == 403
