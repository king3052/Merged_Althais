"""The 60-second demo (/tour), loading the made-up clinic into an account, and the shareable sample report (no CPT codes)."""
import datetime as dt
import re

from sqlalchemy import func, select

import demo_tour as dtour
import lost_money as lm

DAY = dt.date(2026, 12, 5)


def _client(email, role="biller", org="Tour Clinic"):
    from fastapi.testclient import TestClient
    import auth
    import main
    with auth.SessionLocal() as s:
        if not s.scalar(select(auth.User).where(auth.User.email == email)):
            s.add(auth.User(email=email, password_hash=auth.hash_password("violet maple harbor 42"), full_name="Pat Test", organization=org,
                            role=role, claims_submitted=0, onboarding_complete=1, active=1, email_verified=1))
            s.commit()
    c = TestClient(main.app)
    c.post("/login", data={"email": email, "password": "violet maple harbor 42"})
    return c


def test_the_default_sample_is_unchanged():
    # the original sample (tests and /admin/lost-money/sample) keeps its 240 visits from July 1
    a = lm.analyze(lm.sample_files(), today=dt.date(2026, 11, 1))
    s = a.summary()
    assert s["visits"] == 240 and s["period"]["start"] == "2026-07-01"


def test_the_demo_clinic_is_recent_and_its_deadlines_are_ahead():
    f = dtour.facts(DAY)
    assert f["visits"] == dtour.VISITS
    end = dt.date.fromisoformat(f["period"]["end"])
    assert DAY - dt.timedelta(days=40) <= end <= DAY - dt.timedelta(days=30)
    a = dtour.analysis_for(DAY)
    assert all(r.date <= DAY.isoformat() for r in a.remits)                 # no payment from the future
    first = dtour._soonest(a)
    assert len(first) == 4 and all(x.days_left >= 0 and x.dollars >= 75 for x in first)
    assert f["found"] > 10000 and f["rules"]
    assert dtour.facts(DAY + dt.timedelta(days=30))["period"]["end"] > f["period"]["end"]    # it moves with the calendar


def test_the_shared_summary_has_no_cpt_codes():
    page = dtour.summary_html(DAY)
    text = re.sub(r"<[^>]+>", " ", page)
    for code in dtour.PLAIN:
        assert code not in text, code
    import html
    assert html.escape(dtour.MADE_UP) in page and "Sample" in page
    assert "Rapid strep test" in page or "Office visit" in page
    assert not re.search(r"\b25\b|59/XU|\bQW\b", text)
    assert dtour._plain("99214 denied — Patient not identified") == "denied — Patient not identified"


def test_sample_report_is_public():
    from fastapi.testclient import TestClient
    import main
    r = TestClient(main.app).get("/sample-report")
    assert r.status_code == 200 and "Lost Money Report" in r.text and "99213" not in r.text


def test_tour_is_for_billers_and_shows_the_four_steps():
    from fastapi.testclient import TestClient
    import main
    assert TestClient(main.app).get("/tour", follow_redirects=False).status_code == 303
    assert _client("tour-viewer@example.com", role="viewer").get("/tour").status_code == 403
    c = _client("tour-biller@example.com", org="Tour Clinic A")
    page = c.get("/tour").text
    for step in ("Money found", "Fix this first", "It learns each payer", "Check before sending"):
        assert step in page
    assert "Load the sample clinic" in page and "TESTPATIENT" in page
    assert c.get("/tour/report").status_code == 200


def test_loading_the_sample_fills_recovery_once_and_never_a_real_clinic():
    import auth
    import recovery
    c = _client("tour-loader@example.com", org="Tour Clinic B")
    r = c.post("/api/tour/load")
    assert r.status_code == 200 and r.json()["created"] > 100
    assert c.post("/api/tour/load").json()["created"] == 0                # loading again refreshes, doesn't double
    assert "Sample clinic loaded" in c.get("/tour").text

    real = _client("tour-real@example.com", org="Tour Clinic C")
    import billing_activation as ba
    with auth.SessionLocal() as db:
        org = ba.org_of(db.scalar(select(auth.User).where(auth.User.email == "tour-real@example.com")))
        db.add(recovery.RecoveryCase(org_key=org, dedupe="x", category="denial", kind="appeal", claim_id="R1", created_by="x",
                                     status="OPEN", history="[]", recovered=0.0, basis_date=""))
        db.commit()
    r = real.post("/api/tour/load")
    assert r.status_code == 409 and "real Recovery items" in r.json()["error"]
    assert "Real clinic account" in real.get("/tour").text
    with auth.SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(recovery.RecoveryCase).where(recovery.RecoveryCase.org_key == org)) == 1
