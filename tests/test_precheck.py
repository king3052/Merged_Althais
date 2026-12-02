"""Checking a batch of claims before it's sent (precheck.py)."""
import datetime as dt

from sqlalchemy import select

import lost_money as lm
import precheck as pc

DAY = dt.date(2026, 12, 5)


def _client(email, role="biller", org="Precheck Clinic"):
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


def _claims(files):
    ds = lm.Dataset()
    for n, d in files:
        ds.add(n, d)
    return ds.claims


def _run(files, today=DAY):
    import auth
    with auth.SessionLocal() as db:
        res = pc.check_claims(db, "Precheck Org", _claims(files), today=today)
    return {r["claim_id"]: r for r in res}, res


def test_the_sample_batch_catches_the_usual_mistakes():
    by, res = _run(pc.sample_batch(DAY))
    codes = lambda cid: {f["code"] for f in by[cid]["flags"]}    # noqa: E731
    assert "money_qw" in codes("PC1001")                           # Medicare strep test without QW
    assert "money_mod25" in codes("PC1002")                        # visit + laceration repair, no 25
    assert "money_no_drug" in codes("PC1003")                      # injection without the drug
    assert "duplicate" in codes("PC1005") and by["PC1005"]["worst"] == "error"
    assert "late_soon" in codes("PC1008")
    assert by["PC1010"]["worst"] in ("clean", "info") and by["PC1009"]["worst"] in ("clean", "info")
    assert res[0]["worst"] == "error"                              # rejections first
    s = pc.summary(res)
    assert s["claims"] == 10 and s["errors"] >= 1 and s["priced"] is False      # no payment files yet: nothing to price with


def test_with_payer_memory_the_batch_is_priced_once_per_code():
    import auth
    import demo_tour
    import money_checks
    with auth.SessionLocal() as db:
        money_checks.learn(db, "Precheck Priced", demo_tour.analysis_for(DAY))
        db.commit()
        res = pc.check_claims(db, "Precheck Priced", _claims(pc.sample_batch(DAY)), today=DAY)
    by = {r["claim_id"]: r for r in res}
    assert pc.summary(res)["priced"] and pc.summary(res)["at_stake"] > 0
    assert by["PC1001"]["at_stake"] <= by["PC1001"]["expected"]
    qw = [f for f in by["PC1001"]["flags"] if f["code"] in ("money_qw", "money_payer_pattern")]
    assert len(qw) >= 1 and by["PC1001"]["at_stake"] == max(f["dollars"] for f in qw)    # QW and the payer's pattern: one $16, not two
    assert by["PC1010"]["worst"] in ("clean", "info")             # QW present, no noise from chance denials


def test_rejections_before_review():
    text = lm.build_837([{"id": "X1", "payer": "AETNA", "ind": "CI", "dos": "2027-01-10", "lines": [("99213", [], 145.0, 1)]},
                         {"id": "X2", "payer": "AETNA", "ind": "CI", "dos": "2026-01-02", "lines": [("99213", [], 145.0, 1)]}])
    text = text.replace("NM1*IL*1*DOE*PAT****MI*MX1~", "NM1*IL*1*DOE*PAT****MI*~")
    by, _ = _run([("a.837", text.encode())])
    assert {"no_member", "future"} <= {f["code"] for f in by["X1"]["flags"]}
    assert "late" in {f["code"] for f in by["X2"]["flags"]}        # 337 days after the visit, commercial limit 180
    terms = lm.ClinicTerms(filing_days={"AETNA": 365})
    import auth
    with auth.SessionLocal() as db:
        r = {x["claim_id"]: x for x in pc.check_claims(db, "Precheck Org", _claims([("a.837", text.encode())]), terms, DAY)}
    assert "late" not in {f["code"] for f in r["X2"]["flags"]}      # the clinic's own limit wins


def test_charges_below_what_the_payer_pays_and_payer_patterns():
    import auth
    import money_checks
    a = lm.analyze(lm.sample_files(), today=dt.date(2026, 11, 1))
    with auth.SessionLocal() as db:
        money_checks.learn(db, "Precheck Memory", a)
        db.commit()
        text = lm.build_837([{"id": "L1", "payer": "AETNA", "ind": "CI", "dos": "2026-12-01", "lines": [("99213", [], 60.0, 1)]},
                             {"id": "L2", "payer": "MEDICARE PART B", "ind": "MB", "dos": "2026-12-01", "lines": [("87880", [], 45.0, 1)]}])
        res = {r["claim_id"]: r for r in pc.check_claims(db, "Precheck Memory", _claims([("a.837", text.encode())]), today=DAY)}
    low = [f for f in res["L1"]["flags"] if f["code"] == "low_charge"]
    assert low and low[0]["dollars"] > 20
    assert "money_payer_pattern" in {f["code"] for f in res["L2"]["flags"]}   # Medicare denied 87880 without QW in the files


def test_the_page_and_api_are_for_billers():
    from fastapi.testclient import TestClient
    import main
    anon = TestClient(main.app)
    assert anon.get("/precheck", follow_redirects=False).status_code == 303
    assert anon.post("/api/precheck/sample").status_code == 401
    assert _client("pre-viewer@example.com", role="viewer").post("/api/precheck/sample").status_code == 403
    c = _client("pre-biller@example.com")
    assert "Check before sending" in c.get("/precheck").text
    assert c.get("/precheck", headers={"sec-fetch-dest": "document"}, follow_redirects=False).headers["location"] == "/v4/revenue/precheck"
    j = c.post("/api/precheck/sample").json()
    assert j["summary"]["claims"] == 10 and j["results"]
    up = c.post("/api/precheck", files=[("files", ("b.837", pc.sample_batch()[0][1], "text/plain"))]).json()
    assert up["summary"]["claims"] == 10
    bad = c.post("/api/precheck", files=[("files", ("p.835", lm.sample_files()[1][1], "text/plain"))])
    assert bad.status_code == 400 and "837" in bad.json()["error"]
    csv = c.post("/api/precheck/csv", json=j["results"]).text
    assert csv.startswith("claim,payer") and "CPT" in csv
