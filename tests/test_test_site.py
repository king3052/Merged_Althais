"""test.althais.com (TEST_SITE=1): banner on every page, no indexing, every clinic in test mode. Production: none of it."""
import importlib

from fastapi.testclient import TestClient


def test_test_site_marks_pages_and_forces_test_mode(monkeypatch):
    import agent_loop as al
    import clearinghouse as chx
    import main
    c = TestClient(main.app)
    assert "TEST SITE" not in c.get("/login").text and "x-robots-tag" not in c.get("/login").headers
    assert chx.environment_for("Some Real Clinic") == "production" and not al.is_sandbox("Some Real Clinic")
    monkeypatch.setenv("TEST_SITE", "1")
    r = c.get("/login")
    assert r.status_code == 200 and "TEST SITE" in r.text and r.text.rstrip().endswith("</html>")
    assert r.headers["x-robots-tag"] == "noindex, nofollow" and int(r.headers["content-length"]) == len(r.content)
    assert "TEST SITE" not in c.get("/api/health").text
    assert c.get("/robots.txt").text.startswith("User-agent: *\nDisallow: /")
    assert chx.environment_for("Some Real Clinic") == "sandbox" and al.is_sandbox("Some Real Clinic")
    assert type(chx.connector_for("Some Real Clinic")).__name__ == "Sandbox"


def test_test_site_keeps_every_cookie(monkeypatch):
    import main
    from fastapi.responses import HTMLResponse
    if not any(getattr(r, "path", "") == "/__two_cookies" for r in main.app.routes):
        @main.app.get("/__two_cookies")
        def _two():
            r = HTMLResponse("<html><body>x</body></html>")
            r.set_cookie("a", "1")
            r.set_cookie("b", "2")
            return r
    monkeypatch.setenv("TEST_SITE", "1")
    r = TestClient(main.app).get("/__two_cookies")
    assert r.cookies.get("a") == "1" and r.cookies.get("b") == "2" and "TEST SITE" in r.text
