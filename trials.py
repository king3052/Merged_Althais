"""
trials.py: which of a clinic's patients may qualify for a clinical trial or a medicine program. A screening list for a
clinician, never a decision: every "eligible" still needs a person to confirm it against the chart and the protocol.

How it decides, in order:
  1. A program (a trial, or a medicine's eligibility rules) is a list of criteria. Each criterion is structured data
     (age range, sex, diagnosis codes present or absent, medicines present or absent, a lab value in a range, a yes/no
     fact such as pregnancy) or plain text that no rule could read (always "needs review").
  2. Each patient is checked against every criterion by rules, in this process. Each criterion is met, not met, or
     unknown (the patient's record doesn't have what it needs).
  3. Any criterion not met: not eligible. Otherwise any unknown: needs review. Otherwise: eligible. Every result lists
     its reasons, criterion by criterion.

Where criteria come from:
  * Built-in examples (EXAMPLES): made-up programs written to look like real ones, so the dashboard has something to show.
    Not real studies. Medical details are illustrative and must be checked against the real protocol or drug label.
  * ClinicalTrials.gov: from_ctgov() reads a study's record (the public API v2 JSON). Sex, ages and conditions become
    rules; each inclusion/exclusion line becomes a rule when read_line() recognizes it (common lab, age, diagnosis,
    medicine and pregnancy patterns), otherwise a "needs review" text criterion. A model may turn the remaining lines
    into rules (structure_lines_with_model): it only ever sees the public criteria text, never a patient.

Patients: a de-identified record per patient (pseudonymous id, age, sex, diagnosis codes, medicines, labs, a few facts).
cohort() makes a made-up one; from_csv() reads a clinic export. No patient data goes to any model.
"""

from __future__ import annotations

import csv
import io
import json
import random
import re
from collections import Counter
from dataclasses import dataclass, field, asdict
from typing import Dict, Iterable, List, Optional

# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Patients
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

LABS = {  # name: (plain words, unit)
    "a1c": ("HbA1c", "%"), "egfr": ("eGFR", "mL/min/1.73m²"), "bmi": ("BMI", "kg/m²"), "sbp": ("systolic BP", "mmHg"),
    "ldl": ("LDL", "mg/dL"), "alt": ("ALT", "U/L"), "weight_kg": ("weight", "kg"), "fev1_pct": ("FEV1 % predicted", "%"),
}
FACTS = {"pregnant": "pregnant or breastfeeding", "smoker": "current or former smoker",
         "symptom_days": "days since symptoms began"}


@dataclass
class Patient:
    id: str
    age: Optional[int]
    sex: str                                       # F | M | ""
    conditions: List[str] = field(default_factory=list)      # ICD-10 codes, e.g. E11.9
    meds: List[str] = field(default_factory=list)            # generic names, lower case
    labs: Dict[str, float] = field(default_factory=dict)
    facts: Dict[str, object] = field(default_factory=dict)   # pregnant: bool, smoker: bool, symptom_days: int
    display: Dict[str, str] = field(default_factory=dict)     # name, mrn, dob, phone: made-up, or a clinic's own under a BAA

    def to_dict(self) -> dict:
        return asdict(self)


def _norm_code(c: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (c or "").upper())


def _norm_med(m: str) -> str:
    return re.sub(r"\s+", " ", (m or "").strip().lower())


def patient_from_dict(d: dict) -> Patient:
    return Patient(id=str(d.get("id", "")), age=d.get("age"), sex=(d.get("sex") or "").upper()[:1],
                   conditions=[c for c in d.get("conditions") or []], meds=[_norm_med(m) for m in d.get("meds") or []],
                   labs={k: float(v) for k, v in (d.get("labs") or {}).items() if v not in (None, "")},
                   facts=dict(d.get("facts") or {}), display=dict(d.get("display") or {}))


CSV_COLUMNS = ["id", "age", "sex", "conditions", "meds"] + list(LABS) + ["pregnant", "smoker", "symptom_days"]


def from_csv(text: str) -> List[Patient]:
    """A de-identified export: one row per patient. conditions and meds are separated by ; or |. Refuses columns that
    look like identifiers, so a full export can't be loaded by mistake."""
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        return []
    cols = {c.strip().lower() for c in rows[0].keys() if c}
    bad = [c for c in cols if re.search(r"name|dob|birth|address|phone|email|ssn|mrn|street|zip", c)]
    if bad:
        raise ValueError(f"This file has identifying columns ({', '.join(sorted(bad))}). Export it de-identified: "
                         f"{', '.join(CSV_COLUMNS)}.")
    out = []
    split = lambda s: [x.strip() for x in re.split(r"[;|]", s or "") if x.strip()]
    yes = lambda s: None if (s or "").strip() == "" else (s or "").strip().lower() in ("1", "y", "yes", "true")
    for i, r in enumerate(rows, 1):
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
        labs = {}
        for k in LABS:
            if r.get(k):
                try:
                    labs[k] = float(r[k])
                except ValueError:
                    raise ValueError(f"Row {i}: {k} '{r[k]}' isn't a number.")
        facts = {}
        for k in ("pregnant", "smoker"):
            v = yes(r.get(k))
            if v is not None:
                facts[k] = v
        if r.get("symptom_days"):
            facts["symptom_days"] = int(float(r["symptom_days"]))
        out.append(Patient(id=r.get("id") or f"P{i:04d}", age=int(float(r["age"])) if r.get("age") else None,
                           sex=(r.get("sex") or "")[:1].upper(), conditions=split(r.get("conditions")),
                           meds=[_norm_med(m) for m in split(r.get("meds"))], labs=labs, facts=facts))
    return out


def cohort(n: int = 300, seed: int = 7) -> List[Patient]:
    """A made-up adult outpatient panel with realistic overlaps (diabetes with high A1c and metformin, kidney disease
    with low eGFR...). Some labs are missing on purpose, as in real charts."""
    rng = random.Random(seed)
    out = []
    for i in range(n):
        age = max(18, min(92, int(rng.gauss(54, 17))))
        sex = rng.choice("FM")
        cond, meds, labs, facts = [], [], {}, {}
        bmi = round(max(18.0, rng.gauss(30.5, 6.0)), 1)
        t2d = rng.random() < (0.12 + 0.004 * max(0, age - 40) + (0.08 if bmi >= 30 else 0))
        htn = rng.random() < (0.15 + 0.008 * max(0, age - 35))
        ckd = rng.random() < (0.04 + 0.004 * max(0, age - 50) + (0.08 if t2d else 0))
        if t2d:
            cond.append(rng.choice(["E11.9", "E11.65", "E11.22" if ckd else "E11.9"]))
            meds.append("metformin")
            if rng.random() < 0.25:
                meds.append("insulin glargine")
            if rng.random() < 0.15:
                meds.append(rng.choice(["semaglutide", "dulaglutide"]))
            if rng.random() < 0.85:
                labs["a1c"] = round(min(13.5, max(6.0, rng.gauss(8.0, 1.3))), 1)
        elif rng.random() < 0.5:
            labs["a1c"] = round(min(6.4, max(4.6, rng.gauss(5.5, 0.4))), 1)
        if htn:
            cond.append("I10")
            meds.append(rng.choice(["lisinopril", "amlodipine", "losartan", "hydrochlorothiazide"]))
            labs["sbp"] = int(min(196, max(110, rng.gauss(142, 15))))
        else:
            labs["sbp"] = int(min(150, max(98, rng.gauss(122, 10))))
        if ckd:
            stage = rng.choices(["N18.3", "N18.4", "N18.5"], [0.75, 0.2, 0.05])[0]
            cond.append(stage)
            labs["egfr"] = {"N18.3": rng.randint(31, 59), "N18.4": rng.randint(15, 29), "N18.5": rng.randint(6, 14)}[stage]
        elif rng.random() < 0.8:
            labs["egfr"] = max(60, min(120, int(rng.gauss(88, 14) - 0.4 * max(0, age - 50))))
        if rng.random() < 0.3 + (0.15 if t2d else 0):
            cond.append("E78.5")
            meds.append(rng.choice(["atorvastatin", "rosuvastatin", "simvastatin"]))
            labs["ldl"] = int(max(50, rng.gauss(110, 30)))
        if bmi >= 30:
            cond.append("E66.9" if bmi < 40 else "E66.01")
        if age >= 40 and rng.random() < 0.09:
            cond.append("J44.9")
            labs["fev1_pct"] = int(min(85, max(25, rng.gauss(58, 14))))
            facts["smoker"] = True
        elif rng.random() < 0.18:
            facts["smoker"] = rng.random() < 0.5
        if rng.random() < 0.08:
            cond.append("J45.909")
            meds.append("albuterol")
        if age >= 45 and rng.random() < 0.14:
            cond.append(rng.choice(["M17.11", "M17.12", "M17.0"]))
            if rng.random() < 0.5:
                meds.append(rng.choice(["naproxen", "meloxicam", "acetaminophen"]))
        if age < 66 and rng.random() < 0.1:
            cond.append(rng.choice(["G43.909", "G43.009", "G43.709"]))
            if rng.random() < 0.2:
                meds.append(rng.choice(["erenumab", "topiramate", "propranolol"]))
        if age >= 55 and rng.random() < 0.07:
            cond.append("I48.91")
            meds.append(rng.choice(["apixaban", "warfarin", "amiodarone"]))
        if age >= 60 and rng.random() < 0.04:
            cond.append("I50.9")
        if rng.random() < 0.05:
            cond.append("U07.1")
            facts["symptom_days"] = rng.randint(1, 9)
        if rng.random() < 0.03:
            cond.append("G47.33")
        if sex == "F" and 18 <= age <= 45:
            facts["pregnant"] = rng.random() < 0.06
        elif sex == "M" or age > 55:
            facts["pregnant"] = False
        labs["bmi"] = bmi
        labs["weight_kg"] = round(bmi * (1.62 if sex == "F" else 1.76) ** 2, 1)
        if rng.random() < 0.6:
            labs["alt"] = int(max(8, rng.gauss(26, 12)))
        first = rng.choice(_FIRST_F if sex == "F" else _FIRST_M)
        name = f"{rng.choice(_LAST)}, {first}"
        dob = f"{2026 - age:04d}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        out.append(Patient(id=f"P{i + 1:04d}", age=age, sex=sex, conditions=sorted(set(cond)),
                           meds=sorted(set(meds)), labs=labs, facts=facts,
                           display={"name": name, "mrn": f"DEMO-{20000 + i}", "dob": dob, "made_up": "1"}))
    return out


# Made-up names for the demo panel (obviously invented surnames, so a demo screenshot can't be mistaken for a chart)
_FIRST_F = ["Ava", "Mia", "Rosa", "Iris", "Tess", "Zoe", "June", "Olga", "Norma", "Ruth", "Bea", "Lucy", "Dina", "Priya", "Marisol"]
_FIRST_M = ["Leo", "Owen", "Hugo", "Eli", "Kai", "Sam", "Abe", "Tom", "Wes", "Carl", "Dale", "Grant", "Jonah", "Ruben", "Felix"]
_LAST = ["Testa", "Faux", "Mockley", "Sampleton", "Placeholder", "Notreal", "Imaginary", "Pretend", "Fakename", "Dummy",
         "Madeup", "Specimen", "Phantom", "Fictive", "Simulated", "Invented", "Doesntexist", "Unreal", "Fakerson", "Nonesuch"]


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Criteria
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#
# A criterion is a dict:
#   {"id", "side": "inclusion"|"exclusion", "label": plain words, "source": the protocol's own line (if any),
#    "type": one of TYPES, plus its fields}
# An exclusion criterion is written as what must NOT be true: e.g. {"side": "exclusion", "type": "condition",
# "codes": ["N18.4"]} means "excluded if the patient has N18.4". The engine flips it.

TYPES = {
    "age": "min/max years",
    "sex": "sex: F or M",
    "condition": "codes: ICD-10 prefixes; true if the patient has any",
    "med": "names: medicines; true if the patient takes any",
    "lab": "lab, min/max (inclusive); unknown if the lab isn't recorded",
    "fact": "fact, value: e.g. pregnant true",
    "any": "of: a list of criteria (inclusion side); true if any is true",
    "all": "of: a list of criteria; true if all are true (for an AND inside an 'any')",
    "text": "free text no rule could read: always needs review",
}

MET, NOT_MET, UNKNOWN = "met", "not_met", "unknown"


def _has_condition(p: Patient, codes: Iterable[str]) -> bool:
    pc = [_norm_code(c) for c in p.conditions]
    return any(c.startswith(_norm_code(x)) for x in codes for c in pc)


def _raw(c: dict, p: Patient) -> str:
    """Is the criterion's statement true for this patient? met = true, not_met = false, unknown = can't tell."""
    t = c.get("type")
    if t == "age":
        if p.age is None:
            return UNKNOWN
        lo, hi = c.get("min"), c.get("max")
        return MET if (lo is None or p.age >= lo) and (hi is None or p.age <= hi) else NOT_MET
    if t == "sex":
        if not p.sex:
            return UNKNOWN
        return MET if p.sex == (c.get("sex") or "")[:1].upper() else NOT_MET
    if t == "condition":
        return MET if _has_condition(p, c.get("codes") or []) else NOT_MET
    if t == "med":
        names = {_norm_med(x) for x in c.get("names") or []}
        return MET if any(any(n == m or m.startswith(n + " ") for n in names) for m in p.meds) else NOT_MET
    if t == "lab":
        v = p.labs.get(c.get("lab"))
        if v is None:
            return UNKNOWN
        lo, hi = c.get("min"), c.get("max")
        return MET if (lo is None or v >= lo) and (hi is None or v <= hi) else NOT_MET
    if t == "fact":
        if c.get("fact") not in p.facts:
            return UNKNOWN
        v, want = p.facts[c["fact"]], c.get("value")
        if isinstance(want, dict):                        # {"max": 5}
            return MET if (want.get("min") is None or v >= want["min"]) and (want.get("max") is None or v <= want["max"]) else NOT_MET
        return MET if v == want else NOT_MET
    if t == "any":
        parts = [_raw(x, p) for x in c.get("of") or []]
        return MET if MET in parts else UNKNOWN if UNKNOWN in parts else NOT_MET
    if t == "all":
        parts = [_raw(x, p) for x in c.get("of") or []]
        return NOT_MET if NOT_MET in parts else UNKNOWN if UNKNOWN in parts else MET
    return UNKNOWN                                        # text


def check(c: dict, p: Patient) -> str:
    """Whether the patient passes the criterion (exclusions flipped): met = passes, not_met = fails, unknown."""
    r = _raw(c, p)
    if c.get("side") == "exclusion":
        # A diagnosis or medicine that isn't on the record counts as absent: an EHR problem list is the record.
        # A missing lab or fact stays unknown: an exclusion on a lab can't be cleared without the value.
        return {MET: NOT_MET, NOT_MET: MET, UNKNOWN: UNKNOWN}[r]
    return r


CONFIRM = "confirm"      # a criterion only a person can judge (free text): the same for every patient, so it never
                          # decides a status or a score; it's listed once per study, to confirm at screening


def evaluate(program: dict, p: Patient) -> dict:
    results = []
    for c in program.get("criteria") or []:
        res = CONFIRM if c.get("type") == "text" else check(c, p)
        results.append({"id": c.get("id"), "label": c.get("label"), "side": c.get("side"), "result": res})
    met = sum(1 for r in results if r["result"] == MET)
    unknown = sum(1 for r in results if r["result"] == UNKNOWN)
    failed = sum(1 for r in results if r["result"] == NOT_MET)
    total = (len(results) - sum(1 for r in results if r["result"] == CONFIRM)) or 1
    if failed:
        status = "not_eligible"
        score = round(45 * met / total)                       # below everyone who might qualify
    elif unknown:
        status = "review"
        score = 50 + round(45 * met / total)                  # fewer things left to check ranks higher
    else:
        status, score = "eligible", 100
    # a near miss: out on one lab value only (an A1c of 10.8 against 10.5), the kind a retest can change. Missing the
    # diagnosis itself, an age, or a medicine is never "near".
    types = {c.get("id"): c.get("type") for c in program.get("criteria") or []}
    near = failed == 1 and all(types.get(r["id"]) == "lab" for r in results if r["result"] == NOT_MET)
    return {"patient": p.id, "status": status, "score": score, "away": failed, "near": near, "criteria": results,
            "failed": [r["label"] for r in results if r["result"] == NOT_MET],
            "unknown": [r["label"] for r in results if r["result"] == UNKNOWN],
            "confirm": sum(1 for r in results if r["result"] == CONFIRM)}


RANK = {"eligible": 0, "review": 1, "not_eligible": 2}


def ranked(rows: List[dict]) -> List[dict]:
    """Most likely first: eligible, then needs review by how much is left to check, then not eligible by how close."""
    return sorted(rows, key=lambda r: (RANK[r["status"]], -r["score"], r["away"], r["patient"]))


def screen(program: dict, patients: List[Patient]) -> dict:
    """Every patient against one program, plus the funnel: how many patients are still in after each inclusion
    criterion and each exclusion, in the protocol's order (the feasibility view a trial sponsor asks for)."""
    rows = [evaluate(program, p) for p in patients]
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in ("eligible", "review", "not_eligible")}
    counts["near"] = sum(1 for r in rows if r["near"])
    remaining = list(range(len(patients)))
    funnel = [{"label": "All patients", "remaining": len(remaining)}]
    per_criterion = []
    for idx, c in enumerate(program.get("criteria") or []):
        fails = sum(1 for r in rows if r["criteria"][idx]["result"] == NOT_MET)
        unknown = sum(1 for r in rows if r["criteria"][idx]["result"] in (UNKNOWN, CONFIRM))
        per_criterion.append({"id": c.get("id"), "label": c.get("label"), "side": c.get("side"), "type": c.get("type"),
                              "source": c.get("source", ""), "fails": fails, "unknown": unknown})
        remaining = [i for i in remaining if rows[i]["criteria"][idx]["result"] != NOT_MET]
        funnel.append({"label": c.get("label"), "remaining": len(remaining)})
    confirm = [{"label": c.get("label"), "side": c.get("side"), "source": c.get("source", "")}
               for c in program.get("criteria") or [] if c.get("type") == "text"]
    return {"program": {k: program.get(k) for k in ("id", "kind", "title", "source", "sponsor", "phase", "note")},
            "patients": len(patients), "counts": counts, "funnel": funnel, "criteria": per_criterion, "rows": ranked(rows),
            "confirm": confirm}


def validate(program: dict) -> List[str]:
    """Problems with a program's criteria; empty when it's usable."""
    errs = []
    if not program.get("id") or not program.get("title"):
        errs.append("A program needs an id and a title.")
    seen = set()
    for i, c in enumerate(program.get("criteria") or [], 1):
        where = f"criterion {i} ({c.get('label') or c.get('type')})"
        if c.get("id") in seen:
            errs.append(f"{where}: duplicate id {c.get('id')}")
        seen.add(c.get("id"))
        if c.get("side") not in ("inclusion", "exclusion"):
            errs.append(f"{where}: side must be inclusion or exclusion")
        if c.get("type") not in TYPES:
            errs.append(f"{where}: unknown type {c.get('type')}")
        if c.get("type") == "lab" and c.get("lab") not in LABS:
            errs.append(f"{where}: unknown lab {c.get('lab')} (known: {', '.join(LABS)})")
        if c.get("type") in ("lab", "age") and c.get("min") is None and c.get("max") is None:
            errs.append(f"{where}: needs a min or a max")
        if c.get("type") == "condition" and not c.get("codes"):
            errs.append(f"{where}: needs ICD-10 codes")
        if c.get("type") == "med" and not c.get("names"):
            errs.append(f"{where}: needs medicine names")
        if c.get("type") in ("any", "all"):
            if c.get("side") != "inclusion" or not c.get("of"):
                errs.append(f"{where}: 'any' must be an inclusion with at least one part")
        if not c.get("label"):
            errs.append(f"{where}: needs a label")
    return errs


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Reading protocol text: the common patterns, by rule
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

# plain words -> ICD-10 prefixes. Small on purpose: only conditions whose code family is unambiguous.
CONDITION_WORDS = [
    (r"type 2 diabetes|t2dm|type ii diabetes", ["E11"], "type 2 diabetes"),
    (r"type 1 diabetes|t1dm", ["E10"], "type 1 diabetes"),
    (r"hypertension|high blood pressure", ["I10", "I11", "I12", "I13", "I15"], "hypertension"),
    (r"heart failure", ["I50"], "heart failure"),
    (r"chronic kidney disease|\bckd\b", ["N18"], "chronic kidney disease"),
    (r"end.stage (renal|kidney)|dialysis", ["N18.6", "Z99.2"], "end-stage kidney disease or dialysis"),
    (r"\bcopd\b|chronic obstructive pulmonary", ["J44"], "COPD"),
    (r"asthma", ["J45"], "asthma"),
    (r"obesity", ["E66"], "obesity"),
    (r"atrial fibrillation", ["I48"], "atrial fibrillation"),
    (r"hyperlipidemia|dyslipidemia|hypercholesterolemia", ["E78"], "high cholesterol"),
    (r"osteoarthritis of the knee|knee osteoarthritis", ["M17"], "knee osteoarthritis"),
    (r"migraine", ["G43"], "migraine"),
    (r"pancreatitis", ["K85", "K86.0", "K86.1"], "pancreatitis"),
    (r"medullary thyroid|men ?2|multiple endocrine neoplasia", ["C73", "E31.22", "E31.23"], "medullary thyroid cancer or MEN2"),
    (r"sleep apnea", ["G47.33"], "obstructive sleep apnea"),
    (r"covid", ["U07.1"], "COVID-19"),
    (r"depression|major depressive", ["F32", "F33"], "depression"),
]
LAB_WORDS = [(r"hba1c|a1c|glycated h(a)?emoglobin", "a1c"), (r"egfr|glomerular filtration", "egfr"),
             (r"\bbmi\b|body mass index", "bmi"), (r"systolic", "sbp"), (r"\bldl\b", "ldl"), (r"\balt\b|alanine", "alt"),
             (r"fev1", "fev1_pct")]
_NUM = r"(\d+(?:\.\d+)?)"
_CMP = [(r"(?:≥|>=|at least|greater than or equal to|no less than)\s*" + _NUM, "min", 0),
        (r"(?:≤|<=|at most|less than or equal to|no more than|up to)\s*" + _NUM, "max", 0),
        (r"(?:>|greater than|above|more than)\s*" + _NUM, "min", 1e-6),
        (r"(?:<|less than|below|under)\s*" + _NUM, "max", -1e-6)]
_BETWEEN = r"(?:between\s*)?" + _NUM + r"\s*(?:%|mg/dl|kg/m2|kg/m²|mmhg|ml/min(?:/1\.73\s*m2)?)?\s*(?:and|to|-|–)\s*" + _NUM


def _bounds(text: str) -> Optional[dict]:
    t = text.lower()
    m = re.search(_BETWEEN, t)
    if m:
        return {"min": float(m.group(1)), "max": float(m.group(2))}
    out = {}
    for pat, side, nudge in _CMP:
        for mm in re.finditer(pat, t):
            out[side] = round(float(mm.group(1)) + nudge, 6)
            if nudge:
                out["_strict_" + side] = float(mm.group(1))
    return out or None


def read_line(line: str, side: str, cid: str) -> dict:
    """One protocol line -> a structured criterion when a pattern is clear, else a text criterion for review."""
    text = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip()
    low = text.lower()
    base = {"id": cid, "side": side, "source": text}
    if re.search(r"pregnan|breast.?feeding|lactating|nursing", low) and side == "exclusion":
        return {**base, "type": "fact", "fact": "pregnant", "value": True, "label": "Not pregnant or breastfeeding"}
    # limits relative to a lab's normal range ("ALT > 3 times the upper limit of normal", "> 2x ULN") depend on the
    # lab's own range: never read as a number
    relative = re.search(r"\b(?:times|x|×)\s*(?:the\s*)?(?:uln|upper limit|lower limit|lln)|\buln\b|\blln\b|(?:upper|lower) limit of normal", low)
    for pat, lab in LAB_WORDS:
        if re.search(pat, low) and not relative:
            b = _bounds(low)
            if b:
                words = _range_words(b, LABS[lab][1])
                b = {k: v for k, v in b.items() if not k.startswith("_")}
                if side == "exclusion":                   # "excluded if eGFR < 30" -> lab statement eGFR in (-, 30)
                    return {**base, "type": "lab", "lab": lab, **b, "label": f"{LABS[lab][0]} {words} (excluded)"}
                return {**base, "type": "lab", "lab": lab, **b, "label": f"{LABS[lab][0]} {words}"}
    m = re.search(r"(?:age[ds]?\s*)?(\d{1,3})\s*(?:years?)?\s*(?:to|-|–|and)\s*(\d{1,3})\s*years", low)
    if m and side == "inclusion":
        return {**base, "type": "age", "min": int(m.group(1)), "max": int(m.group(2)), "label": f"Age {m.group(1)}-{m.group(2)}"}
    m = re.search(r"(?:≥|>=|at least|aged)\s*(\d{1,3})\s*years", low)
    if m and side == "inclusion":
        return {**base, "type": "age", "min": int(m.group(1)), "label": f"Age {m.group(1)} or older"}
    found = [(codes, words) for pat, codes, words in CONDITION_WORDS if re.search(pat, low)]
    if len(found) == 1 and not re.search(r"\bor\b.*\bif\b|unless|except|within the (last|past)|history of .* (more|less) than", low):
        codes, words = found[0]
        return {**base, "type": "condition", "codes": codes,
                "label": ("Has " if side == "inclusion" else "No ") + words}
    return {**base, "type": "text", "label": text[:90] + ("…" if len(text) > 90 else "")}


def _range_words(b: dict, unit: str = "") -> str:
    lo, hi = b.get("min"), b.get("max")
    f = lambda v: f"{v:g}"
    u = unit if unit == "%" else ""
    if lo is not None and hi is not None:
        return f"{f(lo)}–{f(hi)}{u}"
    if lo is not None:
        return (f"> {f(b['_strict_min'])}" if "_strict_min" in b else f"≥ {f(lo)}") + u
    return (f"< {f(b['_strict_max'])}" if "_strict_max" in b else f"≤ {f(hi)}") + u


def _age_years(s: Optional[str]) -> Optional[int]:
    m = re.match(r"\s*(\d+)\s*(year|month|week|day)", (s or "").lower())
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2)
    return n if unit == "year" else 0


def split_criteria(text: str) -> Dict[str, List[str]]:
    """ClinicalTrials.gov's eligibilityCriteria text -> inclusion and exclusion lines."""
    out = {"inclusion": [], "exclusion": []}
    side = "inclusion"
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        low = line.lower().rstrip(":")
        if re.match(r"^(key )?inclusion criteria", low):
            side = "inclusion"
            continue
        if re.match(r"^(key )?exclusion criteria", low):
            side = "exclusion"
            continue
        if re.match(r"^\s*(?:[-*•]|\d+[.)])", line) or len(line) > 3:
            out[side].append(line)
    return out


def from_ctgov(study: dict) -> dict:
    """A ClinicalTrials.gov API v2 study record -> a program. Structured fields become rules; each criteria line is
    read by read_line() and left for review when no pattern fits."""
    ps = study.get("protocolSection") or {}
    ident, elig = ps.get("identificationModule") or {}, ps.get("eligibilityModule") or {}
    status = (ps.get("statusModule") or {}).get("overallStatus", "")
    nct = ident.get("nctId") or "NCT-UNKNOWN"
    crit: List[dict] = []
    lo, hi = _age_years(elig.get("minimumAge")), _age_years(elig.get("maximumAge"))
    if lo is not None or hi is not None:
        crit.append({"id": "age", "side": "inclusion", "type": "age", "min": lo, "max": hi,
                     "label": f"Age {lo if lo is not None else 0}{'-' + str(hi) if hi is not None else ' or older'}",
                     "source": f"minimumAge {elig.get('minimumAge', '-')}, maximumAge {elig.get('maximumAge', '-')}"})
    sex = (elig.get("sex") or "ALL").upper()
    if sex in ("FEMALE", "MALE"):
        crit.append({"id": "sex", "side": "inclusion", "type": "sex", "sex": sex[0], "label": sex.title() + " only",
                     "source": f"sex {sex}"})
    lines = split_criteria(elig.get("eligibilityCriteria", ""))
    for side in ("inclusion", "exclusion"):
        for i, line in enumerate(lines[side], 1):
            c = read_line(line, side, f"{side[:3]}{i}")
            if c["type"] == "age" and any(x["type"] == "age" for x in crit):
                continue                                   # the structured ages already cover it
            crit.append(c)
    conds = (ps.get("conditionsModule") or {}).get("conditions") or []
    return {"id": nct, "kind": "trial", "title": ident.get("briefTitle") or nct, "source": "ClinicalTrials.gov",
            "sponsor": ((ps.get("sponsorCollaboratorsModule") or {}).get("leadSponsor") or {}).get("name", ""),
            "phase": ", ".join((ps.get("designModule") or {}).get("phases") or []), "status": status,
            "conditions": conds, "criteria": crit,
            "note": "Read from ClinicalTrials.gov. Rules marked auto-read came from the protocol text: check them against it."}


def fetch_ctgov(nct_id: str, timeout: int = 20) -> dict:
    """The public ClinicalTrials.gov API v2 (no key). Only a study id goes out; no patient data."""
    import urllib.request
    nct = nct_id.strip().upper()
    if not re.fullmatch(r"NCT\d{8}", nct):
        raise ValueError("A ClinicalTrials.gov id looks like NCT01234567.")
    req = urllib.request.Request(f"https://clinicaltrials.gov/api/v2/studies/{nct}?format=json",
                                 headers={"Accept": "application/json", "User-Agent": "Althais/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


STRUCTURE_PROMPT = """You turn clinical trial eligibility lines into rules. You see only the public protocol text, never
a patient. For each line return a JSON object: {"index": n, "type": one of age|sex|condition|med|lab|fact|text, and the
fields that type needs: age: min,max; sex: sex (F or M); condition: codes (ICD-10 prefixes); med: names (generic, lower
case); lab: lab (one of LABS), min, max; fact: fact (pregnant|smoker|symptom_days), value}. Use "text" whenever the line
can't be expressed exactly by one rule; never approximate. Return {"rules": [...]}."""


def structure_lines_with_model(criteria: List[dict], backend) -> List[dict]:
    """Optional: a model turns the text criteria into rules. Its input is protocol text only. Anything it returns that
    doesn't validate stays a text criterion. Every rule it makes is marked auto-read for review."""
    todo = [(i, c) for i, c in enumerate(criteria) if c.get("type") == "text"]
    if not todo:
        return criteria
    prompt = STRUCTURE_PROMPT.replace("LABS", ", ".join(LABS)) + "\n\nLines:\n" + "\n".join(
        f"{n}. [{c['side']}] {c.get('source') or c.get('label')}" for n, (_, c) in enumerate(todo))
    raw = backend(prompt)
    try:
        rules = json.loads(re.search(r"\{.*\}", raw, re.S).group(0)).get("rules") or []
    except Exception:
        return criteria
    out = list(criteria)
    for r in rules:
        try:
            n = int(r.get("index"))
            i, c = todo[n]
        except Exception:
            continue
        if r.get("type") in (None, "text", "any"):
            continue
        cand = {**{k: v for k, v in r.items() if k != "index"}, "id": c["id"], "side": c["side"], "source": c.get("source", ""),
                "label": c["label"] + " (auto-read)", "auto": True}
        if not validate({"id": "x", "title": "x", "criteria": [cand]}):
            out[i] = cand
    return out


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Built-in examples (made up: not real studies)
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def _c(cid, side, type_, label, **kw):
    return {"id": cid, "side": side, "type": type_, "label": label, **kw}


EXAMPLES: List[dict] = [
    {"id": "DEMO-T2D-01", "kind": "trial", "title": "Once-weekly injectable for type 2 diabetes (example)", "phase": "Phase 3",
     "sponsor": "Example sponsor", "source": "Built-in example", "conditions": ["Type 2 diabetes"],
     "note": "Made-up study for the demo. Criteria resemble common diabetes trials.",
     "criteria": [
         _c("age", "inclusion", "age", "Age 18-75", min=18, max=75),
         _c("t2d", "inclusion", "condition", "Has type 2 diabetes", codes=["E11"]),
         _c("a1c", "inclusion", "lab", "HbA1c 7.0–10.5%", lab="a1c", min=7.0, max=10.5),
         _c("bmi", "inclusion", "lab", "BMI ≥ 25", lab="bmi", min=25),
         _c("egfr", "exclusion", "lab", "eGFR < 30 (excluded)", lab="egfr", max=29.99),
         _c("insulin", "exclusion", "med", "Not on insulin", names=["insulin glargine", "insulin lispro", "insulin aspart", "insulin"]),
         _c("glp1", "exclusion", "med", "Not already on a GLP-1 medicine", names=["semaglutide", "dulaglutide", "liraglutide", "tirzepatide"]),
         _c("panc", "exclusion", "condition", "No history of pancreatitis", codes=["K85", "K86.0", "K86.1"]),
         _c("preg", "exclusion", "fact", "Not pregnant or breastfeeding", fact="pregnant", value=True),
     ]},
    {"id": "DEMO-HTN-02", "kind": "trial", "title": "Uncontrolled high blood pressure despite treatment (example)", "phase": "Phase 2",
     "sponsor": "Example sponsor", "source": "Built-in example", "conditions": ["Hypertension"],
     "note": "Made-up study for the demo.",
     "criteria": [
         _c("age", "inclusion", "age", "Age 40-80", min=40, max=80),
         _c("htn", "inclusion", "condition", "Has hypertension", codes=["I10"]),
         _c("treated", "inclusion", "med", "On at least one blood pressure medicine",
            names=["lisinopril", "amlodipine", "losartan", "hydrochlorothiazide"]),
         _c("sbp", "inclusion", "lab", "Systolic BP 140–180 mmHg", lab="sbp", min=140, max=180),
         _c("hf", "exclusion", "condition", "No heart failure", codes=["I50"]),
         _c("egfr", "exclusion", "lab", "eGFR < 45 (excluded)", lab="egfr", max=44.99),
     ]},
    {"id": "DEMO-COPD-03", "kind": "trial", "title": "Inhaled therapy for COPD with frequent flares (example)", "phase": "Phase 3",
     "sponsor": "Example sponsor", "source": "Built-in example", "conditions": ["COPD"],
     "note": "Made-up study for the demo.",
     "criteria": [
         _c("age", "inclusion", "age", "Age 40 or older", min=40),
         _c("copd", "inclusion", "condition", "Has COPD", codes=["J44"]),
         _c("smoke", "inclusion", "fact", "Current or former smoker", fact="smoker", value=True),
         _c("fev1", "inclusion", "lab", "FEV1 30–70% predicted", lab="fev1_pct", min=30, max=70),
         _c("asthma", "exclusion", "condition", "No asthma", codes=["J45"]),
     ]},
    {"id": "DEMO-OA-04", "kind": "trial", "title": "Knee osteoarthritis pain, non-opioid (example)", "phase": "Phase 2",
     "sponsor": "Example sponsor", "source": "Built-in example", "conditions": ["Knee osteoarthritis"],
     "note": "Made-up study for the demo.",
     "criteria": [
         _c("age", "inclusion", "age", "Age 45-85", min=45, max=85),
         _c("oa", "inclusion", "condition", "Has knee osteoarthritis", codes=["M17"]),
         _c("anticoag", "exclusion", "med", "Not on a blood thinner", names=["warfarin", "apixaban", "rivaroxaban", "dabigatran"]),
         _c("alt", "exclusion", "lab", "ALT > 120 U/L (excluded)", lab="alt", min=120.01),
         _c("text1", "exclusion", "text", "Knee injection in the last 3 months",
            source="Intra-articular corticosteroid or hyaluronic acid injection in the study knee within 3 months"),
     ]},
    {"id": "DEMO-MIG-05", "kind": "trial", "title": "Migraine prevention, monthly tablet (example)", "phase": "Phase 3",
     "sponsor": "Example sponsor", "source": "Built-in example", "conditions": ["Migraine"],
     "note": "Made-up study for the demo.",
     "criteria": [
         _c("age", "inclusion", "age", "Age 18-65", min=18, max=65),
         _c("mig", "inclusion", "condition", "Has migraine", codes=["G43"]),
         _c("text1", "inclusion", "text", "4–14 migraine days a month", source="4 to 14 migraine days per month in the 3 months before screening"),
         _c("cgrp", "exclusion", "med", "Not on a CGRP medicine", names=["erenumab", "fremanezumab", "galcanezumab", "eptinezumab", "rimegepant", "atogepant"]),
         _c("preg", "exclusion", "fact", "Not pregnant or breastfeeding", fact="pregnant", value=True),
     ]},
    {"id": "DEMO-MED-COVID", "kind": "medicine", "title": "Oral COVID-19 antiviral screening (example)", "source": "Built-in example",
     "note": "Illustrative screening rules modelled on a common oral antiviral. Not prescribing guidance: check the "
             "current drug label and interaction checker before prescribing.",
     "criteria": [
         _c("covid", "inclusion", "condition", "Has COVID-19", codes=["U07.1"]),
         _c("onset", "inclusion", "fact", "Within 5 days of symptoms", fact="symptom_days", value={"max": 5}),
         _c("age", "inclusion", "age", "Age 12 or older", min=12),
         _c("risk", "inclusion", "any", "At least one high-risk condition or age 50+",
            of=[_c("r1", "inclusion", "age", "Age 50+", min=50),
                _c("r2", "inclusion", "condition", "High-risk condition",
                   codes=["E11", "E10", "E66", "I50", "N18", "J44", "J45", "I48"])]),
         _c("egfr", "exclusion", "lab", "eGFR < 30 (not recommended)", lab="egfr", max=29.99),
         _c("ddi", "exclusion", "med", "Not on a medicine with a serious interaction",
            names=["amiodarone", "simvastatin", "lovastatin", "carbamazepine", "phenytoin", "rifampin", "st john's wort"]),
     ]},
    {"id": "DEMO-MED-WEIGHT", "kind": "medicine", "title": "Weight-management medicine: typical plan criteria (example)",
     "source": "Built-in example",
     "note": "Illustrative prior-authorization style criteria. Each plan's own policy decides.",
     "criteria": [
         _c("age", "inclusion", "age", "Age 18 or older", min=18),
         _c("bmi", "inclusion", "any", "BMI ≥ 30, or BMI ≥ 27 with a weight-related condition",
            of=[_c("b1", "inclusion", "lab", "BMI ≥ 30", lab="bmi", min=30),
                _c("b2", "inclusion", "any", "BMI ≥ 27 and a weight-related condition",
                   of=[])]),                      # filled below: an AND inside an OR
         _c("glp1", "exclusion", "med", "Not already on a GLP-1 medicine", names=["semaglutide", "dulaglutide", "liraglutide", "tirzepatide"]),
         _c("mtc", "exclusion", "condition", "No medullary thyroid cancer or MEN2", codes=["C73", "E31.22", "E31.23"]),
         _c("preg", "exclusion", "fact", "Not pregnant or breastfeeding", fact="pregnant", value=True),
     ]},
]


# An AND inside an OR: "BMI >= 27 and a weight-related condition"
EXAMPLES[-1]["criteria"][1]["of"][1] = {
    "id": "b2", "side": "inclusion", "type": "all", "label": "BMI ≥ 27 and a weight-related condition",
    "of": [_c("b2a", "inclusion", "lab", "BMI ≥ 27", lab="bmi", min=27),
           _c("b2b", "inclusion", "condition", "Weight-related condition", codes=["I10", "E78", "E11", "G47.33"])]}


def example(pid: str) -> Optional[dict]:
    return next((p for p in EXAMPLES if p["id"] == pid), None)


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  A sponsor's protocol document (PDF, Word or text) -> a program
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def document_text(name: str, data: bytes) -> str:
    """Plain text from a PDF, a .docx or a text file. Protocols are public-facing study documents, not patient data."""
    n = (name or "").lower()
    if n.endswith(".pdf") or data[:5] == b"%PDF-":
        from pypdf import PdfReader
        r = PdfReader(io.BytesIO(data))
        return "\n".join((pg.extract_text() or "") for pg in r.pages[:200])
    if n.endswith(".docx") or data[:2] == b"PK":
        import zipfile
        from xml.etree import ElementTree as ET
        z = zipfile.ZipFile(io.BytesIO(data))
        root = ET.fromstring(z.read("word/document.xml"))
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        paras = []
        for p in root.iter(ns + "p"):
            t = "".join(x.text or "" for x in p.iter(ns + "t"))
            numbered = p.find(f"{ns}pPr/{ns}numPr") is not None
            paras.append(("• " if numbered and t.strip() else "") + t)
        return "\n".join(paras)
    return data.decode("utf-8-sig", errors="replace")


_BULLET = re.compile(r"^\s*(?:[-*•●▪◦o]\s+|\(?[0-9]{1,2}[.)]\s+|\(?[a-z][.)]\s+|[ivx]{1,4}[.)]\s+)", re.I)
_INC = re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:key\s+)?inclusion\s+criteria\b|^\s*(?:participants?|subjects?|patients?)\s+(?:must|are eligible|will be eligible|eligible)\b.*\b(?:all|following)\b", re.I)
_EXC = re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:key\s+)?exclusion\s+criteria\b|^\s*(?:participants?|subjects?|patients?)\s+(?:must not|will be excluded|are not eligible|who meet any)\b", re.I)
_STOP = re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s+)?(?:study\s+(?:treatment|design|procedures|drug|intervention)|treatments?|withdrawal|discontinuation|"
                   r"(?:study\s+)?assessments|schedule of|statistical|endpoints?|objectives|randomi[sz]ation|lifestyle|screen failures?|"
                   r"concomitant|dosing|safety)\b[^.]{0,60}$", re.I)


def split_protocol(text: str) -> Dict[str, List[str]]:
    """Inclusion and exclusion criteria out of a whole protocol: find the headings, gather the items under each,
    join lines a PDF wrapped, and stop at the next section."""
    out = {"inclusion": [], "exclusion": []}
    side, cur = None, None
    lines = [l.rstrip() for l in (text or "").replace("\r", "\n").split("\n")]
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if _INC.search(line):
            side, cur = "inclusion", None
            continue
        if _EXC.search(line):
            side, cur = "exclusion", None
            continue
        if side is None:
            continue
        # the next section: "6. STUDY INTERVENTION" or "Study Design" (a numbered criterion like "6. Treatment with
        # insulin within 90 days" isn't a heading: headings are short and either in capitals or not numbered like items)
        if _STOP.match(line) and len(line) < 80 and (line.upper() == line or not _BULLET.match(line) or re.match(r"^\d+\.\d+", line)):
            if out["inclusion"] or out["exclusion"]:
                side = None
                continue
        if re.fullmatch(r"(page\s+)?\d+(\s+of\s+\d+)?|confidential.*|protocol\s+[\w-]+.*version.*", line, re.I):
            continue                                              # page furniture
        if line.endswith(":") and not _BULLET.match(line):
            continue                                              # "...if any of the following criteria apply:"
        if _BULLET.match(line):
            cur = _BULLET.sub("", line).strip()
            out[side].append(cur)
        elif out[side] and not re.search(r"[.;:]$", out[side][-1]) and (line[:1].islower() or len(out[side][-1]) > 40):
            out[side][-1] = (out[side][-1] + " " + line).strip()  # a wrapped line
        else:
            out[side].append(line)
    for k in out:
        out[k] = [re.sub(r"\s+", " ", x).strip(" ;") for x in out[k] if len(x.strip()) > 3][:80]
    return out


def from_protocol(text: str, title: str = "", sponsor: str = "", pid: str = "") -> dict:
    lines = split_protocol(text)
    if not lines["inclusion"] and not lines["exclusion"]:
        raise ValueError("Couldn't find 'Inclusion criteria' or 'Exclusion criteria' headings in that document. If it's the full protocol, check it has them; if it's a scanned PDF (a picture of text), paste the eligibility section instead.")
    crit: List[dict] = []
    for side in ("inclusion", "exclusion"):
        for i, line in enumerate(lines[side], 1):
            crit.append(read_line(line, side, f"{side[:3]}{i}"))
    if not title:
        head = []
        for l in (text or "").splitlines():
            l = l.strip()
            if not l:
                if head:
                    break
                continue
            if re.match(r"(protocol|version|amendment|sponsor|confidential|\d+(\.\d+)*\s)", l, re.I) or _INC.search(l) or len(head) >= 3:
                break
            head.append(l)
        title = " ".join(head)[:200] or "Uploaded protocol"
    m = re.search(r"\bNCT\d{8}\b", text or "")
    pn = re.search(r"\bprotocol(?:\s+(?:number|no\.?|id))?[:\s]+([A-Z0-9][A-Z0-9\-_.]{3,30}[A-Z0-9])", text or "", re.I)
    if not pid:
        import hashlib
        pid = m.group(0) if m else (pn.group(1).upper() if pn else "PROT-" + hashlib.sha1(title.encode()).hexdigest()[:8].upper())
    return {"id": pid[:64], "kind": "trial", "title": title[:200], "sponsor": sponsor[:120], "source": "Protocol document",
            "criteria": crit, "note": "Read from the sponsor's protocol. Rules marked auto-read and every 'needs a person' line "
                                      "should be checked against the protocol before contacting patients."}


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  Patient data from several exports, merged per patient (EHR demographics, problem list, medicines, lab results)
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

LAB_NAMES = [  # lab name or LOINC code -> lab key. Most recent result wins.
    (r"\b(hba1c|a1c|hemoglobin a1c|glycated|glycohemoglobin)\b|4548-4|17856-6", "a1c"),
    (r"\begfr\b|glomerular|33914-3|62238-1|98979-8|48642-3|48643-1", "egfr"),
    (r"\bbmi\b|body mass|39156-5", "bmi"),
    (r"\bldl\b|low density|13457-7|18262-6|2089-1", "ldl"),
    (r"\balt\b|alanine|sgpt|1742-6|1743-4", "alt"),
    (r"systolic|\bsbp\b|8480-6", "sbp"),
    (r"\bweight\b|29463-7", "weight_kg"),
    (r"fev1.*(pred|%)|20150-9", "fev1_pct"),
]
ID_COLS = ["mrn", "patient_id", "patient id", "patientid", "patient_number", "patient_no", "patient_num", "pt_id", "pt",
           "medical_record_number", "record_number", "id", "chart", "chart_number", "account", "acct", "person_id", "member"]


def _lab_key(name: str) -> Optional[str]:
    t = (name or "").lower()
    for pat, key in LAB_NAMES:
        if re.search(pat, t):
            return key
    return None


def _cols(headers: List[str]) -> Dict[str, str]:
    return {re.sub(r"[^a-z0-9]+", "_", (h or "").strip().lower()).strip("_"): h for h in headers}


def _pick(cols: Dict[str, str], *names) -> Optional[str]:
    for n in names:
        for k, h in cols.items():
            if k == n or k.startswith(n + "_") or k.endswith("_" + n):
                return h
    return None


def file_kind(headers: List[str]) -> str:
    c = _cols(headers)
    if _pick(c, "loinc", "test", "lab", "component", "analyte", "test_name", "result_name") and _pick(c, "value", "result", "result_value"):
        return "labs"
    if _pick(c, "medication", "drug", "med", "rx", "medication_name"):
        return "medications"
    if _pick(c, "icd", "icd10", "icd_10", "diagnosis", "dx", "problem", "diagnosis_code") and not _pick(c, "age", "dob", "sex", "gender"):
        return "diagnoses"
    return "patients"


IDENTIFYING = re.compile(r"name|dob|birth|address|phone|email|ssn|mrn|street|zip|chart|account|member", re.I)


def merge_files(files: List[tuple], identified: bool = False, today: Optional[str] = None) -> (List[Patient], dict):
    """files: [(filename, headers, rows)]. Each file is recognized (patients, labs, diagnoses, medications) and joined on
    the patient's id. identified=True keeps name, MRN, date of birth and phone for the clinic's own view (a signed BAA);
    otherwise a file carrying any of them is refused."""
    import datetime as _dt
    today_d = _dt.date.fromisoformat(today) if today else _dt.date.today()
    people: Dict[str, Patient] = {}
    report = {"files": [], "unmatched_labs": Counter()}

    def get(pid: str) -> Patient:
        if pid not in people:
            people[pid] = Patient(id=pid, age=None, sex="")
        return people[pid]

    for name, headers, rows in files:
        c = _cols(headers)
        kind = file_kind(headers)
        idc = _pick(c, *[x.replace(" ", "_") for x in ID_COLS])
        bad = [h for h in headers if h and IDENTIFYING.search(h) and h != idc]
        if not identified and (bad or (idc and IDENTIFYING.search(idc))):
            raise ValueError(f"{name} has identifying columns ({', '.join(sorted(set(bad + ([idc] if idc and IDENTIFYING.search(idc) else []))))}). "
                             "Upload a de-identified export (a study id per patient), or record the BAA and upload as real patients.")
        if not idc:
            raise ValueError(f"{name}: no patient id column (mrn, patient_id or id) to join the files on.")
        idx = {h: i for i, h in enumerate(headers)}
        val = lambda r, h: (str(r[idx[h]]).strip() if h and idx[h] < len(r) and r[idx[h]] is not None else "")
        n = 0
        if kind == "patients":
            agec, sexc, dobc = _pick(c, "age"), _pick(c, "sex", "gender"), _pick(c, "dob", "date_of_birth", "birth_date", "birthdate")
            condc, medc = _pick(c, "conditions", "diagnoses", "problems"), _pick(c, "meds", "medications")
            first, last, full = _pick(c, "first_name", "first"), _pick(c, "last_name", "last"), _pick(c, "name", "patient_name", "full_name")
            phone = _pick(c, "phone", "phone_number", "mobile")
            for r in rows:
                pid = val(r, idc)
                if not pid:
                    continue
                p = get(pid)
                n += 1
                if agec and val(r, agec):
                    p.age = int(float(val(r, agec)))
                dob = val(r, dobc)
                if dob:
                    d = _parse_date(dob)
                    if d:
                        p.age = p.age if p.age is not None else today_d.year - d.year - ((today_d.month, today_d.day) < (d.month, d.day))
                        if identified:
                            p.display["dob"] = d.isoformat()
                if sexc and val(r, sexc):
                    p.sex = val(r, sexc)[:1].upper()
                for k in ("pregnant", "smoker"):
                    h = _pick(c, k)
                    if h and val(r, h):
                        p.facts[k] = val(r, h).lower() in ("1", "y", "yes", "true")
                h = _pick(c, "symptom_days")
                if h and val(r, h):
                    p.facts["symptom_days"] = int(float(val(r, h)))
                for k in LABS:
                    h = _pick(c, k)
                    if h and val(r, h):
                        try:
                            p.labs[k] = float(val(r, h))
                        except ValueError:
                            pass
                if condc:
                    p.conditions += [x.strip() for x in re.split(r"[;|]", val(r, condc)) if x.strip()]
                if medc:
                    p.meds += [clean_med(x) for x in re.split(r"[;|]", val(r, medc)) if x.strip()]
                if identified:
                    nm = val(r, full) or ", ".join(x for x in (val(r, last), val(r, first)) if x)
                    if nm:
                        p.display["name"] = nm
                    p.display["mrn"] = pid
                    if val(r, phone):
                        p.display["phone"] = val(r, phone)
        elif kind == "diagnoses":
            codec = _pick(c, "icd10", "icd_10", "icd", "diagnosis_code", "dx_code", "code", "diagnosis", "dx", "problem")
            for r in rows:
                pid, code = val(r, idc), val(r, codec)
                if pid and code:
                    get(pid).conditions.append(code.split()[0])
                    n += 1
        elif kind == "medications":
            medc = _pick(c, "medication_name", "medication", "drug", "med", "rx")
            for r in rows:
                pid, m = val(r, idc), val(r, medc)
                if pid and m:
                    get(pid).meds.append(clean_med(m))
                    n += 1
        else:  # labs
            testc = _pick(c, "loinc", "test_name", "result_name", "test", "lab", "component", "analyte")
            namec = _pick(c, "test_name", "result_name", "component", "analyte", "test", "lab")
            valc = _pick(c, "result_value", "value", "result")
            datec = _pick(c, "result_date", "collected", "collection_date", "date", "resulted")
            latest: Dict[tuple, str] = {}
            for r in rows:
                pid = val(r, idc)
                key = _lab_key(val(r, testc)) or _lab_key(val(r, namec))
                if not pid:
                    continue
                if not key:
                    report["unmatched_labs"][val(r, namec) or val(r, testc)] += 1
                    continue
                try:
                    v = float(re.sub(r"[^0-9.\-]", "", val(r, valc)) or "x")
                except ValueError:
                    continue
                d = val(r, datec)
                if (pid, key) in latest and d and latest[(pid, key)] > d:
                    continue
                latest[(pid, key)] = d
                get(pid).labs[key] = v
                n += 1
        report["files"].append({"file": name, "kind": kind, "rows": n})
    for p in people.values():
        p.conditions = sorted(set(p.conditions))
        p.meds = sorted(set(p.meds))
    report["unmatched_labs"] = [k for k, _ in report["unmatched_labs"].most_common(8) if k]
    report["patients"] = len(people)
    report["without_age"] = sum(1 for p in people.values() if p.age is None)
    return list(people.values()), report


_FORMS = r"\b(tablets?|tabs?|capsules?|caps?|oral|solution|suspension|injection|injectable|pen|inhaler|aerosol|cream|ointment|" \
         r"extended release|er|xr|sr|dr|hcl|hydrochloride|sodium|potassium|calcium|po|sq|subq|iv|im|daily|bid|tid|qd)\b"


def clean_med(m: str) -> str:
    """'Metformin HCl 500 mg tablet (as prescribed)' -> 'metformin'; 'insulin glargine 100 unit/mL pen' -> 'insulin glargine'."""
    t = (m or "").lower()
    t = re.split(r"[(\[,;]|\s\d|^\d", t)[0]
    t = re.sub(_FORMS, " ", t)
    return _norm_med(re.sub(r"[^a-z' \-]", " ", t))


def _parse_date(s: str):
    import datetime as _dt
    s = str(s).strip()
    # what EHR and lab exports write: 1955-03-04, 03/04/1955, 3/4/55, 03-04-1955, 19550304, 4-Mar-1955, Mar 4, 1955,
    # and any of them with a time after it
    for cand in (s, s[:10], s.split(" ")[0], s.split("T")[0]):
        for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y", "%Y%m%d", "%d-%b-%Y", "%d-%b-%y", "%d %b %Y", "%b %d, %Y", "%B %d, %Y", "%Y/%m/%d"):
            try:
                d = _dt.datetime.strptime(cand.strip(), fmt).date()
            except ValueError:
                continue
            if d.year > _dt.date.today().year + 1 and fmt.endswith("%y"):
                d = d.replace(year=d.year - 100)          # 3/4/55 is 1955, not 2055
            return d
    return None


def read_table(name: str, data: bytes) -> (List[str], List[list]):
    """Headers and rows from a clinic's export: CSV/TSV/semicolon text in any common encoding, or .xlsx, with report
    titles above the column names skipped (tables.py)."""
    import tables
    return tables.read(name, data)
