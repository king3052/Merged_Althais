"""The Clinic Revenue Assessment (assessment.py): verified dollars kept apart from estimates, the share link shows the
summary only, and every clinic sees only its own assessments."""
import datetime as dt
import re

import pytest

import assessment as A
import lost_money as lm

TODAY = dt.date(2026, 11, 1)


@pytest.fixture(scope="module")
def doc():
    return A.sample(TODAY)


def test_section_a_is_only_verified_findings_and_adds_up(doc):
    a = lm.analyze(lm.sample_files(), today=TODAY)
    verified = sum(f.dollars for f in a.findings if f.counted and f.confidence in ("high", "medium")
                   and f.category in {"denial", "no_response", "missed", "underpaid"})
    sa = doc["section_a"]
    assert sa["recoverable_now"] == pytest.approx(verified, abs=0.01)
    assert sa["recoverable_now"] == pytest.approx(sum(o["dollars_now"] for o in sa["opportunities"]), abs=0.01)
    assert {o["kind"] for o in sa["opportunities"]} <= {"preventable_denial", "unanswered_claim", "missed_charge", "underpayment"}
    assert all(o["how_we_know"] and o["action"] for o in sa["opportunities"])
    # undercoding is never a verified dollar
    assert "levels" not in {o["category"] for o in sa["opportunities"]}
    assert doc["chart_review"]["clinic_wide"] and doc["chart_review"]["share_level3"] > doc["chart_review"]["benchmark_level3"]


def test_per_year_is_a_separate_number_never_a_sum(doc):
    sa = doc["section_a"]
    assert sa["per_year"] == round(sa["recoverable_now"] * 365 / doc["period"]["days"])
    assert "total" not in sa


def test_section_b_is_labelled_estimate_with_its_arithmetic(doc):
    b = doc["section_b"]
    assert b["label"] == "Estimate" and b["counts"]["visits"] == 240
    elig = next(i for i in b["items"] if i["kind"] == "eligibility")
    assert elig["hours_per_week"] == round(240 * 5 / 60 / (90 / 7), 1)
    assert "240 visits × 5 min" in elig["arithmetic"]
    assert b["hours_per_week"] == pytest.approx(sum(i["hours_per_week"] for i in b["items"]), abs=0.15)


def test_assumptions_are_editable_and_clamped(doc):
    d2 = A.with_assumptions(doc, {"eligibility_minutes": 10, "hourly_cost": "9999", "denial_minutes": "abc"})
    a = d2["section_b"]["assumptions"]
    assert a["eligibility_minutes"] == 10 and a["hourly_cost"] == 200 and a["denial_minutes"] == A.DEFAULTS["denial_minutes"]
    assert d2["section_b"]["hours_per_week"] > doc["section_b"]["hours_per_week"]
    assert d2["section_a"] == doc["section_a"]          # editing estimates never moves verified dollars


def test_shared_view_has_no_claims_codes_or_providers(doc):
    full, shared = A.render(doc, "full", 1), A.render(doc, "shared")
    assert "UC000" in full and "Example claims" in full
    for leak in ("UC000", "ICN", "Example claims", "Riya", "1111111", "CARC", "Recalculate"):
        assert leak not in shared, leak
    assert not re.search(r"\b(99\d{3}|[0-9]{4}[0-9F]|[A-Z]\d{4})\b", re.sub(r"<[^>]+>", " ", shared).replace("2026", "").replace("2027", ""))
    assert "Estimate" in shared and "Not counted" in shared and "Made-up data" in shared


def test_nothing_to_assess_is_an_error():
    with pytest.raises(ValueError):
        A.from_files([("a.txt", b"hello")])


# ── in the app ──
def _signed_in(role, org="Assessment Clinic", email=None):
    from fastapi.testclient import TestClient
    from sqlalchemy import select
    import auth
    import main
    email = email or f"assess-{role}-{org.split()[0].lower()}@example.com"
    with auth.SessionLocal() as db:
        if not db.scalar(select(auth.User).where(auth.User.email == email)):
            db.add(auth.User(email=email, password_hash=auth.hash_password("violet maple harbor 42"), full_name="Pat Test",
                             organization=org, role=role, claims_submitted=0, onboarding_complete=1, active=1, email_verified=1))
            db.commit()
    c = TestClient(main.app)
    c.post("/login", data={"email": email, "password": "violet maple harbor 42"})
    return c


def test_routes_need_a_biller():
    from fastapi.testclient import TestClient
    import main
    anon = TestClient(main.app)
    assert anon.post("/api/assessment/sample").status_code == 401
    assert anon.get("/assessment", follow_redirects=False).status_code in (302, 303)
    assert _signed_in("viewer").post("/api/assessment/sample").status_code == 403


def test_build_view_share_revoke_and_tenancy():
    c = _signed_in("biller")
    era = lm.sample_files()
    r = c.post("/api/assessment", data={"clinic": "Test UC", "data_basis": "synthetic"},
               files=[("files", (n, b)) for n, b in era])
    assert r.status_code == 200, r.text
    aid = r.json()["id"]
    page = c.get(f"/assessment/{aid}")
    assert page.status_code == 200 and "Verified, recoverable now" in page.text and "no-store" in page.headers["cache-control"]
    assert c.post(f"/api/assessment/{aid}/assumptions", json={"eligibility_minutes": 8}).json()["section_b"]["assumptions"]["eligibility_minutes"] == 8
    link = c.post(f"/api/assessment/{aid}/share").json()["url"]
    token = link.rsplit("/", 1)[-1]
    from fastapi.testclient import TestClient
    import main
    anon = TestClient(main.app)
    shared = anon.get(f"/a/{token}")
    assert shared.status_code == 200 and "Test UC" in shared.text and "Example claims" not in shared.text
    # another clinic can't open it
    other = _signed_in("biller", org="Other Clinic")
    assert other.get(f"/api/assessment/{aid}").status_code == 404
    assert other.post(f"/api/assessment/{aid}/share").status_code == 404
    # bad data basis, and revoking
    assert c.post("/api/assessment", data={"data_basis": "whatever"}, files=[("files", era[0])]).status_code == 400
    assert c.delete(f"/api/assessment/{aid}/share").json()["revoked"] == 1
    assert anon.get(f"/a/{token}").status_code == 404
    assert anon.get("/a/not-a-token").status_code == 404


def test_public_sample_is_the_summary():
    from fastapi.testclient import TestClient
    import main
    r = TestClient(main.app).get("/sample-assessment")
    assert r.status_code == 200 and "Made-up data" in r.text and "Example claims" not in r.text


def test_denial_causes_group_by_reason_and_rank_by_dollars(doc):
    D = doc["denial_causes"]
    assert D["denied_claims"] == doc["section_b"]["counts"]["denied_claims"]
    titles = [c["title"] for c in D["causes"]]
    assert titles[0] == "Modifiers and bundling" and "Prior authorization" in titles
    assert [c["dollars"] for c in D["causes"]] == sorted((c["dollars"] for c in D["causes"]), reverse=True)
    assert abs(sum(c["share"] for c in D["causes"]) - 1) < 0.01
    assert all(c["fix"] and c["clusters"] and c["clusters"][0]["prevent"] for c in D["causes"])
    # a diagnosis, not money found
    assert doc["section_a"]["recoverable_now"] == pytest.approx(sum(o["dollars_now"] for o in doc["section_a"]["opportunities"]))


def test_cause_mapping():
    assert A._cause_of("197") == "auth" and A._cause_of("31") == "eligibility" and A._cause_of("22") == "cob"
    assert A._cause_of("4") == "bundle" and A._cause_of("97") == "bundle" and A._cause_of("29") == "timely"
    assert A._cause_of("ZZ9") == "other"


def test_denial_patterns_with_codes_only_in_the_full_view(doc):
    full, shared = A.render(doc, "full", 1), A.render(doc, "shared")
    assert "Why your claims get denied" in full and "Why your claims get denied" in shared
    assert "Biggest patterns" in full and "Biggest patterns" not in shared


def test_the_sample_never_goes_stale():
    """About the same dollars on any day (holidays move a little), and no countdown that has already passed."""
    base = A.sample(TODAY)["section_a"]["recoverable_now"]
    for day in (dt.date(2026, 12, 28), dt.date(2027, 6, 15)):
        s = A.sample(day)
        assert abs(s["section_a"]["recoverable_now"] - base) < 0.1 * base
        dates = [dt.date.fromisoformat(x) for x in re.findall(r"'deadline': '(\d{4}-\d\d-\d\d)'", str(s["section_a"]))]
        assert dates and min(dates) > day
