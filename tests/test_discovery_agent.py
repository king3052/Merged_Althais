"""The Discovery Agent and the operations team on the SYNTHETIC three-physician clinic:

    onboarding (read-only by default) -> connect -> activate -> the agent investigates, asks, remembers
    -> eligibility denials found with evidence and a recommended Insurance Verification Employee
    -> a person answers; the answer becomes verified, sourced, versioned knowledge
    -> employees, approvals, the briefing and opportunities are read from stored rows only
"""
import uuid

import pytest
from sqlalchemy import select

import agent_loop as al
from opsintel import autonomy, discovery_agent as da, engine, ingest, jobs, synthetic
from opsintel import models as m


@pytest.fixture(autouse=True, scope="module")
def _schema():
    import main  # noqa: F401
    from opsintel import migrations
    migrations.migrate()


def _db(org):
    import auth
    db = auth.SessionLocal()
    al.scope(db, org)
    return db


def _clinic(onboard=True):
    org = f"team-{uuid.uuid4().hex[:8]}"
    with _db(org) as db:
        if onboard:
            da.save_profile(db, org, "admin@clinic.test", {"name": "Riverside Family Clinic (SYNTHETIC)", "industry": "healthcare", "size": "3 physicians",
                                                            "departments": ["Front desk", "Billing", "Clinical", "Scheduling"],
                                                            "objectives": ["Fewer denials"], "access": {"actions": "read_only"}})
        row = ingest.create_connector(db, org, name="SYNTHETIC healthcare demo", kind="csv", industry="healthcare", actor="admin@clinic.test",
                                      synthetic=True, simulated=True, config={"tables": synthetic.healthcare(), "cursor_fields": synthetic.CURSORS["healthcare"]})
        ingest.sync(db, org, row, "admin@clinic.test")
        if onboard:
            da.activate(db, org, "admin@clinic.test")
        engine.tick(db, org)
        db.commit()
    jobs.run_until_idle(200)
    return org


def test_onboarding_defaults_to_read_only_discovery():
    org = f"team-{uuid.uuid4().hex[:8]}"
    with _db(org) as db:
        p = da.save_profile(db, org, "admin@clinic.test", {"name": "X", "industry": "healthcare", "access": {"actions": "whatever"}})
        assert da.profile_view(p)["access"]["actions"] == "read_only"
        assert autonomy.get(db, org).mode == "observe"
        assert not da.active(db, org)                                     # not until step 4
        assert da.run(db, org, "test").get("skipped")
        with pytest.raises(ValueError):
            da.save_profile(db, org, "admin@clinic.test", {"industry": "spaceflight"})
        db.rollback()


def test_agent_investigates_asks_and_finds_eligibility_denials():
    org = _clinic()
    with _db(org) as db:
        page = da.agent_page(db, org)
        assert page["active"] and page["runs"] and page["runs"][0]["status"] == "done"
        rules = {f.rule for f in db.scalars(select(m.OpsFinding).where(m.OpsFinding.org_key == org))}
        assert "eligibility_denials" in rules
        elig = db.scalar(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.rule == "eligibility_denials"))
        inv = db.scalar(select(m.OpsInvestigation).where(m.OpsInvestigation.org_key == org, m.OpsInvestigation.key == f"finding:{elig.id}"))
        body = m.unseal(inv.body)
        assert inv.status == "needs_input" and "Hypothesis" in body["hypothesis"]
        assert any(c["check"] == "Concentration by payer" and "BCBS" in c["result"] for c in body["checks"])
        qs = db.scalars(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org, m.OpsQuestion.finding_id == elig.id)).all()
        assert {q.kind for q in qs} == {"question", "demonstration"} and all(q.audience == "Front desk" for q in qs)
        # a department nobody connected: a request to demonstrate, never a guess
        assert db.scalar(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org, m.OpsQuestion.key == "coverage:dept:scheduling")).kind == "demonstration"
        u = page["understanding"]
        assert u["departments"]["stated"] == 4 and u["departments"]["with_data"] < 4 and any("Scheduling" in x for x in u["unknown"])
        assert "percent" not in str(u).lower()
        opp = da.opportunity(db, org, elig)
        assert opp["root_cause_basis"] == "hypothesis" and opp["role"] == "Insurance Verification Employee"
        assert opp["proposed_solution"]["kind"].startswith("Deterministic") and opp["dollars"] > 0 and opp["impact"]["method"]


def test_answers_become_versioned_sourced_knowledge():
    org = _clinic()
    with _db(org) as db:
        q = db.scalar(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org, m.OpsQuestion.kind == "question", m.OpsQuestion.audience == "Front desk"))
        da.answer(db, org, q.id, "frontdesk@clinic.test", "We only check coverage for new patients, never for returning ones.")
        inv_id = q.investigation_id
        db.commit()
    jobs.run_until_idle(50)
    with _db(org) as db:
        k = da.recall(db, org, "coverage returning patients", scopes=["Front desk"])
        assert k and k[0]["type"] == "answer" and k[0]["basis"] == "verified" and k[0]["sources"][0]["id"] == "frontdesk@clinic.test"
        assert not da.recall(db, org, "coverage returning patients", scopes=["Billing"])     # another department doesn't see it
        inv = db.get(m.OpsInvestigation, inv_id)
        assert m.unseal(inv.body)["answers"][0]["by"] == "frontdesk@clinic.test"
        # a change in the records makes a new version and keeps the old one
        c = db.scalar(select(m.OpsConnector).where(m.OpsConnector.org_key == org))
        c.health = "degraded"
        da.refresh_knowledge(db, org)
        rows = db.scalars(select(m.OpsKnowledge).where(m.OpsKnowledge.org_key == org, m.OpsKnowledge.key == f"sys:{c.id}").order_by(m.OpsKnowledge.version)).all()
        assert [r.current for r in rows] == [0, 1] and rows[-1].version == 2
        db.rollback()


def test_dismissed_recommendations_are_remembered_and_not_asked_again():
    org = _clinic()
    with _db(org) as db:
        f = db.scalar(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.rule == "eligibility_denials"))
        from opsintel import discovery
        discovery.decide(db, org, f.id, "dismissed", "manager@clinic.test")
        da.run(db, org, "test")
        assert all(q.status == "dismissed" for q in db.scalars(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org, m.OpsQuestion.finding_id == f.id)))
        mem = da.recall(db, org, "", types=["decision"])
        assert any("dismissed" in x["text"] and "will not raise it again" in x["text"] for x in mem)
        db.commit()


def test_employees_only_operational_roles_and_hiring():
    org = _clinic()
    with _db(org) as db:
        emps = {e["role"]: e for e in da.employees(db, org)["employees"]}
        assert emps["prior_authorization"]["status"] == "not_available" and emps["scheduling"]["status"] == "not_available"
        assert emps["insurance_verification"]["status"] == "recommended"
        with pytest.raises(ValueError):
            da.hire(db, org, "scheduling", "admin@clinic.test")
        da.hire(db, org, "insurance_verification", "admin@clinic.test")
        e = da.employee(db, org, next(r for r in da.roles("healthcare") if r.key == "insurance_verification"), full=True)
        assert e["status"] == "active" and "read:claims" in e["permissions"] and e["mode"] == "observe"
        assert all(x["scope"] in ("", "Front desk") for x in e["memory"])          # permission-aware memory
        db.commit()


def test_briefing_and_approvals_come_from_rows():
    org = _clinic()
    with _db(org) as db:
        b = da.briefing(db, org)
        assert any("Discovery Agent ran" in x for x in b["accomplished"]) and b["discovered"]
        assert any("question" in x for x in b["attention"])
        # a problem just listed under Discovered isn't listed again under Investigating: it says where they stand
        titles = [x.split(" (est.")[0] for x in b["discovered"]]
        assert not any(x.startswith(t + ":") for t in titles for x in b["investigating"])
        assert any(x.startswith("The ") and "problem" in x for x in b["investigating"])
        u = da.understanding(db, org)
        assert u["events"] > 0 and u["records"] > 0
        ap = da.approvals(db, org)
        assert ap["actions"] == []                                     # observe mode: nothing is prepared to change
        assert any(h["role"] == "insurance_verification" for h in ap["hires"])


def test_healthcare_demo_never_adds_unsupported_modifier_25():
    org = _clinic()
    with _db(org) as db:
        autonomy.set_policy(db, org, "admin@clinic.test", mode="supervised")
        engine.tick(db, org)
        db.commit()
    jobs.run_until_idle(300)
    with _db(org) as db:
        keys = [a.action_key for a in db.scalars(select(m.OpsAction).where(m.OpsAction.org_key == org))]
        assert "add_modifier_25" not in keys and "eligibility_worklist" in keys
        from opsintel import discovery, graph as gr
        from opsintel.adapters import healthcare as hc
        g = gr.load(db, org, "healthcare")
        bundle = next(f for f in discovery.find(g) if f.rule == "recurring_preventable_denial" and "97" in f.title).model_dump()
        assert hc.plan_add_modifier_25(bundle, g) == []                  # the laceration notes document one problem only
        review = hc.plan_em_documentation_review(bundle, g)[0]
        assert len(review["evidence"]) == len(bundle["evidence"]) and "addendum" in review["artifact"]["description"]
        assert "separately identifiable" in bundle["cause"] and "incorrect coding" in bundle["cause"]
        rows = db.scalars(select(m.OpsKnowledge).where(m.OpsKnowledge.org_key == org)).all()
        assert all(r.org_key == org for r in rows)


def test_skills_hold_no_customer_data():
    from opsintel.discovery_agent import skills
    for s in skills():
        flat = str(s)
        assert "team-" not in flat and "$" not in flat


def test_http_endpoints_are_scoped_and_role_checked():
    from fastapi.testclient import TestClient
    import auth
    import main
    org = _clinic()
    c = TestClient(main.app)
    import billing_activation as ba
    orig_cu, orig_org = auth.current_user, ba.org_of
    try:
        for role in ("biller", "admin"):
            u = type("U", (), {"email": f"{role}@clinic.test", "role": role, "organization": org, "full_name": role})()
            auth.current_user = lambda request, db, u=u: u
            ba.org_of = lambda user: org
            h = c.get("/api/ops/home").json()
            assert h["metrics"]["potential"]["value"] > 0 and h["metrics"]["realized"]["value"] == 0
            assert h["metrics"]["hours"]["value"] is None and "Not measured" in h["metrics"]["hours"]["note"]
            cols = [x["key"] for x in h["map"]["columns"]]
            assert cols[-2:] == ["employee", "outcome"]
            assert c.get("/api/ops/agent").status_code == 200
            o = c.get("/api/ops/organization").json()
            if role == "biller":
                assert o["scoped"] and all(k["scope"] in ("", "Billing", "Revenue cycle", "Coding", "Front desk") for k in o["knowledge"])
                assert c.post("/api/ops/employees/insurance_verification/hire").status_code == 403
                assert c.put("/api/ops/onboarding", json={"name": "x"}).status_code == 403
            else:
                assert c.post("/api/ops/employees/insurance_verification/hire").json()["status"] == "active"
                assert c.post("/api/ops/employees/scheduling/hire").status_code == 400
            fid = h["opportunities"][0]["id"]
            assert c.get(f"/api/ops/opportunities/{fid}").json()["success_criteria"]
            assert c.get(f"/api/ops/team/node?id=find:{fid}").json()["facts"]
    finally:
        auth.current_user, ba.org_of = orig_cu, orig_org


def test_changes_prepared_under_old_rules_are_withdrawn_before_sending():
    """A modifier-25 change prepared before the documentation rule existed is withdrawn, not left for someone to approve."""
    org = _clinic()
    with _db(org) as db:
        f = db.scalar(select(m.OpsFinding).where(m.OpsFinding.org_key == org, m.OpsFinding.rule == "recurring_preventable_denial", m.OpsFinding.title.like("%reason 97%")))
        case = db.scalar(select(m.OpsCase).where(m.OpsCase.org_key == org, m.OpsCase.finding_id == f.id))
        cid = m.unseal(f.body)["evidence"][0].split(":")[1]
        old = m.OpsAction(org_key=org, case_id=case.id, agent_id=0, action_key="add_modifier_25", risk="high", external=1, status="awaiting_approval",
                          idempotency_key="old-rules", steps=m.seal([{"table": "claims", "key_field": "claim_id", "key": cid, "set": {"codes": "99213-25|12002"}}]))
        db.add(old)
        db.flush()
        out = da.run(db, org, "test")
        assert out["changes_withdrawn"] == 1
        assert old.status == "declined" and old.decided_by == da.AGENT and "Withdrawn" in old.reason
        assert not db.scalar(select(m.OpsLifecycleEvent).where(m.OpsLifecycleEvent.org_key == org, m.OpsLifecycleEvent.event == "action_declined"))
        db.rollback()


def test_same_question_is_asked_once_and_knowledge_follows_the_workspace():
    org = _clinic()
    with _db(org) as db:
        texts = [(q.audience, q.text) for q in db.scalars(select(m.OpsQuestion).where(m.OpsQuestion.org_key == org, m.OpsQuestion.status == "open"))]
        assert len(texts) == len(set(texts))                         # two denial findings, one question to Billing
        assert all(k["industry"] in ("", "healthcare") for k in da.recall(db, org, "", k=500))
        assert not da.recall(db, org, "", k=500, industries=["aerospace"], types=["problem"])


def test_a_retired_statement_that_comes_back_gets_a_new_version():
    org = f"team-{uuid.uuid4().hex[:8]}"
    with _db(org) as db:
        da.remember(db, org, "problem:1", "problem", "x", "first")
        assert da.forget(db, org, set(), "problem:") == 1             # the finding went away
        row, new = da.remember(db, org, "problem:1", "problem", "x", "back again")
        assert new and row.version == 2 and row.current == 1
        db.rollback()


def test_checks_never_read_all_200_against_202_records():
    """A finding keeps the details of at most 200 records; its checks say so instead of 'All 200' under '202 records'."""
    from types import SimpleNamespace
    from opsintel import discovery_agent as da
    f = SimpleNamespace(status="verified")
    b = {"evidence": list(range(202)), "details": [{"code": "99213", "carc": "97"}] * 200}
    out = {c["check"]: c["result"] for c in da._checks(f, b)}
    assert out["Evidence"].startswith("202 records")
    assert out["Concentration by code"] == "Every one is 99213 (of the 200 records with details kept)."
    assert out["Concentration by denial reason (CARC)"].startswith("Every one is 97")
    small = {c["check"]: c["result"] for c in da._checks(f, {"evidence": [1, 2, 3], "details": [{"code": "99213"}] * 3})}
    assert small["Concentration by code"] == "All 3 are 99213."


def test_p_values_read_like_people_write_them():
    from opsintel.adapters.healthcare import _pfmt
    assert _pfmt(0.0) == "p < 0.0001" and _pfmt(0.0123) == "p = 0.0123" and _pfmt(0.00001, bare=True) == "< 0.0001"
