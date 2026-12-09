"""The engine on a clinic's own Althais files, with its claim changes going through the agents' review queue:

    the clinic's 837/835 in Althais -> discovery -> the engine's case -> corrected claims prepared in Agent review
    -> a biller approves each -> one send each (sandbox) -> the payer's 835 -> the engine's case resolved with what was paid

No claim is sent without a person's yes, a simulated payer answer is never counted as savings, and one clinic's files
can't be read into another's graph."""
import datetime as dt
import uuid

import pytest
from sqlalchemy import select

import agent_loop as al
import lost_money as lm
from opsintel import autonomy, engine, ingest, jobs
from opsintel import models as m
from opsintel.adapters import healthcare_althais as src
from opsintel.adapters import healthcare_claims as ch

TODAY = dt.date.today()
D = lambda n: (TODAY - dt.timedelta(days=n)).isoformat()   # noqa: E731
BUNDLED = ["B1", "B2", "B3"]                                # 99214 denied CO-97 with a same-day repair and no modifier 25


@pytest.fixture(autouse=True, scope="module")
def _schema():
    import main  # noqa: F401  (every table created at import, as in the app, before any test transaction is open)
    from opsintel import migrations
    migrations.migrate()


def clinic_files():
    claims = [{"id": c, "payer": "AETNA", "ind": "CI", "dos": D(40), "lines": [("99214", [], 210.0, 1), ("12002", [], 160.0, 1)]} for c in BUNDLED]
    claims += [{"id": f"P{i}", "payer": "AETNA", "ind": "CI", "dos": D(41), "lines": [("99214", [], 210.0, 1)]} for i in range(4)]
    paid = [{"id": c, "charge": 370.0, "paid": 160.0, "dos": D(40),
             "lines": [("99214", [], 210.0, 0.0, 131.0, [("CO", "97", 210.0)], 1), ("12002", [], 160.0, 160.0, 160.0, [], 1)]} for c in BUNDLED]
    paid += [{"id": f"P{i}", "charge": 210.0, "paid": 131.0, "dos": D(41), "lines": [("99214", [], 210.0, 131.0, 131.0, [("CO", "45", 79.0)], 1)]}
             for i in range(4)]
    return [("clinic.837", lm.build_837(claims).encode()), ("clinic.835", lm.build_835("AETNA", D(20), paid, "CI").encode())]


def _db(org):
    import auth
    db = auth.SessionLocal()
    al.scope(db, org)
    return db


NOTE_25 = ("HPI: cut on the hand; also here for follow-up of hypertension. Exam: 2 cm laceration, BP 150/92. "
           "Assessment: laceration of hand; hypertension, uncontrolled, separately evaluated and managed. Plan: repair; increase lisinopril.")


def _with_notes(monkeypatch, note):
    """The 837 carries no visit notes: give the bundled visits one, as the clinic's EHR would."""
    rows_from = src.rows_from

    def rows(*a, **k):
        out = rows_from(*a, **k)
        for r in out:
            if r["_table"] == "encounters" and r["encounter_id"] in BUNDLED:
                r["note"] = note
        return out
    monkeypatch.setattr(src, "rows_from", rows)


def _new_clinic(monkeypatch):
    org = f"chan-{uuid.uuid4().hex[:8]}"
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", org)           # test mode: the sandbox clearinghouse, simulated payer answers
    with _db(org) as db:                                      # the agents' own sweep proposes letters only, so the engine's
        al.save_profile(db, org, {"enabledPlaybooks": ["reconsideration"]}, "t@example.test")   # handoff makes the claims
        db.commit()
        al.on_upload(db, org, "t@example.test", clinic_files())
    return org


@pytest.fixture
def clinic(monkeypatch):
    _with_notes(monkeypatch, NOTE_25)
    return _new_clinic(monkeypatch)


def test_no_modifier_25_without_documentation(monkeypatch):
    """The same denials with no note documenting a separate evaluation: Althais adds no modifier; a coder gets the list."""
    org = _new_clinic(monkeypatch)
    _connect(org)
    _supervised(org)
    with _db(org) as db:
        _, case = _bundle_case(db, org)
        keys = {a.action_key: a for a in db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.case_id == case.id))}
        assert "add_modifier_25" not in keys
        review = keys["em_documentation_review"]
        art = m.unseal(review.steps)[0]["artifact"]
        assert {r["claim"] for r in art["claims"]} == set(BUNDLED) and "separately identifiable" in art["requirement"]
        assert not db.scalars(select(al.AgentProposal).where(al.AgentProposal.org_key == org, al.AgentProposal.kind == "corrected")).all()


def _connect(org):
    with _db(org) as db:
        row, run = src.connect(db, org, "admin@example.test")
        engine.tick(db, org)
        db.commit()
        return row.id, run.status


def _supervised(org):
    with _db(org) as db:
        autonomy.set_policy(db, org, "admin@example.test", mode="supervised")
        engine.tick(db, org)
        db.commit()
    jobs.run_until_idle(200)


def _bundle_case(db, org):
    f = db.scalar(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.rule == "recurring_preventable_denial"))
    assert f is not None, "discovery should find the recurring bundling denial in the clinic's own files"
    return f, db.scalar(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.finding_id == f.id))


def test_clinic_files_become_graph_rows_without_patient_identity(clinic):
    rows = src.clinic_rows(clinic)
    assert {r["_table"] for r in rows} == {"encounters", "claims", "remits"}
    claims = {r["claim_id"]: r for r in rows if r["_table"] == "claims"}
    assert set(BUNDLED) <= set(claims) and claims["B1"]["codes"] == "99214|12002" and claims["B1"]["submitted_at"]
    denied = [r for r in rows if r["_table"] == "remits" and r["claim_id"] == "B1" and r["code"] == "99214"]
    assert denied and denied[0]["carc"] == "97" and float(denied[0]["paid"]) == 0
    flat = repr(rows).upper()
    assert "PATIENT" not in flat and "MEMBER" not in flat


def test_a_connector_cannot_read_another_clinics_files(clinic):
    with _db("someone-else") as db:
        with pytest.raises(PermissionError):
            ingest.create_connector(db, "someone-else", name="x", kind="althais", industry="healthcare", config={"org": clinic}, actor="a@x.test")


def test_observe_mode_prepares_nothing(clinic):
    _connect(clinic)
    jobs.run_until_idle(200)
    with _db(clinic) as db:
        _, case = _bundle_case(db, clinic)
        assert case.stage == "investigating" and case.waiting == engine.OBSERVE_WAIT
        assert not db.scalars(select(al.AgentProposal).where(al.AgentProposal.org_key == clinic, al.AgentProposal.kind == "corrected")).all()


def test_engine_hands_claims_to_review_and_settles_on_the_payers_answer(clinic):
    _connect(clinic)
    _supervised(clinic)
    with _db(clinic) as db:
        f, case = _bundle_case(db, clinic)
        act = db.scalar(select(m.OpsAction).where(m.OpsAction.org_key == clinic, m.OpsAction.case_id == case.id,
                                                  m.OpsAction.action_key == "add_modifier_25"))
        assert act is not None and act.status == "done" and not act.simulated
        res = m.unseal(act.result)
        assert res["channel"] == "review_queue" and set(res["claims"]) == set(BUNDLED) and len(res["proposals"]) == 3
        assert case.stage == "monitoring" and "Agent review" in case.waiting
        props = db.scalars(select(al.AgentProposal).where(al.AgentProposal.org_key == clinic, al.AgentProposal.id.in_(res["proposals"]))).all()
        assert all(p.status == "open" and not p.blocked for p in props)               # prepared, not sent: a person decides
        assert not db.scalars(select(al.AgentSubmission).where(al.AgentSubmission.org_key == clinic)).all()
        assert all(any(l["code"] == "99214" and "25" in l["mods"] for l in al.proposal_view(p)["newLines"]) for p in props)
        pids = list(res["proposals"])
        fid, cid, aid = f.id, case.id, act.id

    # running the engine again changes nothing: the same claims aren't handed off twice
    with _db(clinic) as db:
        engine.tick(db, clinic)
        db.commit()
    jobs.run_until_idle(200)
    with _db(clinic) as db:
        assert len(db.scalars(select(al.AgentProposal).where(al.AgentProposal.org_key == clinic, al.AgentProposal.kind == "corrected")).all()) == 3

    # a biller approves two and rejects one; the two are sent once each
    with _db(clinic) as db:
        al.decide(db, clinic, pids[0], "biller@example.test", "approve")
        al.decide(db, clinic, pids[1], "biller@example.test", "approve")
        al.decide(db, clinic, pids[2], "biller@example.test", "reject", "Payer contract bundles these")
        for pid in pids[:2]:
            assert al.submit(db, clinic, pid, "biller@example.test")["ok"]
    with _db(clinic) as db:
        o = m.unseal(db.get(m.OpsAction, aid).result)["outcome"]
        assert o["states"] == {str(pids[0]): "sent", str(pids[1]): "sent", str(pids[2]): "rejected"} and not o["final"]
        assert db.get(m.OpsCase, cid).stage == "monitoring"

    # the payer answers (test mode: a simulated 835 through the same upload path)
    with _db(clinic) as db:
        assert al.simulate_answer(db, clinic, "biller@example.test")["answered"] == 2
    with _db(clinic) as db:
        act, case, f = db.get(m.OpsAction, aid), db.get(m.OpsCase, cid), db.get(m.OpsFinding, fid)
        o = m.unseal(act.result)["outcome"]
        assert o["final"] and o["fixed"] == 2 and o["paid"] > 0 and o["simulated"] is True
        assert case.stage == "resolved" and engine.data(case)["outcome"]["paid"] == o["paid"]
        assert f.state != "resolved"                          # one claim was rejected, so the problem isn't fully gone
        ev = db.scalars(select(m.OpsLifecycleEvent).where(m.OpsLifecycleEvent.org_key == clinic, m.OpsLifecycleEvent.case_id == cid,
                                                          m.OpsLifecycleEvent.event == "outcome_verified")).all()
        assert ev and "SIMULATED" in ev[-1].detail
        from opsintel import workforce
        paid = workforce.paid_outcomes(db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == clinic)).all())
        assert paid["verified"] == 0 and paid["simulated"] == o["paid"]           # a test answer is never savings


def test_a_failing_listener_never_breaks_the_agents(clinic, monkeypatch):
    def boom(*a):
        raise RuntimeError("listener down")
    _connect(clinic)
    _supervised(clinic)
    monkeypatch.setattr(al, "HOOKS", [boom])
    with _db(clinic) as db:
        p = db.scalar(select(al.AgentProposal).where(al.AgentProposal.org_key == clinic, al.AgentProposal.status == "open"))
        al.decide(db, clinic, p.id, "biller@example.test", "reject", "not this one")
        assert db.get(al.AgentProposal, p.id).status == "rejected"


def test_admin_connects_the_clinics_own_files_over_http(monkeypatch):
    from fastapi.testclient import TestClient
    import auth
    import billing_activation as ba
    import main
    email = f"admin-{uuid.uuid4().hex[:6]}@example.test"
    with auth.SessionLocal() as s:
        s.add(auth.User(email=email, password_hash=auth.hash_password("violet maple harbor 42"), full_name="Ad Min", organization=f"Clinic {email}",
                        role="admin", claims_submitted=0, onboarding_complete=1, active=1, email_verified=1))
        s.commit()
        org = ba.org_of(s.scalar(select(auth.User).where(auth.User.email == email)))
    c = TestClient(main.app)
    c.post("/login", data={"email": email, "password": "violet maple harbor 42"})
    with _db(org) as db:
        al.on_upload(db, org, email, clinic_files())
    r = c.post("/api/ops/connectors", json={"kind": "althais", "industry": "healthcare", "name": "mine", "config": {"org": "someone-else"}})
    assert r.status_code == 200, r.text                      # the org in the request is ignored: always the caller's clinic
    cid = r.json()["connector"]["id"]
    assert c.post(f"/api/ops/connectors/{cid}/sync").json()["run"]["status"] == "ok"
    assert c.post("/api/ops/discover").status_code == 200
    rules = {f["rule"] for f in c.get("/api/ops/findings").json()["findings"]}
    assert "recurring_preventable_denial" in rules
    assert any(x["kind"] == "althais" for x in c.get("/api/ops/connectors").json()["connectors"])


def test_follow_up_bot_lists_claims_no_payer_answered(monkeypatch):
    org = f"fu-{uuid.uuid4().hex[:8]}"
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", org)
    late = lm.build_837([{"id": f"N{i}", "payer": "CIGNA", "ind": "CI", "dos": D(50), "lines": [("99214", [], 210.0, 1)]} for i in range(2)])
    with _db(org) as db:
        al.on_upload(db, org, "t@example.test", clinic_files() + [("late.837", late.encode())])
    _connect(org)
    _supervised(org)
    with _db(org) as db:
        f = db.scalar(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.rule == "claims_without_response"))
        assert f is not None and f.status == "verified" and "2 claims" in f.title
        body = m.unseal(f.body)
        assert sorted(body["evidence"]) == ["claim:N0", "claim:N1"] and body["impact"]["dollars"] > 0   # 99214 is paid often enough
        case = db.scalar(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.finding_id == f.id))
        act = db.scalar(select(m.OpsAction).where(m.OpsAction.org_key == org, m.OpsAction.case_id == case.id))
        assert act.action_key == "follow_up_worklist" and act.status == "done" and not act.external
        agent = db.get(m.OpsAgent, act.agent_id)
        assert agent.template_key == "claim_follow_up"
        arts = engine.spec(agent)["artifacts"]
        assert arts[-1]["kind"] == "follow_up_list" and {c["claim"] for c in arts[-1]["claims"]} == {"N0", "N1"}


def test_pre_send_bot_checks_new_claims_with_what_it_learned(clinic):
    import precheck
    new = lm.Dataset()
    new.add("new.837", lm.build_837([{"id": "NEW1", "payer": "AETNA", "ind": "CI", "dos": D(2), "lines": [("99214", [], 210.0, 1), ("12002", [], 160.0, 1)]},
                                     {"id": "NEW2", "payer": "AETNA", "ind": "CI", "dos": D(2), "lines": [("99214", ["25"], 210.0, 1), ("12002", [], 160.0, 1)]}]).encode())
    with _db(clinic) as db:
        before = {r["claim_id"]: r for r in precheck.check_claims(db, clinic, new.claims)}
        assert before["NEW1"]["worst"] == "warn"                  # the general warning only: nothing learned yet
    _connect(clinic)
    _supervised(clinic)
    with _db(clinic) as db:
        assert precheck.learned_rules(db, clinic) == [{"code": "99214", "carc": "97", "at": precheck.learned_rules(db, clinic)[0]["at"]}]
        after = {r["claim_id"]: r for r in precheck.check_claims(db, clinic, new.claims)}
        f = next(x for x in after["NEW1"]["flags"] if "pre-send agent" in x["message"])
        assert after["NEW1"]["worst"] == "error" and f["severity"] == "error" and f["fix"]
        assert not any("pre-send agent" in x["message"] for x in after["NEW2"]["flags"])     # modifier 25 is on: nothing to say
        ag = db.scalar(select(m.OpsAgent).where(m.OpsAgent.org_key == clinic, m.OpsAgent.template_key == "claim_precheck"))
        ag.status = "paused"                                       # the emergency stop switches its checks off too
        db.flush()
        assert precheck.learned_rules(db, clinic) == []


def test_a_payment_file_from_the_clearinghouse_settles_fixes_within_the_hour(clinic):
    import monitor
    _connect(clinic)
    _supervised(clinic)
    with _db(clinic) as db:
        p = db.scalar(select(al.AgentProposal).where(al.AgentProposal.org_key == clinic, al.AgentProposal.kind == "corrected",
                                                     al.AgentProposal.status == "open"))
        al.decide(db, clinic, p.id, "biller@example.test", "approve")
        assert al.submit(db, clinic, p.id, "biller@example.test")["ok"]
        claim = al.proposal_view(p)["claimRef"]
    answer = lm.build_835("AETNA", TODAY.isoformat(), [{"id": claim, "charge": 210.0, "paid": 131.0, "dos": D(40),
                                                        "lines": [("99214", ["25"], 210.0, 131.0, 131.0, [("CO", "45", 79.0)], 1)]}], "CI")
    with _db(clinic) as db:                                   # what monitor.route_era does with an ERA Claim.MD delivered
        assert monitor.add_file(db, clinic, "claimmd-era-1.835", answer.replace(f"ICN{claim}", f"ICN{claim}R"), "claimmd")
        db.commit()
    assert al.payments_arrived([clinic, "a-clinic-without-agents"]) == 1
    with _db(clinic) as db:
        e = db.scalar(select(al.AgentLedger).where(al.AgentLedger.org_key == clinic, al.AgentLedger.proposal_id == p.id))
        assert e.status == "paid" and e.paid == 131.0
        t = db.scalars(select(al.AgentTask).where(al.AgentTask.org_key == clinic, al.AgentTask.type == "payment_check")).all()
        assert len(t) == 1 and t[0].status == "done"
