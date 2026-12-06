"""The agent loop (agent_loop.py, agent_review.py): upload -> proposal -> approval -> one send -> reconciliation, all audited."""
import datetime as dt
import json

import pytest
from sqlalchemy import select

import agent_loop as al
import lost_money as lm

TODAY = dt.date.today()
D = lambda n: (TODAY - dt.timedelta(days=n)).isoformat()   # noqa: E731


def files_first():
    c837 = lm.build_837([{"id": "A1", "payer": "AETNA", "ind": "CI", "dos": D(40), "lines": [("99213", [], 145.0, 1), ("12002", [], 140.0, 1)]},
                         {"id": "A2", "payer": "AETNA", "ind": "CI", "dos": D(40), "lines": [("99214", [], 210.0, 1)]}])
    r835 = lm.build_835("AETNA", D(20), [
        {"id": "A1", "charge": 285.0, "paid": 140.0, "dos": D(40),
         "lines": [("99213", [], 145.0, 0.0, 92.0, [("CO", "97", 145.0)], 1), ("12002", [], 140.0, 140.0, 140.0, [], 1)]},
        {"id": "A2", "charge": 210.0, "paid": 131.0, "dos": D(40), "lines": [("99214", [], 210.0, 131.0, 131.0, [("CO", "45", 79.0)], 1)]}])
    return [("claims.837", c837.encode()), ("payments.835", r835.encode())]


def file_answer(paid=92.0):
    r = lm.build_835("AETNA", TODAY.isoformat(), [
        {"id": "A1", "charge": 145.0, "paid": paid, "dos": D(40),
         "lines": [("99213", ["25"], 145.0, paid, 92.0, [("CO", "45", 53.0)] if paid else [("CO", "97", 145.0)], 1)]}])
    return [("answer.835", r.replace("ICNA1", "ICNA1R").encode())]


def _client(email, org, role="biller"):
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


def _org(email):
    import auth
    import billing_activation as ba
    with auth.SessionLocal() as s:
        return ba.org_of(s.scalar(select(auth.User).where(auth.User.email == email)))


def _up(c, pairs):
    return c.post("/api/agent/upload", files=[("files", (n, d, "text/plain")) for n, d in pairs])


@pytest.fixture
def sandbox(monkeypatch):
    def make(email, org_name):
        c = _client(email, org_name)
        monkeypatch.setenv("BILLING_SANDBOX_ORGS", _org(email))
        return c, _org(email)
    return make


def test_the_whole_loop_upload_approve_send_once_reconcile(sandbox):
    c, org = sandbox("agent-loop@example.com", "Agent Loop Clinic")
    r = _up(c, files_first()).json()
    assert r["status"] == "done", r
    props = r["proposals"]
    assert len(props) == 1
    p = props[0]
    assert p["kind"] == "corrected" and p["claimRef"] == "A1" and p["dollars"] > 0
    assert [l["code"] for l in p["oldLines"]] == ["99213", "12002"] and p["oldLines"][0]["mods"] == []
    assert p["newLines"][0]["mods"] == ["25"]                      # the fix: modifier 25 on the visit
    assert p["evidence"]["carc"] == "97" and p["rulesVersion"] == al.RULES_VERSION and p["model"] == al.MODEL
    assert c.post(f"/api/agent/proposals/{p['id']}/approve", json={}).status_code == 400      # needs confirm
    s = c.post(f"/api/agent/proposals/{p['id']}/approve", json={"confirm": True}).json()
    assert s["ok"] and s["status"] == "sent" and s["environment"] == "sandbox" and s["reference"].startswith("TEST-")
    # exactly once: approving again is refused, sending again is a no-op
    assert c.post(f"/api/agent/proposals/{p['id']}/approve", json={"confirm": True}).status_code == 409
    again = c.post(f"/api/agent/proposals/{p['id']}/send", json={"confirm": True}).json()
    assert again["status"] == "already_sent" and again["submission"] == s["submission"]
    with al.tenant(org) as db:
        assert len(db.scalars(select(al.AgentSubmission).where(al.AgentSubmission.org_key == org)).all()) == 1
        import recovery
        case = db.scalar(select(recovery.RecoveryCase).where(recovery.RecoveryCase.org_key == org, recovery.RecoveryCase.id == p["caseId"]))
        assert case.status == "SENT" and case.sent_via == "althais"
    assert c.get("/api/agent/ledger").json()["totals"]["waiting"] == 1
    # the payer answers
    r2 = _up(c, file_answer()).json()
    assert r2["status"] == "done", r2
    led = c.get("/api/agent/ledger").json()
    row = led["rows"][0]
    assert row["paid"] == 92.0 and led["totals"]["waiting"] == 0
    assert row["status"] == ("paid" if row["paid"] + 0.01 >= row["expected"] else "partial")     # expected vs. actually paid, as recorded
    tasks = {t["id"]: t for t in c.get("/api/agent/tasks").json()["tasks"]}
    assert tasks[p["taskId"]]["status"] == "reconciled"
    # every step is in the audit log, and the chain verifies
    a = c.get("/api/agent/audit").json()
    assert a["verify"]["ok"]
    acts = [x["action"] for x in a["rows"]]
    for step in ("task_queued", "proposal_made", "proposal_approved", "submission_started", "submission_sent", "ledger_reconciled", "task_reconciled"):
        assert step in acts, step
    # no patient data in the audit log
    assert "DOE" not in json.dumps(a) and "A1" not in json.dumps([x["detail"] for x in a["rows"]])
    # uploading the same files again proposes nothing new
    assert _up(c, files_first()).json()["proposals"] == []


def test_a_denial_comes_back_as_failed_in_the_ledger(sandbox):
    c, org = sandbox("agent-denied@example.com", "Agent Denied Clinic")
    p = _up(c, files_first()).json()["proposals"][0]
    c.post(f"/api/agent/proposals/{p['id']}/approve", json={"confirm": True})
    _up(c, file_answer(paid=0.0))
    row = c.get("/api/agent/ledger").json()["rows"][0]
    assert row["status"] == "denied" and row["carc"] == "97"
    t = {t["id"]: t for t in c.get("/api/agent/tasks").json()["tasks"]}[p["taskId"]]
    assert t["status"] == "failed" and "Denied again" in t["error"]
    assert c.post(f"/api/agent/tasks/{p['taskId']}/retry").status_code == 409      # something was sent: no automatic retry


def test_reject_needs_a_reason_and_is_kept(sandbox):
    c, org = sandbox("agent-reject@example.com", "Agent Reject Clinic")
    p = _up(c, files_first()).json()["proposals"][0]
    assert "reason" in c.post(f"/api/agent/proposals/{p['id']}/reject", json={}).json()["error"]
    assert c.post(f"/api/agent/proposals/{p['id']}/reject", json={"reason": "The note doesn't support a separate visit"}).json()["status"] == "rejected"
    done = c.get("/api/agent/proposals?status=all").json()["proposals"][0]
    assert done["status"] == "rejected" and "separate visit" in done["reason"] and done["submission"] is None


def test_edit_is_rebuilt_and_rechecked_before_it_counts(sandbox):
    c, org = sandbox("agent-edit@example.com", "Agent Edit Clinic")
    p = _up(c, files_first()).json()["proposals"][0]
    bad = c.post(f"/api/agent/proposals/{p['id']}/edit", json={"confirm": True, "edits": [{"op": "add_modifier", "code": "99999", "mod": "25"}]})
    assert bad.status_code == 400 and "isn't on this claim" in bad.json()["error"]
    ok = c.post(f"/api/agent/proposals/{p['id']}/edit", json={"confirm": True, "reason": "25 and 59 per payer policy",
                                                              "edits": [{"op": "add_modifier", "code": "99213", "mod": "25"},
                                                                        {"op": "add_modifier", "code": "12002", "mod": "59"}]}).json()
    assert ok["status"] == "sent"
    v = c.get("/api/agent/proposals?status=all").json()["proposals"][0]
    assert v["status"] == "edited" and v["editedEdits"][1]["mod"] == "59" and v["newLines"][1]["mods"] == ["59"]


def test_nothing_is_sent_without_a_test_clearinghouse(monkeypatch):
    monkeypatch.delenv("BILLING_SANDBOX_ORGS", raising=False)
    monkeypatch.delenv("CLAIMMD_TEST_ACCOUNT_KEY", raising=False)
    c = _client("agent-noconn@example.com", "Agent No Conn Clinic")
    p = _up(c, files_first()).json()["proposals"][0]
    r = c.post(f"/api/agent/proposals/{p['id']}/approve", json={"confirm": True}).json()
    assert r["status"] == "not_configured" and not r["ok"]
    org = _org("agent-noconn@example.com")
    with al.tenant(org) as db:
        assert db.scalar(select(al.AgentSubmission).where(al.AgentSubmission.org_key == org)) is None
    # never the production Claim.MD account, even if one is connected
    import clearinghouse as chx
    monkeypatch.setattr(chx, "connector_for", lambda o: (_ for _ in ()).throw(AssertionError("production connector used")))
    assert al.phase1_connector(org) is None


def test_idempotency_one_send_even_if_called_twice_at_once(sandbox, monkeypatch):
    c, org = sandbox("agent-twice@example.com", "Agent Twice Clinic")
    p = _up(c, files_first()).json()["proposals"][0]
    import clearinghouse as chx
    calls = []
    real = chx.Sandbox.upload_x12

    def counting(self, name, edi):
        calls.append(name)
        # a second request arrives while the first is still at the clearinghouse
        with al.tenant(org) as db2:
            inner = al.submit(db2, org, p["id"], "second@example.com")
            assert inner["status"] == "already_sending"
        return real(self, name, edi)
    monkeypatch.setattr(chx.Sandbox, "upload_x12", counting)
    assert c.post(f"/api/agent/proposals/{p['id']}/approve", json={"confirm": True}).json()["status"] == "sent"
    assert len(calls) == 1


def test_unknown_outcome_is_never_retried_automatically_but_a_definite_failure_is(sandbox, monkeypatch):
    c, org = sandbox("agent-unknown@example.com", "Agent Unknown Clinic")
    p = _up(c, files_first()).json()["proposals"][0]
    import clearinghouse as chx
    monkeypatch.setattr(chx.Sandbox, "upload_x12", lambda self, n, e: (_ for _ in ()).throw(TimeoutError()))
    assert c.post(f"/api/agent/proposals/{p['id']}/approve", json={"confirm": True}).json()["status"] == "unknown"
    monkeypatch.setattr(chx.Sandbox, "upload_x12", lambda self, n, e: chx.Result(ok=True, environment="sandbox", status="SENT", reference="X"))
    assert c.post(f"/api/agent/proposals/{p['id']}/send", json={"confirm": True}).json()["status"] == "already_unknown"

    c2, org2 = sandbox("agent-fail@example.com", "Agent Fail Clinic")
    q = _up(c2, files_first()).json()["proposals"][0]
    monkeypatch.setattr(chx.Sandbox, "upload_x12", lambda self, n, e: chx.Result(ok=False, environment="sandbox", status="REJECTED", message="Bad NPI"))
    assert c2.post(f"/api/agent/proposals/{q['id']}/approve", json={"confirm": True}).json()["status"] == "failed"
    monkeypatch.setattr(chx.Sandbox, "upload_x12", lambda self, n, e: chx.Result(ok=True, environment="sandbox", status="SENT", reference="TEST-OK"))
    r = c2.post(f"/api/agent/proposals/{q['id']}/send", json={"confirm": True}).json()
    assert r["status"] == "sent"
    with al.tenant(org2) as db:
        s = db.scalar(select(al.AgentSubmission).where(al.AgentSubmission.org_key == org2))
        assert s.attempts == 2 and s.status == "sent"


def test_clinics_cant_see_or_act_on_each_others_proposals(sandbox):
    c, org = sandbox("agent-a@example.com", "Agent Clinic A")
    p = _up(c, files_first()).json()["proposals"][0]
    other = _client("agent-b@example.com", "Agent Clinic B")
    assert other.get("/api/agent/proposals?status=all").json()["proposals"] == []
    assert other.post(f"/api/agent/proposals/{p['id']}/approve", json={"confirm": True}).status_code == 404
    assert other.post(f"/api/agent/proposals/{p['id']}/reject", json={"reason": "x"}).status_code == 404
    assert other.get("/api/agent/ledger").json()["rows"] == [] and other.get("/api/agent/audit").json()["rows"] == []
    viewer = _client("agent-viewer@example.com", "Agent Clinic A", role="viewer")
    assert viewer.get("/api/agent/proposals").status_code == 403


def test_state_machine_refuses_illegal_moves():
    with al.tenant("Agent SM Org") as db:
        t = al.new_task(db, "Agent SM Org", "fix_claim", {"case": 0})
        with pytest.raises(al.IllegalTransition):
            al.move(db, t, "approved")
        al.move(db, t, "running")
        al.move(db, t, "failed", detail="boom")
        for _ in range(al.MAX_RETRIES):
            al.move(db, t, "queued")
            al.move(db, t, "running")
            al.move(db, t, "failed")
        with pytest.raises(al.IllegalTransition):
            al.move(db, t, "queued")                          # retried too often
        db.rollback()


def test_profile_is_versioned_and_never_holds_credentials():
    with al.tenant("Agent Profile Org") as db:
        assert al.current_profile(db, "Agent Profile Org")[0] == 0
        v1 = al.save_profile(db, "Agent Profile Org", {"payerMix": {"AETNA": 1.0}, "enabledPlaybooks": ["corrected"]}, "me")
        v2 = al.save_profile(db, "Agent Profile Org", {"payerMix": {"AETNA": 0.5}}, "me")
        assert (v1, v2) == (1, 2) and al.current_profile(db, "Agent Profile Org")[1]["payerMix"]["AETNA"] == 0.5
        with pytest.raises(ValueError, match="Secret Manager"):
            al.save_profile(db, "Agent Profile Org", {"claimmd": {"AccountKey": "abc"}}, "me")
        with pytest.raises(ValueError):
            al.save_profile(db, "Agent Profile Org", {"enabledPlaybooks": ["autosubmit"]}, "me")
        db.rollback()


def test_the_first_upload_makes_a_profile_from_the_files(sandbox):
    c, org = sandbox("agent-prof@example.com", "Agent Prof Clinic")
    _up(c, files_first())
    pr = c.get("/api/agent/profile").json()
    assert pr["version"] == 1 and pr["profile"]["payerMix"] == {"AETNA": 1.0}


def test_tampering_with_the_audit_log_is_detected(sandbox):
    c, org = sandbox("agent-tamper@example.com", "Agent Tamper Clinic")
    _up(c, files_first())
    with al.tenant(org) as db:
        assert al.verify_audit(db, org)["ok"]
        row = db.scalars(select(al.AgentAudit).where(al.AgentAudit.org_key == org).order_by(al.AgentAudit.id)).all()[1]
        row.actor = "someone-else"
        db.commit()
        v = al.verify_audit(db, org)
        assert not v["ok"] and v["brokenAt"] == row.id


def test_the_page_is_for_billers_and_opens_inside_the_app():
    from fastapi.testclient import TestClient
    import main
    assert TestClient(main.app).get("/agent-review", follow_redirects=False).status_code == 303
    c = _client("agent-page@example.com", "Agent Page Clinic")
    assert "Agent review" in c.get("/agent-review").text
    assert c.get("/agent-review", headers={"sec-fetch-dest": "document"}, follow_redirects=False).headers["location"] == "/v4/revenue/review"


def test_demo_reset_and_the_simulated_answer_are_test_mode_only(sandbox):
    real = _client("agent-real-demo@example.com", "Agent Real Demo Clinic")
    assert real.post("/api/agent/demo/reset", json={"confirm": True}).status_code == 403
    assert real.post("/api/agent/demo/answer").status_code == 403
    c, org = sandbox("agent-demo@example.com", "Agent Demo Clinic")
    assert c.post("/api/agent/demo/reset", json={}).status_code == 400
    r = c.post("/api/agent/demo/reset", json={"confirm": True}).json()
    assert r["proposals"] == 4                                 # two 25s, a QW and an appeal letter; the drug and the eligibility denial need a person
    allp = c.get("/api/agent/proposals").json()["proposals"]
    assert [p["kind"] for p in allp].count("appeal") == 1
    props = [p for p in allp if p["kind"] == "corrected"]
    mods = sorted((p["newLines"][0]["code"] if p["newLines"][0]["mods"] else p["newLines"][1]["code"]) for p in props)
    assert mods == ["87880", "99213", "99214"]
    s = c.get("/api/agent/summary").json()
    assert s["proposed"]["count"] == 4 and s["testMode"] and s["found"]["count"] >= 5
    reject = [p for p in props if p["newLines"][0]["code"] == "99213"][0]
    c.post(f"/api/agent/proposals/{reject['id']}/reject", json={"reason": "Note doesn't support a separate visit"})
    for p in props:
        if p["id"] != reject["id"]:
            assert c.post(f"/api/agent/proposals/{p['id']}/approve", json={"confirm": True}).json()["status"] == "sent"
    assert c.get("/api/agent/summary").json()["sent"]["count"] == 2
    a = c.post("/api/agent/demo/answer").json()
    assert a["answered"] == 2
    s = c.get("/api/agent/summary").json()
    assert s["sent"]["count"] == 0 and s["paid"]["count"] == 2 and s["paid"]["dollars"] > 0 and s["rejected"] == 1
    led = c.get("/api/agent/ledger").json()
    assert all(r["status"] == "paid" for r in led["rows"])
    assert c.get("/api/agent/audit").json()["verify"]["ok"]
    # reset again for the next rehearsal: fresh proposals, the audit log keeps everything
    assert c.post("/api/agent/demo/reset", json={"confirm": True}).json()["proposals"] == 4
    acts = [x["action"] for x in c.get("/api/agent/audit").json()["rows"]]
    assert acts.count("demo_reset") == 2 and "submission_sent" in acts
