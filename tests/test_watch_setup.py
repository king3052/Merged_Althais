"""Setting a real clinic up to be watched (guide.py, admin_page.py), and what Althais does by itself afterwards (upkeep.py)."""
import datetime as dt
import json
import uuid

import pytest
from sqlalchemy import select

import agent_loop as al
import auth
from clinic_program import guide, mining, observation, synthetic, upkeep
from clinic_program.models import WorkflowEvent
from opsintel import observe as ob
from tests.test_agent_loop import _client, _org

HOST = {"host": "app.example.test"}


@pytest.fixture()
def clinic(monkeypatch):
    monkeypatch.delenv("BILLING_SANDBOX_ORGS", raising=False)
    tag = uuid.uuid4().hex[:6]
    email = f"own-{tag}@example.test"
    c = _client(email, f"Watched Clinic {tag}", "admin")
    return c, _org(email), tag


def _admin():
    from fastapi.testclient import TestClient
    import main
    c = TestClient(main.app)
    return c


def _start(c, org, baa=True):
    today = dt.datetime.utcnow().date()
    assert c.post("/api/program/period", json={"days": 14, "start_date": (today - dt.timedelta(days=1)).isoformat()}).status_code == 200
    assert c.post("/api/program/period/consent", json={"signer": "Dana Reyes", "title": "Owner", "date": today.isoformat(), "document": "Shared drive"}).status_code == 200
    if baa:
        with al.tenant(org) as db:
            observation.confirm_baa(db, org, "althais-admin")


def _join(c, name="Maria Lopez", role="front_desk"):
    link = c.post("/api/program/setup/people", json={"people": [{"name": name, "role": role}]}, headers=HOST).json()["people"][0]
    r = c.post("/api/observe/enroll", json={"key": link["link"].split("#")[1], "consent": True, "client": "browser", "version": "0.1.0"})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}, link


def test_each_step_unlocks_the_next_and_nothing_starts_without_consent_and_the_agreement(clinic):
    c, org, _ = clinic
    nxt = lambda: c.get("/api/program/setup").json()["next"]
    assert nxt() == "start"
    _start(c, org, baa=False)
    assert nxt() == "baa" and c.post("/api/program/period/activate").status_code == 400
    with al.tenant(org) as db:
        observation.confirm_baa(db, org, "althais-admin")
    assert nxt() == "sites"
    r = c.post("/api/program/setup/sites", json={"sites": [{"match": "https://app.some-ehr.com/patients/jane-doe?id=9", "app": "Our EHR"}]})
    assert r.json()["sites"] == [{"match": "app.some-ehr.com", "app": "Our EHR"}]                # a pasted patient link is cut to the site
    assert c.post("/api/program/setup/sites", json={"sites": [{"match": "our ehr", "app": "x"}]}).status_code == 400
    assert nxt() == "people"
    _join(c)
    assert nxt() == "watching" and c.post("/api/program/period/activate").status_code == 200 and nxt() == ""


def test_an_invited_person_joins_with_their_role_and_their_link_works_once(clinic):
    c, org, _ = clinic
    _start(c, org)
    c.post("/api/program/setup/sites", json={"sites": [{"match": "app.some-ehr.com", "app": "Our EHR"}]})
    first = c.post("/api/program/setup/people", json={"people": [{"name": "Maria Lopez", "role": "front_desk"}]}, headers=HOST).json()["people"][0]
    assert "/observer#ALT1." in first["link"] and first["link"] in first["message"] and "Maria" in first["message"]
    h, link = _join(c)                                                                          # a second link replaces the first
    assert c.post("/api/observe/enroll", json={"key": first["link"].split("#")[1], "consent": True}).status_code == 400
    assert c.post("/api/observe/enroll", json={"key": link["link"].split("#")[1], "consent": True}).status_code == 400
    p = c.get("/api/program/setup").json()
    assert [(x["name"], x["role"], x["state"], x["old"]) for x in p["people"]] == [("Maria Lopez", "front_desk", "joined", True)] and p["invited"] == []
    assert c.post("/api/program/setup/people", json={"people": [{"name": "Tom", "role": "boss"}]}).status_code == 400
    assert c.post("/api/program/setup/people", json={"people": []}).status_code == 400


def test_the_staff_list_offers_who_is_at_this_clinic_and_not_who_already_has_a_link(clinic):
    import staff_onboarding as so
    c, org, tag = clinic
    pick = lambda: [(p["name"], p["role"]) for p in c.get("/api/program/setup").json()["staff"]]
    with auth.SessionLocal() as db:
        me = db.scalar(select(auth.User).where(auth.User.organization == org))
        me.full_name = "Ana Owner"
        for i, (n, role, o, on) in enumerate([("Bo Desk", "front_desk", org, 1), ("Cy Same", "provider", org, 1), ("Cy Same", "viewer", org, 1),
                                              ("Gone Person", "biller", org, 0), ("Other Clinic", "biller", org + " West", 1)]):
            db.add(auth.User(email=f"s{i}-{tag}@example.test", password_hash="x", full_name=n, organization=o, role=role, claims_submitted=0, onboarding_complete=1, active=on, email_verified=1))
        db.commit()
    with al.tenant(org) as db:
        row, doc = so.load_staff(db, org)
        doc["people"] += [{"id": "p1", "name": "Dee Nurse", "role": "Nurse"}, {"id": "p2", "name": "bo desk", "role": "Front Desk"}]
        so.save_staff(db, org, row, doc)
        db.commit()
    assert pick() == [("Ana Owner", "manager"), ("Bo Desk", "front_desk"), (f"Cy Same (s1-{tag}@example.test)", "clinician"),
                      (f"Cy Same (s2-{tag}@example.test)", "other"), ("Dee Nurse", "clinician")]
    _start(c, org)
    c.post("/api/program/setup/people", json={"people": [{"name": "Bo Desk", "role": "front_desk"}]}, headers=HOST)
    assert "Bo Desk" not in [n for n, _ in pick()]
    biller = _client(f"bill-{tag}@example.test", org, "biller")
    assert biller.get("/api/program/setup").status_code == 403


def test_job_titles_become_roles():
    got = {t: guide._job(t) for t in ("Front Desk", "Medical Assistant", "NP / PA", "Biller", "Practice Manager", "Volunteer", "Patient Coordinator", "Certified Coder")}
    assert got == {"Front Desk": "front_desk", "Medical Assistant": "clinician", "NP / PA": "clinician", "Biller": "biller", "Practice Manager": "manager",
                   "Volunteer": "other", "Patient Coordinator": "other", "Certified Coder": "coder"}


def test_a_screen_is_named_from_a_fixed_list_and_the_heading_itself_is_never_kept(clinic):
    c, org, _ = clinic
    _start(c, org)
    c.post("/api/program/setup/sites", json={"sites": [{"match": "app.some-ehr.com", "app": "Our EHR"}]})
    h, _ = _join(c)
    c.post("/api/program/period/activate")
    now = dt.datetime.utcnow()
    evs = [{"event_id": f"e{i:08d}", "ts": (now - dt.timedelta(minutes=9 - i)).isoformat() + "Z", "action": "navigate", "url": "https://app.some-ehr.com/", "source": "browser", "meta": {"screen": s}}
           for i, s in enumerate(["Insurance for Doe, Jane", "Schedule", "Jane Doe", "xx"])]
    assert c.post("/api/observe/events", json={"events": evs}, headers=h).json()["accepted"] == 4
    with al.tenant(org) as db:
        got = [e["screen_template"] for e in observation.events(db, org)]
        from opsintel import models as om
        raw = json.dumps([[str(getattr(x, k.name)) for k in x.__table__.columns] for x in db.scalars(select(om.OpsObsEvent).where(om.OpsObsEvent.org_key == org))])
    assert got == ["our-ehr:/ | insurance", "our-ehr:/ | schedule", "our-ehr:/", "our-ehr:/"]
    assert "jane" not in raw.lower() and "doe" not in raw.lower()


@pytest.mark.parametrize("text,name", [("Insurance: Doe, Jane", "insurance"), ("Prior Authorization Queue", "prior authorization"), ("Check-In", "check-in"), ("Jane Chartwell", ""), ("Visitation", ""), ("", "")])
def test_screen_names(text, name):
    assert ob.hc_screen(text) == name


def test_the_extension_has_the_same_list():
    import pathlib
    import subprocess
    root = pathlib.Path(ob.__file__).resolve().parent.parent
    js = "require('./extension-observe/redact.js');const R=globalThis.AlthaisRedact;console.log(JSON.stringify(%s.map(R.screen)))" % json.dumps(["Insurance: Doe, Jane", "Jane Chartwell", *ob.HC_SCREENS])
    out = json.loads(subprocess.run(["node", "-e", js], cwd=root, capture_output=True, text=True, check=True).stdout)
    assert out == [ob.hc_screen(x) for x in ["Insurance: Doe, Jane", "Jane Chartwell", *ob.HC_SCREENS]] and out[1] == ""


def test_watching_cannot_be_switched_on_around_the_period(clinic):
    c, org, _ = clinic
    _start(c, org, baa=False)
    r = c.put("/api/ops/observe/policy", json={"status": "active"})
    assert r.status_code == 400 and "period" in r.json()["error"]


def test_a_period_ends_on_its_last_day_after_one_more_discovery_and_old_steps_go(clinic):
    c, org, _ = clinic
    _start(c, org)
    c.post("/api/program/setup/sites", json={"sites": [{"match": "app.some-ehr.com", "app": "Our EHR"}]})
    c.post("/api/program/period/activate")
    with al.tenant(org) as db:
        p = observation.current(db, org)
        for i, e in enumerate(synthetic.office_workflow(days=3, end=dt.date.today() - dt.timedelta(days=1))):
            db.add(WorkflowEvent(org_key=org, period_id=p.id, source="t", source_event_id=f"{i:016x}", **{k: e[k] for k in ("staff_ref", "role", "screen_template", "action_type", "ts", "duration_ms", "session_id")}))
        db.commit()
        assert upkeep.one(db, org) == ["discovery"] and upkeep.one(db, org) == []                 # once a night, not every hour
        last = dt.date.fromisoformat(p.end_date)
        assert "completed" not in upkeep.one(db, org, dt.datetime.combine(last + dt.timedelta(days=1), dt.time(4)))     # 10 pm in Texas on the last day
        assert "completed" in upkeep.one(db, org, dt.datetime.combine(last + dt.timedelta(days=1), dt.time(11)))
        assert observation.latest(db, org).status == "complete" and ob.policy(db, org).status == "paused"
        assert upkeep.one(db, org, dt.datetime.utcnow() + dt.timedelta(days=120)) == ["purged"]
        assert observation.events(db, org) == []


def test_steps_sent_late_by_an_offline_laptop_still_set_off_the_nightly_run(clinic):
    c, org, _ = clinic
    _start(c, org)
    c.post("/api/program/setup/sites", json={"sites": [{"match": "app.some-ehr.com", "app": "Our EHR"}]})
    c.post("/api/program/period/activate")
    with al.tenant(org) as db:
        pid = observation.current(db, org).id

        def add(day, tag):
            for i, e in enumerate(synthetic.office_workflow(days=1, end=day)):
                db.add(WorkflowEvent(org_key=org, period_id=pid, source=tag, source_event_id=f"{i:016x}", **{k: e[k] for k in ("staff_ref", "role", "screen_template", "action_type", "ts", "duration_ms", "session_id")}))
            db.commit()
        add(dt.date.today() - dt.timedelta(days=2), "a")
        assert upkeep.one(db, org) == ["discovery"]
        add(dt.date.today() - dt.timedelta(days=1), "b")                                          # happened before the last run, arrived after it
        assert upkeep.one(db, org, dt.datetime.utcnow() + dt.timedelta(hours=21)) == ["discovery"]


def test_working_days_follow_the_clinic_not_utc():
    evs = synthetic.office_workflow(days=5)
    late = [dict(e, ts=e["ts"] + 9 * 3_600_000) for e in evs]                                     # an evening clinic: every shift crosses midnight UTC
    assert mining.observed_days(evs) == mining.observed_days(late) == 5
    assert mining.observed_days(evs).month == pytest.approx(21.7)
    sat = [dict(e, ts=e["ts"] + 86_400_000 * d) for e in evs[:200] for d in range(7)]
    assert mining.observed_days(sat).month == pytest.approx(30.4, abs=0.1)


def test_only_althais_confirms_the_agreement_and_sees_every_clinic(clinic, monkeypatch):
    c, org, _ = clinic
    _start(c, org, baa=False)
    assert c.get("/api/admin/watching").status_code == 401 and c.post("/api/admin/watching/baa", json={"org": org}).status_code == 401
    monkeypatch.setattr(auth, "current_admin", lambda r: True)
    row = next(x for x in c.get("/api/admin/watching").json()["clinics"] if x["org"] == org)
    assert "waiting for you" in row["next"] and row["baa"] is False
    assert c.post("/api/admin/watching/baa", json={"org": "Nobody"}).status_code == 404
    assert c.post("/api/admin/watching/baa", json={"org": org}).status_code == 200
    assert next(x for x in c.get("/api/admin/watching").json()["clinics"] if x["org"] == org)["baa"] is True
    assert c.get("/admin/watching", follow_redirects=False).headers["location"] == "/admin#overview"


def test_what_staff_need_is_public_and_carries_no_secret():
    a = _admin()
    assert a.get("/observer").status_code == 200 and "Load unpacked" in a.get("/observer").text
    assert a.get("/observer/consent").status_code == 200
    z = a.get("/observer/althais-observer.zip")
    assert z.status_code == 200 and z.headers["content-type"] == "application/zip"


def test_approving_nonsense_is_refused_not_a_crash(clinic):
    c, _, _ = clinic
    for ids in ("zz", None, ["x"], {}):
        assert c.post("/api/program/ehr-jobs/approve", json={"ids": ids}).status_code == 400


def test_the_guide_never_shows_staff_names_to_someone_who_is_not_an_admin(clinic):
    c, org, tag = clinic
    _start(c, org)
    _join(c, name="Maria Lopez")
    b = _client(f"b-{tag}@example.test", f"Watched Clinic {tag}", "biller")
    assert b.get("/api/program/setup").status_code == 403 and "Maria" not in b.get("/api/program").text and "Maria" not in b.get("/api/ops/observe").text
    assert guide.recognised("a:/ | insurance") and guide.recognised("a:/patients/:id") and not guide.recognised("a:/:x/:id")
