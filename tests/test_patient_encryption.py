"""Patient names, birthdates, records and visit notes are encrypted in the database (auth.SealedPHI)."""
from sqlalchemy import select, text

import auth
import crypto_box


def _raw(db, table, col, rid):
    return db.execute(text(f"SELECT {col} FROM {table} WHERE id = :i"), {"i": rid}).scalar()


def test_patient_identity_is_ciphertext_in_the_database():
    with auth.SessionLocal() as db:
        p = auth.OrgPatient(org_key="Enc Clinic", mrn="ENC-1", name="Testpatient, Maria", dob="1991-03-14",
                            data='{"allergies": ["penicillin"]}')
        c = auth.OrgClaim(org_key="Enc Clinic", claim_id="ENC-C1", patient_name="Maria Testpatient", note="Strep throat, laceration repaired",
                          appeal_letter="Dear payer")
        db.add_all([p, c])
        db.commit()
        for table, col, rid, secret in (("org_patients", "name", p.id, "Maria"), ("org_patients", "dob", p.id, "1991"),
                                        ("org_patients", "data", p.id, "penicillin"), ("org_claims", "patient_name", c.id, "Maria"),
                                        ("org_claims", "note", c.id, "Strep"), ("org_claims", "appeal_letter", c.id, "Dear")):
            raw = _raw(db, table, col, rid)
            assert secret not in raw and crypto_box.is_current(raw), (table, col)
        db.expire_all()
        p2 = db.get(auth.OrgPatient, p.id)
        assert (p2.name, p2.dob, p2.data) == ("Testpatient, Maria", "1991-03-14", '{"allergies": ["penicillin"]}')
        assert db.get(auth.OrgClaim, c.id).note == "Strep throat, laceration repaired"
        db.delete(p2)
        db.delete(db.get(auth.OrgClaim, c.id))
        db.commit()


def test_rows_stored_before_still_read_and_get_sealed():
    with auth.SessionLocal() as db:
        db.execute(text("INSERT INTO org_patients (org_key, mrn, name, dob, sex, payer, provider, data, created_at, updated_at) "
                        "VALUES ('Enc Clinic', 'ENC-OLD', 'Oldrow, Pat', '1980-01-01', 'F', '', '', '{}', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"))
        db.commit()
        p = db.scalars(select(auth.OrgPatient).where(auth.OrgPatient.mrn == "ENC-OLD")).one()
        assert p.name == "Oldrow, Pat"                                  # plain text from before reads as it is
        assert crypto_box.seal_patient_columns()["org_patients"] >= 1
        db.expire_all()
        assert "Oldrow" not in _raw(db, "org_patients", "name", p.id)
        assert db.get(auth.OrgPatient, p.id).name == "Oldrow, Pat"
        assert crypto_box.seal_patient_columns()["org_patients"] == 0   # nothing left to do
        db.delete(db.get(auth.OrgPatient, p.id))
        db.commit()


def test_empty_values_stay_empty():
    assert auth.SealedPHI().process_bind_param("", None) == ""
    assert auth.SealedPHI().process_result_value(None, None) == ""
