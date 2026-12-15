"""autofill.py: records from spreadsheets, Excel templates filled, site setups (no values), per-clinic access."""
import io
import json

import pytest
from openpyxl import Workbook, load_workbook

import autofill as A


def xlsx(rows, sheet="Sheet1", start=1):
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    for i, r in enumerate(rows, start):
        for j, v in enumerate(r, 1):
            ws.cell(row=i, column=j, value=v)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_header_matching():
    cols = A.guess_columns(["Patient Name", "DOB", "Member ID #", "Insurance Company", "Group #", "Dx 1", "CPT Code", "Notes"])
    assert cols == {"Patient Name": "full_name", "DOB": "dob", "Member ID #": "member_id", "Insurance Company": "payer",
                    "Group #": "group_number", "Dx 1": "diagnosis_1", "CPT Code": "cpt_1"}


def test_records_from_csv_and_xlsx():
    csv_bytes = b"Patient Name,DOB,Zip Code,Member ID\n\"Testa, Marisol\",4/12/1998,79761,XQZ1\nDale Faux,09/30/1965,79701,W2\n"
    h, rows = A.read_table("p.csv", csv_bytes)
    recs = A.to_records(h, rows, A.guess_columns(h))
    assert recs[0] == {"first_name": "Marisol", "last_name": "Testa", "dob": "1998-04-12", "zip": "79761", "member_id": "XQZ1"}
    assert recs[1]["first_name"] == "Dale" and recs[1]["last_name"] == "Faux" and recs[1]["dob"] == "1965-09-30"
    import datetime as dt
    data = xlsx([["Clinic log"], [], ["First Name", "Last Name", "Date of Birth", "ZIP", "Charge"],
                 ["Mia", "Notreal", dt.datetime(2019, 2, 3), 79762.0, 240.0]])
    h, rows = A.read_table("log.xlsx", data)
    recs = A.to_records(h, rows, A.guess_columns(h))
    assert recs == [{"first_name": "Mia", "last_name": "Notreal", "dob": "2019-02-03", "zip": "79762", "charge": "240.00"}]


def test_excel_table_template_fills_rows_after_existing_ones():
    tpl = xlsx([["Referral log"], ["Last Name", "First Name", "DOB", "Insurance", "Member ID", "Reason for referral"],
                ["Existing", "Row", "2000-01-01", "X", "1", "keep"]])
    plan = A.plan_workbook(tpl)
    assert plan["mode"] == "table" and plan["header_row"] == 2 and plan["columns"]["A"] == "last_name"
    out, summary = A.fill_workbook(tpl, A.DEMO_RECORDS[:2])
    ws = load_workbook(io.BytesIO(out)).active
    assert ws["A3"].value == "Existing" and ws["A4"].value == "Testa" and ws["B5"].value == "Dale"
    assert ws["F4"].value == A.DEMO_RECORDS[0]["referral_reason"] and summary == {"mode": "table", "rows": 2, "cells": 12}


def test_excel_form_template_fills_next_to_labels():
    tpl = xlsx([["Prior authorization request"], ["Patient name:", None], ["Date of birth:", None], ["Member ID:", None],
                ["Diagnosis (ICD-10):", None], ["Requesting provider NPI", None], ["Signature", "do not touch"]])
    plan = A.plan_workbook(tpl)
    assert plan["mode"] == "form" and plan["cells"]["B3"] == "dob" and plan["cells"]["B4"] == "member_id"
    out, summary = A.fill_workbook(tpl, [A.DEMO_RECORDS[3]])
    ws = load_workbook(io.BytesIO(out)).active
    assert ws["B3"].value == "1988-07-21" and ws["B4"].value == "U900000104" and ws["B7"].value == "do not touch"
    assert ws["B6"].value == "1111111112" and summary["mode"] == "form"


def test_profile_cleaning_keeps_no_values():
    p = A.clean_profile({"host": "EMR.Example.com", "path": "/reg", "fields": {
        "first_name": {"tag": "input", "id": "f", "value": "Marisol", "label": "First"},
        "dob": {"tag": "input", "type": "password", "id": "x"},
        "nope": {"tag": "input", "id": "y"}}})
    assert p == {"host": "emr.example.com", "path": "/reg", "fields": {"first_name": {"tag": "input", "id": "f", "label": "First"}}}
    with pytest.raises(ValueError):
        A.clean_profile({"host": "bad host!", "fields": {}})


# ── the app ──
def _client(role="biller", org="Autofill Clinic", email=None):
    from fastapi.testclient import TestClient
    from sqlalchemy import select
    import auth
    import main
    email = email or f"af-{role}-{org.replace(' ', '').lower()}@example.com"
    with auth.SessionLocal() as db:
        if not db.scalar(select(auth.User).where(auth.User.email == email)):
            db.add(auth.User(email=email, password_hash=auth.hash_password("violet maple harbor 42"), full_name="Pat Test",
                             organization=org, role=role, claims_submitted=0, onboarding_complete=1, active=1, email_verified=1))
            db.commit()
    c = TestClient(main.app)
    c.post("/login", data={"email": email, "password": "violet maple harbor 42"})
    return c


def test_app_records_excel_profiles_and_isolation():
    c = _client()
    assert "Autofill" in c.get("/autofill").text
    sets = c.get("/api/autofill/records").json()["sets"]
    assert sets[0]["id"] == "demo"
    items = c.get("/api/autofill/records?set=demo&q=faux").json()["items"]
    assert len(items) == 1 and items[0]["label"].startswith("Faux, Dale")
    assert c.get("/api/autofill/record?set=demo&index=1").json()["values"]["member_id"] == "W900000102"
    # upload: real needs a BAA
    f = ("p.csv", b"Patient Name,DOB,Member ID\nZed Example,1/2/1990,M1\n")
    assert c.post("/api/autofill/records", files={"file": f}, data={"basis": "real"}).status_code == 400
    pv = c.post("/api/autofill/records/preview", files={"file": f}).json()
    assert pv["columns"] == {"Patient Name": "full_name", "DOB": "dob", "Member ID": "member_id"}
    up = c.post("/api/autofill/records", files={"file": f}, data={"basis": "synthetic", "title": "Test set", "columns": json.dumps(pv["columns"])}).json()
    assert up["records"] == 1
    assert c.get(f"/api/autofill/record?set={up['id']}&index=0").json()["values"]["last_name"] == "Example"
    # excel
    tpl = xlsx([["First Name", "Last Name", "DOB"]])
    r = c.post("/api/autofill/excel", files={"template": ("log.xlsx", tpl)}, data={"set": "demo", "indices": "0,2"})
    assert r.status_code == 200 and json.loads(r.headers["X-Autofill-Summary"])["rows"] == 2
    assert load_workbook(io.BytesIO(r.content)).active["A3"].value == "Mia"
    # setup
    put = c.put("/api/autofill/profile", json={"host": "emr.example.com", "fields": {"first_name": {"tag": "input", "id": "f"}}})
    assert put.json()["saved"] == 1
    assert c.get("/api/autofill/profile?host=emr.example.com&path=/a/b").json()["profile"]["fields"]["first_name"]["id"] == "f"
    # another clinic sees none of it
    o = _client(org="Other Autofill Clinic")
    assert o.get(f"/api/autofill/record?set={up['id']}&index=0").status_code == 404
    assert o.get("/api/autofill/profile?host=emr.example.com").json()["profile"] is None
    assert len(o.get("/api/autofill/records").json()["sets"]) == 1
    # viewers can't
    assert _client(role="viewer").get("/api/autofill/records").status_code == 403


def test_extension_token_reaches_the_same_clinic():
    import auth, extension_api
    from sqlalchemy import select
    c = _client(org="Token Clinic")
    with auth.SessionLocal() as db:
        u = db.scalar(select(auth.User).where(auth.User.email == "af-biller-tokenclinic@example.com"))
        org = auth._org_namespace(u)
    tok = c.post("/api/extension/token")
    if tok.status_code != 200:
        pytest.skip(f"extension tokens not available in this setup: {tok.status_code}")
    t = tok.json().get("token")
    from fastapi.testclient import TestClient
    import main
    ext = TestClient(main.app)
    H = {"Authorization": f"Bearer {t}"}
    assert ext.put("/api/autofill/profile", json={"host": "portal.example.com", "fields": {"dob": {"tag": "input", "name": "dob"}}}, headers=H).json()["saved"] == 1
    assert c.get("/api/autofill/profile?host=portal.example.com").json()["profile"]["fields"]["dob"]["name"] == "dob"
    assert ext.get("/api/autofill/records", headers={"Authorization": "Bearer 1.notarealtokennotarealtoken"}).status_code == 401


def test_capture_needs_a_baa_or_test_mode_and_merges_records():
    c = _client(role="admin", org="Capture Clinic")
    vals = {"first_name": "Rosa", "last_name": "Ejemplo", "dob": "10/29/1967", "sex": "Female", "mrn": "DEMO-3307",
            "member_id": "XQZ900003307", "not_a_field": "x", "ssn": "123-45-6789"}
    r = c.post("/api/autofill/capture", json={"host": "emr.example.com", "values": vals})
    assert r.status_code == 403 and "BAA" in r.json()["error"]
    assert c.post("/api/clinic-setup/baa", json={"signedAt": "2026-12-01", "signer": "Dr. Owner"}).status_code == 200
    r = c.post("/api/autofill/capture", json={"host": "emr.example.com", "values": vals}).json()
    assert r["created"] is True and r["fields"] == 6 and r["label"].startswith("Ejemplo, Rosa")
    rec = c.get(f"/api/autofill/record?set={r['set']}&index={r['index']}").json()["values"]
    assert rec["dob"] == "1967-10-29" and rec["sex"] == "F" and "ssn" not in rec and "not_a_field" not in rec
    # the same patient from another screen: merged, not duplicated
    r2 = c.post("/api/autofill/capture", json={"host": "portal.example.com", "values": {"mrn": "DEMO-3307", "group_number": "G-5521"}}).json()
    assert r2["created"] is False and r2["index"] == r["index"]
    assert c.get(f"/api/autofill/record?set={r['set']}&index={r['index']}").json()["values"]["group_number"] == "G-5521"
    assert c.post("/api/autofill/capture", json={"host": "x.example.com", "values": {"bogus": "1"}}).status_code == 400
    sets = c.get("/api/autofill/records").json()["sets"]
    assert any(s["title"] == "Captured from browser" and s["count"] == 1 for s in sets)


def test_mined_suggestions_map_retyped_fields_and_sites():
    import autofill as A
    flows = [{"name": "Claim follow-up", "runsPerWeek": 20, "apps": ["payer_portal", "ehr"],
              "screens": ["payer.test/claim-status | claim status", "ehr.test/patients/:x | chart"],
              "rekeyed": [{"fieldType": "member_id", "share": 0.9}, {"fieldType": "claim_id", "share": 0.5}]},
             {"name": "Eligibility check", "runsPerWeek": 10, "apps": ["payer_portal"], "screens": ["payer.test/eligibility | eligibility"],
              "rekeyed": [{"fieldType": "member_id", "share": 1.0}, {"fieldType": "person_name", "share": 0.4}]}]
    m = A.mined_suggestions(flows, ["ehr.test"])
    top = m["fields"][0]
    assert top["fieldType"] == "member_id" and top["perWeek"] == 28.0 and [f["key"] for f in top["fields"]] == ["member_id"]
    assert top["notSetUp"] == ["payer.test"] and m["sitesToSetUp"] == ["payer.test"]
    name = next(x for x in m["fields"] if x["fieldType"] == "person_name")
    assert [f["key"] for f in name["fields"]] == ["first_name", "last_name"]
    assert next(x for x in m["fields"] if x["fieldType"] == "claim_id")["fields"] == []
    assert m["covered"] == 2 and m["total"] == 3
    assert A.mined_suggestions([], [])["fields"] == []


def test_suggestions_endpoint_reads_this_clinics_task_mining(monkeypatch):
    monkeypatch.setenv("BILLING_SANDBOX_ORGS", "Mining Clinic")
    c = _client(role="admin", org="Mining Clinic")
    assert c.get("/api/autofill/suggestions").json()["fields"] == []
    r = c.post("/api/observe/demo")
    assert r.status_code == 200, r.text
    m = c.get("/api/autofill/suggestions").json()
    assert m["steps"] > 100 and any(x["fieldType"] == "member_id" and x["perWeek"] > 0 for x in m["fields"])
    other = _client(role="admin", org="Other Mining Clinic")
    assert other.get("/api/autofill/suggestions").json()["fields"] == []
