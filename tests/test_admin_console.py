"""The admin console (/admin, admin_console.py): the new page, the classic one, and the Pilot page's data."""
import os

from fastapi.testclient import TestClient

from tests.test_autofill import _client


def _admin():
    import main
    c = TestClient(main.app)
    assert c.post("/admin/login", data={"username": os.environ.get("ADMIN_USERNAME", "admin"), "password": os.environ["ADMIN_PASSWORD"]}).json()["ok"]
    return c


def test_admin_pages_need_the_admin_sign_in():
    import main
    c = TestClient(main.app)
    for path in ("/admin", "/admin/classic"):
        r = c.get(path, follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"] == "/admin/login"
    assert c.get("/api/admin/pilot").status_code == 401
    # a clinic's own admin is not an Althais admin
    assert _client(role="admin", org="Not Althais Clinic").get("/api/admin/pilot").status_code == 401


def test_new_console_and_classic():
    a = _admin()
    page = a.get("/admin").text
    assert "Althais admin" in page and "cdn.tailwindcss.com" not in page and "/api/admin/pilot" in page
    assert "admin_dashboard" not in page and "Organizations" in a.get("/admin/classic").text


def test_pilot_clinics_side_by_side(monkeypatch):
    monkeypatch.setenv("TEST_SITE", "1")
    one = _client(role="admin", org="Pilot Alpha Clinic")
    assert one.post("/api/try/load").status_code == 200
    _client(role="provider", org="Pilot Beta Clinic")
    a = _admin()
    s = a.put("/api/admin/settings", json={"pilot_orgs": ["Pilot Alpha Clinic", "Pilot Beta Clinic", "Nobody Clinic"]}).json()
    assert s["pilot_orgs"] == ["Pilot Alpha Clinic", "Pilot Beta Clinic", "Nobody Clinic"]
    p = a.get("/api/admin/pilot").json()
    alpha, beta, nobody = p["clinics"]
    assert alpha["readiness"]["required"] >= 10 and alpha["readiness"]["next"]["key"] == "baa"
    assert alpha["usage"]["trials"]["patients"] == 120 and alpha["usage"]["mining"]["steps"] > 1000
    assert beta["people"] == 1 and beta["usage"]["trials"]["patients"] == 0
    assert nobody["error"].startswith("No accounts")
    # bad values are ignored, and the change is in the audit log
    assert a.put("/api/admin/settings", json={"pilot_orgs": "Pilot Alpha Clinic"}).json()["pilot_orgs"] == s["pilot_orgs"]
    assert a.put("/api/admin/settings", json={"pilot_orgs": ["Pilot Alpha Clinic"]}).json()["pilot_orgs"] == ["Pilot Alpha Clinic"]
    assert any(r["target"] == "pilot_orgs" for r in a.get("/api/admin/audit-log").json())
    a.put("/api/admin/settings", json={"pilot_orgs": []})
