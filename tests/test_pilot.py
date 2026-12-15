"""pilot.py: the readiness checklist reads real state and changes nothing."""


def _client(role="admin", org="Pilot Clinic"):
    from fastapi.testclient import TestClient
    from sqlalchemy import select
    import auth
    import main
    email = f"pilot-{role}-{org.replace(' ', '').lower()}@example.com"
    with auth.SessionLocal() as db:
        if not db.scalar(select(auth.User).where(auth.User.email == email)):
            db.add(auth.User(email=email, password_hash=auth.hash_password("violet maple harbor 42"), full_name="Pat Test",
                             organization=org, role=role, claims_submitted=0, onboarding_complete=1, active=1, email_verified=1))
            db.commit()
    c = TestClient(main.app)
    c.post("/login", data={"email": email, "password": "violet maple harbor 42"})
    return c


def test_admins_only():
    assert _client(role="biller").get("/api/pilot").status_code == 403
    assert _client(role="biller").get("/pilot").status_code == 403


def test_a_new_clinic_is_not_ready_and_the_steps_follow_its_state():
    c = _client()
    r = c.get("/api/pilot").json()
    keys = [s["key"] for s in r["steps"]]
    for k in ("baa", "live", "assessment", "extension", "af_records", "af_pages", "obs_on", "obs_consent", "obs_device", "obs_data",
              "trials", "claimmd_test", "ai_baa"):
        assert k in keys, k
    assert r["ready"] is False and r["next"]["key"] == "baa"
    assert next(s for s in r["steps"] if s["key"] == "trials")["required"] is False
    # autofill: a page setup counts
    c.put("/api/autofill/profile", json={"host": "emr.example.com", "fields": {"first_name": {"tag": "input", "id": "f"}}})
    assert next(s for s in c.get("/api/pilot").json()["steps"] if s["key"] == "af_pages")["done"] is True
    page = c.get("/pilot").text
    assert "Pilot readiness" in page and "required steps done" in page
