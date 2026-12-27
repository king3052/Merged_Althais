"""The orbs' statuses (clinic_program/agent_status.py): only from what each agent's work wrote down, and a failure is never "done"."""
import datetime as dt
import uuid

import pytest
from sqlalchemy import select

import agent_loop as al
from clinic_program import agent_status, findings, openemr, recorder
from opsintel import models as m
from tests.test_agent_loop import _client, _org


@pytest.fixture()
def clinic(monkeypatch):
    tag = uuid.uuid4().hex[:6]
    email = f"orb-{tag}@example.test"
    c = _client(email, f"Orb Clinic {tag}", "admin")
    org = _org(email)
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", org)
    return c, org


def _get(c, key):
    return next(a for a in c.get("/api/agents/status").json()["agents"] if a["key"] == key)


def _jobs(org, *states, ago=0, workflow="openemr_insurance_check"):
    with al.tenant(org) as db:
        for j in db.scalars(select(openemr.EhrJob).where(openemr.EhrJob.org_key == org)):
            db.delete(j)
        db.flush()
        for i, s in enumerate(states):
            st, why = s if isinstance(s, tuple) else (s, "")
            db.add(openemr.EhrJob(org_key=org, finding_id=1, claim_id=f"a{i}", workflow=workflow, status=st, escalation=why,
                                  updated_at=dt.datetime.utcnow() - dt.timedelta(seconds=ago)))
        db.commit()


def test_every_built_agent_has_a_tone_and_only_built_ones_are_listed(clinic):
    c, org = clinic
    d = c.get("/api/agents/status").json()
    tones = {a["key"]: a["tone"] for a in d["agents"]}
    assert len(tones) == 12 and {k for k, t in tones.items() if t == "althais"} == {"discovery", "record_repeat", "autofill"}
    assert {k for k, t in tones.items() if t == "frontdesk"} == {"insurance_check"} and {k for k, t in tones.items() if t == "clinical"} == {"trials", "vbc"}
    assert sum(t == "revenue" for t in tones.values()) == 6
    assert not {"scheduling", "prior_authorization", "revenue_cycle"} & (set(d["roles"]) | set(tones))
    assert all(a["state"] in ("watching", "working", "needs", "done") and a["text"] for a in d["agents"])
    assert {a["key"] for a in d["agents"] if a["tracked"] == "none"} == {"autofill", "trials"}
    assert all(a["hidden"] for a in d["agents"] if a["tone"] == "revenue")              # no claim files: billing stays out of the way


@pytest.mark.parametrize("states,ago,state,says", [
    (["waiting"] * 8, 0, "needs", "8 appointments waiting for approval"),
    (["approved"] * 8, 0, "watching", "waiting for the browser"),                       # approved isn't running
    (["done", "running", "approved"], 0, "working", "2 of 3"),
    (["done", "approved", "approved"], 0, "working", "1 of 3"),                         # between two appointments
    (["done", "approved", "approved"], 600, "watching", "waiting for the browser"),     # the browser was closed half way
    (["done", "running", "approved"], 600, "needs", "Stopped part way"),
    (["done", ("stopped", "This coverage has ended.")], 0, "needs", "1 done, 1 handed to a person"),
    (["done"] * 3, 0, "done", "3 appointments done")])
def test_the_insurance_check_follows_its_jobs(clinic, states, ago, state, says):
    c, org = clinic
    _jobs(org, *states, ago=ago)
    a = _get(c, "insurance_check")
    assert a["state"] == state and says in a["text"]
    assert c.get("/api/agents/status").json()["roles"]["insurance_verification"]["state"] == state


def test_the_reason_is_shown_unless_it_could_name_a_patient(clinic):
    c, org = clinic
    _jobs(org, ("stopped", "This coverage has ended."))
    assert _get(c, "insurance_check")["error"] == "This coverage has ended."
    _jobs(org, ("stopped", "Call 432-555-0188 about MRN 00123"))
    assert "432" not in _get(c, "insurance_check")["error"] and "hidden" in _get(c, "insurance_check")["error"]


def test_a_failed_discovery_run_shows_until_one_succeeds(clinic, monkeypatch):
    c, org = clinic
    real = findings.discover.run
    monkeypatch.setattr(findings.discover, "run", lambda *a, **k: 1 / 0)
    with al.tenant(org) as db, pytest.raises(ZeroDivisionError):
        findings.run_discovery(db, org)
    a = _get(c, "discovery")
    assert a["state"] == "needs" and a["rank"] == "failed" and a["error"] == "ZeroDivisionError"
    monkeypatch.setattr(findings.discover, "run", real)
    with al.tenant(org) as db:
        findings.run_discovery(db, org)
    assert _get(c, "discovery")["rank"] != "failed"


def test_discovery_is_working_only_while_its_job_holds_a_lease(clinic):
    c, org = clinic
    with al.tenant(org) as db:
        db.add(m.OpsJob(org_key=org, kind="discovery_agent", idempotency_key=uuid.uuid4().hex, status="running", attempts=1, lease_until=m.now() + dt.timedelta(minutes=5)))
        db.commit()
    assert _get(c, "discovery")["state"] == "working"
    with al.tenant(org) as db:
        j = db.scalar(select(m.OpsJob).where(m.OpsJob.org_key == org, m.OpsJob.kind == "discovery_agent"))
        j.status, j.last_error, j.lease_until = "failed", "OperationalError: timed out", None
        db.commit()
    assert _get(c, "discovery")["rank"] == "failed" and "timed out" in _get(c, "discovery")["error"]


def test_denials_and_appeals_are_told_apart_and_a_failed_task_is_not_done(clinic):
    import recovery
    c, org = clinic
    with al.tenant(org) as db:
        p = al.AgentProposal(org_key=org, task_id=901, case_id=1, kind="appeal", status="approved")
        db.add(p)
        db.flush()
        db.add(al.AgentSubmission(org_key=org, proposal_id=p.id, idempotency_key=uuid.uuid4().hex, edi_sha="x", status="sent", sent_at=dt.datetime.utcnow()))
        db.commit()
    assert _get(c, "appeals")["state"] == "done" and _get(c, "denials")["state"] == "watching"
    with al.tenant(org) as db:
        db.add(al.AgentProposal(org_key=org, task_id=902, case_id=2, kind="corrected", status="open"))
        db.commit()
    assert _get(c, "denials")["state"] == "needs" and "1 waiting for approval" in _get(c, "denials")["text"]
    with al.tenant(org) as db:
        s = db.scalar(select(al.AgentSubmission).where(al.AgentSubmission.org_key == org))
        s.status, s.message = "failed", "Rejected by the clearinghouse."
        db.commit()
    a = _get(c, "appeals")
    assert a["state"] == "needs" and a["error"] == "Rejected by the clearinghouse."


def test_a_stopped_recorded_task_needs_a_person(clinic):
    c, org = clinic
    with al.tenant(org) as db:
        r = recorder.Recording(org_key=org, name="Task", status="compiled")
        db.add(r)
        db.flush()
        db.add(recorder.WorkflowRun(org_key=org, recording_id=r.id, mode="dry_run", status="stopped", escalation="Step 2: the button moved."))
        db.commit()
    a = _get(c, "record_repeat")
    assert a["rank"] == "failed" and a["error"] == "Step 2: the button moved."


def test_a_real_clinic_is_told_the_ehr_agents_arent_available(clinic, monkeypatch):
    c, org = clinic
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", "Somebody Else")
    a = _get(c, "insurance_check")
    assert a["on"] is False and "Not available" in a["text"]


def test_another_clinic_never_sees_this_ones_status_and_viewers_get_the_staff_version(clinic, monkeypatch):
    c, org = clinic
    _jobs(org, ("stopped", "Ours."))
    tag = uuid.uuid4().hex[:6]
    other = _client(f"o-{tag}@example.test", f"Other Orb {tag}", "admin")
    assert _get(other, "insurance_check")["error"] == ""
    assert _client(f"v-{tag}@example.test", f"Other Orb {tag}", "viewer").get("/api/agents/status").json()["roles"] == {}


def test_the_orb_script_is_loaded_once(clinic):
    c, _ = clinic
    page = c.get("/ops").text
    assert page.count("althais-orb.js") == 1 and page.count("orbs.js") == 1 and page.index("althais-orb.js") < page.index("orbs.js")
    assert c.get("/static/ops/althais-orb.js").status_code == 200
