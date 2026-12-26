"""Real clinics (agent_rollout.py): shadow -> pilot -> live, the hand-off, the coding sign-off, and the pause switch."""
import datetime as dt
import json
import re
import uuid

import pytest
from sqlalchemy import select

import agent_loop as al
import agent_rollout as ro
import lost_money as lm
import recovery
from tests.test_agent_loop import D, TODAY, _client, _org, _up, file_answer, files_first


@pytest.fixture(autouse=True)
def _real(monkeypatch):
    monkeypatch.delenv("BILLING_SANDBOX_ORGS", raising=False)
    monkeypatch.setenv("CLAIMMD_TEST_ACCOUNT_KEY", "must-not-be-used")


def _clinic(baa=True):
    tag = uuid.uuid4().hex[:8]
    c = _client(f"ro-{tag}@example.com", f"Rollout Clinic {tag}", "admin")
    if baa:
        assert c.post("/api/clinic-setup/baa", json={"signedAt": D(1), "signer": "Dr. Lee, owner"}).status_code == 200
    return c, _org(f"ro-{tag}@example.com")


def _stage(org, stage):
    """Put a clinic at a stage directly; the checks have their own test."""
    with al.tenant(org) as db:
        ro._ensure(db, org).stage = stage
        db.commit()


def _approve(c, pid, **kw):
    return c.post(f"/api/agent/proposals/{pid}/approve", json={"confirm": True, "attest": True, **kw})


def _case(org, p):
    with al.tenant(org) as db:
        return db.scalar(select(recovery.RecoveryCase).where(recovery.RecoveryCase.org_key == org, recovery.RecoveryCase.id == p["caseId"])).status


def _many(n):
    """n visits denied as bundled, each fixable with modifier 25."""
    c = lm.build_837([{"id": f"M{i}", "payer": "AETNA", "ind": "CI", "dos": D(40), "lines": [("99213", [], 145.0, 1), ("12002", [], 140.0, 1)]} for i in range(n)])
    r = lm.build_835("AETNA", D(20), [{"id": f"M{i}", "charge": 285.0, "paid": 140.0, "dos": D(40), "lines": [
        ("99213", [], 145.0, 0.0, 92.0, [("CO", "97", 145.0)], 1), ("12002", [], 140.0, 140.0, 140.0, [], 1)]} for i in range(n)])
    return [("c.837", c.encode()), ("p.835", r.encode())]


def test_no_patient_files_before_the_baa():
    c, _ = _clinic(baa=False)
    r = _up(c, files_first())
    assert r.status_code == 403 and "BAA" in r.json()["error"]


def test_shadow_records_the_decision_and_nothing_leaves():
    c, org = _clinic()
    p = _up(c, files_first()).json()["proposals"][0]
    r = _approve(c, p["id"]).json()
    assert r["status"] == "shadow" and _case(org, p) == "READY"
    with al.tenant(org) as db:
        assert db.scalar(select(al.AgentSubmission).where(al.AgentSubmission.org_key == org)) is None
    assert c.get(f"/api/agent/proposals/{p['id']}/claim.837").status_code == 404
    assert c.post(f"/api/agent/proposals/{p['id']}/sent", json={"confirm": True}).status_code == 409
    # once the clinic moves up, the kept approval can be prepared
    _stage(org, "pilot")
    assert c.post(f"/api/agent/proposals/{p['id']}/send", json={"confirm": True}).json()["status"] == "ready"


def test_a_coding_change_needs_someone_who_checked_the_note():
    c, org = _clinic()
    p = _up(c, files_first()).json()["proposals"][0]
    assert c.get("/api/agent/proposals").json()["proposals"][0]["attest"] == ["modifier 25 on 99213"]
    r = _approve(c, p["id"], attest=False)
    assert r.status_code == 400 and "visit note" in r.json()["error"]
    r = c.post(f"/api/agent/proposals/{p['id']}/edit", json={"confirm": True, "edits": p["edits"]})
    assert r.status_code == 400
    assert c.get("/api/agent/proposals").json()["proposals"]                      # still open: a refused approval changes nothing
    assert _approve(c, p["id"]).status_code == 200
    with al.tenant(org) as db:
        a = db.scalar(select(al.AgentAudit).where(al.AgentAudit.org_key == org, al.AgentAudit.action == "coding_attested"))
        assert "modifier 25 on 99213" in a.detail and a.actor.startswith("ro-")


def test_the_hand_off_counts_only_when_the_clinic_sent_it_then_the_payer_answers():
    c, org = _clinic()
    _stage(org, "pilot")
    p = _up(c, files_first()).json()["proposals"][0]
    assert _approve(c, p["id"]).json()["status"] == "ready"
    assert _case(org, p) == "READY" and c.get("/api/agent/ledger").json()["rows"] == []      # approved is not sent
    q = c.get("/api/agent/proposals?status=ready").json()["proposals"][0]
    assert q["id"] == p["id"] and "Add modifier 25 to 99213." in q["steps"] and "frequency code 7" in q["steps"][-1]
    f = c.get(f"/api/agent/proposals/{p['id']}/claim.837")
    ds = lm.Dataset()
    ds.add("x.837", f.content)
    assert [l.mods[0] for l in ds.claims[0].lines if l.code == "99213"] == ["25"] and "REF*F8*" in f.text
    url = f"/api/agent/proposals/{p['id']}/sent"
    assert c.post(url, json={}).status_code == 400
    assert c.post(url, json={"confirm": True, "sent_on": (TODAY + dt.timedelta(days=2)).isoformat()}).status_code == 400
    assert c.post(url, json={"confirm": True, "sent_on": "soon"}).status_code == 400
    assert c.post(url, json={"confirm": True}).json()["status"] == "sent"
    assert c.post(url, json={"confirm": True}).json()["status"] == "already_sent"
    assert _case(org, p) == "SENT" and len(c.get("/api/agent/ledger").json()["rows"]) == 1
    _up(c, file_answer())
    row = c.get("/api/agent/ledger").json()["rows"][0]
    assert row["paid"] == 92.0 and row["status"] in ("paid", "partial")
    a = c.get("/api/agent/audit").json()
    acts = [x["action"] for x in a["rows"]]
    assert a["verify"]["ok"] and all(x in acts for x in ("handoff_ready", "handoff_downloaded", "handoff_sent", "ledger_reconciled"))
    assert "A1" not in json.dumps([x["detail"] for x in a["rows"]])                          # no claim number in the log


def test_a_new_claim_number_from_the_clinics_system_still_matches_the_payment():
    c, org = _clinic()
    _stage(org, "pilot")
    p = _up(c, files_first()).json()["proposals"][0]
    _approve(c, p["id"])
    c.post(f"/api/agent/proposals/{p['id']}/sent", json={"confirm": True, "claim_number": "ZQ-9"})
    name, data = file_answer()[0]
    renamed = data.decode().replace("CLP*A1*", "CLP*ZQ-9*")
    assert "CLP*ZQ-9*" in renamed
    _up(c, [(name, renamed.encode())])
    assert c.get("/api/agent/ledger").json()["rows"][0]["paid"] == 92.0 and _case(org, p) == "RECOVERED"


def test_withdrawn_is_not_sent_not_proposed_again_and_counts_against_the_agents():
    c, org = _clinic()
    _stage(org, "pilot")
    p = _up(c, files_first()).json()["proposals"][0]
    _approve(c, p["id"])
    url = f"/api/agent/proposals/{p['id']}/withdraw"
    assert c.post(url, json={}).status_code == 400
    assert c.post(url, json={"reason": "Patient already paid"}).json()["status"] == "withdrawn"
    assert c.post(url, json={"reason": "again"}).status_code == 409
    assert c.post(f"/api/agent/proposals/{p['id']}/sent", json={"confirm": True}).status_code == 409
    assert _case(org, p) == "READY" and _up(c, files_first()).json()["proposals"] == []
    assert c.post(f"/api/agent/tasks/{p['taskId']}/retry").status_code == 409
    r = c.get("/api/agent/rollout").json()["results"]
    assert r["decided"] == 1 and r["agreement"] == 0


def test_a_claim_someone_already_sent_from_recovery_is_not_prepared_twice():
    c, org = _clinic()
    _stage(org, "pilot")
    p = _up(c, files_first()).json()["proposals"][0]
    assert c.post(f"/api/recovery/cases/{p['caseId']}/status", json={"status": "SENT"}).status_code == 200
    assert _approve(c, p["id"]).json()["status"] == "case_moved"


def test_the_daily_limit(monkeypatch):
    monkeypatch.setitem(ro.CAP, "pilot", 2)
    c, org = _clinic()
    _stage(org, "pilot")
    ps = _up(c, _many(3)).json()["proposals"]
    assert [_approve(c, p["id"]).json()["status"] for p in ps] == ["ready", "ready", "daily_limit"]


def test_moving_up_needs_the_evidence_and_only_althais_can():
    c, org = _clinic()
    ps = _up(c, _many(11)).json()["proposals"]
    assert len(ps) == 11
    with al.tenant(org) as db:
        with pytest.raises(ro.RolloutError, match="One stage"):
            ro.set_stage(db, org, "live", "x")
        with pytest.raises(ro.RolloutError, match="have decided 10"):
            ro.set_stage(db, org, "pilot", "x")
    for p in ps[:10]:
        _approve(c, p["id"])
    c.post(f"/api/agent/proposals/{ps[10]['id']}/reject", json={"reason": "bundled by contract"})
    v = c.get("/api/agent/rollout").json()
    assert v["next"] == "pilot" and all(k["ok"] for k in v["checks"]), v["checks"]           # 10 of 11 = 91%
    assert c.post("/api/admin/agents", json={"org": org, "action": "stage", "stage": "pilot"}).status_code == 401
    assert c.get("/api/admin/agents").status_code == 401
    with al.tenant(org) as db:
        ro.set_stage(db, org, "pilot", "althais-admin")
        with pytest.raises(ro.RolloutError, match="Payers have answered"):
            ro.set_stage(db, org, "live", "althais-admin")
        ro.set_stage(db, org, "shadow", "althais-admin")                                    # down is always allowed


def test_pause_stops_everything_new_but_keeps_what_already_happened():
    c, org = _clinic()
    _stage(org, "pilot")
    ps = _up(c, _many(2)).json()["proposals"]
    _approve(c, ps[0]["id"])
    assert c.post("/api/agent/rollout/pause", json={"reason": "Checking a payer"}).json()["paused"]
    assert _approve(c, ps[1]["id"]).json()["status"] == "paused"
    assert _up(c, files_first()).json()["status"] == "done"
    assert len(c.get("/api/agent/proposals").json()["proposals"]) == 0                       # files kept, nothing new proposed
    assert c.post(f"/api/agent/proposals/{ps[0]['id']}/sent", json={"confirm": True}).json()["status"] == "sent"
    assert not c.post("/api/agent/rollout/resume", json={}).json()["paused"]
    with al.tenant(org) as db:
        ro.set_paused(db, org, True, "althais-admin", "Under review", althais=True)
    assert c.post("/api/agent/rollout/pause", json={}).json()["paused"]
    r = c.post("/api/agent/rollout/resume", json={})
    assert r.status_code == 400 and "Althais" in r.json()["error"]                           # the clinic can't lift Althais's pause


def test_a_pause_also_stops_dispatch_and_ehr_jobs():
    from clinic_program import dispatch, openemr
    from clinic_program.models import ProgramFinding
    c, org = _clinic()
    with al.tenant(org) as db:
        f = ProgramFinding(org_key=org, finding_type="fixable_denials", title="t", fingerprint=uuid.uuid4().hex, status="confirmed", reference_point_used="rules")
        j = openemr.EhrJob(org_key=org, finding_id=1, claim_id="S1", workflow="w", visit="1", params="", status="approved")
        db.add_all([f, j])
        db.commit()
        ro.set_paused(db, org, True, "x")
        with pytest.raises(dispatch.DispatchError, match="paused"):
            dispatch.dispatch(db, org, f.id, "x")
        assert openemr.next_job(db, org, "a" * 16) is None and db.get(openemr.EhrJob, j.id).status == "approved"


def test_a_letter_at_a_real_clinic_also_waits_for_the_clinic_to_send_it():
    c, org = _clinic()
    _stage(org, "pilot")
    p = _up(c, files_first()).json()["proposals"][0]
    with al.tenant(org) as db:
        row, case, doc, task = ro._load(db, org, p["id"])
        row.kind, row.status, case.status, task.status = "appeal", "approved", "OPEN", "approved"
        row.sealed = al._seal({**doc, "letter": "Dear payer, " * 20})
        db.commit()
        assert al.submit(db, org, p["id"], "b@x.test")["status"] == "ready"
    q = c.get("/api/agent/proposals?status=ready").json()["proposals"][0]
    assert "attach the visit note" in q["steps"][0]
    assert c.get("/api/agent/ledger").json()["rows"] == []


def test_the_admin_page_and_api(monkeypatch):
    import auth
    c, org = _clinic()
    assert c.get("/admin/agents", follow_redirects=False).status_code == 303
    monkeypatch.setattr(auth, "current_admin", lambda r: True)
    assert c.get("/admin/agents", follow_redirects=False).headers["location"] == "/admin#clinics"
    v = next(x for x in c.get("/api/admin/agents").json()["clinics"] if x["org"] == org)
    assert v["stage"] == "shadow" and v["checks"]
    assert c.post("/api/admin/agents", json={"org": org, "action": "pause", "reason": "r"}).json()["paused_by_althais"]
    assert c.post("/api/admin/agents", json={"org": org, "action": "stage", "stage": "pilot"}).status_code == 400
    assert c.post("/api/admin/agents", json={"org": "nobody", "action": "pause"}).status_code == 404


def test_clinics_cant_touch_each_others_hand_offs():
    a, org = _clinic()
    _stage(org, "pilot")
    p = _up(a, files_first()).json()["proposals"][0]
    _approve(a, p["id"])
    b, _ = _clinic()
    assert b.get(f"/api/agent/proposals/{p['id']}/claim.837").status_code == 404
    for path in ("sent", "withdraw"):
        assert b.post(f"/api/agent/proposals/{p['id']}/{path}", json={"confirm": True, "reason": "x"}).status_code == 404
