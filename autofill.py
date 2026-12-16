"""
autofill.py: fill the same patient, insurance and visit details into other systems, without retyping them.

    a record (one patient's details, in Althais's standard fields)
        ├─► a web form in the clinic's EHR or a payer portal: the browser extension fills the fields it was taught,
        │   outlines them, and stops. A person checks the page and presses the site's own Save or Submit.
        └─► an Excel workbook: a template the clinic uses (a log, a payer form, a referral sheet) comes back filled.

Records come from a spreadsheet the clinic uploads (CSV or .xlsx, any column names: they're matched to the standard
fields and the clinic can correct the match), or the built-in made-up set for demos. Site setups ("profiles") store
WHERE each field lives on a site (its id, name or label), never any value. Values travel only when a person asks to
fill, from Althais to that person's browser.

Rules: nothing here clicks a submit, save or send button, anywhere. Record sets are encrypted and per clinic
(row-level security). Logs and the audit trail record counts, never values. Real patient records need the clinic's
BAA with Althais to be signed (the upload asks).
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import re
from typing import Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import DateTime, Integer, String, Text, select, text
from sqlalchemy.orm import Mapped, mapped_column

import crypto_box
from auth import Base, _org_namespace, current_user, engine, get_db

router = APIRouter()
HEADERS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}
MAX_UPLOAD = 10 * 1024 * 1024
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# ── the standard fields: key, label, group, words a form label or column header uses for it ──
FIELDS: List[Tuple[str, str, str, str]] = [
    ("first_name", "First name", "Patient", r"first\s*name|given\s*name|\bfname\b|patient\s*first"),
    ("last_name", "Last name", "Patient", r"last\s*name|surname|family\s*name|\blname\b|patient\s*last"),
    ("dob", "Date of birth", "Patient", r"date\s*of\s*birth|\bdob\b|birth\s*date|birthdate"),
    ("sex", "Sex", "Patient", r"\bsex\b|gender"),
    ("phone", "Phone", "Patient", r"phone|mobile|cell|telephone"),
    ("email", "Email", "Patient", r"e-?mail"),
    ("address1", "Street address", "Patient", r"address(\s*(line)?\s*1)?$|street|addr1|address1"),
    ("city", "City", "Patient", r"\bcity\b|town"),
    ("state", "State", "Patient", r"\bstate\b|province"),
    ("zip", "ZIP", "Patient", r"\bzip\b|postal|zip\s*code"),
    ("mrn", "MRN / account", "Patient", r"\bmrn\b|medical\s*record|^account( no| number)?$|account\s*(no|number|#)|chart\s*(no|number|#)?$|patient\s*id"),
    ("payer", "Insurance", "Insurance", r"insurance(\s*(company|carrier|name|plan))?$|payer|carrier|health\s*plan"),
    ("member_id", "Member ID", "Insurance", r"member\s*id|subscriber\s*id|policy\s*(no|number|#|id)|insured\s*id|insurance\s*id|\bid\s*#"),
    ("group_number", "Group number", "Insurance", r"group\s*(no|number|#|id)?$|group\s*(no|number|#)"),
    ("subscriber_relationship", "Relationship to subscriber", "Insurance", r"relationship|relation\s*to"),
    ("dos", "Date of service", "Visit", r"date\s*of\s*service|\bdos\b|service\s*date|visit\s*date|encounter\s*date"),
    ("provider_npi", "Provider NPI", "Visit", r"\bnpi\b"),
    ("provider_name", "Provider", "Visit", r"rendering|provider(\s*name)?$|physician|attending|doctor"),
    ("diagnosis_1", "Diagnosis 1 (ICD-10)", "Visit", r"(diagnosis|dx|icd(-?10)?)[\s\-]*(code)?[\s\-]*(1|a)?$|primary\s*(dx|diagnosis|icd)"),
    ("diagnosis_2", "Diagnosis 2 (ICD-10)", "Visit", r"(diagnosis|dx|icd)[\s\-]*(code)?[\s\-]*(2|b)$|secondary\s*(dx|diagnosis)"),
    ("cpt_1", "Procedure 1 (CPT)", "Visit", r"(cpt|procedure|hcpcs)[\s\-]*(code)?[\s\-]*1?$"),
    ("cpt_2", "Procedure 2 (CPT)", "Visit", r"(cpt|procedure|hcpcs)[\s\-]*(code)?[\s\-]*2$"),
    ("charge", "Charge ($)", "Visit", r"charge|amount|fee"),
    ("prior_auth", "Prior authorization #", "Visit", r"prior\s*auth|authori[sz]ation\s*(no|number|#)?|\bpa\s*#"),
    ("referral_reason", "Reason for referral", "Visit", r"reason\s*for\s*(referral|visit)|chief\s*complaint|referral\s*reason"),
]
FIELD_KEYS = [f[0] for f in FIELDS]
LABEL_OF = {k: l for k, l, _, _ in FIELDS}
_PAT = {k: re.compile(p, re.I) for k, _, _, p in FIELDS}
# when a header matches several fields, the most specific wins
_ORDER = ["dob", "first_name", "last_name", "member_id", "group_number", "provider_npi", "prior_auth", "dos", "mrn",
          "diagnosis_2", "diagnosis_1", "cpt_2", "cpt_1", "subscriber_relationship", "referral_reason", "zip", "city",
          "state", "email", "phone", "address1", "payer", "provider_name", "sex", "charge"]


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_:*#]+", " ", str(s or ""))).strip()


def match_field(label: str) -> Optional[str]:
    """The standard field a form label or column header means, or None. Exact field keys and labels win."""
    t = _clean(label).lower()
    if not t or len(t) > 80:
        return None
    for k, l, _, _ in FIELDS:
        if t in (k.replace("_", " "), l.lower()):
            return k
    if re.fullmatch(r"name|patient( name)?|full name", t):
        return "full_name"
    for k in _ORDER:
        if _PAT[k].search(t):
            return k
    return None


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Records
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

DEMO_RECORDS = [  # made up: no real people
    {"first_name": "Marisol", "last_name": "Testa", "dob": "1998-04-12", "sex": "F", "phone": "555-0101", "email": "marisol.testa@example.com",
     "address1": "12 Sample St", "city": "Odessa", "state": "TX", "zip": "79761", "mrn": "DEMO-1001", "payer": "Blue Cross Blue Shield of Texas",
     "member_id": "XQZ900000101", "group_number": "G-1234", "subscriber_relationship": "Self", "dos": "2026-12-14",
     "provider_npi": "1111111112", "provider_name": "Dr. Lane Unreal", "diagnosis_1": "N30.00", "cpt_1": "99213", "cpt_2": "81003",
     "charge": "185.00", "prior_auth": "", "referral_reason": "Recurrent urinary tract infections"},
    {"first_name": "Dale", "last_name": "Faux", "dob": "1965-09-30", "sex": "M", "phone": "555-0102", "email": "dale.faux@example.com",
     "address1": "48 Placeholder Ave", "city": "Midland", "state": "TX", "zip": "79701", "mrn": "DEMO-1002", "payer": "Aetna",
     "member_id": "W900000102", "group_number": "88-001", "subscriber_relationship": "Self", "dos": "2026-12-14",
     "provider_npi": "1111111112", "provider_name": "Dr. Lane Unreal", "diagnosis_1": "I10", "diagnosis_2": "E78.5", "cpt_1": "99214",
     "charge": "210.00", "prior_auth": "", "referral_reason": "Blood pressure not at goal on two medicines"},
    {"first_name": "Mia", "last_name": "Notreal", "dob": "2019-02-03", "sex": "F", "phone": "555-0103", "email": "",
     "address1": "7 Fiction Ln", "city": "Odessa", "state": "TX", "zip": "79762", "mrn": "DEMO-1003", "payer": "Texas Medicaid (Superior)",
     "member_id": "TXM900000103", "group_number": "", "subscriber_relationship": "Child", "dos": "2026-12-15",
     "provider_npi": "1111111113", "provider_name": "Dr. Ana Placeholder", "diagnosis_1": "J45.901", "cpt_1": "99214", "cpt_2": "94640",
     "charge": "240.00", "prior_auth": "", "referral_reason": "Asthma with frequent flares"},
    {"first_name": "Grant", "last_name": "Imaginary", "dob": "1988-07-21", "sex": "M", "phone": "555-0104", "email": "grant.i@example.com",
     "address1": "301 Example Blvd", "city": "Austin", "state": "TX", "zip": "78701", "mrn": "DEMO-1004", "payer": "UnitedHealthcare",
     "member_id": "U900000104", "group_number": "UHC-77", "subscriber_relationship": "Self", "dos": "2026-12-15",
     "provider_npi": "1111111112", "provider_name": "Dr. Lane Unreal", "diagnosis_1": "N23", "cpt_1": "99214", "cpt_2": "96372",
     "charge": "260.00", "prior_auth": "PA-DEMO-4410", "referral_reason": "Suspected kidney stone, urology follow-up"},
]


def _date(v) -> str:
    if isinstance(v, (dt.date, dt.datetime)):
        return (v.date() if isinstance(v, dt.datetime) else v).isoformat()
    s = str(v or "").strip()
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", s)
    if m:
        y = int(m.group(3))
        y = y + (2000 if y < 50 else 1900) if y < 100 else y
        return f"{y:04d}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    return s


def read_table(name: str, data: bytes) -> Tuple[List[str], List[List[str]]]:
    """Headers and rows from a CSV or .xlsx (first sheet; the header row is the first row with 2+ non-empty cells)."""
    if name.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        ws = load_workbook(io.BytesIO(data), read_only=True, data_only=True).worksheets[0]
        rows = [[("" if v is None else v) for v in r] for r in ws.iter_rows(values_only=True)]
    else:
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    start = next((i for i, r in enumerate(rows[:20]) if sum(1 for v in r if str(v).strip()) >= 2), None)
    if start is None:
        raise ValueError("Couldn't find a header row (a row with at least two column names).")
    headers = [_clean(h) for h in rows[start]]
    body = [r for r in rows[start + 1:] if any(str(v).strip() for v in r)]
    return headers, body


def guess_columns(headers: List[str]) -> Dict[str, str]:
    """header -> standard field, for the headers that clearly mean one. A field is used once."""
    out, used = {}, set()
    for h in headers:
        k = match_field(h)
        if k and k not in used:
            out[h] = k
            used.add(k)
    return out


def to_records(headers: List[str], rows: List[list], columns: Dict[str, str]) -> List[dict]:
    idx = {h: i for i, h in enumerate(headers)}
    out = []
    for r in rows:
        rec = {}
        for h, k in columns.items():
            if h not in idx or (k not in FIELD_KEYS and k != "full_name"):
                continue
            raw = r[idx[h]] if idx[h] < len(r) else ""
            if k in ("dob", "dos"):
                v = _date(raw)
            elif isinstance(raw, (int, float)) and not isinstance(raw, bool):   # spreadsheets give 79761.0 for 79761
                v = f"{float(raw):.2f}" if k == "charge" else (str(int(raw)) if float(raw).is_integer() else str(raw))
            else:
                v = "" if raw is None else str(raw).strip()
            if k == "full_name":
                if "," in v:
                    last, first = [x.strip() for x in v.split(",", 1)]
                else:
                    first, _, last = v.rpartition(" ")
                    first, last = (first or last).strip(), (last if first else "").strip()
                rec.setdefault("first_name", first)
                rec.setdefault("last_name", last)
            elif v:
                rec[k] = v
        if rec:
            out.append(rec)
    return out


def record_label(r: dict, i: int) -> str:
    name = ", ".join(x for x in (r.get("last_name"), r.get("first_name")) if x) or f"Record {i + 1}"
    bits = [name] + [x for x in (r.get("dob"), r.get("mrn"), r.get("dos")) if x]
    return " · ".join(bits)


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Excel templates
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def plan_workbook(data: bytes) -> dict:
    """How a template will be filled: as a table (a header row; one record per row below it) or as a form (label cells
    with an empty cell to their right). Reported so the person can see it before downloading."""
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(data))
    ws = wb.worksheets[0]
    best = None
    for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, 25)):
        cols = {}
        for c in row:
            k = match_field(c.value) if isinstance(c.value, str) else None
            if k and k not in cols.values():
                cols[c.column] = k
        if len(cols) >= 2 and (not best or len(cols) > len(best[1])):
            best = (row[0].row, cols)
    if best:
        return {"mode": "table", "sheet": ws.title, "header_row": best[0],
                "columns": {ws.cell(row=best[0], column=c).column_letter: k for c, k in best[1].items()}}
    cells = {}
    for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, 200)):
        for c in row:
            if isinstance(c.value, str) and len(c.value) < 60:
                k = match_field(c.value)
                if k and k not in cells.values():
                    right = ws.cell(row=c.row, column=c.column + 1)
                    below = ws.cell(row=c.row + 1, column=c.column)
                    target = right if right.value in (None, "") else below if below.value in (None, "") else None
                    if target is not None:
                        cells[target.coordinate] = k
    return {"mode": "form", "sheet": ws.title, "cells": cells}


def fill_workbook(data: bytes, records: List[dict], plan: Optional[dict] = None) -> Tuple[bytes, dict]:
    """The template with the records written in; formatting, formulas and other sheets are kept. Table mode writes one
    row per record from the first empty row under the header; form mode writes the first record."""
    from openpyxl import load_workbook
    plan = plan or plan_workbook(data)
    wb = load_workbook(io.BytesIO(data))
    ws = wb[plan["sheet"]]
    written = 0
    if plan["mode"] == "table":
        from openpyxl.utils import column_index_from_string
        cols = {column_index_from_string(L): k for L, k in plan["columns"].items()}
        r = plan["header_row"] + 1
        while any(ws.cell(row=r, column=c).value not in (None, "") for c in cols):
            r += 1
        for rec in records:
            for c, k in cols.items():
                if rec.get(k) not in (None, ""):
                    ws.cell(row=r, column=c, value=rec[k])
                    written += 1
            r += 1
        summary = {"mode": "table", "rows": len(records), "cells": written}
    else:
        rec = records[0] if records else {}
        for coord, k in plan["cells"].items():
            if rec.get(k) not in (None, ""):
                ws[coord] = rec[k]
                written += 1
        summary = {"mode": "form", "rows": 1 if records else 0, "cells": written}
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue(), summary


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Site setups (where each field is on a page; never a value)
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

_DESC_KEYS = {"id", "name", "aria", "label", "placeholder", "css", "tag", "type"}


def clean_profile(raw: dict) -> dict:
    """A site setup from the extension, checked: host, optional path prefix, and per field a descriptor of the element
    (id, name, aria-label, label text, placeholder, a CSS path, tag, input type). Anything else, values above all, is
    dropped."""
    host = str(raw.get("host") or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9.\-]+(:\d+)?", host):
        raise ValueError("A setup needs the site's host name.")
    path = str(raw.get("path") or "/")[:200]
    fields = {}
    for k, d in (raw.get("fields") or {}).items():
        if k not in FIELD_KEYS or not isinstance(d, dict):
            continue
        dd = {kk: str(v)[:200] for kk, v in d.items() if kk in _DESC_KEYS and v not in (None, "")}
        if dd.get("tag", "").lower() not in ("input", "select", "textarea"):
            continue
        if dd.get("type", "").lower() in ("submit", "button", "image", "reset", "hidden", "password", "file"):
            continue
        fields[k] = dd
    return {"host": host, "path": path, "fields": fields}


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Storage
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def _now():
    return dt.datetime.utcnow()


class AutofillStore(Base):
    __tablename__ = "autofill_store"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_key: Mapped[str] = mapped_column(String(255), index=True)
    kind: Mapped[str] = mapped_column(String(16))                 # records | profile
    key: Mapped[str] = mapped_column(String(255))                 # record set name, or host+path
    title: Mapped[str] = mapped_column(String(300), default="")
    basis: Mapped[str] = mapped_column(String(16), default="synthetic")
    sealed: Mapped[str] = mapped_column(Text, default="")         # records: encrypted; profile: plain JSON (no values)
    created_by: Mapped[str] = mapped_column(String(255), default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


Base.metadata.create_all(engine, tables=[AutofillStore.__table__])


def enable_rls(conn) -> bool:
    if conn.dialect.name != "postgresql":
        return False
    import agent_loop as al
    conn.execute(text("ALTER TABLE autofill_store ENABLE ROW LEVEL SECURITY"))
    conn.execute(text("ALTER TABLE autofill_store FORCE ROW LEVEL SECURITY"))
    conn.execute(text("DROP POLICY IF EXISTS autofill_store_tenant ON autofill_store"))
    conn.execute(text(f"CREATE POLICY autofill_store_tenant ON autofill_store USING (org_key = current_setting('{al.RLS_SETTING}', true)) "
                      f"WITH CHECK (org_key = current_setting('{al.RLS_SETTING}', true))"))
    return True


try:
    with engine.begin() as _c:
        enable_rls(_c)
except Exception as _e:
    print(f"[AUTOFILL] row-level security not enabled: {type(_e).__name__}", flush=True)


def _scope(db, org):
    import agent_loop as al
    al.scope(db, org)


def record_sets(db, org) -> List[dict]:
    out = [{"id": "demo", "title": "Made-up patients (demo)", "basis": "synthetic", "count": len(DEMO_RECORDS)}]
    _scope(db, org)
    for r in db.scalars(select(AutofillStore).where(AutofillStore.org_key == org, AutofillStore.kind == "records").order_by(AutofillStore.id)):
        out.append({"id": str(r.id), "title": r.title, "basis": r.basis, "count": len(_unseal(r))})
    return out


def _unseal(row) -> List[dict]:
    return json.loads(crypto_box.open_text(row.sealed, "autofill", "PHI_ENC_KEY"))


def records_of(db, org, set_id: str) -> List[dict]:
    if set_id == "demo":
        return DEMO_RECORDS
    _scope(db, org)
    try:
        row = db.get(AutofillStore, int(set_id))
    except ValueError:
        row = None
    if not row or row.org_key != org or row.kind != "records":
        raise HTTPException(status_code=404, detail="No such record set.")
    return _unseal(row)


def profile_for(db, org, host: str, path: str = "/") -> Optional[dict]:
    _scope(db, org)
    best = None
    for r in db.scalars(select(AutofillStore).where(AutofillStore.org_key == org, AutofillStore.kind == "profile")):
        p = json.loads(r.sealed)
        if p["host"] == host and path.startswith(p.get("path") or "/") and (not best or len(p["path"]) > len(best["path"])):
            best = p
    return best


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Who is asking: the signed-in person (pages) or a paired extension (Bearer token)
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def _who(request: Request, db, authorization: Optional[str]) -> Tuple[str, str]:
    if authorization:
        import extension_api
        a = extension_api._auth(db, authorization)
        if not a:
            raise HTTPException(status_code=401, detail="That extension token isn't valid. Pair the extension again.")
        return a[0], f"extension:{a[2] if len(a) > 2 and a[2] else a[1]}"     # the paired person's user id
    user = current_user(request, db)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in first.")
    if (user.role or "viewer") == "viewer":              # front desk, providers, billers and admins may
        raise HTTPException(status_code=403, detail="Your role can't use autofill.")
    if not (user.organization or "").strip():
        raise HTTPException(status_code=400, detail="Add your clinic's name in Settings first.")
    return _org_namespace(user), user.email


def _audit(db, org, who, what, detail):
    try:
        import agent_loop as al
        al.audit(db, org, who, what, detail=detail)
    except Exception:
        pass


def _err(e: HTTPException):
    return JSONResponse({"error": e.detail, "detail": e.detail}, status_code=e.status_code, headers=HEADERS)


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  API
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Capture: a person presses "Capture from this page" in one system; the details go into the clinic's shared record set
#  ("Captured from browser"), ready to fill into another system or an Excel template.
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

CAPTURED = "__captured__"


def _norm_value(k: str, v) -> str:
    v = re.sub(r"\s+", " ", str(v or "")).strip()[:200]
    if k in ("dob", "dos"):
        return _date(v)
    if k == "sex":
        return {"female": "F", "f": "F", "male": "M", "m": "M"}.get(v.lower(), v)
    if k == "state" and len(v) == 2:
        return v.upper()
    return v


def merge_record(recs: List[dict], new: dict) -> Tuple[int, bool]:
    """Add the captured details to the record they belong to (same MRN, or same name and date of birth), else append a
    new record. Returns (index, created). New non-empty values replace old ones: the screen just read is the latest."""
    def same(r):
        if new.get("mrn") and r.get("mrn"):
            return new["mrn"] == r["mrn"]
        keys = ("last_name", "first_name", "dob")
        return all(new.get(k) for k in keys) and all((r.get(k) or "").lower() == new[k].lower() for k in keys)
    for i, r in enumerate(recs):
        if same(r):
            r.update({k: v for k, v in new.items() if v})
            return i, False
    recs.append({k: v for k, v in new.items() if v})
    return len(recs) - 1, True


def capture_allowed(db, who: str) -> Tuple[bool, str]:
    """Reading a patient's details off a screen is patient data: only under a recorded BAA, or in test mode (made-up
    patients only). who: an email (signed in) or "extension:<user id>" (a paired browser)."""
    import agent_loop as al
    import billing_activation as ba
    import clinic_setup as cs
    from auth import User
    if who.startswith("extension:"):
        uid = who.split(":", 1)[1]
        u = db.get(User, int(uid)) if uid.isdigit() else None
    else:
        u = db.scalar(select(User).where(User.email == who))
    if not u:
        return False, "Unknown user."
    org = ba.org_of(u)
    if (cs.load(db, org).get("baa") or {}).get("signedAt"):
        return True, "baa"
    if al.is_sandbox(org):
        return True, "test_mode"
    return False, ("Capturing patient details needs your clinic's BAA with Althais recorded (Clinic Setup), "
                   "or test mode with made-up patients.")


@router.get("/api/autofill/fields")
def api_fields():
    return {"fields": [{"key": k, "label": l, "group": g} for k, l, g, _ in FIELDS],
            "patterns": {k: p for k, _, _, p in FIELDS}}


@router.get("/api/autofill/records")
def api_records(request: Request, set: str = "", q: str = "", authorization: Optional[str] = Header(None), db=Depends(get_db)):
    try:
        org, _ = _who(request, db, authorization)
        sets = record_sets(db, org)
        if not set:
            return JSONResponse({"sets": sets}, headers=HEADERS)
        recs = records_of(db, org, set)
    except HTTPException as e:
        return _err(e)
    ql = q.strip().lower()
    items = [{"index": i, "label": record_label(r, i)} for i, r in enumerate(recs)]
    if ql:
        items = [x for x in items if ql in x["label"].lower()]
    return JSONResponse({"sets": sets, "items": items[:50]}, headers=HEADERS)


@router.get("/api/autofill/record")
def api_record(request: Request, set: str, index: int, host: str = "", authorization: Optional[str] = Header(None), db=Depends(get_db)):
    """One record's values, for a fill a person asked for. Audited (count only)."""
    try:
        org, who = _who(request, db, authorization)
        recs = records_of(db, org, set)
    except HTTPException as e:
        return _err(e)
    if not 0 <= index < len(recs):
        return _err(HTTPException(status_code=404, detail="No such record."))
    _audit(db, org, who, "autofill.record_used", f"set {set}, {len(recs[index])} fields, {host[:100]}")
    db.commit()
    return JSONResponse({"values": recs[index], "label": record_label(recs[index], index)}, headers=HEADERS)


@router.post("/api/autofill/capture")
async def api_capture(request: Request, authorization: Optional[str] = Header(None), db=Depends(get_db)):
    """{"host": "...", "values": {field: value}} from the extension's Capture from this page. Only standard fields are
    kept. Audited with counts, never values."""
    try:
        org, who = _who(request, db, authorization)
        ok, why = capture_allowed(db, who)
        email = who
        if not ok:
            raise HTTPException(status_code=403, detail=why)
        body = await request.json()
        vals = {k: _norm_value(k, v) for k, v in (body.get("values") or {}).items() if k in FIELD_KEYS and str(v or "").strip()}
        if not vals:
            raise HTTPException(status_code=400, detail="Nothing to capture: no filled fields matched on this page.")
    except HTTPException as e:
        return _err(e)
    _scope(db, org)
    row = db.scalar(select(AutofillStore).where(AutofillStore.org_key == org, AutofillStore.kind == "records", AutofillStore.key == CAPTURED))
    recs = _unseal(row) if row else []
    idx, created = merge_record(recs, vals)
    if not row:
        row = AutofillStore(org_key=org, kind="records", key=CAPTURED, title="Captured from browser", basis="real" if why == "baa" else "synthetic",
                            created_by=email)
        db.add(row)
    row.sealed = crypto_box.seal_text(json.dumps(recs), "autofill", "PHI_ENC_KEY")
    db.flush()
    _audit(db, org, who, "autofill.captured", f"{len(vals)} fields from {str(body.get('host', ''))[:100]}, {'new' if created else 'updated'} record")
    db.commit()
    return JSONResponse({"set": str(row.id), "index": idx, "created": created, "fields": len(vals),
                         "label": record_label(recs[idx], idx)}, headers=HEADERS)


@router.get("/api/autofill/profile")
def api_get_profile(request: Request, host: str, path: str = "/", authorization: Optional[str] = Header(None), db=Depends(get_db)):
    try:
        org, _ = _who(request, db, authorization)
    except HTTPException as e:
        return _err(e)
    return JSONResponse({"profile": profile_for(db, org, host.lower(), path)}, headers=HEADERS)


@router.put("/api/autofill/profile")
async def api_put_profile(request: Request, authorization: Optional[str] = Header(None), db=Depends(get_db)):
    try:
        org, who = _who(request, db, authorization)
        prof = clean_profile(await request.json())
    except HTTPException as e:
        return _err(e)
    except ValueError as e:
        return _err(HTTPException(status_code=400, detail=str(e)))
    key = f"{prof['host']}{prof['path']}"[:255]
    _scope(db, org)
    row = db.scalar(select(AutofillStore).where(AutofillStore.org_key == org, AutofillStore.kind == "profile", AutofillStore.key == key))
    if not row:
        row = AutofillStore(org_key=org, kind="profile", key=key, title=prof["host"], created_by=who)
        db.add(row)
    row.sealed = json.dumps(prof)
    _audit(db, org, who, "autofill.setup_saved", f"{prof['host']}: {len(prof['fields'])} fields")
    db.commit()
    return JSONResponse({"saved": len(prof["fields"]), "host": prof["host"]}, headers=HEADERS)


@router.get("/api/autofill/profiles")
def api_profiles(request: Request, authorization: Optional[str] = Header(None), db=Depends(get_db)):
    try:
        org, _ = _who(request, db, authorization)
    except HTTPException as e:
        return _err(e)
    _scope(db, org)
    rows = db.scalars(select(AutofillStore).where(AutofillStore.org_key == org, AutofillStore.kind == "profile").order_by(AutofillStore.key))
    return JSONResponse({"profiles": [{"key": r.key, **json.loads(r.sealed)} for r in rows]}, headers=HEADERS)


@router.delete("/api/autofill/profile")
def api_delete_profile(request: Request, key: str, authorization: Optional[str] = Header(None), db=Depends(get_db)):
    try:
        org, _ = _who(request, db, authorization)
    except HTTPException as e:
        return _err(e)
    _scope(db, org)
    n = 0
    for r in db.scalars(select(AutofillStore).where(AutofillStore.org_key == org, AutofillStore.kind == "profile", AutofillStore.key == key)):
        db.delete(r)
        n += 1
    db.commit()
    return {"deleted": n}


@router.post("/api/autofill/records/preview")
async def api_preview(request: Request, file: UploadFile = File(...), db=Depends(get_db)):
    """Read an uploaded spreadsheet's headers and guess which standard field each column is. Nothing is stored."""
    try:
        _who(request, db, None)
        data = await file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(status_code=413, detail="Over 10 MB.")
        headers, rows = read_table(file.filename or "", data)
    except HTTPException as e:
        return _err(e)
    except Exception as e:
        return _err(HTTPException(status_code=400, detail=f"Couldn't read that file: {str(e)[:150]}"))
    return JSONResponse({"headers": headers, "rows": len(rows), "columns": guess_columns(headers)}, headers=HEADERS)


@router.post("/api/autofill/records")
async def api_upload_records(request: Request, file: UploadFile = File(...), title: str = Form(""), columns: str = Form(""),
                             basis: str = Form("synthetic"), baa_signed: str = Form(""), db=Depends(get_db)):
    try:
        org, who = _who(request, db, None)
        if basis not in ("synthetic", "de_identified", "real"):
            raise HTTPException(status_code=400, detail="Say what kind of data this is.")
        if basis == "real" and baa_signed != "yes":
            raise HTTPException(status_code=400, detail="Real patient records need a signed BAA between the clinic and Althais first.")
        data = await file.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(status_code=413, detail="Over 10 MB.")
        headers, rows = read_table(file.filename or "", data)
        cols = json.loads(columns) if columns else guess_columns(headers)
        if not isinstance(cols, dict):
            raise HTTPException(status_code=400, detail="columns must map header -> field")
        recs = to_records(headers, rows, cols)
        if not recs:
            raise HTTPException(status_code=400, detail="No rows matched any field. Check the column matches.")
    except HTTPException as e:
        return _err(e)
    except (ValueError, UnicodeDecodeError) as e:
        return _err(HTTPException(status_code=400, detail=f"Couldn't read that file: {str(e)[:150]}"))
    _scope(db, org)
    row = AutofillStore(org_key=org, kind="records", key=(title or file.filename or "records")[:255], title=(title or file.filename or "Records")[:300],
                        basis=basis, sealed=crypto_box.seal_text(json.dumps(recs), "autofill", "PHI_ENC_KEY"), created_by=who)
    db.add(row)
    _audit(db, org, who, "autofill.records_uploaded", f"{len(recs)} records, {basis}")
    db.commit()
    return JSONResponse({"id": str(row.id), "records": len(recs), "fields": sorted({k for r in recs for k in r})}, headers=HEADERS)


@router.delete("/api/autofill/records/{set_id}")
def api_delete_records(set_id: str, request: Request, db=Depends(get_db)):
    try:
        org, _ = _who(request, db, None)
    except HTTPException as e:
        return _err(e)
    _scope(db, org)
    try:
        row = db.get(AutofillStore, int(set_id))
    except ValueError:
        row = None
    if not row or row.org_key != org or row.kind != "records":
        return _err(HTTPException(status_code=404, detail="No such record set."))
    db.delete(row)
    db.commit()
    return {"deleted": 1}


@router.post("/api/autofill/excel/plan")
async def api_excel_plan(request: Request, template: UploadFile = File(...), db=Depends(get_db)):
    try:
        _who(request, db, None)
        data = await template.read(MAX_UPLOAD + 1)
        plan = plan_workbook(data)
    except HTTPException as e:
        return _err(e)
    except Exception as e:
        return _err(HTTPException(status_code=400, detail=f"Couldn't read that workbook: {str(e)[:150]}"))
    plan["labels"] = {k: LABEL_OF.get(v, v) for k, v in (plan.get("columns") or plan.get("cells") or {}).items()}
    return JSONResponse(plan, headers=HEADERS)


@router.post("/api/autofill/excel")
async def api_excel(request: Request, template: UploadFile = File(...), set: str = Form("demo"), indices: str = Form(""),
                    db=Depends(get_db)):
    """The template filled with the chosen records (all, or the indices given). Returned as a download; not stored."""
    try:
        org, who = _who(request, db, None)
        recs = records_of(db, org, set)
        if indices.strip():
            pick = [int(x) for x in indices.split(",") if x.strip()]
            recs = [recs[i] for i in pick if 0 <= i < len(recs)]
        data = await template.read(MAX_UPLOAD + 1)
        if len(data) > MAX_UPLOAD:
            raise HTTPException(status_code=413, detail="Over 10 MB.")
        out, summary = fill_workbook(data, recs)
    except HTTPException as e:
        return _err(e)
    except Exception as e:
        return _err(HTTPException(status_code=400, detail=f"Couldn't fill that workbook: {str(e)[:150]}"))
    _audit(db, org, who, "autofill.excel_filled", f"{summary['rows']} records, {summary['cells']} cells")
    db.commit()
    name = re.sub(r"[^A-Za-z0-9._ -]", "", (template.filename or "template.xlsx").rsplit(".", 1)[0])[:60] or "filled"
    return Response(out, media_type=XLSX_MIME, headers={**HEADERS, "Content-Disposition": f'attachment; filename="{name}-filled.xlsx"',
                                                        "X-Autofill-Summary": json.dumps(summary)})


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Page
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

# What task mining saw being typed into more than one system, in autofill's terms. The observer only knows coarse field
# types (it never keeps values); these are the standard fields each one becomes.
MINED_TO_FIELDS: Dict[str, List[str]] = {
    "member_id": ["member_id"], "patient_id": ["mrn"], "dob": ["dob"], "date": ["dos"], "person_name": ["first_name", "last_name"],
    "procedure_code": ["cpt_1"], "diagnosis_code": ["diagnosis_1"], "amount": ["charge"], "payer": ["payer"], "npi": ["provider_npi"],
    "phone": ["phone"], "address": ["address1", "city", "state", "zip"],
}


def mined_suggestions(flows: List[dict], profile_hosts: List[str]) -> dict:
    """flows: observe workflows (observe_mining.workflows). Returns one row per re-typed field type: how often a week it is
    typed into 2+ systems, in which workflows and on which sites, which standard fields autofill uses for it, and the sites
    that still need Set up this page."""
    labels = {k: lbl for k, lbl, _, _ in FIELDS}
    rows: Dict[str, dict] = {}
    for w in flows:
        hosts = []
        for sc in w.get("screens", []):
            h = sc.split(" | ")[0].split("/")[0].lower()
            if "." in h and h not in hosts:
                hosts.append(h)
        for r in w.get("rekeyed", []):
            t = r["fieldType"]
            row = rows.setdefault(t, {"fieldType": t, "fields": [{"key": k, "label": labels[k]} for k in MINED_TO_FIELDS.get(t, [])],
                                      "perWeek": 0.0, "workflows": [], "apps": [], "hosts": []})
            row["perWeek"] += r["share"] * w.get("runsPerWeek", 0)
            row["workflows"].append({"name": w["name"], "share": r["share"], "runsPerWeek": w.get("runsPerWeek", 0)})
            row["apps"] += [a for a in w.get("apps", []) if a not in row["apps"]]
            row["hosts"] += [h for h in hosts if h not in row["hosts"]]
    out = sorted(rows.values(), key=lambda x: -x["perWeek"])
    for x in out:
        x["perWeek"] = round(x["perWeek"], 1)
        x["coveredBy"] = "autofill" if x["fields"] else None
        x["notSetUp"] = [h for h in x["hosts"] if not any(p == h or p.endswith("." + h) or h.endswith("." + p) for p in profile_hosts)]
    hosts_all = sorted({h for x in out for h in x["hosts"] if x["fields"]})
    return {"fields": out, "sitesToSetUp": [h for h in hosts_all if h not in {p for p in profile_hosts}],
            "covered": sum(1 for x in out if x["fields"]), "total": len(out)}


@router.get("/api/autofill/suggestions")
def api_suggestions(request: Request, db=Depends(get_db)):
    """Signed-in staff only (not the extension): reads task mining for this clinic."""
    import billing_activation as ba
    import observe as obs
    import observe_mining as om
    user = current_user(request, db)
    if not user:
        return JSONResponse({"error": "Sign in."}, status_code=401)
    org = ba.org_of(user)
    obs.al.scope(db, org)
    ev = obs._events(db, org)
    sess = om.sessions(ev) if ev else []
    flows = om.workflows(sess) if sess else []
    ns = _org_namespace(user)
    _scope(db, ns)
    hosts = [r.title for r in db.scalars(select(AutofillStore).where(AutofillStore.org_key == ns, AutofillStore.kind == "profile"))]
    out = mined_suggestions(flows, hosts)
    out.update({"steps": len(ev), "workflows": len(flows)})
    return JSONResponse(out, headers=HEADERS)


@router.get("/autofill", response_class=HTMLResponse)
def autofill_page(request: Request, db=Depends(get_db)):
    user = current_user(request, db)
    if not user:
        return RedirectResponse("/login?next=/autofill", status_code=303)
    return HTMLResponse(PAGE, headers=HEADERS)


PAGE = """<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<meta name=robots content=noindex><title>Autofill · Althais</title><style>
:root{--ink:#17202b;--ink2:#465363;--muted:#6b7785;--line:#dfe4ea;--soft:#f4f6f9;--card:#fff;--bg:#eef1f4;--good:#17784a;--good-bg:#e7f4ec;--bad:#9b2c2c}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
header{background:var(--card);border-bottom:1px solid var(--line);padding:14px 22px}header h1{font-size:18px;margin:0;font-weight:600}header p{margin:2px 0 0;color:var(--muted);font-size:13px}
main{max-width:1100px;margin:0 auto;padding:16px 22px;display:grid;grid-template-columns:1fr 1fr;gap:16px}@media(max-width:900px){main{grid-template-columns:1fr}}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px}section.wide{grid-column:1/-1}
h2{font-size:15px;margin:0 0 4px;font-weight:600}p.lede{margin:0 0 10px;color:var(--ink2);font-size:13px}
button,select,input{font:inherit;font-size:13px}select,input[type=text]{height:32px;border:1px solid var(--line);border-radius:8px;padding:0 8px;background:#fff}
button{height:32px;border:1px solid var(--line);border-radius:8px;background:#fff;padding:0 12px;cursor:pointer}button.primary{background:var(--ink);color:#fff;border-color:var(--ink)}
table{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:8px}th,td{text-align:left;padding:5px 6px;border-bottom:1px solid var(--line);vertical-align:top}th{color:var(--ink2);font-weight:600;font-size:12px}
.fine{font-size:12px;color:var(--muted)}.err{color:var(--bad);font-size:12.5px;min-height:18px}.ok{color:var(--good);font-size:12.5px}
.flow{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:6px}.flow div{background:var(--soft);border-radius:10px;padding:10px 12px;font-size:12.5px;color:var(--ink2)}.flow b{display:block;color:var(--ink);font-size:13px}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:8px 0}
.pill{display:inline-block;background:var(--soft);border-radius:99px;padding:1px 8px;margin:1px 3px 1px 0;font-size:12px;color:var(--ink2)}.pill.todo{background:#fff4e0;color:#8a5300}.pill.done{background:var(--good-bg);color:var(--good)}
.big{font-size:20px;font-weight:600;color:var(--ink)}
.steps3{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}.steps3>div{display:grid;grid-template-columns:28px 1fr;column-gap:10px;align-items:start}
.steps3 .n{grid-row:span 2;width:26px;height:26px;border-radius:50%;background:var(--soft);display:inline-flex;align-items:center;justify-content:center;font-weight:600;font-size:13px;color:var(--ink2)}
.steps3 b{font-size:14px}.steps3 span:last-child{color:var(--ink2);font-size:13px}@media(max-width:760px){.steps3{grid-template-columns:1fr}}
</style></head><body>
<header><h1>Autofill</h1><p>Type a patient's details once; Althais fills them into your EHR, payer portals and spreadsheets.</p></header>
<main>
<section class=wide id=mined><h2>What task mining saw being typed twice</h2><p class=lede>From the screens your staff agreed to record on <a href="/v4/emr/task-mining" target=_top>Task mining</a>: fields typed into more than one system in the same task. No values are ever recorded, only which kind of field it was.</p><div id=minedBody class=fine>Loading…</div></section>
<section class=wide><div class=steps3>
<div><span class=n>1</span><b>Records</b><span>Upload a patient spreadsheet (any column names), or capture a patient from a chart.</span></div>
<div><span class=n>2</span><b>Web forms</b><span>In the extension: <i>Set up this page</i> once, then <i>Fill</i>. Or <i>Capture</i> on a chart, <i>Fill</i> in the portal.</span></div>
<div><span class=n>3</span><b>Excel</b><span>Upload a template you already use; download it filled.</span></div></div>
<p class=fine style="margin:10px 0 0">It fills and outlines the fields. A person always presses the site's own Save or Submit.</p></section>
<section><h2>Record sets</h2><p class=lede>The patients autofill can use.</p><table id=sets></table>
<h2 style="margin-top:16px">Add a spreadsheet</h2><form id=upForm><div class=row><input type=file name=file accept=.csv,.xlsx required> <input type=text name=title placeholder="Name, e.g. December registrations"></div>
<div id=cols class=fine></div>
<p class=fine><label><input type=radio name=basis value=synthetic checked> Made-up</label> <label><input type=radio name=basis value=de_identified> De-identified</label>
<label><input type=radio name=basis value=real> Real patients</label> <label><input type=checkbox name=baa_signed value=yes> Our BAA with Althais is signed</label></p>
<input type=hidden name=columns><div class=err id=upErr></div><button class=primary type=submit>Save record set</button></form></section>
<section><h2>Fill an Excel template</h2><p class=lede>The workbook comes back with the records written in. Formatting and formulas are kept. Nothing is stored. <a href="/static/demo/referral-log-template.xlsx" download>Example template</a></p>
<form id=xlForm><div class=row><input type=file name=template accept=.xlsx,.xlsm required></div><div class=row><label class=fine>Records <select name=set id=xlSet></select></label>
<input type=text name=indices placeholder="Which rows (e.g. 0,2) — blank for all" style="width:240px"></div><div id=plan class=fine></div><div class=err id=xlErr></div>
<button class=primary type=submit>Fill and download</button></form></section>
<section class=wide><h2>Pages set up for autofill</h2><p class=lede>Where each field is on each site (never any patient's details). Made by the extension's <i>Set up this page</i>.</p><table id=profiles></table></section>
</main>
<script>
const $=s=>document.querySelector(s),el=(t,c,x)=>{const e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e};
let FIELDS=[];
async function j(u,o){const r=await fetch(u,o);let b={};try{b=await r.json()}catch(_){}if(!r.ok)throw new Error(b.error||b.detail||('Error '+r.status));return b}
async function load(){FIELDS=(await j('/api/autofill/fields')).fields;const s=await j('/api/autofill/records');const T=$('#sets');T.textContent='';
  T.insertAdjacentHTML('beforeend','<tr><th>Name</th><th>Kind</th><th>Records</th><th></th></tr>');$('#xlSet').textContent='';
  for(const x of s.sets){const tr=el('tr');tr.append(el('td',null,x.title),el('td',null,{synthetic:'made-up',de_identified:'de-identified',real:'real'}[x.basis]||x.basis),el('td',null,String(x.count)));
    const td=el('td');if(x.id!=='demo'){const b=el('button',null,'Delete');b.onclick=async()=>{if(confirm('Delete this record set?')){await j('/api/autofill/records/'+x.id,{method:'DELETE'});load()}};td.append(b)}tr.append(td);T.append(tr);
    const o=el('option',null,x.title);o.value=x.id;$('#xlSet').append(o)}
  const p=await j('/api/autofill/profiles');const P=$('#profiles');P.textContent='';P.insertAdjacentHTML('beforeend','<tr><th>Site</th><th>Fields</th><th></th></tr>');
  if(!p.profiles.length)P.insertAdjacentHTML('beforeend','<tr><td colspan=3 class=fine>None yet.</td></tr>');
  for(const x of p.profiles){const tr=el('tr');tr.append(el('td',null,x.host+(x.path&&x.path!=='/'?x.path:'')),el('td','fine',Object.keys(x.fields).map(k=>(FIELDS.find(f=>f.key===k)||{}).label||k).join(', ')));
    const td=el('td');const b=el('button',null,'Delete');b.onclick=async()=>{await j('/api/autofill/profile?key='+encodeURIComponent(x.key),{method:'DELETE'});load()};td.append(b);tr.append(td);P.append(tr)}}
$('#upForm input[type=file]').onchange=async ev=>{$('#upErr').textContent='';const f=ev.target.files[0];if(!f)return;const fd=new FormData();fd.append('file',f);
  try{const g=await j('/api/autofill/records/preview',{method:'POST',body:fd});const C=$('#cols');C.textContent=g.rows+' rows. Match each column:';
    const map={...g.columns};const t=el('table');for(const h of g.headers){if(!h)continue;const tr=el('tr');tr.append(el('td',null,h));const s=el('select');s.append(new Option('(skip)',''));s.append(new Option('Full name (split into first/last)','full_name'));
      for(const f of FIELDS)s.append(new Option(f.label,f.key));s.value=map[h]||'';s.onchange=()=>{if(s.value)map[h]=s.value;else delete map[h];$('#upForm [name=columns]').value=JSON.stringify(map)};
      const td=el('td');td.append(s);tr.append(td);t.append(tr)}C.append(t);$('#upForm [name=columns]').value=JSON.stringify(map)}catch(e){$('#upErr').textContent=e.message}};
$('#upForm').onsubmit=async ev=>{ev.preventDefault();$('#upErr').textContent='';try{const r=await j('/api/autofill/records',{method:'POST',body:new FormData(ev.target)});
  $('#upErr').className='ok';$('#upErr').textContent=r.records+' records saved.';ev.target.reset();$('#cols').textContent='';load()}catch(e){$('#upErr').className='err';$('#upErr').textContent=e.message}};
$('#xlForm [name=template]').onchange=async ev=>{const f=ev.target.files[0];if(!f)return;const fd=new FormData();fd.append('template',f);
  try{const p=await j('/api/autofill/excel/plan',{method:'POST',body:fd});$('#plan').textContent=(p.mode==='table'?'Table: one row per record under row '+p.header_row+'. ':'Form: ')+
    Object.entries(p.labels).map(([c,l])=>c+' ← '+l).join(', ')||'No fields recognized in this template.'}catch(e){$('#plan').textContent=e.message}};
$('#xlForm').onsubmit=async ev=>{ev.preventDefault();$('#xlErr').textContent='';const r=await fetch('/api/autofill/excel',{method:'POST',body:new FormData(ev.target)});
  if(!r.ok){let b={};try{b=await r.json()}catch(_){}$('#xlErr').textContent=b.error||'Error';return}
  const blob=await r.blob();const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=(r.headers.get('Content-Disposition')||'').split('filename=')[1]?.replace(/"/g,'')||'filled.xlsx';a.click()};
async function mined(){const B=$('#minedBody');let m;try{m=await j('/api/autofill/suggestions')}catch(e){B.textContent=e.message;return}
  B.textContent='';if(!m.fields.length){B.innerHTML=m.steps?'Nothing re-typed across systems yet in '+m.steps.toLocaleString()+' recorded steps.':'No task mining yet. Once staff record a few days on <a href="/v4/emr/task-mining" target=_top>Task mining</a>, the fields they type twice show up here.';return}
  const per=m.fields.reduce((a,x)=>a+(x.fields.length?x.perWeek:0),0);
  B.insertAdjacentHTML('beforeend','<div class=row><span class=big>'+Math.round(per)+'</span> times a week a field autofill knows is typed again into a second system, across '+m.workflows+' recorded task'+(m.workflows==1?'':'s')+'.</div>');
  const T=el('table');T.insertAdjacentHTML('beforeend','<tr><th>Typed twice</th><th>A week</th><th>In</th><th>Autofill fields</th><th>Sites</th></tr>');
  for(const x of m.fields){const tr=el('tr');tr.append(el('td',null,x.fieldType.replace(/_/g,' ')),el('td',null,String(x.perWeek)));
    tr.append(el('td',null,x.workflows.map(w=>w.name+' ('+Math.round(w.share*100)+'% of runs)').join('; ')));
    const f=el('td');if(x.fields.length)x.fields.forEach(k=>f.append(el('span','pill',k.label)));else f.append(el('span','fine','Not an autofill field yet'));tr.append(f);
    const h=el('td');x.hosts.forEach(k=>h.append(el('span','pill '+(x.notSetUp.includes(k)?'todo':'done'),(x.notSetUp.includes(k)?'set up: ':'✓ ')+k)));tr.append(h);T.append(tr)}
  B.append(T);if(m.sitesToSetUp.length)B.insertAdjacentHTML('beforeend','<p class=fine>Next: open each orange site in the browser extension and press <i>Set up this page</i> once. After that, <i>Capture</i> on the first system and <i>Fill</i> on the second replaces the re-typing.</p>')}
load();mined();
</script></body></html>"""
