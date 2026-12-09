"""TEMPORARY: remove with opsintel/ops_console.py. The Ops Console (beta) is admin-only and hidden unless
OPS_CONSOLE_ENABLED=1."""
import pytest
from sqlalchemy import select


def _client(email, role):
    from fastapi.testclient import TestClient
    import auth
    import main
    with auth.SessionLocal() as s:
        if not s.scalar(select(auth.User).where(auth.User.email == email)):
            s.add(auth.User(email=email, password_hash=auth.hash_password("violet maple harbor 42"), full_name="Pat Test",
                            organization="Console Synthetic Clinic", role=role, claims_submitted=0, onboarding_complete=1, active=1, email_verified=1))
            s.commit()
    c = TestClient(main.app)
    c.post("/login", data={"email": email, "password": "violet maple harbor 42"})
    return c


@pytest.fixture(scope="module")
def people():
    return {r: _client(f"console-{r}@example.test", r) for r in ("admin", "biller", "viewer")}


def test_hidden_when_disabled(people, monkeypatch):
    monkeypatch.delenv("OPS_CONSOLE_ENABLED", raising=False)
    admin = people["admin"]
    assert admin.get("/api/ops/console").status_code == 404
    page = admin.get("/ops").text
    assert "console.js" not in page and "Ops Console" not in page
    monkeypatch.setenv("OPS_CONSOLE_ENABLED", "0")
    assert admin.get("/api/ops/console").status_code == 404


def test_admin_only_when_enabled(people, monkeypatch):
    monkeypatch.setenv("OPS_CONSOLE_ENABLED", "1")
    monkeypatch.delenv("OPS_AGENTS_DASHBOARD_URL", raising=False)
    r = people["admin"].get("/api/ops/console")
    assert r.status_code == 200 and r.json() == {"url": "http://localhost:5173"}
    assert 'src="/static/ops/console.js' in people["admin"].get("/ops").text
    for role in ("biller", "viewer"):
        assert people[role].get("/api/ops/console").status_code == 403
    assert "console.js" not in people["biller"].get("/ops").text
    from fastapi.testclient import TestClient
    import main
    assert TestClient(main.app).get("/api/ops/console").status_code == 401        # not signed in


def test_url_from_env(people, monkeypatch):
    monkeypatch.setenv("OPS_CONSOLE_ENABLED", "1")
    monkeypatch.setenv("OPS_AGENTS_DASHBOARD_URL", "https://ops.example.test/")
    assert people["admin"].get("/api/ops/console").json()["url"] == "https://ops.example.test"
