"""Observation period, consent gating and the PHI guard (clinic_program/observation.py, phi.py)."""
import datetime as dt
import json
import time
import uuid

import pytest
from sqlalchemy import select

import agent_loop as al
from clinic_program import observation as ob, phi
from clinic_program.models import ObservationPeriod, PhiRejection, WorkflowEvent


@pytest.fixture(autouse=True, scope="module")
def _schema():
    import main  # noqa: F401
    from opsintel import migrations
    migrations.migrate()


@pytest.fixture
def org(monkeypatch):
    o = "org_prog_" + uuid.uuid4().hex[:8]
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", o)
    return o


def _db(org):
    import auth
    db = auth.SessionLocal()
    al.scope(db, org)
    return db


def _ev(i=0, tpl="ehr:/claims/:id | claim", **kw):
    now = int(time.time() * 1000)
    e = {"staff_ref": "a" * 16, "role": "biller", "screen_template": tpl, "action_type": "view", "ts": now - 60_000 + i,
         "duration_ms": 0, "session_id": "b" * 16, "source_event_id": f"{i:016x}"}
    e.update(kw)
    return e


def _active(db, org, who="admin@x.test"):
    ob.start(db, org, who)
    ob.record_consent(db, org, who, "Pat Manager", "Practice manager", dt.date.today().isoformat(), "Signed consent, binder 3")
    ob.set_status(db, org, who, "activate")


# ── lifecycle and consent ─────────────────────────────────────────────────────────────────────────────────────

def test_a_period_cannot_go_active_without_consent(org):
    with _db(org) as db:
        p = ob.start(db, org, "admin@x.test", days=14)
        assert p.status == "pending_consent" and p.end_date == (dt.date.fromisoformat(p.start_date) + dt.timedelta(days=13)).isoformat()
        with pytest.raises(ob.ProgramError, match="consent"):
            ob.set_status(db, org, "admin@x.test", "activate")
        with pytest.raises(ob.ProgramError):
            ob.start(db, org, "admin@x.test")                       # one open period at a time


def test_consent_is_validated(org):
    with _db(org) as db:
        ob.start(db, org, "a@x.test")
        tomorrow = (dt.date.today() + dt.timedelta(days=2)).isoformat()
        for args in [("", "t", "2026-01-01", "d"), ("Pat", "Manager", tomorrow, "doc"), ("Pat", "Manager", "not a date", "doc"),
                     ("Pat <script>", "Manager", "2026-01-01", "doc")]:
            with pytest.raises(ob.ProgramError):
                ob.record_consent(db, org, "a@x.test", *args)


def test_a_real_clinic_also_needs_the_baa(org, monkeypatch):
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", "someone-else")      # this clinic is NOT in test mode
    with _db(org) as db:
        ob.start(db, org, "a@x.test")
        ob.record_consent(db, org, "a@x.test", "Pat Manager", "Practice manager", "2026-12-01", "Signed copy in the binder")
        with pytest.raises(ob.ProgramError, match="BAA"):
            ob.set_status(db, org, "a@x.test", "activate")
        ob.confirm_baa(db, org, "althais-admin")
        assert ob.set_status(db, org, "a@x.test", "activate").status == "active"


def test_illegal_transitions_are_refused(org):
    with _db(org) as db:
        _active(db, org)
        with pytest.raises(ob.ProgramError):
            ob.set_status(db, org, "a@x.test", "resume")            # not paused
        assert ob.set_status(db, org, "a@x.test", "pause").status == "paused"
        assert ob.set_status(db, org, "a@x.test", "resume").status == "active"
        assert ob.set_status(db, org, "a@x.test", "complete").status == "complete"
        assert ob.current(db, org) is None


def test_the_ops_observer_follows_the_period_and_labels_go_off(org):
    from opsintel import observe as oob
    with _db(org) as db:
        ob.start(db, org, "a@x.test")
        pol = oob.policy(db, org)
        assert pol.status == "paused" and oob.capture_of(pol)["labels"] is False and pol.healthcare_mode
        ob.record_consent(db, org, "a@x.test", "Pat Manager", "Manager", "2026-12-01", "binder")
        ob.set_status(db, org, "a@x.test", "activate")
        assert oob.policy(db, org).status == "active"
        ob.set_status(db, org, "a@x.test", "pause")
        assert oob.policy(db, org).status == "paused"


# ── storing events ─────────────────────────────────────────────────────────────────────────────────────────────

def test_nothing_is_stored_unless_the_period_is_active(org):
    with _db(org) as db:
        ob.start(db, org, "a@x.test")
        assert ob.store(db, org, "synthetic", [_ev(1)]) == {"stored": 0, "off": 1}
        assert not db.scalars(select(WorkflowEvent).where(WorkflowEvent.org_key == org)).all()


def test_clean_events_are_stored_once(org):
    with _db(org) as db:
        _active(db, org)
        r = ob.store(db, org, "synthetic", [_ev(1), _ev(2)])
        assert r["stored"] == 2
        assert ob.store(db, org, "synthetic", [_ev(1)])["duplicate"] == 1
        rows = db.scalars(select(WorkflowEvent).where(WorkflowEvent.org_key == org)).all()
        assert len(rows) == 2 and {r.screen_template for r in rows} == {"ehr:/claims/:id | claim"}


@pytest.mark.parametrize("tpl,reason", [
    ("ehr:/patients/doe-jane-123456", "phi_digits"),               # digits in a path
    ("ehr:/claims | DOE, JANE", "screen_template"),                # a name (capitals and a comma aren't a screen name)
    ("ehr:/claims | pat@x.com", "screen_template"),                # an email
    ("ehr:/claims | 12/01/1980", "screen_template"),               # a date
    ("ehr:/claims/:id?mrn=4417", "screen_template"),               # a query string
    ("ehr:/visits/mrn:44a | visit", "phi_mrn"),                    # an identifier label with a value
    ("ehr:/patients/dob-01 | patient", "phi_mrn"),
])
def test_phi_shaped_content_is_refused_counted_and_never_stored(org, monkeypatch, tpl, reason):
    sent = []
    import ops_alerts
    monkeypatch.setattr(ops_alerts, "notify", lambda kind, o="", error=None, detail="", now=None: sent.append((kind, detail)) or True)
    with _db(org) as db:
        _active(db, org)
        r = ob.store(db, org, "synthetic", [_ev(7, tpl=tpl)])
        assert r["stored"] == 0 and r["refused"] == 1
        rej = db.scalars(select(PhiRejection).where(PhiRejection.org_key == org)).all()
        assert [x.reason for x in rej] == [reason]
        assert not db.scalars(select(WorkflowEvent).where(WorkflowEvent.org_key == org)).all()
        assert sent and sent[0][0] == "program_phi_rejected"
        assert tpl not in sent[0][1] and "JANE" not in sent[0][1] and "4417" not in sent[0][1]     # counts only


def test_names_that_dont_look_like_names_collapse_to_x(org):
    with _db(org) as db:
        _active(db, org)
        r = ob.store(db, org, "synthetic", [_ev(11, tpl="ehr:/patients/jane-doe | patient chart"), _ev(12, tpl="ehr:/claims | jane doe")])
        assert r["stored"] == 2
        got = sorted(db.scalars(select(WorkflowEvent.screen_template).where(WorkflowEvent.org_key == org)))
        assert got == ["ehr:/claims", "ehr:/patients/:x | patient chart"]


def test_ordinary_screens_pass():
    now = int(time.time() * 1000)
    w = phi.vocabulary()
    for t in ("ehr:/patients/:id | patient", "ehr:/patients/:id/insurance | insurance", "ehr:/charges/:id/review | charge review",
              "clearinghouse:/claims/:id/submit | submit", "ehr:/schedule | schedule", "portal:/eligibility | eligibility check"):
        e = {k: v for k, v in _ev(1, tpl=phi.vocab_template(t, w)).items() if k != "source_event_id"}
        assert phi.check(e, now) == "" and e["screen_template"] == t, t


def test_shape_checks():
    now = int(time.time() * 1000)
    good = {k: v for k, v in _ev(1).items() if k != "source_event_id"}
    assert phi.check(good, now) == ""
    assert phi.check(dict(good, role="surgeon"), now) == "role"
    assert phi.check(dict(good, action_type="type_text"), now) == "action_type"
    assert phi.check(dict(good, staff_ref="Jane Doe"), now) == "staff_ref"
    assert phi.check(dict(good, ts=now - 30 * 86_400_000), now) == "ts"
    assert phi.check(dict(good, duration_ms=-1), now) == "duration"
    assert phi.check(dict(good, session_id="has space"), now) == "session"


def test_roles_apply_to_new_events(org):
    with _db(org) as db:
        _active(db, org)
        ob.set_role(db, org, "a@x.test", "a" * 16, "coder")
        ob.store(db, org, "synthetic", [_ev(3, role="unknown")])
        assert db.scalar(select(WorkflowEvent.role).where(WorkflowEvent.org_key == org)) == "coder"
        with pytest.raises(ob.ProgramError):
            ob.set_role(db, org, "a@x.test", "a" * 16, "surgeon")


def test_one_clinics_events_are_not_another_clinics(org, monkeypatch):
    other = "org_prog_" + uuid.uuid4().hex[:8]
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", f"{org}|{other}")
    with _db(org) as db:
        _active(db, org)
        ob.store(db, org, "synthetic", [_ev(5)])
    with _db(other) as db:
        assert ob.events(db, other) == []
        assert ob.current(db, other) is None


# ── the two observers' hooks ───────────────────────────────────────────────────────────────────────────────────

def test_ops_observer_events_arrive_minimal_and_without_labels(org):
    from opsintel import models as m, observe as oob
    with _db(org) as db:
        _active(db, org)
        oob.update_policy(db, org, {"sites": [{"match": "ehr.example.com", "app": "EHR"}]}, "a@x.test")
        inv, key = oob.create_invite(db, org, "Front desk Mac", "a@x.test", "https://app.althais.com")
        code = oob.parse_key(key)["c"]
        e, token = oob.enroll(db, org, code, "browser", "0.2.0")
        db.commit()
        now = dt.datetime.now(dt.timezone.utc)
        evs = [{"event_id": f"ev{i:08d}", "action": a, "ts": now.isoformat(), "url": "https://ehr.example.com/claims/884421/edit?mrn=55",
                "label": "Doe, Jane", "session_id": "s1", "duration_ms": 1200} for i, a in enumerate(["navigate", "click", "field_change"])]
        out = oob.ingest(db, org, e, evs)
        db.commit()
        assert out["accepted"] == 3
        assert all(r.label == "" for r in db.scalars(select(m.OpsObsEvent).where(m.OpsObsEvent.org_key == org)))   # labels off
        rows = db.scalars(select(WorkflowEvent).where(WorkflowEvent.org_key == org)).all()
        assert len(rows) == 3 and {r.screen_template for r in rows} == {"ehr:/claims/:id/edit"}
        assert {r.action_type for r in rows} == {"view", "click", "edit"} and {r.source for r in rows} == {"ops_obs"}
        blob = json.dumps([[r.staff_ref, r.session_id, r.screen_template] for r in rows])
        assert "Jane" not in blob and "884421" not in blob and "mrn" not in blob and "s1" not in blob


def test_clinic_observer_events_are_projected_and_checked(org):
    with _db(org) as db:
        _active(db, org)
        now = int(time.time() * 1000)
        evs = [{"type": "screen", "app": "EHR", "screen_sig": "ehr.example.com/claims/:x | claim worklist", "session_id": "c" * 32, "ts": now - 5000},
               {"type": "form_submit", "app": "EHR", "screen_sig": "ehr.example.com/claims/:x/edit | claim", "session_id": "c" * 32, "ts": now - 1000}]
        ob._clinic_hook(db, org, 42, evs)
        db.commit()
        rows = db.scalars(select(WorkflowEvent).where(WorkflowEvent.org_key == org).order_by(WorkflowEvent.ts)).all()
        assert [r.screen_template for r in rows] == ["ehr:/claims/:id | claim worklist", "ehr:/claims/:id/edit | claim"]
        assert [r.action_type for r in rows] == ["view", "submit"] and rows[0].staff_ref == ob._ref(org, "clinic", 42)


def test_a_failing_hook_never_breaks_ingestion(org):
    from opsintel import observe as oob

    def boom(*a, **k):
        raise RuntimeError("listener bug")
    oob.INGEST_HOOKS.append(boom)
    try:
        with _db(org) as db:
            oob.update_policy(db, org, {"sites": [{"match": "ehr.example.com", "app": "EHR"}]}, "a@x.test")
            inv, key = oob.create_invite(db, org, "x", "a@x.test", "https://app.althais.com")
            e, _ = oob.enroll(db, org, oob.parse_key(key)["c"], "browser", "0.2.0")
            out = oob.ingest(db, org, e, [{"event_id": "evboom0001", "action": "navigate", "ts": dt.datetime.now(dt.timezone.utc).isoformat(),
                                           "url": "https://ehr.example.com/x", "session_id": "s"}])
            assert out["accepted"] == 1
    finally:
        oob.INGEST_HOOKS.remove(boom)


def test_day1_assessment_runs_on_start_and_keeps_counts_only(org):
    import monitor
    from clinic_program import synthetic as sy
    files, _ = sy.claims(visits=120)
    with _db(org) as db:
        monitor.add_uploads(db, org, files)
        db.commit()
        p = ob.start(db, org, "a@x.test")
        d1 = json.loads(p.day1)
        assert d1["ran"] and d1["claims"] == 120 and d1["found"] >= 0
        assert "DOE" not in p.day1 and "S000" not in p.day1
