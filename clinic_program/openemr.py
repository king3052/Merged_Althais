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
                                  "specialty": "Urgent care (synthetic)", "info": "", "billname": f"{ln}, {fn}"}))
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


INSURANCE = {
    "id": "openemr_insurance_check",
    "name": "Check insurance before a visit",
    "params": ["pid", "eid"],
    "done": "Coverage is active. The note is on the appointment, saved and checked.",
    # "read" keeps a value in the browser for a later step (as {$name}); it is never shown in the banner or sent to Althais.
    "steps": [
        {"n": 1, "brief": "Open the patient's chart", "action": "goto", "path": "/interface/patient_file/summary/demographics.php?set_pid={pid}",
         "say": "Open the patient's chart"},
        {"n": 2, "brief": "Read the insurance on file", "action": "read", "panel": "Insurance", "label": "Policy Number", "save": "member", "say": "Read the insurance on file"},
        {"n": 3, "brief": "Read the date of birth", "action": "read", "panel": "Demographics", "label": "DOB", "save": "dob", "say": "Read the date of birth"},
        {"n": 4, "brief": "Open the payer portal", "action": "goto", "site": "portal", "path": "/static/mock-emr/eligibility.html", "say": "Open the payer portal"},
        {"n": 5, "brief": "Enter the member ID", "action": "fill_field", "label": "Member ID", "value": "{$member}", "say": "Enter the member ID"},
        {"n": 6, "brief": "Enter the date of birth", "action": "fill_field", "label": "Date of birth", "value": "{$dob}", "say": "Enter the date of birth"},
        {"n": 7, "brief": "Ask the payer", "action": "click", "name": "Check eligibility", "stays": True, "say": "Ask the payer if coverage is active"},
        {"n": 8, "brief": "Stop unless coverage is active", "action": "require", "label": "Coverage status", "equals": "Active", "say": "Read the payer's answer",
         "otherwise": {"Inactive": "The payer says this coverage has ended. Someone should call the patient for new insurance before the visit.",
                       "Not found": "The payer can't find this member. Someone should check the insurance card on file."}},
        {"n": 9, "brief": "Read the copay", "action": "read", "label": "Copay", "save": "copay", "say": "Read the copay"},
        {"n": 10, "brief": "Open the appointment", "action": "goto", "path": "/interface/main/calendar/add_edit_event.php?eid={eid}", "say": "Open the appointment"},
        {"n": 11, "brief": "Write the note, read it back", "action": "fill_field", "label": "Comments", "add": True, "value": "{note}", "say": "Write the result on the appointment, then read it back"},
        {"n": 12, "brief": "Save", "action": "click", "name": "Save", "say": "Save the appointment"},
        {"n": 13, "brief": "Re-open the appointment", "action": "goto", "path": "/interface/main/calendar/add_edit_event.php?eid={eid}", "say": "Re-open the appointment"},
        {"n": 14, "brief": "Check the note stayed", "action": "verify_field", "label": "Comments", "value": "{note}", "say": "Check the note was saved"},
    ],
    "note": "Insurance checked {today}: active, copay {$copay}",
    "stop_on": ["coverage that isn't active", "a member the payer can't find", "a popup", "an unexpected screen", "a note that doesn't read back"],
}
WORKFLOWS = {w["id"]: w for w in (WORKFLOW, INSURANCE)}
from clinic_program import records as _records  # noqa: E402
WORKFLOWS[_records.WORKFLOW["id"]] = _records.WORKFLOW          # discovery's look through the records: reads lists, changes nothing

# The next working day's appointments at the demo clinic: (event id, time, patient id). Two need a person: one patient's
# coverage has ended, one isn't found (static/mock-emr/eligibility.html answers for the made-up payers).
APPT_BASE = 900000
APPOINTMENTS = [(APPT_BASE + 1, "09:00", 3), (APPT_BASE + 2, "09:15", 58), (APPT_BASE + 3, "09:30", 112), (APPT_BASE + 4, "10:00", 21),
                (APPT_BASE + 5, "10:15", 164), (APPT_BASE + 6, "10:45", 77), (APPT_BASE + 7, "11:00", 135), (APPT_BASE + 8, "11:30", 40)]


def next_workday(d: Optional[dt.date] = None) -> dt.date:
    d = (d or dt.date.today()) + dt.timedelta(days=1)
    while d.weekday() > 4:
        d += dt.timedelta(days=1)
    return d


def _clock(tz: str) -> str:
    """The clinic's own clock: a fresh OpenEMR's database runs on UTC, where a Texas evening is already the next day."""
    from zoneinfo import ZoneInfo
    off = dt.datetime.now(ZoneInfo(tz)).strftime("%z")
    return f"SET time_zone = '{off[:3]}:{off[3:]}';"


def appointments_sql(day: Optional[dt.date] = None, tz: str = "America/Chicago") -> str:
    """The demo day's schedule in OpenEMR. Safe to run again: it replaces only its own rows, with empty notes. With no day
    given, MySQL picks the next working day when it runs."""
    d = _q(day.isoformat()) if day else "DATE_ADD(CURDATE(), INTERVAL CASE DAYOFWEEK(CURDATE()) WHEN 6 THEN 3 WHEN 7 THEN 2 ELSE 1 END DAY)"
    provs = [p[0] for p in PROVIDERS.values()]
    cols = ("pc_eid, pc_catid, pc_multiple, pc_aid, pc_pid, pc_title, pc_time, pc_hometext, pc_topic, pc_informant, pc_eventDate, pc_endDate, "
            "pc_duration, pc_startTime, pc_endTime, pc_eventstatus, pc_sharing, pc_apptstatus, pc_facility, pc_billing_location, pc_room")

    def row(eid, cat, prov, pid, title, start, end, dur):
        return (f"INSERT INTO `openemr_postcalendar_events` ({cols}) VALUES ({eid}, {cat}, 0, '{prov}', '{pid}', '{title}', NOW(), '', 1, '1', @d, @d, "
                f"{dur}, '{start}:00', '{end}:00', 1, 1, '-', {FACILITY_ID}, {FACILITY_ID}, '');")
    out = ["-- Althais demo clinic: the next working day's schedule. SYNTHETIC DATA ONLY. Generated by clinic_program/openemr.py",
           "SET NAMES utf8mb4;", _clock(tz), f"SET @d = {d};",
           f"DELETE FROM `openemr_postcalendar_events` WHERE `pc_eid` BETWEEN {APPT_BASE + 1} AND {APPT_BASE + 99};",
           f"UPDATE `users` SET `info` = '', `username` = CONCAT('demo_', LOWER(`lname`)) WHERE `id` IN ({', '.join(map(str, provs))});"]
    for i, p in enumerate(provs):                           # "in office" all day, or OpenEMR asks before every save
        out.append(row(APPT_BASE + 91 + i, 2, p, "", "In Office", "08:00", "17:00", 0))
    for i, (eid, at, pid) in enumerate(APPOINTMENTS):
        h, m = map(int, at.split(":"))
        end = f"{h + (m + 15) // 60:02d}:{(m + 15) % 60:02d}"
        out.append(row(eid, 5, provs[i % len(provs)], pid, "Office Visit", at, end, 900))
    return "\n".join(out) + "\n"


WORK_BASE = 910000                   # ids of the backlog rows below: only these are ever replaced


def work_sql(tz: str = "America/Chicago") -> str:
    """The work waiting in the demo clinic today, booking to billing: people in the waiting room, calls to return, refill messages nobody has
    answered, lab results to review, referrals to send. Safe to run again (it replaces only its own rows) and dated from the day it runs.
    SYNTHETIC DATA ONLY. The same problems are in the watched week (clinic_program/full_clinic.py)."""
    provs = [p[0] for p in PROVIDERS.values()]
    lo, hi = WORK_BASE + 1, WORK_BASE + 999
    out = ["-- Althais demo clinic: today's waiting work. SYNTHETIC DATA ONLY. Generated by clinic_program/openemr.py", "SET NAMES utf8mb4;",
           _clock(tz), f"INSERT INTO `globals` (`gl_name`, `gl_index`, `gl_value`) VALUES ('gbl_time_zone', 0, {_q(tz)}) ON DUPLICATE KEY UPDATE `gl_value` = VALUES(`gl_value`);",
           f"DELETE FROM `openemr_postcalendar_events` WHERE `pc_eid` BETWEEN {lo} AND {hi};", f"DELETE FROM `patient_tracker_element` WHERE `pt_tracker_id` BETWEEN {lo} AND {hi};",
           f"DELETE FROM `patient_tracker` WHERE `id` BETWEEN {lo} AND {hi};", f"DELETE FROM `medex_recalls` WHERE `r_ID` BETWEEN {lo} AND {hi};",
           f"DELETE FROM `pnotes` WHERE `id` BETWEEN {lo} AND {hi};", f"DELETE FROM `lbt_data` WHERE `form_id` BETWEEN {lo} AND {hi};",
           f"DELETE FROM `transactions` WHERE `id` BETWEEN {lo} AND {hi};", f"DELETE FROM `procedure_result` WHERE `procedure_result_id` BETWEEN {lo} AND {hi};",
           f"DELETE FROM `procedure_report` WHERE `procedure_report_id` BETWEEN {lo} AND {hi};", f"DELETE FROM `procedure_order_code` WHERE `procedure_order_id` BETWEEN {lo} AND {hi};",
           f"DELETE FROM `procedure_order` WHERE `procedure_order_id` BETWEEN {lo} AND {hi};"]

    def add(table: str, d: dict, **raw):                     # raw: SQL expressions (dates), everything else quoted
        cols = list(d) + list(raw)
        out.append(f"INSERT INTO `{table}` ({', '.join('`' + c + '`' for c in cols)}) VALUES ({', '.join([_q(v) for v in d.values()] + list(raw.values()))});")
    # The waiting room and the recalls are user 1's (admin): both boards open showing only the signed-in person's.
    # today, around the time this is run: arrived and waiting, in a room, done, and still to come
    for i, (at, status) in enumerate([(-75, ">"), (-60, ">"), (-50, "<"), (-35, "<"), (-30, "@"), (-24, "@"), (-16, "@"), (-8, "@"), (20, "-"), (45, "-")]):
        n, pid, t = WORK_BASE + 1 + i, 5 + i * 13, f"DATE_ADD(NOW(), INTERVAL {at} MINUTE)"
        add("openemr_postcalendar_events", {"pc_eid": n, "pc_catid": 5, "pc_multiple": 0, "pc_aid": "1", "pc_pid": str(pid), "pc_title": "Office Visit", "pc_hometext": "",
                                            "pc_topic": 1, "pc_informant": "1", "pc_duration": 900,
                                            "pc_eventstatus": 1, "pc_sharing": 1, "pc_apptstatus": status, "pc_facility": FACILITY_ID, "pc_billing_location": FACILITY_ID, "pc_room": ""},
            pc_time="NOW()", pc_eventDate="CURDATE()", pc_endDate="CURDATE()", pc_startTime=f"DATE_FORMAT({t}, '%H:%i:00')", pc_endTime=f"DATE_FORMAT(DATE_ADD({t}, INTERVAL 15 MINUTE), '%H:%i:00')")
        if status != "-":
            add("patient_tracker", {"id": n, "eid": n, "pid": pid, "original_user": "admin", "encounter": 0, "lastseq": "1"}, date="NOW()", apptdate="CURDATE()", appttime=f"DATE_FORMAT({t}, '%H:%i:00')")
            add("patient_tracker_element", {"pt_tracker_id": n, "room": "", "status": status, "seq": "1", "user": "admin"}, start_datetime=t)
    # patients due a call to book: overdue, because the phone keeps ringing
    for i, why in enumerate(["Annual physical", "Blood pressure recheck", "Wound check", "Annual physical", "Lab follow-up", "Vaccine, second dose", "Blood pressure recheck", "Annual physical"]):
        add("medex_recalls", {"r_ID": WORK_BASE + 101 + i, "r_PRACTID": 0, "r_pid": 9 + i * 17, "r_facility": FACILITY_ID, "r_provider": 1, "r_reason": why}, r_eventDate=f"DATE_SUB(CURDATE(), INTERVAL {3 * i + 2} DAY)")
    # refill requests and callbacks taken down by the front desk, still waiting for a clinician
    for i, (title, body) in enumerate([("Pharmacy", "Refill request, 30-day supply. Pharmacy is waiting."), ("Phone Note", "Patient called about a refill. Out in two days."), ("Pharmacy", "Second request for the same refill."),
                                       ("Phone Note", "Would like lab results explained."), ("Pharmacy", "Refill request, 90-day supply."), ("Phone Note", "Asks if the prior authorization came through."),
                                       ("Phone Note", "Asks again if the prior authorization came through."), ("Pharmacy", "Refill request. No refills left.")]):
        add("pnotes", {"id": WORK_BASE + 201 + i, "body": body, "pid": 12 + i * 11, "user": "admin", "groupname": "Default", "activity": 1, "authorized": 1, "title": title, "assigned_to": "admin", "deleted": 0, "message_status": "New"},
            date=f"DATE_SUB(NOW(), INTERVAL {5 + i * 7} HOUR)")
    visit = lambda pid: f"(SELECT MAX(`encounter`) FROM `form_encounter` WHERE `pid` = {pid})"   # noqa: E731  (OpenEMR lists an order only under a visit)
    # lab results that came back and nobody has signed off
    for i, (code, name, val, unit, rng_, ab) in enumerate([("80048", "Basic metabolic panel", "102", "mg/dL", "70-99", "high"), ("85025", "Complete blood count", "7.2", "K/uL", "4.0-11.0", "no"),
                                                           ("83036", "Hemoglobin A1c", "6.9", "%", "4.0-5.6", "high"), ("84443", "TSH", "2.1", "mIU/L", "0.4-4.0", "no"), ("80061", "Lipid panel", "214", "mg/dL", "0-199", "high")]):
        n = WORK_BASE + 301 + i
        back = f"DATE_SUB(NOW(), INTERVAL {i + 1} DAY)"
        add("procedure_order", {"procedure_order_id": n, "provider_id": provs[i % 3], "patient_id": 14 + i * 19, "order_priority": "normal", "order_status": "complete", "activity": 1}, encounter_id=visit(14 + i * 19), date_ordered=f"DATE_SUB(NOW(), INTERVAL {i + 4} DAY)", date_collected=back)
        add("procedure_order_code", {"procedure_order_id": n, "procedure_order_seq": 1, "procedure_code": code, "procedure_name": name, "procedure_source": "1"})
        add("procedure_report", {"procedure_report_id": n, "procedure_order_id": n, "procedure_order_seq": 1, "report_status": "final", "review_status": "received"}, date_report=back, date_collected=back)
        add("procedure_result", {"procedure_result_id": n, "procedure_report_id": n, "result_data_type": "N", "result_code": code, "result_text": name, "units": unit, "result": val, "range": rng_, "abnormal": ab, "result_status": "final"}, date=back)
    # tests ordered today, not back yet
    for i, (code, name) in enumerate([("80053", "Comprehensive metabolic panel"), ("81001", "Urinalysis"), ("87086", "Urine culture"), ("85610", "Prothrombin time")]):
        n = WORK_BASE + 321 + i
        add("procedure_order", {"procedure_order_id": n, "provider_id": provs[i % 3], "patient_id": 31 + i * 23, "order_priority": "normal", "order_status": "pending", "activity": 1}, encounter_id=visit(31 + i * 23), date_ordered="CURDATE()")
        add("procedure_order_code", {"procedure_order_id": n, "procedure_order_seq": 1, "procedure_code": code, "procedure_name": name, "procedure_source": "1"})
    # referrals written in the EHR, still to be typed into the referral portal
    for i, (pid, why) in enumerate([(3, "Orthopedics: knee pain after a fall, six weeks"), (58, "Cardiology: palpitations, normal ECG"), (112, "Dermatology: changing mole, left shoulder"), (164, "Physical therapy: low back pain")]):
        n = WORK_BASE + 401 + i
        add("transactions", {"id": n, "title": "LBTref", "pid": pid, "user": "admin", "groupname": "Default", "authorized": 1}, date="NOW()")
        for k, v in (("refer_date", None), ("body", why), ("refer_external", "1"), ("refer_from", str(provs[i % 3]))):
            add("lbt_data", {"form_id": n, "field_id": k, **({"field_value": v} if v else {})}, **({} if v else {"field_value": f"DATE_SUB(CURDATE(), INTERVAL {i + 1} DAY)"}))
    return "\n".join(out) + "\n"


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


def workflow_for(f) -> str:
    """The EHR workflow that handles this finding, or ""."""
    if fixable(f) is not None:
        return WORKFLOW["id"]
    if f.finding_type == "automation_candidate":
        from clinic_program import registry
        ev = json.loads(f.evidence or "{}") if isinstance(f.evidence, str) else (f.evidence or {})
        if registry.is_insurance_check(ev.get("counts") or {}):
            return INSURANCE["id"]
    return ""


def _now():
    return dt.datetime.utcnow()


def _seconds(j: EhrJob) -> int:
    """How long the agent worked on it: from its first logged step to its end."""
    log = json.loads(j.log or "[]")
    if j.status not in ("done", "stopped") or not log:
        return 0
    return max(1, int((j.updated_at - dt.datetime.fromisoformat(log[0]["at"].rstrip("Z"))).total_seconds()))


def view(j: EhrJob) -> dict:
    return {"id": j.id, "finding_id": j.finding_id, "claim_id": j.claim_id, "visit": j.visit, "workflow": j.workflow, "status": j.status,
            "approved_by": j.approved_by, "step": j.step, "steps": len(WORKFLOWS.get(j.workflow, WORKFLOW)["steps"]), "seconds": _seconds(j), "log": json.loads(j.log or "[]"),
            "escalation": j.escalation, "updated_at": j.updated_at.isoformat() + "Z"}


def _test_only(org: str, base: str) -> None:
    if not is_test_host(base):
        raise EhrError("EHR runs go only to a test system (localhost or a .test host) until the clinic's BAA and the vendor's terms allow more.")
    if not al.is_sandbox(org):
        raise EhrError("Agents run in an EHR only at test clinics today. Ask Althais to build this for your clinic: it needs your EHR vendor's permission first.")


def create_insurance_jobs(db: Session, org: str, finding, who: str, base: str, portal: str) -> List[EhrJob]:
    """One job per appointment on the demo clinic's next working day, waiting for a person's approval. Appointments with a
    job still open are skipped; a finished one can be checked again. `portal` is Althais's own made-up payer portal."""
    from clinic_program import findings, registry
    if workflow_for(finding) != INSURANCE["id"]:
        raise EhrError("Althais has no EHR workflow for this kind of finding yet.")
    if finding.status not in ("confirmed", "dispatched"):
        raise EhrError("Confirm the finding first.")
    _test_only(org, base)
    if next((r.status for r in registry.entries(db, org) if r.agent_id == "insurance_check"), "") != "approval_required":
        raise EhrError("The insurance check agent is turned off for this clinic (Agent registry).")
    open_ = set(db.scalars(select(EhrJob.claim_id).where(EhrJob.org_key == org, EhrJob.workflow == INSURANCE["id"],
                                                         EhrJob.status.in_(("waiting", "approved", "running")))))
    out = []
    for eid, at, pid in APPOINTMENTS:
        if f"appt-{eid}" in open_:
            continue
        j = EhrJob(org_key=org, finding_id=finding.id, claim_id=f"appt-{eid}", workflow=INSURANCE["id"], visit=at,
                   params=seal({"pid": pid, "eid": eid, "base": base.rstrip("/"), "portal": portal.rstrip("/")}))
        db.add(j)
        out.append(j)
    if not out:
        raise EhrError("These appointments already have a check waiting or running.")
    db.flush()
    if finding.status == "confirmed":
        findings.move(db, finding, "dispatched", who, f"insurance check agent: {len(out)} appointments, waiting for approval")
    al.audit(db, org, who, "program_ehr_jobs_created", detail=f"finding {finding.id}: {len(out)} appointments to check ({INSURANCE['id']}), waiting for approval")
    db.commit()
    return out


def create_jobs(db: Session, org: str, finding, who: str, base: str, limit: int = 5) -> List[EhrJob]:
    """One job per affected visit (up to limit), waiting for a person's approval. Visits already queued are skipped."""
    spec = fixable(finding)
    if spec is None:
        raise EhrError("Althais has no EHR workflow for this kind of finding yet.")
    if finding.status not in ("confirmed", "dispatched"):
        raise EhrError("Confirm the finding first.")
    _test_only(org, base)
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
    if not is_test_host(p.get("base", "")) or not al.is_sandbox(org):
        j.status, j.escalation = "stopped", "Not a test system: refused."
        db.commit()
        return None
    j.status, j.ran_on, j.updated_at = "running", staff_ref[:32], _now()
    al.audit(db, org, f"staff:{staff_ref[:8]}", "program_ehr_job_started", detail=f"job {j.id}, visit {j.visit}, approved by {j.approved_by}")
    db.commit()
    wf = WORKFLOWS[j.workflow]
    return {"id": j.id, "workflow": wf, "params": {k: str(p[k]) for k in wf["params"]}, "base": p["base"], "portal": p.get("portal", ""),
            "approved_by": j.approved_by, "visit": j.visit}


LOOK_LOST = "No browser with OpenEMR signed in and the add-on on picked it up, or it was closed before the end."


def look_lost(j: EhrJob) -> bool:
    return j.status in ("approved", "running") and (_now() - j.updated_at).total_seconds() >= 180


def start_look(db: Session, org: str, who: str, base: str) -> EhrJob:
    """Discovery's look through the EHR's lists. The person asking for it is the approval: it only reads. One at a time."""
    _test_only(org, base)
    j = db.scalar(select(EhrJob).where(EhrJob.org_key == org, EhrJob.workflow == _records.WORKFLOW["id"], EhrJob.status.in_(("approved", "running"))).order_by(EhrJob.id.desc()))
    if j is not None and not look_lost(j):
        return j                                           # already under way
    if j is not None:
        j.status, j.escalation = "stopped", LOOK_LOST
    j = EhrJob(org_key=org, finding_id=0, claim_id="records", workflow=_records.WORKFLOW["id"], visit="", status="approved", approved_by=who[:200], params=seal({"base": base.rstrip("/"), "results": {}}))
    db.add(j)
    db.flush()
    al.audit(db, org, who, "program_records_look", detail=f"job {j.id}: read-only look through the EHR's lists")
    db.commit()
    return j


def look_results(j: EhrJob) -> Dict[str, dict]:
    return (unseal(j.params, {}) or {}).get("results") or {}


def progress(db: Session, org: str, jid: int, staff_ref: str, step: int, outcome: str, results=None) -> None:
    j = db.scalar(select(EhrJob).where(EhrJob.org_key == org, EhrJob.id == jid, EhrJob.ran_on == staff_ref[:32], EhrJob.status == "running"))
    if j is None:
        raise EhrError("No such running job for this browser.")
    log = json.loads(j.log or "[]")
    log.append({"n": int(step), "outcome": str(outcome)[:40], "at": _now().isoformat() + "Z"})
    j.log, j.step, j.updated_at = json.dumps(log[-40:]), int(step), _now()
    if results and j.workflow == _records.WORKFLOW["id"]:     # counts only: records.clean() drops anything else
        p = unseal(j.params, {}) or {}
        j.params = seal({**p, "results": {**(p.get("results") or {}), **_records.clean(results)}})
    db.commit()


def finish(db: Session, org: str, jid: int, staff_ref: str, status: str, escalation: str = "") -> EhrJob:
    j = db.scalar(select(EhrJob).where(EhrJob.org_key == org, EhrJob.id == jid, EhrJob.ran_on == staff_ref[:32], EhrJob.status == "running"))
    if j is None:
        raise EhrError("No such running job for this browser.")
    if status not in ("done", "stopped"):
        raise EhrError("done or stopped")
    j.status, j.escalation, j.updated_at = status, escalation[:400], _now()
    al.audit(db, org, f"staff:{staff_ref[:8]}", "program_ehr_job_" + status,
             detail=f"job {j.id}, visit {j.visit}, path: screen (OpenEMR, {j.workflow}), approved by {j.approved_by}" + (f": {escalation[:200]}" if escalation else ""))
    db.commit()
    if j.workflow == _records.WORKFLOW["id"]:                 # what it read becomes findings, even if it stopped part way
        from clinic_program import findings
        got = look_results(j)
        findings.save_run(db, org, _records.found(got), "Althais (records)", scope={_records.PREFIX + k for k in got})
    return j

