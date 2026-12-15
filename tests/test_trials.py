"""trials.py (the eligibility rules) and trials_page.py (the dashboard and its API). Made-up patients and studies only."""
import json
import os

import pytest

import trials as T

STUDY = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "ctgov_study.json")))


def P(**kw):
    base = dict(id="X1", age=55, sex="F", conditions=[], meds=[], labs={}, facts={})
    base.update(kw)
    return T.Patient(**base)


T2D = T.example("DEMO-T2D-01")


def test_examples_are_valid_and_the_cohort_is_stable():
    for p in T.EXAMPLES:
        assert T.validate(p) == [], p["id"]
    a, b = T.cohort(), T.cohort()
    assert [x.to_dict() for x in a] == [x.to_dict() for x in b] and len(a) == 300


def test_eligible_not_eligible_and_review():
    ok = P(conditions=["E11.9"], meds=["metformin"], labs={"a1c": 8.2, "bmi": 31, "egfr": 80}, facts={"pregnant": False})
    assert T.evaluate(T2D, ok)["status"] == "eligible"
    assert T.evaluate(T2D, P(**{**ok.to_dict(), "labs": {"a1c": 11.2, "bmi": 31, "egfr": 80}}))["status"] == "not_eligible"
    no_egfr = T.evaluate(T2D, P(**{**ok.to_dict(), "labs": {"a1c": 8.2, "bmi": 31}}))
    assert no_egfr["status"] == "review" and no_egfr["unknown"] == ["eGFR < 30 (excluded)"]
    on_insulin = T.evaluate(T2D, P(**{**ok.to_dict(), "meds": ["metformin", "insulin glargine"]}))
    assert on_insulin["status"] == "not_eligible" and "Not on insulin" in on_insulin["failed"]
    ckd4 = T.evaluate(T2D, P(**{**ok.to_dict(), "labs": {"a1c": 8.2, "bmi": 31, "egfr": 22}}))
    assert "eGFR < 30 (excluded)" in ckd4["failed"]


def test_exclusions_on_missing_diagnoses_pass_but_missing_labs_and_facts_dont():
    ok = P(conditions=["E11.9"], labs={"a1c": 8.2, "bmi": 31, "egfr": 80}, facts={})
    r = T.evaluate(T2D, ok)
    assert r["status"] == "review" and r["unknown"] == ["Not pregnant or breastfeeding"]
    man = P(sex="M", conditions=["E11.9"], labs={"a1c": 8.2, "bmi": 31, "egfr": 80}, facts={"pregnant": False})
    assert T.evaluate(T2D, man)["status"] == "eligible"


def test_any_and_all_nested():
    w = T.example("DEMO-MED-WEIGHT")
    base = dict(age=40, facts={"pregnant": False})
    assert T.evaluate(w, P(labs={"bmi": 31}, **base))["status"] == "eligible"
    assert T.evaluate(w, P(labs={"bmi": 28}, conditions=["I10"], **base))["status"] == "eligible"
    assert T.evaluate(w, P(labs={"bmi": 28}, **base))["status"] == "not_eligible"
    assert T.evaluate(w, P(labs={}, **base))["status"] == "review"


def test_medicine_program_interactions_and_symptom_window():
    c = T.example("DEMO-MED-COVID")
    p = dict(age=62, conditions=["U07.1"], labs={"egfr": 70})
    assert T.evaluate(c, P(facts={"symptom_days": 3}, **p))["status"] == "eligible"
    assert T.evaluate(c, P(facts={"symptom_days": 7}, **p))["status"] == "not_eligible"
    assert T.evaluate(c, P(facts={"symptom_days": 2}, meds=["amiodarone"], **p))["failed"] == ["Not on a medicine with a serious interaction"]
    young = dict(p, age=30, conditions=["U07.1"])
    assert T.evaluate(c, P(facts={"symptom_days": 2}, **young))["status"] == "not_eligible"      # no risk factor


def test_funnel_and_counts_add_up():
    pts = T.cohort()
    s = T.screen(T2D, pts)
    assert sum(s["counts"].values()) == 300 and s["funnel"][0]["remaining"] == 300
    rem = [f["remaining"] for f in s["funnel"]]
    assert rem == sorted(rem, reverse=True)
    assert rem[-1] == s["counts"]["eligible"] + s["counts"]["review"]


def test_read_line_patterns():
    r = T.read_line("* HbA1c between 7.0% and 10.5% (both inclusive)", "inclusion", "i1")
    assert (r["type"], r["lab"], r["min"], r["max"]) == ("lab", "a1c", 7.0, 10.5)
    r = T.read_line("* eGFR < 30 mL/min/1.73 m2", "exclusion", "e1")
    assert r["type"] == "lab" and r["lab"] == "egfr" and r["max"] < 30 and "min" not in r
    assert T.read_line("Body mass index (BMI) >= 25.0 kg/m2", "inclusion", "i2")["min"] == 25.0
    assert T.read_line("* Female who is pregnant or breastfeeding", "exclusion", "e2")["fact"] == "pregnant"
    assert T.read_line("History of chronic or acute pancreatitis", "exclusion", "e3")["codes"][0] == "K85"
    assert T.read_line("* Diagnosed with type 2 diabetes at least 180 days before screening", "inclusion", "i3")["type"] == "condition"
    # anything ambiguous stays for a person
    assert T.read_line("Treatment with any medication for diabetes other than metformin within 90 days", "exclusion", "e4")["type"] == "text"
    assert T.read_line("Any condition that in the investigator's opinion would interfere", "exclusion", "e5")["type"] == "text"


def test_from_ctgov():
    prog = T.from_ctgov(STUDY)
    assert prog["id"] == "NCT09999901" and prog["phase"] == "PHASE3" and T.validate(prog) == []
    kinds = [(c["side"], c["type"]) for c in prog["criteria"]]
    assert kinds[0] == ("inclusion", "age") and ("exclusion", "fact") in kinds and ("exclusion", "lab") in kinds
    assert sum(1 for c in prog["criteria"] if c["type"] == "age") == 1        # the structured age, not twice
    texts = [c for c in prog["criteria"] if c["type"] == "text"]
    assert len(texts) == 1 and "other than metformin" in texts[0]["source"]
    s = T.screen(prog, T.cohort())
    assert s["counts"]["eligible"] == 0 and s["counts"]["review"] > 0          # the text criterion keeps everyone in review


def test_fetch_ctgov_rejects_bad_ids():
    with pytest.raises(ValueError):
        T.fetch_ctgov("12345; rm -rf")


def test_model_structuring_only_sees_protocol_text_and_is_checked():
    prog = T.from_ctgov(STUDY)
    seen = []

    def backend(prompt):
        seen.append(prompt)
        return json.dumps({"rules": [{"index": 0, "type": "med", "names": ["insulin", "glipizide"]},
                                     {"index": 0, "type": "lab", "lab": "made_up_lab", "min": 1}]})
    out = T.structure_lines_with_model(prog["criteria"], backend)
    assert "P0001" not in seen[0] and "other than metformin" in seen[0]
    new = [c for c in out if c.get("auto")]
    assert len(new) == 1 and new[0]["type"] == "med" and new[0]["side"] == "exclusion" and "auto-read" in new[0]["label"]


def test_csv_upload_refuses_identifiers():
    good = "id,age,sex,conditions,meds,a1c,egfr,bmi,pregnant\nA1,60,M,E11.9;I10,metformin,8.1,75,31,no\n"
    pts = T.from_csv(good)
    assert pts[0].conditions == ["E11.9", "I10"] and pts[0].labs["a1c"] == 8.1 and pts[0].facts["pregnant"] is False
    with pytest.raises(ValueError, match="identifying"):
        T.from_csv("id,name,dob,age\nA1,Jane Doe,1960-01-01,60\n")
    with pytest.raises(ValueError, match="a1c"):
        T.from_csv("id,age,a1c\nA1,60,high\n")


# ── the app ──
def _client(role="provider", org="Trial Clinic", email=None):
    from fastapi.testclient import TestClient
    from sqlalchemy import select
    import auth
    import main
    email = email or f"trials-{role}-{org.replace(' ', '').lower()}@example.com"
    with auth.SessionLocal() as db:
        if not db.scalar(select(auth.User).where(auth.User.email == email)):
            db.add(auth.User(email=email, password_hash=auth.hash_password("violet maple harbor 42"), full_name="Pat Test",
                             organization=org, role=role, claims_submitted=0, onboarding_complete=1, active=1, email_verified=1))
            db.commit()
    c = TestClient(main.app)
    c.post("/login", data={"email": email, "password": "violet maple harbor 42"})
    return c


def test_page_and_api_access():
    from fastapi.testclient import TestClient
    import main
    anon = TestClient(main.app)
    assert anon.get("/api/trials/summary").status_code == 401
    assert anon.get("/trials", follow_redirects=False).status_code in (302, 303)
    assert _client("viewer").get("/api/trials/summary").status_code == 403
    c = _client()
    assert "Trial and medicine eligibility" in c.get("/trials").text
    s = c.get("/api/trials/summary").json()
    assert s["panel"]["patients"] == 300 and len(s["programs"]) == len(T.EXAMPLES)
    sc = c.get("/api/trials/screen/DEMO-T2D-01").json()
    assert sum(sc["counts"].values()) == 300 and sc["patient_info"]["P0001"]["age"]
    csv_text = c.get("/api/trials/export/DEMO-T2D-01.csv").text
    assert csv_text.startswith("patient_id,age,sex,status") and "not eligible" not in csv_text


def test_import_upload_and_clinic_isolation():
    c = _client(org="Trial Clinic A")
    r = c.post("/api/trials/import", json={"study": STUDY})
    assert r.status_code == 200 and r.json()["review"] == 1
    assert c.post("/api/trials/import", json={"nct": "bad id"}).status_code == 400
    assert any(p["id"] == "NCT09999901" and p["own"] for p in c.get("/api/trials/programs").json())
    other = _client(org="Trial Clinic B")
    assert all(p["id"] != "NCT09999901" for p in other.get("/api/trials/programs").json())
    assert other.get("/api/trials/screen/NCT09999901").status_code == 404
    # patients
    csv_ok = "id,age,sex,conditions,meds,a1c,egfr,bmi,pregnant\nA1,60,M,E11.9,metformin,8.1,75,31,no\nA2,50,F,I10,,,80,24,no\n"
    assert c.post("/api/trials/patients", files={"file": ("p.csv", csv_ok)}, data={"basis": "real"}).status_code == 400
    assert c.post("/api/trials/patients", files={"file": ("p.csv", "id,name,age\n1,Jo,5\n")}).status_code == 400
    assert c.post("/api/trials/patients", files={"file": ("p.csv", csv_ok)}, data={"basis": "de_identified"}).json()["patients"] == 2
    sc = c.get("/api/trials/screen/DEMO-T2D-01?panel=clinic").json()
    assert sc["panel"]["patients"] == 2 and sc["counts"]["eligible"] == 1
    assert other.get("/api/trials/screen/DEMO-T2D-01?panel=clinic").status_code == 404
    # hand-written program
    prog = {"id": "MY-1", "title": "Ours", "criteria": [{"id": "a", "side": "inclusion", "type": "age", "min": 18, "label": "Adult"}]}
    assert c.post("/api/trials/programs", json=prog).status_code == 200
    assert c.post("/api/trials/programs", json={**prog, "id": "DEMO-T2D-01"}).status_code == 400
    assert c.post("/api/trials/programs", json={"id": "x", "title": "y", "criteria": [{"id": "a", "side": "sideways", "type": "age", "label": "z"}]}).status_code == 400
    assert c.delete("/api/trials/programs/MY-1").json()["deleted"] == 1


def test_read_with_ai_only_for_the_clinics_own_studies(monkeypatch):
    import trials_page as TP
    seen = []

    def fake_backend():
        def call(prompt):
            seen.append(prompt)
            return json.dumps({"rules": [{"index": 0, "type": "med", "names": ["insulin", "glipizide"]}]})
        return call
    monkeypatch.setattr(TP, "_model_backend", fake_backend)
    c = _client(org="Trial Clinic AI")
    assert c.post("/api/trials/programs/DEMO-T2D-01/read-with-ai").status_code == 400
    c.post("/api/trials/import", json={"study": STUDY})
    r = c.post("/api/trials/programs/NCT09999901/read-with-ai").json()
    assert r == {"read": 1, "left": 0}
    assert "P0001" not in seen[0] and "Visit note" not in seen[0]
    s = c.get("/api/trials/screen/NCT09999901").json()
    assert any("auto-read" in (x["label"] or "") for x in s["criteria"]) and s["counts"]["eligible"] > 0
