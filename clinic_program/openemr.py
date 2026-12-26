"""
clinic_program/openemr.py: OpenEMR as the demo clinic's EHR. Synthetic data only.

  1. The same clinic on both sides. seed_sql() builds the synthetic clinic inside OpenEMR (facility, providers, payers,
     200 ZZTEST patients, 600 visits with their fee sheets); synthetic.claims(end=END, seed=SEED, names=True) builds the
     837/835 files Althais reads for the same visits. Claim S00042 is OpenEMR visit 100042 of patient patient_for(...).
  2. The agent fixes the visit in the EHR. EHR fix jobs: from a confirmed finding (AETNA denies 99214 billed with no
     modifier), one job per affected visit: open the visit, open its fee sheet, type 25 in the Modifiers cell of the
     99214 row, read it back, save, re-open and check it stayed. A person approves the jobs; the Ops Observer extension
     runs them in the browser where OpenEMR is signed in (a banner shows the agent at work and who approved it), and
     stops and asks a person on anything unexpected: a popup, the wrong screen, a missing or locked field, two matching
     rows, a value that doesn't read back. Test hosts only (localhost / 127.0.0.1 / *.test).

Seed state that matters for the demo: the visits AETNA denied are re-opened for correction (billed = 0, so their fee
sheet is editable), except one that is still marked billed, where the Modifiers cell is locked: the agent's run on it
stops and asks a person to re-open it. That stop is OpenEMR's real behaviour, not a staged popup.
"""

from __future__ import annotations

import datetime as dt
import json
import random
from typing import Dict, List, Optional
from urllib.parse import urlsplit

from sqlalchemy import DateTime, Integer, String, Text, select, text
from sqlalchemy.orm import Mapped, Session, mapped_column

import agent_loop as al
from auth import Base, engine
from clinic_program.models import seal, unseal

END = dt.date(2026, 12, 18)          # the demo clinic's data ends here (a fixed date: the EHR and the claims must agree)
SEED = 11
ENC_BASE = 100000                    # OpenEMR visit number = ENC_BASE + claim number
PER_PAYER = 50
PAYER_ORDER = ["AETNA", "BCBS", "UHC", "MEDICARE"]
PAYER_IDS = {"AETNA": (101, "60054"), "BCBS": (102, "84980"), "UHC": (103, "87726"), "MEDICARE": (104, "04412")}
PROVIDERS = {"SMITH": (9001, "Alex", "Smith", "1111111112"), "PATEL": (9002, "Priya", "Patel", "1111111120"),
             "LEE": (9003, "Jordan", "Lee", "1111111138")}
FACILITY_ID = 3
FIRST = ["Alex", "Blake", "Casey", "Drew", "Emery", "Finley", "Gray", "Harper", "Indy", "Jules", "Kai", "Logan", "Morgan",
         "Noel", "Oakley", "Parker", "Quinn", "Reese", "Sage", "Tatum", "Uma", "Val", "Wren", "Xen", "Yael"]
DX = {"12002": ("S51.811A", "Laceration without foreign body of right forearm, initial encounter"),
      "87880": ("J02.0", "Streptococcal pharyngitis"), "96372": ("M54.50", "Low back pain, unspecified"),
      "J1885": ("M54.50", "Low back pain, unspecified"), "99213": ("J06.9", "Acute upper respiratory infection, unspecified"),
      "99214": ("J06.9", "Acute upper respiratory infection, unspecified")}
DESC = {"99213": "Office or other outpatient visit, est. patient, low MDM", "99214": "Office or other outpatient visit, est. patient, moderate MDM",
        "12002": "Simple repair of superficial wounds, 2.6 to 7.5 cm", "87880": "Strep A antigen test, rapid",
        "96372": "Therapeutic injection, IM or subcut", "J1885": "Injection, ketorolac tromethamine, per 15 mg"}


def patient_for(payer: str, i: int) -> dict:
    """The synthetic patient claim i (to this payer) belongs to: 50 patients per payer, ZZTEST surnames."""
    k = PAYER_ORDER.index(payer) * PER_PAYER + (i * 7) % PER_PAYER
    first = FIRST[k % len(FIRST)]
    last = f"Zztest-{k + 1:03d}"
    return {"pid": k + 1, "fname": first, "lname": last, "claim_name": (last.upper(), first.upper()),
            "dob": (dt.date(1960, 1, 1) + dt.timedelta(days=(k * 97) % 15000)).isoformat(), "sex": "Female" if k % 2 else "Male"}


def visit_of(claim_id: str, payer: str) -> dict:
    """Claim S00042 → OpenEMR pid and visit (encounter) number."""
    i = int(claim_id.lstrip("S"))
    return {"pid": patient_for(payer, i)["pid"], "encounter": ENC_BASE + i}


def _q(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return str(v)
    return "'" + str(v).replace("\\", "\\\\").replace("'", "''") + "'"


def _row(table: str, d: dict) -> str:
    return f"INSERT INTO `{table}` ({', '.join('`' + k + '`' for k in d)}) VALUES ({', '.join(_q(v) for v in d.values())});"


def demo_claims():
    """The claims as sent, with which AETNA visits the agent will fix and the one left billed (locked)."""
    import re
    from clinic_program import synthetic
    files, truth, sent = synthetic.plan(end=END, seed=SEED, names=True)
    to_fix = [c["id"] for c in sent if c["payer"] == "AETNA" and any(l[0] == "99214" and not l[1] for l in c["lines"])
              and any(l[0] == "12002" for l in c["lines"])]
    denied = set()                                          # the visits AETNA denied as bundled (CARC 97): the finding's claims
    for name, body in files:
        if name.endswith(".835"):
            for clp in body.decode().split("CLP*")[1:]:
                if "CAS*CO*97*" in clp:
                    denied.add(clp.split("*", 1)[0])
    jobs_order = sorted(c for c in to_fix if c in denied)
    locked = jobs_order[2] if len(jobs_order) > 2 else ""  # the third job the agent runs: still billed, so its fee sheet is locked
    return sent, truth, to_fix, locked


def seed_sql() -> str:
    """SQL that builds the synthetic clinic in a fresh OpenEMR 8.4 database (run once; ids are fixed, so it refuses to run
    twice: the second run fails on duplicate keys rather than doubling the clinic)."""
    sent, _, to_fix, locked = demo_claims()
    fix = set(to_fix) - {locked}
    out = ["-- Althais demo clinic for OpenEMR: SYNTHETIC DATA ONLY (ZZTEST patients). Generated by clinic_program/openemr.py",
           "SET NAMES utf8mb4;", "START TRANSACTION;"]
    # A fresh OpenEMR already has facility 3 ("Your Clinic Name Here"): make it the demo clinic rather than add another.
    fac = {"name": "Lone Star Urgent Care (synthetic)", "street": "100 Test Street", "city": "Odessa", "state": "TX", "postal_code": "79761",
           "federal_ein": "990000000", "service_location": 1, "billing_location": 1, "pos_code": 20, "facility_npi": "1111111112",
           "tax_id_type": "EI", "inactive": 0}
    out.append(f"UPDATE `facility` SET {', '.join(f'`{k}` = {_q(v)}' for k, v in fac.items())} WHERE `id` = {FACILITY_ID};")
    for key, (uid, fn, ln, npi) in PROVIDERS.items():
        out.append(_row("users", {"id": uid, "username": f"demo_{ln.lower()}", "fname": fn, "lname": ln, "authorized": 1, "active": 1, "npi": npi,
                                  "facility_id": FACILITY_ID, "facility": "Lone Star Urgent Care (synthetic)", "calendar": 1,
                                  "specialty": "Urgent care (synthetic)", "billname": f"{ln}, {fn}"}))
    for payer, (iid, cms) in PAYER_IDS.items():
        out.append(_row("insurance_companies", {"id": iid, "name": f"{payer} (synthetic)", "cms_id": cms, "ins_type_code": 1 if payer != "MEDICARE" else 2,
                                                "inactive": 0}))
    for p_i, payer in enumerate(PAYER_ORDER):
        for j in range(PER_PAYER):
            k = p_i * PER_PAYER + j
            fn, ln = FIRST[k % len(FIRST)], f"Zztest-{k + 1:03d}"
            pt = {"pid": k + 1}
            dob = (dt.date(1960, 1, 1) + dt.timedelta(days=(k * 97) % 15000)).isoformat()
            out.append(_row("patient_data", {"pid": pt["pid"], "pubpid": f"ZZ{k + 1:05d}", "fname": fn, "lname": ln, "DOB": dob,
                                             "sex": "Female" if k % 2 else "Male", "street": f"{k + 1} Synthetic Ln", "city": "Odessa",
                                             "state": "TX", "postal_code": "79761", "phone_home": "", "status": "",
                                             "date": "2026-01-02 09:00:00"}))
            out.append(_row("insurance_data", {"type": "primary", "provider": str(PAYER_IDS[payer][0]), "plan_name": f"{payer} PPO (synthetic)",
                                               "policy_number": f"ZZ{payer[:2]}{k + 1:05d}", "group_number": "ZZ-GRP", "date": "2026-01-01",
                                               "pid": pt["pid"], "subscriber_relationship": "self", "subscriber_fname": fn,
                                               "subscriber_lname": ln, "subscriber_DOB": dob, "accept_assignment": "TRUE"}))
    for c in sent:
        i = int(c["id"].lstrip("S"))
        v = visit_of(c["id"], c["payer"])
        uid = PROVIDERS[c["prov"]][0]
        when = c["dos"] + " 10:00:00"
        billed = 0 if c["id"] in fix else 1
        out.append(_row("form_encounter", {"date": when, "reason": "Urgent care visit (synthetic)", "facility": "Lone Star Urgent Care (synthetic)",
                                           "facility_id": FACILITY_ID, "pid": v["pid"], "encounter": v["encounter"], "pc_catid": 5,
                                           "provider_id": uid, "billing_facility": FACILITY_ID, "pos_code": 20, "class_code": "AMB"}))
        out.append(f"INSERT INTO `forms` (`date`, `encounter`, `form_name`, `form_id`, `pid`, `user`, `groupname`, `authorized`, `deleted`, "
                   f"`formdir`, `provider_id`) VALUES ({_q(when)}, {v['encounter']}, 'New Patient Encounter', LAST_INSERT_ID(), {v['pid']}, "
                   f"'admin', 'Default', 1, 0, 'newpatient', {uid});")
        dx = DX[c["lines"][-1][0]]
        out.append(_row("billing", {"date": when, "code_type": "ICD10", "code": dx[0], "pid": v["pid"], "provider_id": uid, "user": 1,
                                    "groupname": "Default", "authorized": 1, "encounter": v["encounter"], "code_text": dx[1], "billed": billed,
                                    "activity": 1, "payer_id": PAYER_IDS[c["payer"]][0], "modifier": "", "units": 1, "fee": 0, "justify": "",
                                    "notecodes": ""}))
        for code, mods, charge, units in c["lines"]:
            out.append(_row("billing", {"date": when, "code_type": "CPT4" if code[0].isdigit() else "HCPCS", "code": code, "pid": v["pid"],
                                        "provider_id": uid, "user": 1, "groupname": "Default", "authorized": 1, "encounter": v["encounter"],
                                        "code_text": DESC[code], "billed": billed, "activity": 1, "payer_id": PAYER_IDS[c["payer"]][0],
                                        "bill_date": None if not billed else c["dos"] + " 18:00:00", "modifier": ":".join(mods),
                                        "units": units, "fee": charge, "justify": dx[0] + ":", "notecodes": ""}))
    out.append(f"UPDATE `sequences` SET `id` = GREATEST(`id`, {ENC_BASE + len(sent) + 1});")
    out += ["UPDATE `patient_data` SET `uuid` = UNHEX(REPLACE(UUID(), '-', '')) WHERE `uuid` IS NULL;",
            "UPDATE `form_encounter` SET `uuid` = UNHEX(REPLACE(UUID(), '-', '')) WHERE `uuid` IS NULL;",
            "UPDATE `insurance_data` SET `uuid` = UNHEX(REPLACE(UUID(), '-', '')) WHERE `uuid` IS NULL;",
            "UPDATE `insurance_companies` SET `uuid` = UNHEX(REPLACE(UUID(), '-', '')) WHERE `uuid` IS NULL;",
            "UPDATE `facility` SET `uuid` = UNHEX(REPLACE(UUID(), '-', '')) WHERE `uuid` IS NULL;",
            "COMMIT;"]
    return "\n".join(out) + "\n"


# ── the workflow the agent runs in the EHR ─────────────────────────────────────────────────────────────────────

WORKFLOW = {
    "id": "openemr_add_modifier",
    "name": "Add a modifier to a visit's E/M line (OpenEMR fee sheet)",
    "params": ["pid", "encounter", "em_code", "modifier"],
    "steps": [
        {"n": 1, "brief": "Open the visit", "action": "goto", "path": "/interface/patient_file/encounter/encounter_top.php?set_pid={pid}&set_encounter={encounter}",
         "say": "Open visit {encounter}"},
        {"n": 2, "brief": "Open its fee sheet", "action": "goto", "path": "/interface/patient_file/encounter/load_form.php?formname=fee_sheet", "say": "Open its fee sheet"},
        {"n": 3, "brief": "Check the screen (no popup)", "action": "expect", "screen": "/interface/patient_file/encounter/load_form.php", "table_column": "Modifiers",
         "say": "Check it's the fee sheet, with no popup"},
        {"n": 4, "brief": "Type the modifier on the E/M line, read it back", "action": "fill_cell", "row": "{em_code}", "column": "Modifiers", "value": "{modifier}",
         "say": "Type {modifier} in the Modifiers cell of the {em_code} line, then read it back"},
        {"n": 5, "brief": "Save", "action": "click", "name": "Save", "say": "Save the fee sheet"},
        {"n": 6, "brief": "Re-open the fee sheet", "action": "goto", "path": "/interface/patient_file/encounter/load_form.php?formname=fee_sheet", "say": "Re-open the fee sheet"},
        {"n": 7, "brief": "Check the modifier stayed", "action": "verify_cell", "row": "{em_code}", "column": "Modifiers", "value": "{modifier}",
         "say": "Check the {em_code} line now has modifier {modifier}"},
    ],
    "stop_on": ["a popup or dialog", "an unexpected screen", "a missing, locked or ambiguous field", "a value that doesn't read back"],
}


def is_test_host(base: str) -> bool:
    h = (urlsplit(base).hostname or "").lower()
    return h in ("localhost", "127.0.0.1") or h.endswith(".test") or h.endswith(".localhost")


class EhrJob(Base):
    __tablename__ = "program_ehr_jobs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_key: Mapped[str] = mapped_column(String(64), index=True)
    finding_id: Mapped[int] = mapped_column(Integer, index=True)
    claim_id: Mapped[str] = mapped_column(String(40))
    workflow: Mapped[str] = mapped_column(String(60))
    params: Mapped[str] = mapped_column(Text, default="")            # sealed {"pid", "encounter", "em_code", "modifier", "base"}
    visit: Mapped[str] = mapped_column(String(40), default="")       # the visit number, shown in lists (no names)
    status: Mapped[str] = mapped_column(String(20), default="waiting")   # waiting | approved | running | done | stopped
    approved_by: Mapped[str] = mapped_column(String(200), default="")
    ran_on: Mapped[str] = mapped_column(String(32), default="")      # the browser's staff reference
    step: Mapped[int] = mapped_column(Integer, default=0)
    log: Mapped[str] = mapped_column(Text, default="[]")             # step outcomes; no values
    escalation: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=lambda: dt.datetime.utcnow())
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=lambda: dt.datetime.utcnow())


TABLES = ("program_ehr_jobs",)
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
    print(f"[EHR jobs] row-level security not enabled: {type(_e).__name__}", flush=True)


class EhrError(ValueError):
    pass


def fixable(f) -> Optional[dict]:
    """What the agent would change in the EHR for this finding, or None. Today: an E/M code denied as bundled because it
    was billed with no modifier → add modifier 25 on that line."""
    ev = json.loads(f.evidence or "{}") if isinstance(f.evidence, str) else (f.evidence or {})
    c = ev.get("counts") or {}
    if f.finding_type == "denial_pattern" and c.get("carc_kind") == "bundle" and c.get("mods") == "none" and str(c.get("code", "")).startswith("99"):
        return {"em_code": c["code"], "modifier": "25", "payer": c.get("payer", ""), "claims": ev.get("claims") or []}
    return None


def _now():
    return dt.datetime.utcnow()


def view(j: EhrJob) -> dict:
    return {"id": j.id, "finding_id": j.finding_id, "claim_id": j.claim_id, "visit": j.visit, "workflow": j.workflow, "status": j.status,
            "approved_by": j.approved_by, "step": j.step, "steps": len(WORKFLOW["steps"]), "log": json.loads(j.log or "[]"),
            "escalation": j.escalation, "updated_at": j.updated_at.isoformat() + "Z"}


def create_jobs(db: Session, org: str, finding, who: str, base: str, limit: int = 5) -> List[EhrJob]:
    """One job per affected visit (up to limit), waiting for a person's approval. Visits already queued are skipped."""
    spec = fixable(finding)
    if spec is None:
        raise EhrError("Althais has no EHR workflow for this kind of finding yet.")
    if finding.status not in ("confirmed", "dispatched"):
        raise EhrError("Confirm the finding first.")
    if not is_test_host(base):
        raise EhrError("EHR runs go only to a test system (localhost or a .test host) until the clinic's BAA and the vendor's terms allow more.")
    have = set(db.scalars(select(EhrJob.claim_id).where(EhrJob.org_key == org, EhrJob.finding_id == finding.id)))
    out = []
    for cid in sorted(spec["claims"]):
        if cid in have or len(out) >= limit:
            continue
        payer = spec["payer"] or "AETNA"
        try:
            v = visit_of(cid, payer)
        except (ValueError, KeyError):
            continue
        j = EhrJob(org_key=org, finding_id=finding.id, claim_id=cid, workflow=WORKFLOW["id"], visit=str(v["encounter"]),
                   params=seal({**v, "em_code": spec["em_code"], "modifier": spec["modifier"], "base": base.rstrip("/")}))
        db.add(j)
        out.append(j)
    db.flush()
    al.audit(db, org, who, "program_ehr_jobs_created", detail=f"finding {finding.id}: {len(out)} visits to fix in the EHR ({WORKFLOW['id']}), waiting for approval")
    db.commit()
    return out


def approve(db: Session, org: str, ids: List[int], who: str) -> int:
    n = 0
    for j in db.scalars(select(EhrJob).where(EhrJob.org_key == org, EhrJob.id.in_(ids), EhrJob.status == "waiting")):
        j.status, j.approved_by, j.updated_at = "approved", who[:200], _now()
        al.audit(db, org, who, "program_ehr_job_approved", detail=f"job {j.id}, visit {j.visit}")
        n += 1
    db.commit()
    return n


def next_job(db: Session, org: str, staff_ref: str) -> Optional[dict]:
    """For the extension: the oldest approved job, with its workflow and values (handed only to an enrolled browser)."""
    import agent_rollout
    if agent_rollout.paused(db, org):
        return None
    if db.scalar(select(EhrJob.id).where(EhrJob.org_key == org, EhrJob.status == "running", EhrJob.ran_on == staff_ref)):
        return None                                        # one at a time per browser
    j = db.scalar(select(EhrJob).where(EhrJob.org_key == org, EhrJob.status == "approved").order_by(EhrJob.id))
    if j is None:
        return None
    p = unseal(j.params, {}) or {}
    if not is_test_host(p.get("base", "")):
        j.status, j.escalation = "stopped", "Not a test system: refused."
        db.commit()
        return None
    j.status, j.ran_on, j.updated_at = "running", staff_ref[:32], _now()
    al.audit(db, org, f"staff:{staff_ref[:8]}", "program_ehr_job_started", detail=f"job {j.id}, visit {j.visit}, approved by {j.approved_by}")
    db.commit()
    return {"id": j.id, "workflow": WORKFLOW, "params": {k: str(p[k]) for k in WORKFLOW["params"]}, "base": p["base"],
            "approved_by": j.approved_by, "visit": j.visit}


def progress(db: Session, org: str, jid: int, staff_ref: str, step: int, outcome: str) -> None:
    j = db.scalar(select(EhrJob).where(EhrJob.org_key == org, EhrJob.id == jid, EhrJob.ran_on == staff_ref[:32], EhrJob.status == "running"))
    if j is None:
        raise EhrError("No such running job for this browser.")
    log = json.loads(j.log or "[]")
    log.append({"n": int(step), "outcome": str(outcome)[:40], "at": _now().isoformat() + "Z"})
    j.log, j.step, j.updated_at = json.dumps(log[-40:]), int(step), _now()
    db.commit()


def finish(db: Session, org: str, jid: int, staff_ref: str, status: str, escalation: str = "") -> EhrJob:
    j = db.scalar(select(EhrJob).where(EhrJob.org_key == org, EhrJob.id == jid, EhrJob.ran_on == staff_ref[:32], EhrJob.status == "running"))
    if j is None:
        raise EhrError("No such running job for this browser.")
    if status not in ("done", "stopped"):
        raise EhrError("done or stopped")
    j.status, j.escalation, j.updated_at = status, escalation[:400], _now()
    al.audit(db, org, f"staff:{staff_ref[:8]}", "program_ehr_job_" + status,
             detail=f"job {j.id}, visit {j.visit}, path: screen (OpenEMR fee sheet), approved by {j.approved_by}" + (f": {escalation[:200]}" if escalation else ""))
    db.commit()
    return j

