"""Value-based care module (clinic_program/vbc.py): verbatim evidence, MEAT, negation / family / risk filters, hierarchy,
coder decisions and acceptance, quality-gap CSV without identifiers, the BAA gate, and the eval."""
import csv
import datetime as dt
import io
import uuid

import pytest

import agent_loop as al
from clinic_program import vbc, vbc_eval


@pytest.fixture(autouse=True, scope="module")
def _schema():
    import main  # noqa: F401


def codes(note, coded=()):
    return [s["icd10"] for s in vbc.suggest(note, coded)]


@pytest.mark.parametrize("note,want", [
    ("Type 2 diabetes is stable; continue metformin.", ["E11.9"]),
    ("Assessment: CHF, compensated. Continue carvedilol.", ["I50.9"]),
    ("No COPD exacerbation today; continue tiotropium.", ["J44.9"]),          # addressed, though "No" comes first
    ("PMH: type 2 diabetes, COPD.", []),                                       # history list only
    ("Type 2 diabetes.", []),                                                  # mentioned, not addressed (no MEAT)
    ("Denies atrial fibrillation; continue current plan.", []),
    ("Mother has heart failure, follow up with cardiology.", []),
    ("Discussed the risk of heart failure if BP stays high; continue lisinopril.", []),
    ("Diabetic nephropathy - monitoring. Type 2 diabetes managed with metformin, continue.", ["E11.22"]),   # specific wins
])
def test_rules_extractor(note, want):
    assert codes(note) == want


def test_already_coded_and_superseded_codes_are_not_suggested():
    n = "Type 2 diabetes stable, continue metformin. CHF stable, continue furosemide."
    assert codes(n, ["E11.9"]) == ["I50.9"]
    assert codes(n, ["E11.22"]) == ["I50.9"]


def test_every_suggestion_quotes_the_note_verbatim():
    n = "Vitals reviewed. Afib: rate-controlled, continue apixaban. Return as needed."
    s = vbc.suggest(n, [])
    assert s and all(x["quote"] in n for x in s) and s[0]["quote"] == "Afib: rate-controlled, continue apixaban."


def test_a_model_quote_that_isnt_in_the_note_is_dropped():
    def be(system, user):
        return '{"conditions":[{"icd10":"I50.9","quote":"heart failure worsening"},{"icd10":"J44.9","quote":"COPD stable, continue inhaler"},' \
               '{"icd10":"Z99.9","quote":"COPD stable"}]}'
    got = vbc.suggest("COPD stable, continue inhaler.", [], extractor="model", backend=be, synthetic=True)
    assert [s["icd10"] for s in got] == ["J44.9"] and got[0]["source"] == "model"


def test_a_real_note_never_goes_to_a_backend_without_a_baa():
    import chart_extract as ce

    def be(system, user):
        raise AssertionError("should not be called")
    with pytest.raises(ce.NotCovered):
        vbc.suggest("COPD stable, continue inhaler.", [], extractor="model", backend=be, synthetic=False)


def test_patient_refs_are_keyed_and_per_clinic():
    a, b = vbc.patient_ref("org_a", "12345"), vbc.patient_ref("org_b", "12345")
    assert a != b and len(a) == 16 and a == vbc.patient_ref("org_a", "12345")
    import hashlib
    assert a != hashlib.sha256(b"org_a|12345").hexdigest()[:16]


def test_gaps():
    as_of = dt.date(2026, 12, 1)
    p = {"patient_id": "ZZTEST1", "age": 60, "problems": ["E11.9", "I10"], "a1c": {"date": "2026-06-01", "value": 9.4},
         "bp": {"date": "2026-11-01", "systolic": 128, "diastolic": 78}, "colorectal": {"date": "2020-01-01", "type": "colonoscopy"}}
    assert [g["measure"] for g in vbc.gaps_for(p, as_of)] == ["diabetes_a1c"]
    p2 = dict(p, age=80, a1c=None, bp=None, colorectal=None)
    assert [g["measure"] for g in vbc.gaps_for(p2, as_of)] == ["blood_pressure"]           # outside the A1c and screening ages
    rows = list(csv.DictReader(io.StringIO(vbc.gaps_csv("org_x", [p, p2], as_of))))
    assert len(rows) == 2 and "ZZTEST" not in str(rows) and set(rows[0]) == {"patient_ref", "measure", "measure_name", "gap", "last_date"}


def test_load_mapping(tmp_path):
    f = tmp_path / "map.csv"
    f.write_text("icd10,category,description\nE11.9,X38,Diabetes\nbad,,\nI50.9,X226,Heart failure\n")
    m = vbc.load_mapping(str(f), {"I50.9": ["Heart Failure"]})
    assert set(m) == {"E11.9", "I50.9"} and m["I50.9"]["phrases"] == ["heart failure"] and m["E11.9"]["phrases"] == []
    assert [s["icd10"] for s in vbc.suggest("Heart failure stable, continue furosemide.", [], m)] == ["I50.9"]


def test_review_decide_and_acceptance():
    import auth
    org = "org_vbc_" + uuid.uuid4().hex[:8]
    with auth.SessionLocal() as db:
        al.scope(db, org)
        visits = [{"patient_id": "ZZTEST1", "visit_id": "V1", "note": "CHF stable, continue furosemide. COPD stable, continue inhaler.", "coded": []}]
        assert vbc.review_visits(db, org, visits, synthetic=True)["new"] == 2
        assert vbc.review_visits(db, org, visits, synthetic=True)["new"] == 0          # idempotent per visit and code
        rows = db.query(vbc.VbcSuggestion).filter_by(org_key=org).order_by(vbc.VbcSuggestion.icd10).all()
        assert "CHF" not in rows[0].evidence and vbc.view(rows[0])["quote"] == "CHF stable, continue furosemide."   # sealed at rest
        with pytest.raises(vbc.VbcError, match="why"):
            vbc.decide(db, org, rows[0].id, "rejected", "c@x.test", "")
        vbc.decide(db, org, rows[0].id, "accepted", "c@x.test")
        vbc.decide(db, org, rows[1].id, "rejected", "c@x.test", "not addressed")
        with pytest.raises(vbc.VbcError, match="Already"):
            vbc.decide(db, org, rows[1].id, "accepted", "c@x.test")
        a = vbc.acceptance(db, org)
        assert a["total"] == {"accepted": 1, "rejected": 1, "pending": 0, "rate": 0.5} and a["by_source"]["rules"]["rate"] == 0.5


def test_the_api_refuses_patient_data_before_the_baa(monkeypatch):
    from fastapi.testclient import TestClient
    import main
    from clinic_program import api
    monkeypatch.setattr(api, "_who", lambda r, db, role: (type("U", (), {"email": "c@x.test"})(), "org_live_" + uuid.uuid4().hex[:6], None))
    c = TestClient(main.app)
    r = c.post("/api/program/vbc/visits", json={"visits": [{"patient_id": "1", "visit_id": "1", "note": "CHF stable, continue."}]})
    assert r.status_code == 403 and "BAA" in r.json()["error"]
    assert c.post("/api/program/vbc/gaps.csv", json={}).status_code == 403
    assert c.post("/api/program/vbc/demo").status_code == 403


def test_vbc_eval_meets_its_bar():
    res = vbc_eval.run(n_visits=150, seeds=2)
    r = res["rules"]
    assert r["verbatim"] == r["suggestions"] > 0
    assert r["precision"] >= 0.9 and r["recall"] >= 0.7
    assert res["gaps"]["mismatch"] == 0 and res["gaps"]["names_or_dobs_in_csv"] == 0
