"""The PHI guard for everything an outside sensor sends (sensor_api.py).

scan(payload) walks the parsed JSON and returns the paths of the fields that look like patient data, such as
"items[2].detail" or "items[0].patient_name". The ingest endpoints refuse the whole request with 422 when the list
is not empty. Only the paths are ever returned, logged or audited, never the values.

What counts as PHI here:
    keys        patient_name, dob, ssn, mrn, member_id, insurance_id, address (camelCase and dashes normalised)
    SSN         123-45-6789 or 123 45 6789
    MRN-like    "MRN 00123", "medical record #A1234", "record no: 77881"
    DOB + name  a DOB label next to a date, or a person-like name next to a birth-plausible date (1900-2015)
    phone       (555) 123-4567, 555-123-4567, +1 555.123.4567
    email       anything@anything.tld
    address     a house number, one to four words, then a street suffix ("12 Oak Hill Rd")

It errs on the side of refusing: a false alarm costs the sensor one blocked item, a miss could leak a patient.
"""
from __future__ import annotations

import re
from typing import Any, List

BLOCKED_KEYS = {"patient_name", "dob", "ssn", "mrn", "member_id", "insurance_id", "address"}

SSN = re.compile(r"\b(?!000|666|9\d\d)\d{3}[- ](?!00)\d{2}[- ](?!0000)\d{4}\b")
MRN = re.compile(r"\b(?:MRN|med(?:ical)?\s+rec(?:ord)?(?:\s+(?:number|no\.?|num))?|record\s+(?:number|no\.?|num|#))\s*[:#]?\s*[A-Z0-9][A-Z0-9-]{3,}\b",
                 re.IGNORECASE)
PHONE = re.compile(r"(?<![\d-])(?:\+?1[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?![\d-])")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
ADDRESS = re.compile(r"\b\d{1,6}\s+(?:[A-Z0-9][A-Za-z0-9'.-]*\s+){1,4}(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Ln|Lane|Dr|Drive|Ct|Court|"
                     r"Way|Pl|Place|Ter|Terrace|Pkwy|Parkway|Hwy|Highway|Cir|Circle)\b\.?")

_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?"
_DATE = rf"(?:\d{{1,2}}[/-]\d{{1,2}}[/-](?:\d{{4}}|\d{{2}})|\d{{4}}-\d{{2}}-\d{{2}}|{_MONTH}\s+\d{{1,2}},?\s+\d{{4}}|\d{{1,2}}\s+{_MONTH}\s+\d{{4}})"
DOB_LABEL = re.compile(rf"\b(?:DOB|D\.O\.B\.?|date\s+of\s+birth|birth\s*date|born)\b\W{{0,4}}(?:on\s+)?{_DATE}", re.IGNORECASE)
_BIRTH_DATE = re.compile(rf"{_DATE}")
_NAME = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z]\.)?\s+[A-Z][a-z]+(?:-[A-Z][a-z]+)?\b|\b[A-Z][a-z]+,\s*[A-Z][a-z]+\b")
NEAR = 40                                      # characters between a name and a birth-like date


def _norm_key(k: str) -> str:
    k = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(k))
    return re.sub(r"[\s-]+", "_", k).lower()


def _birth_year(date_text: str) -> bool:
    y = re.findall(r"\d{4}", date_text)
    if y:
        return 1900 <= int(y[-1]) <= 2015
    two = re.findall(r"\d{2}$", date_text)                   # 3/4/80
    return bool(two)


def _dob_near_name(s: str) -> bool:
    if DOB_LABEL.search(s):
        return True
    for d in _BIRTH_DATE.finditer(s):
        if not _birth_year(d.group(0)):
            continue
        lo, hi = max(0, d.start() - NEAR), min(len(s), d.end() + NEAR)
        if _NAME.search(s[lo:d.start()]) or _NAME.search(s[d.end():hi]):
            return True
    return False


def string_hits(s: str) -> List[str]:
    """The kinds of PHI found in one string (for the tests; scan() only returns paths)."""
    found = []
    for kind, rx in (("ssn", SSN), ("mrn", MRN), ("phone", PHONE), ("email", EMAIL), ("address", ADDRESS)):
        if rx.search(s):
            found.append(kind)
    if _dob_near_name(s):
        found.append("dob")
    return found


def scan(payload: Any, path: str = "") -> List[str]:
    """Paths of every field in payload that looks like PHI: a blocked key, or a string value with a PHI pattern."""
    out: List[str] = []
    if isinstance(payload, dict):
        for k, v in payload.items():
            p = f"{path}.{k}" if path else str(k)
            if _norm_key(k) in BLOCKED_KEYS:
                out.append(p)
                continue
            out.extend(scan(v, p))
    elif isinstance(payload, list):
        for i, v in enumerate(payload):
            out.extend(scan(v, f"{path}[{i}]"))
    elif isinstance(payload, str):
        if string_hits(payload):
            out.append(path or "$")
    return out
