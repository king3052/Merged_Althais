"""
clinic_program/vbc.py: the value-based care module (addendum, Change 3). Suggestions for a coder; never a code on a claim.

  1. HCC suggestions. A visit note in; out come conditions the note DOCUMENTS AND ADDRESSES (MEAT: monitored, evaluated,
     assessed or treated) that the visit didn't code, each with the note's own words as evidence. Every suggestion
     carries a verbatim quote, which is checked against the note; a quote that isn't in the note drops the suggestion.
     Negated ("denies diabetes"), family ("mother has CHF") and history-only mentions are not suggested.
     A coder accepts or rejects each one (rejecting needs a reason). Nothing is added to a claim here.
  2. Quality gaps. Structured facts per patient (problems, last A1c, last BP, last colorectal screening) in; a CSV of open
     gaps out, keyed by a pseudonymous patient reference (HMAC with the clinic's key), never a name or date of birth.
  3. Acceptance tracking. Accepted / rejected / pending per category and per source, so a mapping or a prompt that
     coders keep rejecting is visible.

Two extractors, both checked the same way:
  rules   deterministic: a phrase list per code, negation and family-history filters, a MEAT word in the same sentence.
          Runs without a model; the default.
  model   chart_extract's backends (Gemini on Vertex under the BAA, or a BAA-covered OpenAI-compatible server). A real
          note goes only to a BAA-covered backend, de-identified first (deid.py), exactly as chart_extract does.

MAPPING AND LICENSING. The mapping shipped here (TEST_MAPPING) is a SMALL SYNTHETIC TEST MAPPING with made-up category
names ("TEST-DM"...). It is NOT the CMS-HCC model and must not be used for real risk adjustment. For real use, load the
CMS-HCC ICD-10 mapping CMS publishes for the payment year with load_mapping(): CMS's risk adjustment model software and
mappings are US government works, and ICD-10-CM is published by CDC/NCHS; both are free to use. Quality measures here are
SIMPLIFIED versions of three CMS eCQMs (CMS122, CMS165, CMS130) on structured fields only: the official specifications'
value sets come from VSAC (needs a free UMLS licence) and include CPT codes (AMA licence; Althais's is not signed), so
none are shipped. HEDIS measures are NCQA's and need NCQA's licence; none are implemented.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import hmac
import io
import json
import re
from typing import Callable, Dict, Iterable, List, Optional

from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint, select, text
from sqlalchemy.orm import Mapped, Session, mapped_column

import agent_loop as al
import crypto_box
from auth import Base, engine
from clinic_program.models import seal, unseal

_now = lambda: dt.datetime.utcnow()   # noqa: E731
PROMPT_VERSION = "vbc-conditions-v1"


class VbcError(ValueError):
    pass


# ── the synthetic test mapping (see the licensing note above) ──────────────────────────────────────────────────

TEST_MAPPING: Dict[str, dict] = {
    # icd10: category (made up), description, phrases (lower case), supersedes (codes this one replaces in its family)
    "E11.9":  {"category": "TEST-DM", "description": "Type 2 diabetes without complications",
               "phrases": ["type 2 diabetes", "type ii diabetes", "t2dm", "diabetes mellitus type 2", "dm2", "non-insulin dependent diabetes"]},
    "E11.22": {"category": "TEST-DM-CX", "description": "Type 2 diabetes with diabetic chronic kidney disease",
               "phrases": ["diabetic nephropathy", "diabetic ckd", "diabetic kidney disease", "ckd due to diabetes"], "supersedes": ["E11.9"]},
    "N18.4":  {"category": "TEST-CKD4", "description": "Chronic kidney disease, stage 4",
               "phrases": ["ckd stage 4", "ckd 4", "stage 4 ckd", "stage iv chronic kidney disease", "chronic kidney disease stage 4"]},
    "I50.9":  {"category": "TEST-HF", "description": "Heart failure, unspecified",
               "phrases": ["heart failure", "chf", "congestive heart failure", "hfref", "hfpef"]},
    "J44.9":  {"category": "TEST-COPD", "description": "Chronic obstructive pulmonary disease, unspecified",
               "phrases": ["copd", "chronic obstructive pulmonary disease", "emphysema"]},
    "I48.91": {"category": "TEST-AF", "description": "Atrial fibrillation, unspecified",
               "phrases": ["atrial fibrillation", "afib", "a-fib", "a fib"]},
    "E66.01": {"category": "TEST-OB", "description": "Morbid (severe) obesity due to excess calories",
               "phrases": ["morbid obesity", "severe obesity", "class 3 obesity", "class iii obesity"]},
}
MAPPING_NOTE = "SYNTHETIC TEST MAPPING: made-up categories, not the CMS-HCC model. Load CMS's published mapping for real use."


def load_mapping(path: str, phrases: Optional[Dict[str, List[str]]] = None) -> Dict[str, dict]:
    """A mapping CSV with columns icd10, category, description (CMS's published ICD-10 → HCC table, reshaped). Phrases
    for the rules extractor come separately (the CMS table has none); a code with no phrases is model-only."""
    out: Dict[str, dict] = {}
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            code = (row.get("icd10") or "").strip().upper()
            if not re.fullmatch(r"[A-Z]\d{2}(\.[0-9A-Z]{1,4})?", code) or not row.get("category"):
                continue
            out[code] = {"category": row["category"].strip(), "description": (row.get("description") or "").strip(),
                         "phrases": [p.lower() for p in (phrases or {}).get(code, [])]}
    if not out:
        raise VbcError("No usable rows: the mapping needs icd10, category and description columns.")
    return out


# ── reading a note: sentences, negation, family history, MEAT ───────────────────────────────────────────────────

MEAT = re.compile(r"\b(continue[sd]?|refill(?:ed)?|increase[sd]?|decrease[sd]?|start(?:ed)?|stable|controlled|uncontrolled|"
                  r"worsen(?:ing|ed)?|improv(?:ing|ed)|monitor(?:ing|ed)?|follow(?:s|ed|ing)?[ -]up|recheck|a1c|egfr|bnp|"
                  r"on (?:metformin|insulin|lisinopril|furosemide|apixaban|warfarin|albuterol|tiotropium|carvedilol)|"
                  r"managed|management|assess(?:ed|ment)|plan|titrat(?:e|ed|ing)|counsel(?:ed|ing)|referr?(?:al|ed)|"
                  r"exacerbations?|compensated|decompensat(?:ed|ion)|rate[- ]controlled|anticoagulat(?:ed|ion))\b", re.I)
NEGATION = re.compile(r"\b(no|denies|denied|negative for|ruled out|r/o|rule out|without|not|never|free of|resolved)\b[^.;:]{0,40}$", re.I)
FAMILY = re.compile(r"\b(mother|father|mom|dad|sister|brother|grandmother|grandfather|aunt|uncle|family history|fhx|fh:)\b", re.I)
RISK = re.compile(r"\b(risk of|risk for|at risk|screen(?:ing)? for|prevent(?:ion of|ing)?|to avoid|concern for|evaluate for|"
                  r"rule out|possible|suspected|probable)\b[^.;:]{0,30}$", re.I)
NOT_NEGATED_AFTER = re.compile(r"^\s*(?:\w+\s+){0,1}(exacerbation|decompensation|flare|symptoms)\b", re.I)   # "no COPD exacerbation"
HISTORY_ONLY = re.compile(r"^\s*(pmh|past medical history|history)\s*:", re.I)


def sentences(note: str) -> List[str]:
    """The note's sentences, exactly as written (so a sentence is always a verbatim quote)."""
    out = []
    for line in (note or "").splitlines():
        for s in re.split(r"(?<=[.])\s+", line):
            s = s.strip()
            if s:
                out.append(s)
    return out


def _mentions(sentence: str, phrase: str) -> Optional[re.Match]:
    return re.search(r"(?<![a-z0-9])" + re.escape(phrase) + r"(?![a-z0-9])", sentence.lower())


def rules_conditions(note: str, mapping: Dict[str, dict]) -> List[dict]:
    """Conditions the note documents and addresses, each with the sentence that shows it (verbatim)."""
    found: Dict[str, dict] = {}
    for s in sentences(note):
        if FAMILY.search(s) or HISTORY_ONLY.search(s) or not MEAT.search(s):
            continue
        for code, m in mapping.items():
            for p in m.get("phrases", []):
                hit = _mentions(s, p)
                if not hit or RISK.search(s[:hit.start()]):    # "risk of", "screen for", "possible": not a diagnosis
                    continue
                before, after = s[:hit.start()], s[hit.end():]
                if not NEGATION.search(before) or NOT_NEGATED_AFTER.search(after):
                    found.setdefault(code, {"icd10": code, "quote": s, "source": "rules"})
                    break
    return list(found.values())


SYSTEM = """You read one clinic visit note (identifiers removed) and list the chronic conditions the note both DOCUMENTS and
ADDRESSES at this visit (monitored, evaluated, assessed or treated). For each: "icd10" (one code from the list given),
"quote" (words copied EXACTLY from the note that show the condition is addressed). Leave out conditions that are only in
the past history, only in family history, negated, or not addressed today. Never paraphrase a quote. If unsure, leave it
out. Answer with JSON only: {"conditions": [{"icd10": "...", "quote": "..."}]}"""


def model_conditions(note: str, mapping: Dict[str, dict], backend: Callable[[str, str], str], synthetic: bool = False) -> List[dict]:
    """The model's conditions, de-identified on the way in and quote-checked on the way out (chart_extract's rules)."""
    import chart_extract as ce
    import deid
    if not synthetic and not getattr(backend, "covered", False):
        raise ce.NotCovered(f"{getattr(backend, 'label', 'this backend')} isn't covered by a BAA: real notes can't be sent to it.")
    scr = deid.scrubber(note)
    clean = scr.scrub(note)
    codes = "\n".join(f"{c}: {m['description']}" for c, m in sorted(mapping.items()))
    raw = (backend(SYSTEM, f"Codes you may use:\n{codes}\n\nVisit note:\n\n{clean}") or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    try:
        data = json.loads(raw if raw.startswith("{") else (re.search(r"\{.*\}", raw, re.S) or [None])[0] or "{}")
    except (json.JSONDecodeError, TypeError):
        return []
    out = []
    for c in (data.get("conditions") or []) if isinstance(data, dict) else []:
        code, quote = str((c or {}).get("icd10", "")).strip().upper(), str((c or {}).get("quote", "")).strip()
        if code in mapping and len(quote) >= 4 and quote in clean:          # verbatim in the note the model saw
            out.append({"icd10": code, "quote": scr.restore(quote), "source": "model"})
    return out


def suggest(note: str, coded: Iterable[str], mapping: Optional[Dict[str, dict]] = None, extractor: str = "rules",
            backend: Optional[Callable[[str, str], str]] = None, synthetic: bool = False) -> List[dict]:
    """Suggestions for one visit: documented, addressed, not already coded (or covered by a code in the same family)."""
    mapping = mapping or TEST_MAPPING
    found = model_conditions(note, mapping, backend, synthetic) if extractor == "model" else rules_conditions(note, mapping)
    found = [f for f in found if f["quote"] and f["quote"] in note]                # the last word: verbatim or nothing
    have = {c.strip().upper() for c in coded if c}
    # a more specific code found or coded (E11.22) replaces the general one in its family (E11.9)
    replaced = {r for c in {f["icd10"] for f in found} | have if c in mapping for r in mapping[c].get("supersedes", [])}
    out = []
    for f in sorted(found, key=lambda x: x["icd10"]):
        c = f["icd10"]
        if c in have or c in replaced:
            continue
        m = mapping[c]
        out.append(dict(f, category=m["category"], description=m["description"]))
    return out


# ── storage: suggestions a coder decides ────────────────────────────────────────────────────────────────────────

class VbcSuggestion(Base):
    __tablename__ = "program_vbc_suggestions"
    __table_args__ = (UniqueConstraint("org_key", "visit_ref", "icd10", name="uq_vbc_suggestion"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_key: Mapped[str] = mapped_column(String(64), index=True)
    patient_ref: Mapped[str] = mapped_column(String(32), index=True)
    visit_ref: Mapped[str] = mapped_column(String(32))
    icd10: Mapped[str] = mapped_column(String(12))
    category: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(12))
    mapping: Mapped[str] = mapped_column(String(20), default="test")             # test | loaded
    evidence: Mapped[str] = mapped_column(Text, default="")                      # sealed {"quote": ...}
    status: Mapped[str] = mapped_column(String(12), default="pending")           # pending | accepted | rejected
    decided_by: Mapped[str] = mapped_column(String(200), default="")
    reason: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    decided_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime, nullable=True)


TABLES = ("program_vbc_suggestions",)
Base.metadata.create_all(engine, tables=[Base.metadata.tables[t] for t in TABLES])
try:
    with engine.begin() as _c:
        if _c.dialect.name == "postgresql":
            for _t in TABLES:
                _c.execute(text(f"ALTER TABLE {_t} ENABLE ROW LEVEL SECURITY"))
                _c.execute(text(f"ALTER TABLE {_t} FORCE ROW LEVEL SECURITY"))
                _c.execute(text(f"DROP POLICY IF EXISTS {_t}_tenant ON {_t}"))
                _c.execute(text(f"CREATE POLICY {_t}_tenant ON {_t} USING (org_key = current_setting('{al.RLS_SETTING}', true)) "
                                   f"WITH CHECK (org_key = current_setting('{al.RLS_SETTING}', true))"))
except Exception as _e:                  # never take the app down
    print(f"[VBC] row-level security not enabled: {type(_e).__name__}", flush=True)


def patient_ref(org: str, patient_id: str) -> str:
    """A pseudonymous reference: HMAC with a key derived from the clinic data key, so it can't be reversed by guessing
    chart numbers. The same patient gets the same reference within a clinic, and a different one in another clinic."""
    key = crypto_box._key("vbc-patient-ref", "PHI_ENC_KEY")
    return hmac.new(key, f"{org}|{patient_id}".encode(), hashlib.sha256).hexdigest()[:16]


def review_visits(db: Session, org: str, visits: List[dict], extractor: str = "rules", backend=None, synthetic: bool = False,
                  mapping: Optional[Dict[str, dict]] = None) -> dict:
    """visits: [{"patient_id", "visit_id", "note", "coded": [icd10...]}]. Stores new suggestions (idempotent per visit
    and code); returns counts only."""
    mapping = mapping or TEST_MAPPING
    new = seen = 0
    for v in visits:
        vref = patient_ref(org, "visit|" + str(v["visit_id"]))
        for s in suggest(v["note"], v.get("coded", []), mapping, extractor, backend, synthetic):
            seen += 1
            if db.scalar(select(VbcSuggestion.id).where(VbcSuggestion.org_key == org, VbcSuggestion.visit_ref == vref,
                                                         VbcSuggestion.icd10 == s["icd10"])):
                continue
            db.add(VbcSuggestion(org_key=org, patient_ref=patient_ref(org, str(v["patient_id"])), visit_ref=vref, icd10=s["icd10"],
                                 category=s["category"], source=s["source"], mapping="test" if mapping is TEST_MAPPING else "loaded",
                                 evidence=seal({"quote": s["quote"]})))
            new += 1
    al.audit(db, org, "system", "vbc_review", detail=f"{len(visits)} visits read, {seen} suggestions, {new} new ({extractor})")
    db.commit()
    return {"visits": len(visits), "suggestions": seen, "new": new}


def decide(db: Session, org: str, sid: int, decision: str, who: str, reason: str = "") -> VbcSuggestion:
    s = db.scalar(select(VbcSuggestion).where(VbcSuggestion.org_key == org, VbcSuggestion.id == sid))
    if s is None:
        raise VbcError("No such suggestion.")
    if decision not in ("accepted", "rejected"):
        raise VbcError("Accept or reject.")
    if decision == "rejected" and len(reason.strip()) < 3:
        raise VbcError("Say why it's rejected: that is how a bad mapping or extractor gets found.")
    if s.status != "pending":
        raise VbcError(f"Already {s.status}.")
    s.status, s.decided_by, s.reason, s.decided_at = decision, who, reason.strip()[:300], _now()
    al.audit(db, org, who, "vbc_decided", detail=f"{s.icd10} ({s.category}) {decision}")
    db.commit()
    return s


def view(s: VbcSuggestion, mapping: Optional[Dict[str, dict]] = None) -> dict:
    m = (mapping or TEST_MAPPING).get(s.icd10, {})
    return {"id": s.id, "patient_ref": s.patient_ref, "icd10": s.icd10, "category": s.category, "description": m.get("description", ""),
            "source": s.source, "mapping": s.mapping, "quote": (unseal(s.evidence, {}) or {}).get("quote", ""), "status": s.status,
            "decided_by": s.decided_by, "reason": s.reason, "created_at": s.created_at.isoformat() + "Z"}


def acceptance(db: Session, org: str) -> dict:
    """Accepted / rejected / pending, per category and per source; acceptance rate over decided suggestions."""
    rows = db.scalars(select(VbcSuggestion).where(VbcSuggestion.org_key == org)).all()

    def tally(key):
        t: Dict[str, dict] = {}
        for r in rows:
            d = t.setdefault(getattr(r, key), {"accepted": 0, "rejected": 0, "pending": 0})
            d[r.status] += 1
        for d in t.values():
            n = d["accepted"] + d["rejected"]
            d["rate"] = round(d["accepted"] / n, 3) if n else None
        return t
    total = {"accepted": sum(r.status == "accepted" for r in rows), "rejected": sum(r.status == "rejected" for r in rows),
             "pending": sum(r.status == "pending" for r in rows)}
    n = total["accepted"] + total["rejected"]
    total["rate"] = round(total["accepted"] / n, 3) if n else None
    return {"total": total, "by_category": tally("category"), "by_source": tally("source")}


# ── quality gaps (simplified CMS eCQMs on structured fields; see the licensing note) ────────────────────────────

MEASURES = {
    "diabetes_a1c": "Diabetes: HbA1c poor control or not tested (simplified from CMS122)",
    "blood_pressure": "Hypertension: blood pressure not controlled or not taken (simplified from CMS165)",
    "colorectal_screening": "Colorectal cancer screening not up to date (simplified from CMS130)",
}
SCREEN_YEARS = {"colonoscopy": 10, "ct_colonography": 5, "fit_dna": 3, "fobt": 1, "fit": 1, "sigmoidoscopy": 5}


def _d(s) -> Optional[dt.date]:
    try:
        return dt.date.fromisoformat(str(s)[:10]) if s else None
    except ValueError:
        return None


def gaps_for(p: dict, as_of: dt.date) -> List[dict]:
    """p: {"age", "problems": [icd10], "a1c": {"date","value"}, "bp": {"date","systolic","diastolic"},
    "colorectal": {"date","type"}}. Returns the open gaps (measure, detail, last_date)."""
    out, age = [], int(p.get("age") or 0)
    probs = [str(c).upper() for c in p.get("problems", [])]
    year_ago = as_of - dt.timedelta(days=365)
    if 18 <= age <= 75 and any(c.startswith(("E10", "E11", "E13")) for c in probs):
        a = p.get("a1c") or {}
        d = _d(a.get("date"))
        if not d or d < year_ago:
            out.append({"measure": "diabetes_a1c", "detail": "no HbA1c in the last 12 months", "last_date": d.isoformat() if d else ""})
        elif float(a.get("value") or 0) > 9.0:
            out.append({"measure": "diabetes_a1c", "detail": "most recent HbA1c above 9%", "last_date": d.isoformat()})
    if 18 <= age <= 85 and "I10" in probs:
        b = p.get("bp") or {}
        d = _d(b.get("date"))
        if not d or d < year_ago:
            out.append({"measure": "blood_pressure", "detail": "no blood pressure in the last 12 months", "last_date": d.isoformat() if d else ""})
        elif int(b.get("systolic") or 0) >= 140 or int(b.get("diastolic") or 0) >= 90:
            out.append({"measure": "blood_pressure", "detail": "most recent blood pressure 140/90 or higher", "last_date": d.isoformat()})
    if 45 <= age <= 75:
        c = p.get("colorectal") or {}
        d, years = _d(c.get("date")), SCREEN_YEARS.get(str(c.get("type") or "").lower())
        if not d or not years or d < as_of - dt.timedelta(days=365 * years + years // 4):
            out.append({"measure": "colorectal_screening", "detail": "no screening on record within its interval", "last_date": d.isoformat() if d else ""})
    return out


def gaps_csv(org: str, patients: List[dict], as_of: Optional[dt.date] = None) -> str:
    """The gap list as CSV: pseudonymous patient reference, measure, what's open, last date. No names, no birth dates."""
    as_of = as_of or dt.date.today()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["patient_ref", "measure", "measure_name", "gap", "last_date"])
    for p in patients:
        for g in gaps_for(p, as_of):
            w.writerow([patient_ref(org, str(p["patient_id"])), g["measure"], MEASURES[g["measure"]], g["detail"], g["last_date"]])
    return buf.getvalue()
