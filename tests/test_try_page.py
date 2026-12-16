"""Start here (/try): the test site's one-click demo clinic. Only where nothing can be real."""
from tests.test_autofill import _client


def test_demo_clinic_only_on_the_test_site_or_in_test_mode():
    c = _client(role="admin", org="Real Looking Clinic")
    st = c.get("/api/try/status").json()
    assert st["allowed"] is False and st["mining"]["steps"] == 0
    r = c.post("/api/try/load")
    assert r.status_code == 403 and "test site" in r.json()["error"]
    assert "Try the Althais MVP" in c.get("/try").text


def test_load_the_demo_clinic_twice_and_see_every_part(monkeypatch):
    monkeypatch.setenv("TEST_SITE", "1")
    c = _client(role="admin", org="Start Here Clinic")
    assert c.post("/api/try/load", headers={}).status_code == 200
    r = c.post("/api/try/load").json()                      # pressing it again replaces, never doubles
    st = r["status"]
    assert r["trials"]["protocol"] == "EXM-401-302" and r["trials"]["patients"] == 120 and r["autofill"]["records"] == 120
    assert st["mining"]["steps"] > 1000 and st["trials"]["patients"] == 120 and len(st["trials"]["protocols"]) == 1
    assert st["autofill"]["demo"] and st["autofill"]["sets"].count("Demo clinic patients (made up)") == 1
    # trials: the uploaded protocol is listed first, on the clinic's panel, names shown and marked made up
    s = c.get("/api/trials/summary?panel=clinic").json()
    assert s["panel"]["patients"] == 120 and s["panel"]["basis"] == "synthetic"
    first = s["programs"][0]
    assert first["id"] == "EXM-401-302" and first["own"] and first["counts"]["eligible"] > 0
    rows = c.get("/api/trials/screen/EXM-401-302?panel=clinic").json()
    some = next(iter(rows["patient_info"].values()))
    assert some["name"] and some["made_up"] is True
    # autofill and task mining see each other
    assert any(x["fieldType"] == "member_id" for x in c.get("/api/autofill/suggestions").json()["fields"])
    # the test site's nav gets Start here; the page sits in the app frame
    assert '"test_site": true' in c.get("/ops").text and c.get("/v4/start", follow_redirects=False).headers["location"] == "/ops#start"


def test_only_admins_load_it(monkeypatch):
    monkeypatch.setenv("TEST_SITE", "1")
    c = _client(role="biller", org="Start Here Billers")
    assert c.post("/api/try/load").status_code == 403


def test_live_site_nav_has_no_start_here():
    c = _client(role="admin", org="Live Nav Clinic")
    assert '"test_site": false' in c.get("/ops").text
