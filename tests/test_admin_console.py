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
    assert c.get("/api/admin/users").status_code == 401
    # a clinic's own admin is not an Althais admin
    assert _client(role="admin", org="Not Althais Clinic").get("/api/admin/users").status_code == 401


def test_new_console_and_classic():
    a = _admin()
    page = a.get("/admin").text
    assert "Althais admin" in page and "cdn.tailwindcss.com" not in page and "/api/admin/encryption" in page and "/api/admin/pilot" not in page
    assert "admin_dashboard" not in page and "Organizations" in a.get("/admin/classic").text


def test_join_althais_page_is_the_public_signup_again():
    """/pilot is the public "Join Althais" form (footer, menu, About, Contact): open to anyone, never a login page."""
    import main
    r = TestClient(main.app).get("/pilot", follow_redirects=False)
    assert r.status_code == 200 and "login" not in r.headers.get("location", "")


def test_old_pilot_readiness_link_lands_on_settings():
    c = _client(role="admin", org="Old Pilot Link Clinic")
    r = c.get("/v4/settings/pilot", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/v4/settings"
