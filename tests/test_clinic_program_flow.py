"""The program end to end over HTTP, in a test-mode clinic with the synthetic clinic loaded:
observe -> discover -> staff confirm / reject -> dispatch (live through agent_loop, shadow, engineering case) -> resolve.
Plus roles, clinic isolation, the registry's eval gate and the execution-path audit."""
import json
import uuid

import pytest
from sqlalchemy import select

import agent_loop as al
from clinic_program import dispatch, registry
from clinic_program.models import Dispatch, EngineeringCase, ProgramFinding


@pytest.fixture(autouse=True, scope="module")
def _schema():
    import main  # noqa: F401
    from opsintel import migrations
    migrations.migrate()


def _client(email, org, role):
    from tests.test_agent_loop import _client as mk
    return mk(email, org, role)


def _org(email):
    from tests.test_agent_loop import _org as o
    return o(email)


@pytest.fixture(scope="module")
def clinic():
    tag = uuid.uuid4().hex[:6]
    admin_e, biller_e = f"prog-admin-{tag}@example.test", f"prog-biller-{tag}@example.test"
    admin = _client(admin_e, f"Program Clinic {tag}", "admin")
    biller = _client(biller_e, f"Program Clinic {tag}", "biller")
    org = _org(admin_e)
    mp = pytest.MonkeyPatch()
    mp.setenv("BILLING_SANDBOX_ORGS", org)
    r = admin.post("/api/program/demo")
    assert r.status_code == 200, r.text
    yield {"admin": admin, "biller": biller, "org": org, "demo": r.json()}
    mp.undo()


def _find(c, ftype):
    fs = c.get("/api/program/findings").json()["findings"]
    got = [f for f in fs if f["finding_type"] == ftype]
    assert got, (ftype, [f["finding_type"] for f in fs])
    return got[0]


def _db(org):
    import auth
    db = auth.SessionLocal()
    al.scope(db, org)
    return db


def test_the_demo_observes_and_discovers_in_a_test_mode_clinic(clinic):
    d = clinic["demo"]
    assert d["synthetic"] and d["events"]["stored"] > 500 and d["events"].get("refused", 0) == 0
    types = {f["finding_type"] for f in clinic["biller"].get("/api/program/findings").json()["findings"]}
    assert {"denial_pattern", "slow_task", "rework_loop", "underpayment", "missed_charges"} <= types
    st = clinic["admin"].get("/api/program").json()
    assert st["period"]["status"] == "active" and st["recording"] and st["events"] > 500 and st["refused"] == 0
    assert {r["agent_id"]: r["status"] for r in st["registry"]}["denials"] == "approval_required"
    assert {r["agent_id"]: r["status"] for r in st["registry"]}["appeals"] == "shadow"      # its eval needs the model


def test_the_demo_is_refused_outside_test_mode(monkeypatch):
    tag = uuid.uuid4().hex[:6]
    c = _client(f"prog-real-{tag}@example.test", f"Real Clinic {tag}", "admin")
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", "nobody")
    assert c.post("/api/program/demo").status_code == 403


def test_the_demo_loads_once_per_clinic(clinic):
    """A second load (either dataset) would stack claims with the same claim numbers: refused, nothing added."""
    for q in ("", "?dataset=openemr"):
        r = clinic["admin"].post("/api/program/demo" + q)
        assert r.status_code == 409, r.text
        assert "already has claim data" in r.json()["error"]


def test_billers_decide_admins_dispatch(clinic):
    f = _find(clinic["biller"], "rework_loop")
    assert clinic["biller"].post(f"/api/program/findings/{f['id']}/decide", json={"decision": "rejected"}).status_code == 400   # needs a reason
    r = clinic["biller"].post(f"/api/program/findings/{f['id']}/decide", json={"decision": "confirmed", "note": "yes, scrub rejections"})
    assert r.status_code == 200 and r.json()["finding"]["status"] == "confirmed"
    assert clinic["biller"].post(f"/api/program/findings/{f['id']}/dispatch").status_code == 403
    assert clinic["biller"].post("/api/program/period/pause").status_code == 403


def test_unmatched_finding_becomes_an_engineering_case(clinic):
    f = _find(clinic["biller"], "slow_task")
    clinic["biller"].post(f"/api/program/findings/{f['id']}/decide", json={"decision": "confirmed", "note": "confirmed with the manager"})
    r = clinic["admin"].post(f"/api/program/findings/{f['id']}/dispatch")
    assert r.status_code == 200 and r.json()["dispatch"]["mode"] == "engineering"
    cid = r.json()["dispatch"]["engineering_case"]
    a = clinic["admin"]
    assert a.post(f"/api/program/engineering/{cid}", json={"status": "approved"}).status_code == 400        # can't skip building + testing
    for s in ("building", "testing", "approved"):
        assert a.post(f"/api/program/engineering/{cid}", json={"status": s, "note": s}).status_code == 200
    with _db(clinic["org"]) as db:
        c = db.scalar(select(EngineeringCase).where(EngineeringCase.org_key == clinic["org"], EngineeringCase.id == cid))
        assert c.status == "approved" and c.owner and json.loads(c.summary)["counts"]["staff"] == 4


def test_confirmed_denial_pattern_goes_live_through_agent_loop_and_waits_for_a_person(clinic):
    org = clinic["org"]
    f = _find(clinic["biller"], "denial_pattern")
    assert f["matched_agent_id"] == "denials"
    clinic["biller"].post(f"/api/program/findings/{f['id']}/decide", json={"decision": "confirmed", "note": "AETNA, needs 25"})
    with _db(org) as db:
        before = len(db.scalars(select(al.AgentProposal).where(al.AgentProposal.org_key == org)).all())
    r = clinic["admin"].post(f"/api/program/findings/{f['id']}/dispatch")
    assert r.status_code == 200 and r.json()["dispatch"]["mode"] == "live", r.text
    with _db(org) as db:
        d = db.scalar(select(Dispatch).where(Dispatch.org_key == org, Dispatch.finding_id == f["id"]))
        tasks = db.scalars(select(al.AgentTask).where(al.AgentTask.org_key == org, al.AgentTask.id.in_(json.loads(d.task_ids)))).all()
        assert tasks and all(t.type == "fix_claim" and t.status == "proposed" for t in tasks)
        props = db.scalars(select(al.AgentProposal).where(al.AgentProposal.org_key == org, al.AgentProposal.task_id.in_([t.id for t in tasks]))).all()
        assert len(props) == len(tasks) and all(p.status == "open" for p in props)          # waiting for a person in Agent review
        assert len(db.scalars(select(al.AgentProposal).where(al.AgentProposal.org_key == org)).all()) == before + len(tasks)
        assert not db.scalars(select(al.AgentSubmission).where(al.AgentSubmission.org_key == org)).all()   # nothing sent
        paths = [a.detail for a in db.scalars(select(al.AgentAudit).where(al.AgentAudit.org_key == org, al.AgentAudit.action == "program_path"))]
        assert any("submit_correction: clearinghouse" in p for p in paths) and any("build_correction: internal" in p for p in paths)
        assert db.scalar(select(ProgramFinding.status).where(ProgramFinding.id == f["id"])) == "dispatched"
    again = clinic["admin"].post(f"/api/program/findings/{f['id']}/dispatch")
    assert again.status_code == 400                                         # a finding is dispatched once


def test_resolution_comes_from_the_payers_answer(clinic):
    org = clinic["org"]
    with _db(org) as db:
        d = db.scalar(select(Dispatch).where(Dispatch.org_key == org, Dispatch.mode == "live"))
        ids = json.loads(d.task_ids)
        for t in db.scalars(select(al.AgentTask).where(al.AgentTask.org_key == org, al.AgentTask.id.in_(ids))):
            t.status = "reconciled"
        p = db.scalar(select(al.AgentProposal).where(al.AgentProposal.org_key == org, al.AgentProposal.task_id == ids[0]))
        db.add(al.AgentLedger(org_key=org, proposal_id=p.id, submission_id=999999, claim_ref="S-x", expected=131.0, paid=131.0, status="paid"))
        db.flush()
        dispatch._on_agent_event(db, org, "reconciled", p)
        db.commit()
        f = db.scalar(select(ProgramFinding).where(ProgramFinding.org_key == org, ProgramFinding.id == d.finding_id))
        assert f.status == "resolved" and d.status == "done"


def test_shadow_agents_record_without_touching_the_review_queue(clinic):
    org = clinic["org"]
    f = _find(clinic["biller"], "underpayment")
    assert f["matched_agent_id"] == "appeals"
    clinic["biller"].post(f"/api/program/findings/{f['id']}/decide", json={"decision": "confirmed", "note": "BCBS contract says $95"})
    with _db(org) as db:
        before = len(db.scalars(select(al.AgentProposal).where(al.AgentProposal.org_key == org)).all())
    r = clinic["admin"].post(f"/api/program/findings/{f['id']}/dispatch")
    assert r.status_code == 200 and r.json()["dispatch"]["mode"] == "shadow"
    with _db(org) as db:
        assert len(db.scalars(select(al.AgentProposal).where(al.AgentProposal.org_key == org)).all()) == before


def test_rejections_need_a_reason_and_stick(clinic):
    f = _find(clinic["biller"], "missed_charges")
    r = clinic["biller"].post(f"/api/program/findings/{f['id']}/decide", json={"decision": "rejected", "note": "we don't stock J1885"})
    assert r.status_code == 200 and r.json()["finding"]["status"] == "rejected"
    clinic["biller"].post("/api/program/discover")                              # a re-run doesn't undo a person's decision
    all_ = clinic["biller"].get("/api/program/findings?all=1").json()["findings"]
    assert next(x for x in all_ if x["id"] == f["id"])["status"] == "rejected"
    assert clinic["admin"].post(f"/api/program/findings/{f['id']}/dispatch").status_code == 400


def test_the_registry_gate_and_disabling(clinic):
    a = clinic["admin"]
    r = a.put("/api/program/registry/appeals", json={"status": "approval_required"})
    assert r.status_code == 400 and "eval" in r.json()["error"]                 # 0% without the model: stays in shadow
    assert a.put("/api/program/registry/autofill", json={"status": "approval_required"}).status_code == 400   # not a review-queue agent
    assert a.put("/api/program/registry/denials", json={"status": "disabled"}).status_code == 200
    with _db(clinic["org"]) as db:
        assert registry.match(db, clinic["org"], "fixable_denials") is None
        assert registry.match(db, clinic["org"], "denial_pattern").agent_id == "appeals"
    assert a.put("/api/program/registry/denials", json={"status": "approval_required"}).status_code == 200   # passes its eval again
    assert clinic["biller"].put("/api/program/registry/denials", json={"status": "disabled"}).status_code == 403


def test_execution_paths_are_declared_per_step(clinic):
    st = clinic["admin"].get("/api/program").json()
    den = next(r for r in st["registry"] if r["agent_id"] == "denials")
    steps = {s["step"]: s["chosen"] for s in den["steps"]}
    assert steps["submit_correction"]["path"] == "clearinghouse" and steps["build_correction"]["path"] == "internal"
    ehr = next(o for o in steps["submit_correction"]["options"] if o["path"] == "ehr_api")
    assert ehr["available"] is False                                           # no EHR write channel exists
    scr = next(o for o in steps["submit_correction"]["options"] if o["path"] == "screen")
    assert scr["available"] is False
    assert den["api_available"]["submit_correction"] is True


def test_another_clinic_sees_nothing(clinic, monkeypatch):
    tag = uuid.uuid4().hex[:6]
    other = _client(f"prog-other-{tag}@example.test", f"Other Clinic {tag}", "admin")
    st = other.get("/api/program").json()
    assert st["findings"] == [] and st["period"] is None and st["events"] == 0
    f = _find(clinic["biller"], "rework_loop")
    assert other.post(f"/api/program/findings/{f['id']}/decide", json={"decision": "confirmed", "note": "x"}).status_code == 400


def test_the_baa_is_confirmed_only_by_an_althais_admin(clinic):
    r = clinic["admin"].post("/api/admin/program/baa", json={"org": clinic["org"]})
    assert r.status_code == 401


def test_period_states_over_http(clinic):
    a = clinic["admin"]
    assert a.post("/api/program/period/pause").json()["period"]["status"] == "paused"
    assert a.get("/api/program").json()["recording"] is False
    assert a.post("/api/program/period/resume").json()["period"]["status"] == "active"
    assert a.post("/api/program/period/explode").status_code == 400


def test_the_day1_assessment_can_be_run_again(clinic):
    r = clinic["admin"].post("/api/program/period/assessment")
    assert r.status_code == 200 and r.json()["period"]["day1"]["ran"] and r.json()["period"]["day1"]["claims"] == 600
    assert clinic["biller"].post("/api/program/period/assessment").status_code == 403


def test_a_decided_finding_says_who_decided_what(clinic):
    f = next(x for x in clinic["biller"].get("/api/program/findings?all=1").json()["findings"] if x["status"] == "dispatched")
    assert f["decision"] == "confirmed" and f["decided_by"]
