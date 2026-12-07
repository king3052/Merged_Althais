"""The teammates layer (teammates.py): roster statuses read from real rows, one "Needs a yes" list across Agent review and
the ops engine, and a morning brief with no patient data that goes only to the clinic's own people, once a day."""
import uuid

import pytest
from sqlalchemy import select

import agent_loop as al
import teammates as tm
from tests.test_ops_claims_channel import _connect, _db, _supervised, clinic_files


@pytest.fixture(autouse=True, scope="module")
def _schema():
    import main  # noqa: F401
    from opsintel import migrations
    migrations.migrate()


def _user(email, org_name, role="admin"):
    import auth
    import billing_activation as ba
    with auth.SessionLocal() as s:
        s.add(auth.User(email=email, password_hash=auth.hash_password("violet maple harbor 42"), full_name="Pat Test", organization=org_name,
                        role=role, claims_submitted=0, onboarding_complete=1, active=1, email_verified=1))
        s.commit()
        return ba.org_of(s.scalar(select(auth.User).where(auth.User.email == email)))


def _client(email):
    from fastapi.testclient import TestClient
    import main
    c = TestClient(main.app)
    c.post("/login", data={"email": email, "password": "violet maple harbor 42"})
    return c


@pytest.fixture
def clinic(monkeypatch):
    tag = uuid.uuid4().hex[:6]
    admin = f"admin-{tag}@example.test"
    org = _user(admin, f"Team Clinic {tag}")
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", org)
    with _db(org) as db:
        al.on_upload(db, org, admin, clinic_files())        # the agents' own sweep proposes corrected claims
    _connect(org)
    _supervised(org)
    return org, admin


def test_roster_and_needs_yes_read_real_rows(clinic):
    org, admin = clinic
    with _db(org) as db:
        team = {t["key"]: t for t in tm.roster(db, org)}
        assert team["denials"]["status"] == "Needs a yes" and team["denials"]["needs_yes"] >= 3
        assert team["presend"]["learned_checks"] == 1 and team["presend"]["status"] in ("Idle", "Working")
        items = tm.needs_yes(db, org)
        props = [x for x in items if x["kind"] == "proposal"]
        assert len(props) == team["denials"]["needs_yes"] and all(x["where"] == "/agent-review" for x in props)
        flat = repr(items).upper()
        assert "TESTPATIENT" not in flat and "MEMBER" not in flat


def test_brief_has_counts_not_patients_and_posts_once(clinic, monkeypatch):
    org, admin = clinic
    sent = []
    import auth
    monkeypatch.setattr(auth, "send_email", lambda to, subject, html, **k: sent.append((to, subject, html)) or True)
    with _db(org) as db:
        b = tm.brief(db, org)
        assert b["needs_yes"] >= 3 and any("need" in x for x in b["lines"])
        with pytest.raises(ValueError):
            tm.set_recipients(db, org, ["stranger@elsewhere.test"], admin)      # only this clinic's own people
        tm.set_recipients(db, org, [admin], admin)
        r1 = tm.send_brief(db, org)
        r2 = tm.send_brief(db, org)
    assert r1["sent"] == 1 and not r1["already"] and r2["already"] and len(sent) == 1
    to, subject, html = sent[0]
    assert to == admin and "waiting for a yes" in subject and "patient details" in html
    from opsintel import models as m
    with _db(org) as db:
        msgs = db.scalars(select(m.OpsChatMessage).where(m.OpsChatMessage.org_key == org, m.OpsChatMessage.kind == "brief")).all()
        assert len(msgs) == 1


def test_http(clinic):
    org, admin = clinic
    c = _client(admin)
    assert c.get("/api/team").json()["team"][0]["name"] == "Denials"
    ny = c.get("/api/team/needs-yes").json()
    assert ny["count"] >= 3 and ny["dollars"] > 0
    assert c.put("/api/team/brief", json={"to": ["x@elsewhere.test"]}).status_code == 400
    assert c.put("/api/team/brief", json={"to": [admin]}).json()["morningBrief"]["to"] == [admin]
    biller = f"biller-{uuid.uuid4().hex[:6]}@example.test"
    import auth
    with auth.SessionLocal() as s:
        u = s.scalar(select(auth.User).where(auth.User.email == admin))
        s.add(auth.User(email=biller, password_hash=auth.hash_password("violet maple harbor 42"), full_name="B", organization=u.organization,
                        role="biller", claims_submitted=0, onboarding_complete=1, active=1, email_verified=1))
        s.commit()
    b = _client(biller)
    assert b.get("/api/team/needs-yes").status_code == 200
    assert b.put("/api/team/brief", json={"to": [biller]}).status_code == 403      # admins pick recipients


def test_extension_check_carries_teammate_cards(clinic):
    org, admin = clinic
    c = _client(admin)
    tok = c.post("/api/extension/token").json()["token"]
    h = {"Authorization": "Bearer " + tok}
    r = c.post("/api/extension/check", headers=h, json={"claim": {"claim_id": "B1", "payer": "AETNA", "cpt": ["99214", "12002"], "icd": ["S51.812A"],
                                                                   "dos": "11/20/2026"}}).json()
    cards = r["teammates"]
    who = {x["teammate"] for x in cards}
    assert "Denials" in who and "Pre-send" in who
    d = next(x for x in cards if x["teammate"] == "Denials")
    assert "waiting for your yes" in d["title"] and "modifier 25" in d["text"] and d["link"].endswith("/agent-review")
    p = next(x for x in cards if x["teammate"] == "Pre-send")
    assert p["tone"] == "error" and "pre-send agent" in p["text"]
    # a screen claim with modifier 25 on the visit: nothing learned applies
    r2 = c.post("/api/extension/check", headers=h, json={"claim": {"claim_id": "", "payer": "AETNA", "cpt": ["99214", "12002"], "modifiers": ["25"],
                                                                    "line_mods": [{"code": "99214", "mod": "25"}], "icd": ["S51.812A"]}}).json()
    assert not [x for x in r2["teammates"] if x["teammate"] == "Pre-send"]
    assert "TESTPATIENT" not in repr(r).upper()


def test_demo_gives_every_teammate_work_and_only_in_test_mode(monkeypatch):
    tag = uuid.uuid4().hex[:6]
    admin = f"demo-{tag}@example.test"
    org = _user(admin, f"Demo Clinic {tag}")
    c = _client(admin)
    assert c.post("/api/team/demo").status_code == 403          # a real clinic can't be reset
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", org)
    r = c.post("/api/team/demo").json()
    team = {t["key"]: t for t in r["team"]}
    assert team["denials"]["status"] == "Needs a yes" and team["denials"]["needs_yes"] >= 4
    assert team["presend"]["learned_checks"] >= 1
    assert team["followup"]["claims_unanswered"] == 2
    r2 = c.post("/api/team/demo").json()                         # repeatable: the same state again
    assert {t["key"]: t["needs_yes"] for t in r2["team"]} == {t["key"]: t["needs_yes"] for t in r["team"]}
