"""Discovery in the records (clinic_program/records.py): what a browser may report, what becomes a finding, and what a look may not do."""
import json
import uuid

import agent_loop as al
import auth
from clinic_program import findings, messy, openemr, records, screens
from tests.test_agent_loop import _client, _org

GOT = {"no_charges": {"rows": 40, "hits": 3, "oldest": 21}, "duplicate": {"rows": 90, "hits": 1, "oldest": 0}, "not_closed": {"rows": 9, "hits": 0, "oldest": 0}}


def _clinic(monkeypatch, test=True, role="admin"):
    email = f"rec-{uuid.uuid4().hex[:8]}@example.test"
    c = _client(email, "Rec " + uuid.uuid4().hex[:6], role)
    if test:
        monkeypatch.setenv("BILLING_SANDBOX_ORGS", _org(email))
    return c, _org(email)


def _run(org, jid, results, status="done"):
    with auth.SessionLocal() as db:
        al.scope(db, org)
        assert openemr.next_job(db, org, "a" * 16)["id"] == jid
        openemr.progress(db, org, jid, "a" * 16, 3, "read", results)
        openemr.finish(db, org, jid, "a" * 16, status, "")


def _open(c):
    return {f["finding_type"]: f for f in c.get("/api/program/findings").json()["findings"] if f["status"] == "proposed"}


def test_only_known_checks_and_whole_numbers_get_in():
    raw = {"no_charges": {"rows": "12", "hits": 2, "oldest": 5, "names": ["Pat Doe"]}, "made_up": {"rows": 1, "hits": 1, "oldest": 1}, "no_phone": "Pat Doe", "no_show": {"rows": "Pat", "hits": 1}, "no_visit": {"rows": -4, "hits": 10 ** 12, "oldest": 0}}
    assert records.clean(raw) == {"no_charges": {"rows": 12, "hits": 2, "oldest": 5}, "no_visit": {"rows": 0, "hits": 1_000_000, "oldest": 0}}
    assert records.clean(["x"]) == {} and records.clean(None) == {}


def test_every_check_has_words_a_stage_and_an_answer_key():
    ids = [c["id"] for p in records.PAGES for c in p["checks"]]
    assert len(ids) == len(set(ids)) and set(ids) == set(records.ABOUT) == set(messy.TRUTH)
    for k in ids:
        assert screens.stage_of(records.PREFIX + k, "") in dict(screens.STAGES)
    assert {s["action"] for s in records.steps()} == {"goto", "filter", "scan"}              # no fill, no click, no save


def test_what_it_counts_becomes_findings_and_nothing_wrong_does_not(monkeypatch):
    c, org = _clinic(monkeypatch)
    jid = c.post("/api/program/records/look", json={"base": "http://localhost:8300"}).json()["id"]
    assert c.post("/api/program/records/look", json={"base": "http://localhost:8300"}).json()["id"] == jid        # one at a time
    _run(org, jid, GOT)
    fs = _open(c)
    assert set(fs) == {"record_no_charges", "record_duplicate"}
    assert fs["record_no_charges"]["title"] == "3 visits have no charges entered" and fs["record_no_charges"]["stage"] == "billing"
    assert fs["record_duplicate"]["title"] == "1 patient looks registered twice"
    look = c.get("/api/program/records").json()["look"]
    assert look["status"] == "done" and look["found"] == 4 and look["kinds"] == 2


def test_the_two_halves_of_discovery_do_not_wipe_each_other(monkeypatch):
    c, org = _clinic(monkeypatch)
    _run(org, c.post("/api/program/records/look", json={}).json()["id"], GOT)
    with auth.SessionLocal() as db:
        al.scope(db, org)
        findings.save_run(db, org, [])                                                        # a nightly run over the watched work
        db.commit()
    assert set(_open(c)) == {"record_no_charges", "record_duplicate"}
    # looked at again: one fixed, the other list wasn't read, so it stays
    _run(org, c.post("/api/program/records/look", json={}).json()["id"], {"no_charges": {"rows": 40, "hits": 0, "oldest": 0}}, "stopped")
    assert set(_open(c)) == {"record_duplicate"}


def test_only_test_clinics_test_hosts_and_people_who_may_start_it(monkeypatch):
    c, _ = _clinic(monkeypatch, test=False)
    assert c.post("/api/program/records/look", json={"base": "http://localhost:8300"}).status_code >= 400
    c, _ = _clinic(monkeypatch)
    assert c.post("/api/program/records/look", json={"base": "https://emr.realclinic.com"}).status_code >= 400
    c, _ = _clinic(monkeypatch, role="viewer")
    assert c.post("/api/program/records/look", json={}).status_code == 403


def test_the_look_is_not_mixed_with_approved_work(monkeypatch):
    c, _ = _clinic(monkeypatch)
    c.post("/api/program/records/look", json={})
    assert c.get("/api/program/ehr-jobs").json()["jobs"] == []


def test_a_messy_clinic_is_the_same_every_time_and_differs_by_seed():
    assert messy.sql(3) == messy.sql(3) != messy.sql(4)
    assert "zztest" in messy.sql(3).lower() and json.dumps(messy.plan(3)) != json.dumps(messy.plan(4))
