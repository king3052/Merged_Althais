"""AI suggestion -> codes the biller sent -> what the payer did (code_feedback.py)."""
import json

import code_feedback as cf
import lost_money as lm
from test_clinic_ready import _claim, _client, _ok

NOTE = """Name: TESTPATIENT, MARIA · DOB 03/14/1991 · Member ID: TST900000001
ASSESSMENT AND PLAN
1. Strep throat with fever, rapid strep positive. Amoxicillin prescribed.
2. Laceration left forearm 3.5 cm, simple repair."""
HEADER = "patient TESTPATIENT, MARIA, DOB 1991-03-14, sex F, payer AETNA, member ID TST900000001, date of service 2026-10-01"


def _fake_ai(monkeypatch):
    import main

    def fake_json(prompt, *a, **k):
        return {"codes": [{"code": "99213", "type": "CPT", "description": "", "modifier": "", "units": 1, "reason": ""},
                          {"code": "12002", "type": "CPT", "description": "", "modifier": "", "units": 1, "reason": ""},
                          {"code": "J02.0", "type": "ICD-10", "description": "", "modifier": "", "units": 1, "reason": ""}],
                "note_additions": [], "unresolved": []}
    monkeypatch.setattr(main, "_fast_json", fake_json)
    monkeypatch.setattr(main, "_claim_check", lambda h, c, n: {"score": 95, "flags": [], "missing": []})
    return main


def test_diff_names_each_correction():
    d = cf.diff([{"code": "99213", "type": "CPT"}, {"code": "12002", "type": "CPT"}],
                [{"code": "99214", "type": "CPT", "modifier": "25"}, {"code": "12002", "type": "CPT", "modifier": "LT"}])
    assert d == {"added": ["99214"], "removed": ["99213"], "modifiers": ["12002: - -> LT"]}


def test_suggestion_to_submission_to_payment(monkeypatch):
    main = _fake_ai(monkeypatch)
    c = _client("feedback-biller@example.com", org="Feedback Clinic")
    best = main._claim_auto_work(NOTE, "", HEADER, "urgent care visit", [], 0.0, "Feedback Clinic")
    assert best["example_id"]
    with main.SessionLocal() as db:
        row = db.get(cf.CodingExample, best["example_id"])
        assert row.final is None and "12002" in row.suggested
        suggested = json.loads(row.suggested)
        import crypto_box
        stored = crypto_box.open_text(row.sealed_note, cf.PURPOSE, cf.ENV)
        assert "Strep throat" in stored and "TESTPATIENT" not in stored and "1991" not in stored and "TST900000001" not in stored
        assert "Strep" not in row.sealed_note                              # encrypted at rest

    # the biller corrects the level and adds modifier 25, then submits
    sent = [{"code": "99214", "type": "CPT", "modifier": "25"}, {"code": "12002", "type": "CPT"}, {"code": "J02.0", "type": "ICD-10"}]
    r = c.post("/api/claims", json={"id": "FB-CLM-1", "patientName": "Maria Testpatient", "payer": "AETNA", "codes": sent,
                                    "note": NOTE, "status": "Submitted"})
    assert r.status_code == 200
    with main.SessionLocal() as db:
        row = db.get(cf.CodingExample, best["example_id"])
        assert row.claim_id == "FB-CLM-1" and json.loads(row.edits) == cf.diff(suggested, sent)
        assert "99214" in json.loads(row.edits)["added"]

    # the payer pays it
    era = lm.build_835("AETNA", "2026-10-20", [_claim("FB-CLM-1", "2026-10-01", [_ok("99214", 120.0), _ok("12002", 150.0)])])
    r = c.post("/api/lost-money/report", files={"files": ("a.835", era.encode())}, data={"fmt": "json"})
    assert r.status_code == 200
    with main.SessionLocal() as db:
        row = db.get(cf.CodingExample, best["example_id"])
        assert row.outcome == "paid" and json.loads(row.outcome_detail)["paid"] > 0
        st = cf.stats(db)
        assert st["corrected"] >= 1 and st["correctedAndPaid"] >= 1 and "99214" in [c for c, n in st["mostAdded"]]


def test_no_org_or_note_records_nothing():
    with cf.SessionLocal() as db:
        assert cf.record_suggestion(db, None, NOTE, "x", []) is None
        assert cf.record_suggestion(db, "Some Clinic", "   ", "x", []) is None
        assert cf.record_final(db, ["Some Clinic"], "X", "", [{"code": "99213"}]) is None


def test_admin_only_and_export_is_deidentified(monkeypatch):
    from fastapi.testclient import TestClient
    import main
    anon = TestClient(main.app)
    assert anon.get("/api/admin/coding-feedback").status_code in (401, 403)
    assert anon.get("/api/admin/coding-feedback/export").status_code in (401, 403)
    monkeypatch.setattr("auth.current_admin", lambda request: True)
    r = anon.get("/api/admin/coding-feedback/export")
    assert r.status_code == 200
    assert "TESTPATIENT" not in r.text and "TST900000001" not in r.text and "FB-CLM-1" not in r.text
