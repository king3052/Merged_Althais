"""The PHI guard for sensor payloads (opsintel/phi_guard.py). Every value here is made up."""
import pytest

from opsintel import phi_guard as pg


@pytest.mark.parametrize("text,kind", [
    ("SSN on file 123-45-6789", "ssn"),
    ("ssn 123 45 6789 in the note", "ssn"),
    ("MRN 0012345 was opened twice", "mrn"),
    ("medical record #A12345", "mrn"),
    ("record no: 778812", "mrn"),
    ("Call back at (555) 123-4567", "phone"),
    ("phone 555-123-4567", "phone"),
    ("+1 555.123.4567 left a message", "phone"),
    ("sent to jane.roe@example.com", "email"),
    ("lives at 12 Oak Hill Rd", "address"),
    ("1600 Sample Avenue, Springfield", "address"),
    ("DOB 03/04/1980", "dob"),
    ("date of birth: 1975-11-02", "dob"),
    ("John Sample 03/04/1980 checked in", "dob"),
    ("checked in: Sample, Jane (Mar 4, 1980)", "dob"),
])
def test_patterns_catch(text, kind):
    assert kind in pg.string_hits(text)


@pytest.mark.parametrize("text", [
    "Payment failed for invoice 4412 (card declined)",
    "Booking moved to 2026-12-01 at 10:00",
    "Acme Billing retried on 12/01/2026",            # a name-like pair next to a recent date is not a DOB
    "Front desk queue is 14 long",
    "Error 500 from /api/claims after 3 retries",
    "Version 2.18.0 deployed",
    "Order 123-456 shipped",                           # not SSN-shaped
    "Took 4 min and 11 screens",
    "Claim batch 2026-12-09T10:00:00Z sent",
    "Issue seen 3 times since 09:15",
])
def test_patterns_leave_ordinary_text_alone(text):
    assert pg.string_hits(text) == []


def test_scan_returns_paths_not_values():
    body = {"items": [
        {"external_id": "e1", "title": "Payment failed", "detail": "card declined"},
        {"external_id": "e2", "title": "Callback", "detail": "call (555) 123-4567"},
        {"external_id": "e3", "patient_name": "x", "nested": {"memberId": "y", "ok": "fine"}},
    ]}
    paths = pg.scan(body)
    assert paths == ["items[1].detail", "items[2].patient_name", "items[2].nested.memberId"]
    assert not any("555" in p for p in paths)


@pytest.mark.parametrize("key", ["patient_name", "dob", "ssn", "mrn", "member_id", "insurance_id", "address",
                                 "patientName", "DOB", "Member-Id", "insuranceId"])
def test_blocked_keys(key):
    assert pg.scan({key: "anything"}) == [key]


def test_clean_payload_passes():
    assert pg.scan({"items": [{"external_id": "oa-evt-1", "type": "failed_payment", "severity": "high",
                               "title": "Payment failed for a customer", "occurred_at": "2026-12-09T10:00:00Z"}]}) == []
