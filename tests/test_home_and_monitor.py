"""Home for every role (clinic_program/home.py) and Althais's view of every clinic (monitor_page.py, admin_console.py)."""
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import agent_loop as al
import auth
from clinic_program import monitor_page, openemr, recorder
from tests.test_agent_loop import _client, _org


@pytest.fixture()
def clinic(monkeypatch):
    tag = uuid.uuid4().hex[:6]
    name = f"Home Clinic {tag}"
    c = _client(f"boss-{tag}@example.test", name, "admin")
    org = _org(f"boss-{tag}@example.test")
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", org)
    assert c.post("/api/program/demo?dataset=office").status_code == 200
    return c, org, name, tag


@pytest.fixture()
def us(monkeypatch):
    import main
    monitor_page._CACHE.clear()
    monkeypatch.setattr(auth, "current_admin", lambda r: True)
    yield TestClient(main.app)
    monitor_page._CACHE.clear()


@pytest.mark.parametrize("role", ["front_desk", "provider", "viewer"])
def test_staff_get_the_console_with_nothing_they_should_not_see(clinic, role):
    c, org, name, tag = clinic
    with al.tenant(org) as db:
        db.add(openemr.EhrJob(org_key=org, finding_id=1, claim_id="x", workflow="openemr_insurance_check", visit="10:00", status="stopped", escalation="This coverage has ended."))
        db.add(openemr.EhrJob(org_key=org, finding_id=1, claim_id="y", workflow="openemr_insurance_check", visit="10:15", status="stopped", escalation="Call 432-555-0188 about MRN 00123"))
        db.commit()
    s = _client(f"{role}-{tag}@example.test", name, role)
    assert auth.app_home(type("U", (), {"role": role, "organization": name})()) == "/ops" and s.get("/ops").status_code == 200
    r = s.get("/api/program/home")
    h, text = r.json(), r.text
    assert h["staff"] is True and h["waiting"] == [] and h["setup"] is None and "findings_new" not in h
    assert [x["at"] for x in h["handed_back"]] == ["10:00", "10:15"] and h["handed_back"][0]["why"] == "This coverage has ended." and "432" not in text
    st = s.get("/api/agents/status")
    assert all(a["tone"] != "revenue" and a["error"] == "" for a in st.json()["agents"]) and "finding" not in st.text.lower()
    for path in ("/api/program", "/api/program/findings", "/api/program/map", "/api/ops/home", "/api/ops/approvals", "/api/program/setup"):
        assert s.get(path).status_code == 403, path


def test_only_the_asked_role_is_shown_a_task_to_record(clinic):
    c, org, name, tag = clinic
    with al.tenant(org) as db:
        db.add(recorder.RecordRequest(org_key=org, finding_id=1, name="Book a follow-up", role="front_desk", status="open"))
        db.commit()
    assert _client(f"fd-{tag}@example.test", name, "front_desk").get("/api/program/home").json()["asked"] == ["Book a follow-up"]
    assert _client(f"pr-{tag}@example.test", name, "provider").get("/api/program/home").json()["asked"] == []


def test_an_admin_sees_what_is_waiting_and_a_new_clinic_is_told_where_to_start(clinic, monkeypatch):
    c, org, name, tag = clinic
    h = c.get("/api/program/home").json()
    assert h["staff"] is False and h["findings_new"] == 6 and h["waiting"][0]["title"] == "6 findings to look at" and h["setup"] is None
    new = _client(f"new-{tag}@example.test", f"New Clinic {tag}", "admin").get("/api/program/home").json()
    assert new["setup"]["next"] == "start" and new["setup"]["step"] == 1 and new["waiting"] == []


def test_ask_althais_knows_what_was_found_by_watching(clinic):
    c, org, _, _ = clinic
    from opsintel import chat
    with al.tenant(org) as db:
        t = chat.answer_records(db, org, "discovery", "x", "What problems have you discovered?")[0]
        assert "6" in t and "Check insurance before a visit" in t and "#findings" in t
        assert "staff hours a month" in chat.answer_records(db, org, "discovery", "x", "How much money could this save?")[0]
        assert "yes or no" in chat.answer_records(db, org, "discovery", "x", "What do you need from me?")[0]
        assert "Work waits" in chat.answer_records(db, org, "discovery", "x", "What evidence shows work waits between front desk and clinician?")[0]
        assert "Suggested fix" in chat.answer_records(db, org, "discovery", "x", "What evidence supports this finding?")[0]


def test_monitor_is_for_althais_only():
    import main
    c = TestClient(main.app)
    assert c.get("/api/admin/monitor").status_code == 401 and c.post("/api/admin/monitor/request", json={}).status_code == 401
    assert _client(f"x-{uuid.uuid4().hex[:6]}@example.test", "Nosy Clinic", "admin").get("/api/admin/monitor").status_code == 401


def test_a_request_from_a_real_clinic_reaches_us_and_only_we_move_it(clinic, us, monkeypatch):
    c, org, name, tag = clinic
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", "Somebody Else")
    f = next(x for x in c.get("/api/program/findings").json()["findings"] if x["finding_type"] == "slow_handoff")
    assert c.post(f"/api/program/findings/{f['id']}/decide", json={"decision": "confirmed"}).status_code == 200
    assert c.post(f"/api/program/findings/{f['id']}/dispatch").status_code == 200
    d = us.get("/api/admin/monitor").json()
    row = next(x for x in d["clinics"] if x["org"] == org)
    q = row["requests"][0]
    assert q["title"] == f["title"] and q["status"] == "open" and q["next"] == ["building", "declined"] and row["findings"]["confirmed"] == 1
    assert any(a["org"] == org and a["tab"] == "requests" and a["level"] == "bad" for a in d["attention"])
    assert len(row["agents"]) == 12
    assert c.post(f"/api/program/engineering/{q['id']}", json={"status": "building"}).status_code == 403           # not the clinic's to move
    move = lambda s: us.post("/api/admin/monitor/request", json={"org": org, "id": q["id"], "status": s})
    assert move("approved").status_code == 400 and move("building").status_code == 200 and us.post("/api/admin/monitor/request", json={"org": "Nobody", "id": 1, "status": "building"}).status_code == 404
    assert c.get("/api/program").json()["engineering_cases"][0]["status"] == "building"
    assert not any(a["org"] == org and a["tab"] == "requests" for a in us.get("/api/admin/monitor").json()["attention"])


def test_monitor_flags_a_missing_baa_and_unread_screens_and_names_nobody(clinic, us, monkeypatch):
    c, org, name, tag = clinic
    base = {"error": "", "org": "A", "test": False, "next_key": "baa", "next": "x", "requests": [], "agents": [{"name": "Discovery Agent", "rank": "failed", "error": "TimeoutError", "text": "Its last run failed"}],
            "failed_jobs": 0, "status": "active", "steps_day": 10, "progress": {"day": 3, "of": 14}, "people": [{"role": "front_desk", "state": "quiet", "old": True}],
            "sites": [{"app": "Our EHR", "match": "x", "steps": 90, "recognised": .2}]}
    text = [a["text"] for a in monitor_page.attention(base)]
    assert text[0].startswith("Waiting for you to confirm") and "Discovery Agent failed" in text and any("20% of Our EHR" in t for t in text) and any("not seen for 2 days" in t for t in text)
    link = c.post("/api/program/setup/people", json={"people": [{"name": "Maria Lopez", "role": "front_desk"}]}).json()["people"][0]
    c.post("/api/observe/enroll", json={"key": link["link"].split("#")[1], "consent": True, "client": "browser", "version": "0.1.0"})
    assert "Maria" not in us.get("/api/admin/monitor?fresh=1").text


def test_a_clinic_name_cannot_run_code_in_the_admin_console():
    import re

    import admin_console
    for attr in re.findall(r'onclick="[^"]*"', admin_console.PAGE):
        assert not re.search(r"'[^']*\$\{(e|encodeURIComponent)\((key|o\.org_key|c\.org|r\.org)\)\}", attr), attr
