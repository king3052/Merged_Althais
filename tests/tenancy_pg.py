"""Run by test_tenancy.py in its own process, with DATABASE_URL on a real Postgres as an ordinary user: the whole app, and code that
forgets to filter by clinic on purpose. Prints OK at the end."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.update(SECRET_KEY="test-secret-key-for-unit-tests-only", ADMIN_PASSWORD="x", GROQ_API_KEY="x", BILLING_JOBS_DISABLED="1", OPS_ENGINE_DISABLED="1",
                  CPT_NOTICE_ENFORCE="0", MFA_ENFORCE="0", OPS_CHAT_MODEL="off", SENSOR_WATCH_DISABLED="1")
from fastapi import Depends  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

import auth  # noqa: E402
import main  # noqa: E402
import tenancy  # noqa: E402

PW = "violet maple harbor 42"
assert tenancy.status()["ok"] is True and tenancy.status()["tables"] > 120, tenancy.status()


# three ways to get it wrong: no filter with the request's session, no filter with a session of its own, and nobody signed in
@main.app.get("/zz/forgot")
def forgot(user=Depends(auth.require_user), db=Depends(auth.get_db)):
    with auth.SessionLocal() as other:
        return [sorted(p.mrn for p in s.scalars(select(auth.OrgPatient))) for s in (db, other)]


@main.app.get("/zz/nobody")
def nobody(db=Depends(auth.get_db)):
    return sorted(p.mrn for p in db.scalars(select(auth.OrgPatient)))


@main.app.post("/zz/write")
def write_elsewhere(user=Depends(auth.require_user), db=Depends(auth.get_db)):
    db.add(auth.OrgPatient(org_key="org_mesa_clinic", mrn="PLANTED", name="X", data="{}"))
    db.commit()


def join(org, email):
    c = TestClient(main.app, raise_server_exceptions=False)
    r = c.post("/register", data={"email": email, "password": PW, "full_name": "Pat Test", "organization": org})
    return c, r


def add(c, mrn):
    r = c.post("/api/patients", json={"mrn": mrn, "name": "Test, " + mrn, "dob": "1980-01-01"})
    assert r.status_code == 200, r.text


a, r = join("Mesa Clinic", "a@example.com"); assert r.status_code == 200, r.text
b, r = join("Pecos Clinic", "b@example.com"); assert r.status_code == 200, r.text
solo, r = join("", "mesa@clinic.example"); assert r.status_code == 200, r.text
solo2, r = join("", "other@clinic.example"); assert r.status_code == 200, r.text
add(a, "A1"); add(b, "B1"); add(solo, "S1")
assert a.get("/zz/forgot").json() == [["A1"], ["A1"]]
assert b.get("/zz/forgot").json() == [["B1"], ["B1"]]
assert solo.get("/zz/forgot").json() == [["S1"], ["S1"]] and solo2.get("/zz/forgot").json() == [[], []]
assert TestClient(main.app).get("/zz/nobody").json() == []
assert b.post("/zz/write").status_code == 500                       # a row for another clinic is refused by the database
with auth.SessionLocal() as db:                                     # outside a request: jobs see every clinic
    assert {p.mrn for p in db.scalars(select(auth.OrgPatient))} == {"A1", "B1", "S1"}

# sign in again (a session that starts with nobody), and name a clinic: the account's rows come along
again = TestClient(main.app)
assert again.post("/login", data={"email": "a@example.com", "password": PW}).status_code == 200 and again.get("/zz/forgot").json()[0] == ["A1"]
assert solo.post("/api/clinic/name", json={"name": "mesa-clinic"}).status_code == 409
assert solo.post("/api/clinic/name", json={"name": "Solo Clinic"}).status_code == 200 and solo.get("/zz/forgot").json()[0] == ["S1"]

# an admin renames a clinic: its patients come along, its access log still verifies, and the old name starts empty
import audit  # noqa: E402
audit.drain()
import agent_loop as al  # noqa: E402
with al.tenant("Mesa Clinic") as db:
    al.audit(db, "Mesa Clinic", "t", "test")
    db.commit()
adm = TestClient(main.app)
assert adm.post("/admin/login", data={"username": auth.ADMIN_USERNAME, "password": "x"}).status_code == 200
r = adm.put("/api/admin/clinics/Mesa%20Clinic/name", json={"name": "Mesa Verde Clinic"})
assert r.status_code == 200, r.text
assert a.get("/zz/forgot").json() == [["A1"], ["A1"]] and [p["mrn"] for p in a.get("/api/patients").json()] == ["A1"]
v = a.get("/api/access-log/verify").json()
assert v["checked"] > 0 and v["altered_count"] == 0, v
with al.tenant("Mesa Verde Clinic") as db:
    assert al.verify_audit(db, "Mesa Verde Clinic")["ok"]
n, r = join("Mesa Clinic", "new@example.com")
assert r.status_code == 200 and n.get("/zz/forgot").json() == [[], []]

# two clinics that got in with clashing names before names were checked: the later one is locked until it's renamed, and gets nothing of the first's
with auth.SessionLocal() as db:
    db.add(auth.User(email="clash@example.com", password_hash=auth.hash_password(PW), full_name="C", organization="Pecos Clinic.", role="admin", claims_submitted=0,
                     onboarding_complete=1, active=1, email_verified=1))
    db.commit()
tenancy.check(auth.engine)
assert tenancy.status()["locked"] == {"Pecos Clinic.": "Pecos Clinic"}
c = TestClient(main.app)
r = c.post("/login", data={"email": "clash@example.com", "password": PW})
assert r.status_code == 503 and "too close" in r.json()["error"], r.text
assert b.get("/zz/forgot").json()[0] == ["B1"]
m = adm.get("/api/admin/monitor?fresh=1").json()
assert any(x["org"] == "Pecos Clinic." and x["level"] == "bad" for x in m["attention"])
r = adm.put("/api/admin/clinics/Pecos%20Clinic./name", json={"name": "Pecos West"})
assert r.status_code == 200, r.text
assert c.post("/login", data={"email": "clash@example.com", "password": PW}).status_code == 200 and c.get("/zz/forgot").json() == [[], []]
assert b.get("/zz/forgot").json()[0] == ["B1"]

# rows earlier versions filed under a shared key: moved when one owner is certain, hidden when not
with auth.SessionLocal() as db:
    db.add(auth.User(email="old@legacy.example", password_hash=auth.hash_password(PW), full_name="O", organization="", role="admin", claims_submitted=0,
                     onboarding_complete=1, active=1, email_verified=1))
    db.add(auth.OrgPatient(org_key="org_old_legacy_example", mrn="L1", name="L", data="{}"))
    db.add(auth.OrgPatient(org_key="org_default", mrn="L2", name="L", data="{}"))
    db.commit()
db = tenancy.system_session(); got = tenancy.adopt_legacy(db); db.close()
assert got["moved"] == 1 and got["unclaimed"] == 1, got
o = TestClient(main.app); o.post("/login", data={"email": "old@legacy.example", "password": PW})
assert o.get("/zz/forgot").json()[0] == ["L1"]

# the version before this one, still serving during a deploy or after a rollback: it never says who it is, and still sees its clinics
with auth.engine.connect() as raw:
    assert raw.execute(text("SELECT count(*) FROM org_patients")).scalar() == 5

# Althais's own shared rows and old rows with no clinic never set off the alarm
with auth.SessionLocal() as db:
    db.add(auth.OrgSettings(org_key="__network__", category="x", data="{}")); db.add(auth.OrgSettings(org_key="", category="x", data="{}")); db.commit()
assert tenancy.check(auth.engine)["ok"] is True

# the rules stop holding on a live server: real clinics are locked, the test clinic and Althais's admins aren't, and it heals itself
os.environ.update(K_SERVICE="althais", BILLING_SANDBOX_ORGS="Pecos West")
with auth.engine.begin() as raw:
    raw.execute(text("ALTER TABLE org_patients DISABLE ROW LEVEL SECURITY"))
assert tenancy.check(auth.engine)["ok"] is False
r = b.get("/api/patients")
assert r.status_code == 503 and "Nothing is lost" in r.json()["error"], r.text
r = b.get("/ops", headers={"accept": "text/html"})
assert r.status_code == 503 and "Althais is paused" in r.text
assert b.get("/logout").status_code == 200
assert c.get("/api/patients").status_code == 200
h = TestClient(main.app).get("/api/health"); assert h.status_code == 200 and h.json()["clinics_separate"] is False
assert "aren't kept separate" in adm.get("/api/admin/monitor?fresh=1").json()["attention"][0]["text"]
assert tenancy.enable(auth.engine) == [] and tenancy.check(auth.engine)["ok"] is True
b2 = TestClient(main.app); assert b2.post("/login", data={"email": "b@example.com", "password": PW}).status_code == 200
assert b2.get("/zz/forgot").json()[0] == ["B1"]
print("OK")
