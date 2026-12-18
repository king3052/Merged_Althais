"""athenaOne claims as a source for the AI employees: athenahealth API -> connector -> the healthcare adapter's graph.
athenahealth itself is faked here (no network); the shapes are the ones seen in the Preview sandbox."""
import types
import uuid

import pytest
from sqlalchemy import select

import agent_loop as al
import emr_connect  # noqa: F401  (athenahealth.py and emr_connect import each other; the app loads emr_connect first)
import athenahealth as ah
from opsintel import ingest
from opsintel import models as m
from opsintel.adapters import healthcare_athena as ha


@pytest.fixture(autouse=True, scope="module")
def _schema():
    import main  # noqa: F401
    from opsintel import migrations
    migrations.migrate()


RAW = [
    {"claimid": 28523, "patientid": 7, "billedservicedate": "11/19/2026", "claimstatus": "SUBMITTED",
     "diagnoses": [{"diagnosisrawcode": "R07.9"}], "procedures": [{"procedurecode": "99213,25", "chargeamount": "100"}, {"procedurecode": "93000", "chargeamount": "55"}]},
    {"claimid": 28578, "patientid": 8, "billedservicedate": "12/04/2026", "claimstatus": "CLOSED",
     "diagnoses": [{"diagnosisrawcode": "Z00.00"}], "procedures": [{"procedurecode": "G0557", "chargeamount": "49.88"}]},
]


@pytest.fixture
def fake_athena(monkeypatch):
    calls = {"identity": None}

    def fetch(client, days, identity=True):
        calls["identity"] = identity
        return [ah.to_canonical(c, {}, {}) for c in RAW], []
    monkeypatch.setattr(ah, "configured", lambda: True)
    monkeypatch.setattr(ah, "fetch_claims", fetch)
    return calls


def _db(org):
    import auth
    db = auth.SessionLocal()
    al.scope(db, org)
    return db


def test_rows_carry_codes_with_modifiers_and_no_patient_identity():
    rows = ha.rows_from([ah.to_canonical(c, {"firstname": "John", "lastname": "Doe", "dob": "01/01/1980"}, {}) for c in RAW], "2026-12-17T00:00:00")
    claims = {r["claim_id"]: r for r in rows if r["_table"] == "claims"}
    assert claims["AH-28523"]["codes"] == "99213-25|93000" and claims["AH-28523"]["charge"] == "155.00"
    assert claims["AH-28578"]["status"] == "paid" and claims["AH-28523"]["status"] == "sent"
    assert all(r["submitted_at"] == "" for r in claims.values()), "no send date until remits are read, or every claim looks unanswered"
    blob = repr(rows)
    assert "John" not in blob and "Doe" not in blob and "1980" not in blob


def test_connect_reads_athena_into_the_graph_without_patient_lookups(fake_athena):
    org = "org_athena_" + uuid.uuid4().hex[:8]
    user = types.SimpleNamespace(email="admin@example.test", organization=org)
    with _db(org) as db:
        row, run = ha.connect(db, org, user, "195900")
        db.commit()
        assert run.status in ("ok", "partial") and run.received == 4
        assert fake_athena["identity"] is False
        assert m.unseal(row.config, {})["practice_id"] == "195900"
        ents = db.scalars(select(m.OpsEntity).where(m.OpsEntity.org_key == org)).all()
        assert ents, "the claims should land in the graph"
        # syncing again with no practice ID reuses the saved one
        row2, run2 = ha.connect(db, org, user, "")
        assert row2.id == row.id and run2.status in ("ok", "partial")


def test_another_clinics_practice_is_refused():
    with _db("org_a") as db:
        with pytest.raises(PermissionError):
            ingest.create_connector(db, "org_a", name="x", kind="athenahealth", industry="healthcare",
                                    config={"org": "org_b", "practice_id": "195900"}, actor="a@b.c")


def test_bad_practice_id_is_refused(fake_athena):
    user = types.SimpleNamespace(email="admin@example.test", organization="org_x")
    with _db("org_x") as db:
        with pytest.raises(ValueError):
            ha.connect(db, "org_x", user, "abc")


def test_athena_endpoint_still_answers_over_http(fake_athena):
    from tests.test_opsintel_api import _client
    tag = uuid.uuid4().hex[:6]
    admin = _client(f"ah-admin-{tag}@example.test", f"Athena Clinic {tag}", "admin")
    biller = _client(f"ah-biller-{tag}@example.test", f"Athena Clinic {tag}", "biller")
    assert biller.post("/api/ops/athenahealth", json={"practice_id": "195900"}).status_code == 403
    assert admin.post("/api/ops/athenahealth", json={"practice_id": "abc"}).status_code == 400
    r = admin.post("/api/ops/athenahealth", json={"practice_id": "195900"})
    assert r.status_code == 200 and r.json()["run"]["status"] in ("ok", "partial") and r.json()["connector"]["kind"] == "athenahealth"
