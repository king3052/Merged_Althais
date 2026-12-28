"""Email through Resend: failures are recorded, and admins can see whether the From domain is verified and send a test."""
import auth
import clinic_data


class _R:
    def __init__(self, code, body=None, text=""):
        self.status_code, self._b, self.text = code, body or {}, text

    def json(self):
        return self._b


def _admin():
    from fastapi.testclient import TestClient
    import main
    main.app.dependency_overrides[auth.require_admin] = lambda: True
    return TestClient(main.app)


def test_send_records_resends_answer(monkeypatch):
    import requests
    monkeypatch.setattr(auth, "RESEND_API_KEY", "re_test")
    monkeypatch.setattr(requests, "post", lambda *a, **k: _R(403, text='{"message":"The app.althais.com domain is not verified."}'))
    assert auth.send_email("a@example.com", "s", "<p>x</p>") is False
    assert auth.LAST_EMAIL["status"] == 403 and "not verified" in auth.LAST_EMAIL["error"]
    seen = {}
    monkeypatch.setattr(requests, "post", lambda url, json, **k: seen.update(json) or _R(200))
    assert auth.send_email("a@example.com", "s", "<p>x</p>") is True and auth.LAST_EMAIL["ok"] is True
    assert seen["from"] == f"Althais <{auth.FROM_EMAIL}>"
    monkeypatch.setattr(auth, "RESEND_API_KEY", "")
    assert auth.send_email("a@example.com", "s", "x") is False and "isn't set" in auth.LAST_EMAIL["error"]


def test_admin_email_status_names_an_unverified_from_domain(monkeypatch):
    import main
    import requests
    c = _admin()
    try:
        monkeypatch.setattr(auth, "RESEND_API_KEY", "")
        assert "isn't set" in c.get("/api/admin/email").json()["problem"]
        monkeypatch.setattr(auth, "RESEND_API_KEY", "re_test")
        monkeypatch.setattr(auth, "FROM_EMAIL", "noreply@app.althais.com")
        monkeypatch.setattr(requests, "get", lambda *a, **k: _R(200, {"data": [{"name": "althais.com", "status": "verified"}]}))
        j = c.get("/api/admin/email").json()
        assert j["fromDomainVerified"] is False and "app.althais.com isn't a domain" in j["problem"] and "re_test" not in str(j)
        monkeypatch.setattr(auth, "FROM_EMAIL", "noreply@althais.com")
        j = c.get("/api/admin/email").json()
        assert j["fromDomainVerified"] is True and j["problem"] == ""
        monkeypatch.setattr(requests, "post", lambda *a, **k: _R(200))
        t = c.post("/api/admin/email/test", json={"to": "me@example.com"}).json()
        assert t["ok"] is True and t["to"] == "me@example.com"
        assert c.post("/api/admin/email/test", json={}).status_code == 400
    finally:
        main.app.dependency_overrides.clear()


def test_email_admin_routes_are_admin_only():
    from fastapi.testclient import TestClient
    import main
    c = TestClient(main.app)
    assert c.get("/api/admin/email").status_code in (401, 403)
    assert c.post("/api/admin/email/test", json={"to": "x@example.com"}).status_code in (401, 403)


def test_the_built_in_sender_is_at_the_domain_verified_in_resend():
    import os
    import subprocess
    import sys
    env = {k: v for k, v in os.environ.items() if k != "EMAIL_FROM"}
    r = subprocess.run([sys.executable, "-c", "import auth; print(auth.FROM_EMAIL)"], env=env, capture_output=True, text=True, check=True)
    assert r.stdout.strip().splitlines()[-1] == "noreply@althais.com"
