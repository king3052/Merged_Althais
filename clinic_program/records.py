"""Discovery in the records: the agent looks through the EHR's own lists, read-only, and counts what fell through the cracks.

The other half of discovery (mining.py) watches how people work. This half looks at what the work left behind: visits with no charges,
results nobody opened, the same person registered twice. A person starts each look; the extension opens the lists one after another in the
browser where the EHR is signed in, and applies the rules below to the tables on the page.

What leaves the browser: for each check, how many rows it looked at, how many matched, and how many days the oldest has waited. No name,
number, date or cell. When two lists have to be compared, the keys stay in the extension's memory until the look ends.

A rule: where = [column, test, value]. Tests: empty, filled, is, has, older (days, a date column), future, above (a number), in / not_in (rows
kept from an earlier list). group = the same values on more than one row. later = no later row for the same person. unless = dropped when
another row with the same key passes its own tests (OpenEMR puts an appointment and its visit on two lines when their times differ). A column that appears
twice on a list is named "Date#2". OpenEMR's lists only, at test clinics, for now: another EHR needs its own PAGES."""
from __future__ import annotations

import datetime as dt
import json
from typing import Dict, List, Optional, Tuple

R, W60 = "/interface/reports/", {"form_from_date": "{d-60}", "form_to_date": "{d0}"}
PAGES: List[dict] = [
    {"path": R + "appointments_report.php", "say": "Reading the last two months of appointments", "set": {"form_from_date": "{d-60}", "form_to_date": "{d+60}"}, "table": ["Provider", "Date", "Time", "Patient", "ID", "Status"], "carry": ["Provider"],
     "keep": {"name": "seen", "key": ["ID", "Date"], "where": [["Status", "is", "> Checked out"]]},
     "checks": [{"id": "not_closed", "where": [["Status", "is", "- None"], ["Date", "older", 2]], "age": "Date"},
                {"id": "no_show", "where": [["Status", "is", "? No show"], ["Date", "older", 2]], "later": {"key": "ID", "date": "Date"}, "age": "Date"},
                {"id": "double_booked", "where": [["Patient", "filled"], ["Date", "future"]], "group": ["Provider", "Date", "Time"]}]},
    {"path": R + "appt_encounter_report.php", "say": "Comparing appointments with visits and charges", "set": {**W60, "form_details": True}, "table": ["Date/Appt", "Patient", "ID", "Encounter", "Charges", "Billed"],
     "checks": [{"id": "no_visit", "where": [["Patient", "filled"], ["Encounter", "empty"], ["Date/Appt", "older", 2], [["ID", "Date/Appt"], "in", "seen"]], "unless": {"key": ["ID", "Date/Appt"], "where": [["Encounter", "filled"]]}, "age": "Date/Appt"},
                {"id": "no_charges", "where": [["Encounter", "filled"], ["Charges", "empty"], ["Patient", "filled"], ["Date/Appt", "older", 3]], "age": "Date/Appt"},
                {"id": "not_billed", "where": [["Encounter", "filled"], ["Charges", "filled"], ["Billed", "empty"], ["Patient", "filled"], ["Date/Appt", "older", 10]], "age": "Date/Appt"}]},
    {"path": R + "encounters_report.php", "say": "Looking for visits nobody signed", "set": {**W60, "form_details": True, "form_not_esigned": True}, "table": ["Date", "Patient", "ID", "Status"],
     "checks": [{"id": "not_signed", "where": [["Patient", "filled"], ["Date", "older", 3]], "age": "Date"}]},
    {"path": R + "referrals_report.php", "say": "Looking for referrals with no answer", "set": {"form_from_date": "{d-180}", "form_to_date": "{d0}"}, "table": ["Refer Date", "Reply Date", "Patient"],
     "checks": [{"id": "referral_open", "where": [["Patient", "filled"], ["Reply Date", "empty"], ["Refer Date", "older", 14]], "age": "Refer Date"}]},
    {"path": R + "unique_seen_patients_report.php", "say": "Looking for patients with no insurance on file", "set": W60, "table": ["Last Visit", "Patient", "Primary Insurance"],
     "checks": [{"id": "no_insurance", "where": [["Patient", "filled"], ["Last Visit", "filled"], ["Primary Insurance", "empty"]], "age": "Last Visit"}]},
    {"path": R + "patient_list.php", "say": "Looking for missing phones and double registrations", "set": W60, "table": ["Last Visit", "Patient", "Street", "Home Phone", "Work Phone"],
     "checks": [{"id": "no_phone", "where": [["Patient", "filled"], ["Last Visit", "filled"], ["Home Phone", "empty"], ["Work Phone", "empty"]], "age": "Last Visit"},
                {"id": "duplicate", "where": [["Patient", "filled"], ["Street", "filled"]], "group": ["Patient", "Street"]}]},
    {"path": "/interface/orders/list_reports.php", "say": "Looking for tests with no result", "set": {**W60, "form_reviewed": "4"}, "table": ["Name", "Date", "Description", "Date#2"],
     "carry": ["Name", "Date"], "checks": [{"id": "no_result", "where": [["Description", "filled"], ["Date#2", "empty"], ["Date", "older", 7]], "age": "Date"}]},
    {"path": "/interface/orders/list_reports.php", "say": "Looking for results nobody has opened", "set": {**W60, "form_reviewed": "3"}, "table": ["Name", "Description", "Date#2", "Status"],
     "checks": [{"id": "not_reviewed", "where": [["Description", "filled"], ["Date#2", "older", 2]], "age": "Date#2"}]},
    {"path": R + "message_list.php", "say": "Looking for messages still waiting", "set": W60, "table": ["Date", "Patient", "Type", "Status"],
     "checks": [{"id": "message_old", "where": [["Status", "is", "New"], ["Date", "older", 3]], "age": "Date"}]},
    {"path": "/interface/main/messages/messages.php?go=Recalls", "say": "Looking for patients due back and not called", "set": None, "table": ["Name", "Recall", "Progress"],
     "checks": [{"id": "recall_late", "where": [["Name", "filled"], ["Recall", "older", 30]], "age": "Recall"}]},
    {"path": R + "collections_report.php", "say": "Looking for old unpaid balances", "set": {"form_date": "{d-180}", "form_to_date": "{d0}"}, "table": ["Invoice", "Charge", "60+", "Aging Days"],
     "checks": [{"id": "balance_old", "where": [["Invoice", "has", "."], ["60+", "above", 0]]}]},
]
# id: (title, stage, suggested fix). {n} is the count; one of something reads right too.
ABOUT: Dict[str, Tuple[str, str, str, str]] = {
    "not_closed": ("{n} past appointments were never closed: nobody marked if the patient came", "{n} past appointment was never closed: nobody marked if the patient came", "arrival", "Close out the day's schedule before leaving, or have the open ones listed each morning"),
    "no_show": ("{n} patients didn't show up and were never booked again", "{n} patient didn't show up and was never booked again", "booking", "Call or text no-shows the same week to offer another time"),
    "double_booked": ("{n} times are booked twice for the same provider", "{n} time is booked twice for the same provider", "booking", "Move one of the two before the day, and block double bookings where they aren't wanted"),
    "no_visit": ("{n} patients were checked out, but no visit was ever opened for them", "{n} patient was checked out, but no visit was ever opened", "visit", "Open and document these visits, or fix the appointment's status"),
    "no_charges": ("{n} visits have no charges entered", "{n} visit has no charges entered", "billing", "Enter the charges, and list visits without any at the end of each day"),
    "not_billed": ("{n} visits have charges that were never sent", "{n} visit has charges that were never sent", "billing", "Send them, starting with the oldest: payers set a deadline for filing"),
    "not_signed": ("{n} visits aren't signed", "{n} visit isn't signed", "visit", "Give each provider their own list of unsigned visits once a day"),
    "referral_open": ("{n} referrals have had no answer from the specialist", "{n} referral has had no answer from the specialist", "after", "Call the specialist's office, and check open referrals weekly"),
    "no_insurance": ("{n} patients were seen with no insurance on file", "{n} patient was seen with no insurance on file", "before", "Ask for the card at booking, and again at check-in when it's missing"),
    "no_phone": ("{n} patients have no phone number on file", "{n} patient has no phone number on file", "before", "Ask at check-in: without a number, reminders and results can't reach them"),
    "duplicate": ("{n} patients look registered twice", "{n} patient looks registered twice", "before", "Have someone compare the two charts and merge them if they're the same person"),
    "no_result": ("{n} tests were ordered and no result has come back", "{n} test was ordered and no result has come back", "after", "Check with the lab, and look at tests older than a week every week"),
    "not_reviewed": ("{n} results came back and nobody has reviewed them", "{n} result came back and nobody has reviewed it", "after", "Give each provider a daily list, oldest first. A clinician decides what each result means"),
    "message_old": ("{n} messages are still waiting for an answer", "{n} message is still waiting for an answer", "visit", "Give the inbox an owner and a time of day, oldest first"),
    "recall_late": ("{n} patients are due back and haven't been called", "{n} patient is due back and hasn't been called", "booking", "Set aside time for recalls, or let patients book from a text"),
    "balance_old": ("{n} balances have been open for more than 60 days", "{n} balance has been open for more than 60 days", "paid", "Work the oldest and largest first, and check whether the payer ever answered"),
}
ORDER = list(ABOUT)
PREFIX = "record_"


def steps() -> List[dict]:
    """The look as the extension runs it: open a list, ask it for the dates, read it. Never types into a record, never saves."""
    out: List[dict] = []
    for p in PAGES:
        out.append({"n": len(out) + 1, "action": "goto", "path": p["path"], "say": p["say"], "brief": p["say"]})
        if p["set"] is not None:
            out.append({"n": len(out) + 1, "action": "filter", "set": p["set"], "say": p["say"]})
        out.append({"n": len(out) + 1, "action": "scan", "table": p["table"], "carry": p.get("carry") or [], "keep": p.get("keep"), "checks": p["checks"], "say": p["say"]})
    return out


WORKFLOW = {
    "id": "openemr_records", "name": "Look through the records", "params": [], "note": "", "steps": steps(), "done": "Every list read. Nothing was changed.", "read_only": True,
    "stop_on": ["OpenEMR asking to sign in", "a popup", "a page that doesn't open"],
}


def clean(raw, done: Optional[set] = None) -> Dict[str, dict]:
    """What a browser may report for a list: known checks and whole numbers, nothing else."""
    ok = {c["id"] for p in PAGES for c in p["checks"]}
    out: Dict[str, dict] = {}
    for k, v in (raw if isinstance(raw, dict) else {}).items():
        if k in ok and isinstance(v, dict):
            try:
                out[k] = {f: max(0, min(int(v.get(f) or 0), 1_000_000)) for f in ("rows", "hits", "oldest")}
            except (TypeError, ValueError):
                continue
    return out


def found(results: Dict[str, dict], day: Optional[dt.date] = None) -> List[dict]:
    """The findings, in the shape save_run() stores. A check with nothing wrong isn't a finding."""
    from clinic_program import discover
    out = []
    for k in ORDER:
        v = results.get(k)
        if not v or not v["hits"]:
            continue
        many, one, stage, fix = ABOUT[k]
        n, rows, old = v["hits"], v["rows"], v["oldest"]
        text = [f"{n:,} of the {rows:,} lines on this list." if k not in ("double_booked", "duplicate") else f"{n:,} found among {rows:,} lines."]
        if old:
            text.append(f"The oldest is from {old} day{'s' if old != 1 else ''} ago.")
        text.append("Counted on the EHR's own list on " + (day or dt.date.today()).strftime("%b %-d") + ". Which ones they are stays in the EHR: open the list there to see them.")
        out.append(discover._finding(PREFIX + k, (k,), (one if n == 1 else many).format(n=f"{n:,}"), "rules", text=text, counts={"n": n, "rows": rows, "oldest_days": old, "record": True}, fix=fix,
                                     confidence="high" if k not in ("duplicate", "no_result") else "medium"))
    return out


def score(results: Dict[str, dict], truth: Dict[str, int]) -> Tuple[int, int, List[str]]:
    """(checks exactly right, checks, what was off)."""
    off = [f"{k}: found {results.get(k, {}).get('hits', 'nothing read')}, really {n}" for k, n in truth.items() if results.get(k, {}).get("hits") != n]
    return len(truth) - len(off), len(truth), off


def dumps(results: Dict[str, dict]) -> str:
    return json.dumps(results, separators=(",", ":"))
