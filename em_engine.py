"""
em_engine.py: the E/M level a visit note supports, decided by rules from documented facts, never by a model.

The split (the one hard rule of this module):
  1. A model reads the de-identified note and extracts FACTS into FACTS_SCHEMA: each problem addressed and its type, each
     unique test ordered or reviewed, each risk item, total time. Every fact carries a verbatim quote from the note.
     The model never outputs a level or a code. (The extraction step is a separate module; this one takes the facts.)
  2. check_quotes() drops any fact whose quote isn't in the note: a fact the note doesn't say is never used.
  3. The rules here turn the facts into the three MDM elements (2021 AMA office/outpatient table, with the 2023 wording),
     take the level two of the three reach, compare it with the level supported by total time, and use the higher
     (CPT lets either select the level).
  4. compare() checks the supported level against the level billed, in BOTH directions: under-coded and over-coded.
     Over-coding is reported as prominently as under-coding: a tool that only looks for "bill higher" is a compliance
     risk, and catching over-coding is what makes the rest credible.
  5. missed_procedures() lists services the note documents (injection, nebulizer, venipuncture, point-of-care tests) that
     the claim doesn't carry.

Every output is a suggestion for a certified coder's review. Nothing here changes a claim.

Scope: office/outpatient E/M (99202-99205, 99212-99215), which is how urgent care bills. Not 99211 (no MDM), not ED
E/M (99281-99285: MDM only, different table), not hospital codes. CPT values change: re-check against the current
year's CPT book every January (TABLE_VERSION).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Tuple

TABLE_VERSION = "AMA office/outpatient E/M MDM table 2021, 2023 wording; CPT 2024+ time thresholds"

LEVELS = ["straightforward", "low", "moderate", "high"]
EM_FOR = {"new": {"straightforward": "99202", "low": "99203", "moderate": "99204", "high": "99205"},
          "est": {"straightforward": "99212", "low": "99213", "moderate": "99214", "high": "99215"}}
LEVEL_OF = {c: (kind, lvl) for kind, m in EM_FOR.items() for lvl, c in m.items()}
TIME_MIN = {"new": [(60, "high"), (45, "moderate"), (30, "low"), (15, "straightforward")],     # total minutes on the date
            "est": [(40, "high"), (30, "moderate"), (20, "low"), (10, "straightforward")]}

# ── what the model may say (enums are the AMA's own categories) ──
PROBLEM_TYPES = {
    # type: (MDM level of ONE such problem, plain words)
    "self_limited_minor": ("straightforward", "self-limited or minor problem"),
    "stable_chronic": ("low", "stable chronic illness"),
    "acute_uncomplicated": ("low", "acute, uncomplicated illness or injury"),
    "stable_acute": ("low", "stable, acute illness"),
    "chronic_with_exacerbation": ("moderate", "chronic illness with exacerbation, progression or side effects of treatment"),
    "undiagnosed_uncertain_prognosis": ("moderate", "undiagnosed new problem with uncertain prognosis"),
    "acute_with_systemic_symptoms": ("moderate", "acute illness with systemic symptoms"),
    "acute_complicated_injury": ("moderate", "acute, complicated injury"),
    "chronic_severe_exacerbation": ("high", "chronic illness with severe exacerbation, progression or side effects of treatment"),
    "threat_to_life_or_function": ("high", "acute or chronic illness or injury that poses a threat to life or bodily function"),
}
RISK_TYPES = {
    "otc_drug": ("low", "over-the-counter drug"),
    "minor_procedure_no_risk_factors": ("low", "minor procedure without identified risk factors"),
    "therapy_referral": ("low", "physical or occupational therapy"),
    "rx_drug_management": ("moderate", "prescription drug management"),
    "minor_procedure_with_risk_factors": ("moderate", "decision about minor surgery with identified risk factors"),
    "elective_major_surgery_no_risk_factors": ("moderate", "decision about elective major surgery without risk factors"),
    "sdoh_limits_treatment": ("moderate", "diagnosis or treatment significantly limited by social determinants of health"),
    "intensive_toxicity_monitoring": ("high", "drug therapy requiring intensive monitoring for toxicity"),
    "elective_major_surgery_with_risk_factors": ("high", "decision about elective major surgery with risk factors"),
    "emergency_major_surgery": ("high", "decision about emergency major surgery"),
    "hospitalization_decision": ("high", "decision about hospitalization or escalation of care"),
    "dnr_or_deescalation": ("high", "decision not to resuscitate or to de-escalate care because of poor prognosis"),
    "parenteral_controlled_substance": ("high", "parenteral controlled substances"),
}
PROCEDURE_TYPES = ["injection", "nebulizer", "venipuncture", "poc_test", "other"]

_QUOTE = {"type": "string", "description": "Copied word for word from the note. If you can't quote it, leave the fact out."}
FACTS_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["problems", "tests", "external_notes", "independent_historian", "independent_interpretation",
                 "discussion_with_external", "risk", "total_minutes", "procedures"],
    "properties": {
        "problems": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                     "required": ["text", "type", "addressed", "quote"],
                     "properties": {"text": {"type": "string"}, "type": {"type": "string", "enum": sorted(PROBLEM_TYPES)},
                                    "addressed": {"type": "boolean", "description": "Evaluated or treated at this visit, not just listed"},
                                    "quote": _QUOTE}}},
        "tests": {"type": "array", "description": "Each unique test ordered or whose result was reviewed (count a test once even if both)",
                  "items": {"type": "object", "additionalProperties": False, "required": ["name", "action", "read_billed_here", "quote"],
                            "properties": {"name": {"type": "string"}, "action": {"type": "string", "enum": ["ordered", "reviewed"]},
                                           "read_billed_here": {"type": "boolean", "description": "True only for imaging or an ECG done in this clinic, whose reading this clinic bills"},
                                           "quote": _QUOTE}}},
        "external_notes": {"type": "array", "description": "Prior notes reviewed, one per unique outside source",
                           "items": {"type": "object", "additionalProperties": False, "required": ["source", "quote"],
                                     "properties": {"source": {"type": "string"}, "quote": _QUOTE}}},
        "independent_historian": {"type": ["object", "null"], "additionalProperties": False, "required": ["who", "quote"],
                                  "properties": {"who": {"type": "string"}, "quote": _QUOTE}},
        "independent_interpretation": {"type": "array", "description": "The clinician's own read of a test another clinician performed and bills (e.g. reading an X-ray image themselves)",
                                       "items": {"type": "object", "additionalProperties": False, "required": ["test", "billed_by_this_clinic", "quote"],
                                                 "properties": {"test": {"type": "string"}, "billed_by_this_clinic": {"type": "boolean"}, "quote": _QUOTE}}},
        "discussion_with_external": {"type": ["object", "null"], "additionalProperties": False, "required": ["with", "quote"],
                                     "properties": {"with": {"type": "string"}, "quote": _QUOTE}},
        "risk": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["type", "detail", "quote"],
                                            "properties": {"type": {"type": "string", "enum": sorted(RISK_TYPES)},
                                                           "detail": {"type": "string"}, "quote": _QUOTE}}},
        "total_minutes": {"type": ["object", "null"], "additionalProperties": False, "required": ["minutes", "quote"],
                          "properties": {"minutes": {"type": "integer"}, "quote": _QUOTE}},
        "procedures": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                       "required": ["type", "what", "quote"],
                       "properties": {"type": {"type": "string", "enum": PROCEDURE_TYPES}, "what": {"type": "string"}, "quote": _QUOTE}}},
    },
}


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  1. Quotes: a fact the note doesn't say is never used
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"[^a-z0-9%.,/'\-]+", " ", s).strip()


def quote_found(quote: str, note: str) -> bool:
    q = _norm(quote)
    return len(q) >= 3 and q in _norm(note)


def check_quotes(facts: dict, note: str) -> Tuple[dict, List[dict]]:
    """The facts with every unquoted or misquoted item removed, and the list of what was dropped (for the eval: a
    dropped fact is the model saying something the note doesn't)."""
    dropped: List[dict] = []
    out = dict(facts or {})
    for key in ("problems", "tests", "external_notes", "independent_interpretation", "risk", "procedures"):
        keep = []
        for item in out.get(key) or []:
            if isinstance(item, dict) and quote_found(str(item.get("quote", "")), note):
                keep.append(item)
            else:
                dropped.append({"field": key, "item": item})
        out[key] = keep
    for key in ("independent_historian", "discussion_with_external", "total_minutes"):
        item = out.get(key)
        if item and not (isinstance(item, dict) and quote_found(str(item.get("quote", "")), note)):
            dropped.append({"field": key, "item": item})
            out[key] = None
    # enums: an unknown type is dropped, never guessed
    for key, allowed in (("problems", PROBLEM_TYPES), ("risk", RISK_TYPES)):
        bad = [i for i in out[key] if i.get("type") not in allowed]
        dropped += [{"field": key, "item": i, "why": "unknown type"} for i in bad]
        out[key] = [i for i in out[key] if i.get("type") in allowed]
    tm = out.get("total_minutes")
    if tm and not (isinstance(tm.get("minutes"), int) and 0 < tm["minutes"] <= 600 and str(tm["minutes"]) in tm.get("quote", "")):
        dropped.append({"field": "total_minutes", "item": tm, "why": "minutes not in the quote"})
        out["total_minutes"] = None
    return out, dropped


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  2. The rules
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

def _lv(i: int) -> str:
    return LEVELS[max(0, min(i, 3))]


def problems_level(facts: dict) -> Tuple[str, str]:
    addressed = [p for p in facts.get("problems") or [] if p.get("addressed")]
    if not addressed:
        return "straightforward", "no problem documented as addressed"
    best = max(LEVELS.index(PROBLEM_TYPES[p["type"]][0]) for p in addressed)
    why = "; ".join(PROBLEM_TYPES[p["type"]][1] for p in addressed)
    minor = sum(1 for p in addressed if p["type"] == "self_limited_minor")
    stable_chronic = sum(1 for p in addressed if p["type"] == "stable_chronic")
    if stable_chronic >= 2:                       # 2+ stable chronic illnesses: moderate
        best = max(best, LEVELS.index("moderate"))
        why += " (2 or more stable chronic illnesses)"
    if minor >= 2:                                # 2+ self-limited or minor problems: low
        best = max(best, LEVELS.index("low"))
    return _lv(best), why


def data_level(facts: dict) -> Tuple[str, str]:
    """AMA data categories. Category 1: each unique test (ordered or reviewed, counted once), each unique external note,
    and (for moderate and high) an independent historian. Category 2: independent interpretation of a test not billed
    by this clinic. Category 3: discussion of management with an external physician or appropriate source."""
    # a test whose reading this clinic bills separately (its own X-ray, ECG) doesn't count: CPT says ordering and reading it
    # are paid by that code, not by the visit
    tests = {_norm(t.get("name", "")) for t in facts.get("tests") or [] if t.get("name") and not t.get("read_billed_here")}
    notes = {_norm(n.get("source", "")) for n in facts.get("external_notes") or [] if n.get("source")}
    historian = bool(facts.get("independent_historian"))
    interp = [i for i in facts.get("independent_interpretation") or [] if not i.get("billed_by_this_clinic")]
    discuss = bool(facts.get("discussion_with_external"))
    c1_items = len(tests) + len(notes)
    cat1_3 = c1_items + (1 if historian else 0) >= 3
    cat2, cat3 = bool(interp), discuss
    why = f"{len(tests)} unique tests, {len(notes)} outside notes" + (", independent historian" if historian else "") + \
          (", independent interpretation" if cat2 else "") + (", discussion with an outside clinician" if cat3 else "")
    if sum([cat1_3, cat2, cat3]) >= 2:
        return "high", why
    if cat1_3 or cat2 or cat3:
        return "moderate", why
    if c1_items >= 2 or historian:
        return "low", why
    return "straightforward", why


def risk_level(facts: dict) -> Tuple[str, str]:
    items = facts.get("risk") or []
    if not items:
        return "straightforward", "minimal risk documented"
    best = max(items, key=lambda r: LEVELS.index(RISK_TYPES[r["type"]][0]))
    return RISK_TYPES[best["type"]][0], RISK_TYPES[best["type"]][1]


def mdm(facts: dict) -> dict:
    p, d, r = problems_level(facts), data_level(facts), risk_level(facts)
    idx = sorted(LEVELS.index(x[0]) for x in (p, d, r))
    return {"problems": {"level": p[0], "why": p[1]}, "data": {"level": d[0], "why": d[1]}, "risk": {"level": r[0], "why": r[1]},
            "level": LEVELS[idx[1]]}                 # the middle one: two of the three reach it


def time_level(facts: dict, kind: str) -> Optional[str]:
    tm = facts.get("total_minutes")
    if not tm:
        return None
    for floor, lvl in TIME_MIN[kind]:
        if tm["minutes"] >= floor:
            return lvl
    return None


@dataclass
class EMResult:
    billed: str
    kind: str                         # new | est
    supported: str                    # the code the note supports
    by: str                           # mdm | time
    direction: str                    # under | over | match | not_assessed
    levels_apart: int
    mdm: dict
    time_level: Optional[str]
    evidence: List[dict] = field(default_factory=list)      # {element, quote}
    dropped: int = 0                  # facts thrown out because their quote wasn't in the note
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _evidence(facts: dict) -> List[dict]:
    ev = []
    for p in facts.get("problems") or []:
        if p.get("addressed"):
            ev.append({"element": "problem", "what": PROBLEM_TYPES[p["type"]][1], "quote": p["quote"]})
    for t in facts.get("tests") or []:
        ev.append({"element": "data", "what": f"test {t['action']}: {t['name']}", "quote": t["quote"]})
    for n in facts.get("external_notes") or []:
        ev.append({"element": "data", "what": f"outside note: {n['source']}", "quote": n["quote"]})
    for k, what in (("independent_historian", "independent historian"), ("discussion_with_external", "discussion with an outside clinician")):
        if facts.get(k):
            ev.append({"element": "data", "what": what, "quote": facts[k]["quote"]})
    for i in facts.get("independent_interpretation") or []:
        if not i.get("billed_by_this_clinic"):
            ev.append({"element": "data", "what": f"independent interpretation: {i['test']}", "quote": i["quote"]})
    for r in facts.get("risk") or []:
        ev.append({"element": "risk", "what": RISK_TYPES[r["type"]][1], "quote": r["quote"]})
    if facts.get("total_minutes"):
        ev.append({"element": "time", "what": f"{facts['total_minutes']['minutes']} minutes total", "quote": facts["total_minutes"]["quote"]})
    return ev


def compare(facts: dict, billed: str, note: str = "") -> EMResult:
    """The level the note supports against the level billed. Pass the note to apply the quote check here."""
    dropped: List[dict] = []
    if note:
        facts, dropped = check_quotes(facts, note)
    if billed not in LEVEL_OF:
        return EMResult(billed, "", "", "", "not_assessed", 0, {}, None, [], len(dropped),
                        note="Not an office/outpatient E/M code this engine levels (99202-99205, 99212-99215).")
    kind, billed_lvl = LEVEL_OF[billed]
    m = mdm(facts)
    t = time_level(facts, kind)
    lvl, by = m["level"], "mdm"
    if t and LEVELS.index(t) > LEVELS.index(lvl):
        lvl, by = t, "time"
    supported = EM_FOR[kind][lvl]
    apart = LEVELS.index(lvl) - LEVELS.index(billed_lvl)
    direction = "match" if apart == 0 else ("under" if apart > 0 else "over")
    msg = {"match": f"The note supports {billed}, as billed.",
           "under": f"The note supports {supported} ({lvl}, by {'total time' if by == 'time' else 'medical decision making'}); {billed} was billed. "
                    "A coder should confirm before anything is corrected.",
           "over": f"{billed} was billed, but the note supports {supported} ({lvl}). Either the note is missing documentation of what was "
                   "done, or the claim is coded too high: a coder should review before the claim is sent or the payer audits it."}[direction]
    return EMResult(billed, kind, supported, by, direction, apart, m, t, _evidence(facts), len(dropped), msg)


# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
#  3. Documented but not billed
# ══════════════════════════════════════════════════════════════════════════════════════════════════════════════════

# What a documented service is billed as. Deliberately small: only services whose code is unambiguous from a short
# description. Anything else is listed for the coder without a code.
PROCEDURE_CODES = [
    ("injection", r"vaccin|immuniz|tdap|flu shot|tetanus", []),        # vaccines: product + admin codes vary: coder
    ("venipuncture", r"venipuncture|blood draw|drew blood|labs? drawn|blood (was )?drawn", ["36415"]),
    ("nebulizer", r"nebuli[sz]er|neb treatment|duoneb|albuterol.*neb", ["94640"]),
    ("injection", r"\b(im|intramuscular|subcutaneous|sq|subq)\b|injection|injected|\bshot\b", ["96372"]),
    ("poc_test", r"rapid strep|strep (antigen|test)", ["87880"]),
    ("poc_test", r"rapid flu|influenza (a/b )?(antigen|test|swab)", ["87804"]),
    ("poc_test", r"covid.*(antigen|rapid)|rapid covid|sars-cov-2 antigen", ["87811"]),
    ("poc_test", r"urine (pregnancy|hcg)|upt\b|pregnancy test", ["81025"]),
    ("poc_test", r"urinalysis|urine dip|\bua\b", ["81002", "81003"]),
    ("poc_test", r"fingerstick glucose|glucometer|point.of.care glucose|\bpoc glucose", ["82962"]),
]
INJECTION_DRUGS = [   # drug: (J-code, units note). The J-code bills the drug; 96372 bills giving it.
    (r"ceftriaxone|rocephin", "J0696", "per 250 mg"),
    (r"ketorolac|toradol", "J1885", "per 15 mg"),
    (r"dexamethasone|decadron", "J1100", "per 1 mg"),
    (r"methylprednisolone acetate|depo-medrol", "J1030", "per 40 mg"),
    (r"promethazine|phenergan", "J2550", "per 50 mg"),
    (r"ondansetron|zofran", "J2405", "per 1 mg"),
    (r"medroxyprogesterone|depo-provera", "J1050", "per 1 mg"),
]
NEB_DRUGS = [(r"ipratropium.*albuterol|albuterol.*ipratropium|duoneb", "J7620"), (r"albuterol", "J7613")]


def missed_procedures(facts: dict, billed_codes: List[str]) -> List[dict]:
    billed = {c.strip().upper() for c in billed_codes}
    out = []
    for p in facts.get("procedures") or []:
        text = f"{p.get('what', '')} {p.get('quote', '')}".lower()
        codes: List[str] = []
        for ptype, pat, cs in PROCEDURE_CODES:
            if p.get("type") == ptype and re.search(pat, text):
                codes = cs
                break
        if not codes:
            out.append({"what": p.get("what", ""), "quote": p.get("quote", ""), "codes": [], "missing": [],
                        "note": "Documented; no single code can be chosen from the description. Coder to review."})
            continue
        if not billed & set(codes):
            out.append({"what": p.get("what", ""), "quote": p.get("quote", ""), "codes": codes, "missing": codes[:1],
                        "note": "Documented in the note, not on the claim."})
        drugs = INJECTION_DRUGS if p.get("type") == "injection" else NEB_DRUGS if p.get("type") == "nebulizer" else []
        for pat, j, *units in drugs:
            if re.search(pat, text):
                if j not in billed:
                    out.append({"what": f"drug for {p.get('what', '')}", "quote": p.get("quote", ""), "codes": [j], "missing": [j],
                                "note": f"The drug is billed separately ({j}{', ' + units[0] if units else ''}); it isn't on the claim."})
                break
    return out


# Minor procedures whose decision is included in the procedure code: an E/M the same day needs a separate problem (and
# modifier 25). Laceration repair, I&D, foreign body and cerumen removal, nail and wart procedures.
MINOR_PROCEDURE = re.compile(r"^(120\d\d|1201\d|10060|10061|10120|69209|69210|11730|11740|11750|17110|17250|65205|65210|30300)$")


def em_with_procedure(facts: dict, billed_codes: List[str]) -> Optional[str]:
    procs = [c for c in billed_codes if MINOR_PROCEDURE.match(c)]
    em = [c for c in billed_codes if c in LEVEL_OF]
    addressed = [p for p in facts.get("problems") or [] if p.get("addressed")]
    if procs and em and len(addressed) <= 1:
        return (f"{em[0]} is billed with {procs[0]}, but the note addresses only one problem. The decision to do a minor procedure "
                "is included in it: bill the E/M (with modifier 25) only when a separate problem was evaluated. Coder to review.")
    return None


def review(facts: dict, note: str, billed_codes: List[str]) -> dict:
    """Everything for one visit: the E/M comparison and documented-but-not-billed services. A suggestion for a coder."""
    clean, dropped = check_quotes(facts, note)
    em = [c for c in billed_codes if c in LEVEL_OF]
    res = compare(clean, em[0], note="") if em else None
    out = {"table": TABLE_VERSION, "em": res.to_dict() if res else None, "missed": missed_procedures(clean, billed_codes),
           "procedure_warning": em_with_procedure(clean, billed_codes), "dropped": dropped}
    if res:
        out["em"]["dropped"] = len(dropped)
    return out
