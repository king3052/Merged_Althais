"""The screens Althais knows by address, and the stages of a clinic's work.

OPENEMR   OpenEMR's own screens. Its addresses are fixed files in its code, so the file (and, for three of them, one fixed word in
          the query string) says which screen it is. The extension does the same lookup in the browser (extension-observe/src/redact.ts
          keeps a copy; tests/test_find_everything.py checks they're the same) and sends only the screen's name. Nothing else from
          the query string is read, kept or sent.
STAGES    front desk to paid, in the order the work happens. A task belongs to the stage of the screens only it uses."""
from __future__ import annotations

import re
from typing import List, Tuple
from urllib.parse import parse_qs, urlsplit

# (end of the path, query key, query value or "" for "the key is there", screen name). First match wins.
OPENEMR: List[Tuple[str, str, str, str]] = [
    ("/patient_file/encounter/load_form.php", "formname", "fee_sheet", "charges"),
    ("/patient_file/encounter/load_form.php", "formname", "vitals", "vitals"),
    ("/patient_file/encounter/load_form.php", "formname", "soap", "visit note"),
    ("/patient_file/encounter/load_form.php", "formname", "clinical_notes", "visit note"),
    ("/patient_file/encounter/load_form.php", "formname", "procedure_order", "lab orders"),
    ("/patient_file/encounter/load_form.php", "formname", "prior_auth", "prior authorization"),
    ("/patient_file/encounter/view_form.php", "formname", "fee_sheet", "charges"),
    ("/patient_file/encounter/view_form.php", "formname", "vitals", "vitals"),
    ("/patient_file/encounter/view_form.php", "formname", "soap", "visit note"),
    ("/patient_file/encounter/view_form.php", "formname", "clinical_notes", "visit note"),
    ("/patient_file/encounter/view_form.php", "formname", "procedure_order", "lab orders"),
    ("/patient_file/encounter/view_form.php", "formname", "prior_auth", "prior authorization"),
    ("/main/messages/messages.php", "go", "Recalls", "recalls"),
    ("/main/messages/messages.php", "", "", "messages"),
    ("/controller.php", "document", "", "documents"),
    ("/controller.php", "prescription", "", "prescriptions"),
    ("/main/calendar/add_edit_event.php", "", "", "appointment"),
    ("/main/calendar/find_patient_popup.php", "", "", "patient search"),
    ("/main/calendar/index.php", "", "", "schedule"),
    ("/main/main_info.php", "", "", "schedule"),
    ("/main/finder/dynamic_finder.php", "", "", "patient search"),
    ("/main/finder/patient_select.php", "", "", "patient search"),
    ("/patient_tracker/patient_tracker.php", "", "", "waiting room"),
    ("/new/new.php", "", "", "new patient"),
    ("/new/new_comprehensive.php", "", "", "new patient"),
    ("/patient_file/summary/insurance_edit.php", "", "", "insurance"),
    ("/patient_file/summary/demographics.php", "", "", "patient"),
    ("/patient_file/summary/demographics_full.php", "", "", "demographics"),
    ("/patient_file/summary/pnotes_full.php", "", "", "messages"),
    ("/patient_file/summary/labdata.php", "", "", "lab results"),
    ("/patient_file/summary/stats_full.php", "", "", "problem list"),
    ("/patient_file/history/encounters.php", "", "", "visits"),
    ("/patient_file/encounter/forms.php", "", "", "visit"),
    ("/patient_file/encounter/find_code_popup.php", "", "", "code search"),
    ("/patient_file/transaction/transactions.php", "", "", "referrals"),
    ("/patient_file/transaction/add_transaction.php", "", "", "referral"),
    ("/patient_file/front_payment.php", "", "", "payments"),
    ("/patient_file/pos_checkout.php", "", "", "checkout"),
    ("/patient_file/manage_dup_patients.php", "", "", "duplicate patients"),
    ("/forms/newpatient/new.php", "", "", "visit"),
    ("/orders/orders_results.php", "", "", "lab results"),
    ("/orders/pending_orders.php", "", "", "lab orders"),
    ("/orders/pending_followup.php", "", "", "lab results"),
    ("/billing/billing_report.php", "", "", "claims"),
    ("/billing/billing_tracker.php", "", "", "claim status"),
    ("/billing/new_payment.php", "", "", "payment posting"),
    ("/billing/sl_eob_search.php", "", "", "invoice"),
    ("/billing/sl_eob_invoice.php", "", "", "invoice"),
    ("/billing/edi_270.php", "", "", "eligibility"),
    ("/billing/edi_271.php", "", "", "coverage"),
    ("/reports/collections_report.php", "", "", "collections"),
    ("/reports/referrals_report.php", "", "", "referrals"),
    ("/reports/appointments_report.php", "", "", "appointments"),
    ("/fax/faxq.php", "", "", "faxes"),
]


def openemr_screen(url: str) -> str:
    """The name of an OpenEMR screen from its address, or ''."""
    u = urlsplit(url)
    path, q = u.path, parse_qs(u.query, keep_blank_values=True)
    if "/interface/" not in path and not path.endswith("/controller.php"):
        return ""
    for end, key, val, name in OPENEMR:
        if path.endswith(end) and (not key or key in q and (not val or q[key][0] == val)):
            return name
    return ""


def template(app: str, url: str, name: str = "") -> str:
    """The screen template a live visit to this address is stored as: the same steps a real event goes through."""
    from clinic_program import observation, phi
    from opsintel import observe as ob
    path = observation._path_template(ob.page_template(urlsplit(url).path, True))
    nm = name or openemr_screen(url)
    return phi.vocab_template(f"{observation._app(app)}:{path}" + (f" | {nm}" if nm else ""), phi.vocabulary())


STAGES: List[Tuple[str, str]] = [("booking", "Booking"), ("before", "Before the visit"), ("arrival", "Arrival"), ("visit", "The visit"),
                                 ("after", "After the visit"), ("billing", "Billing"), ("paid", "Getting paid")]

# Everyday tasks, named by screens only they use (every word must be in the task; first match wins): (words, name, stage).
TASKS: List[Tuple[Tuple[str, ...], str, str]] = [
    (("| authorization",), "Check on a prior authorization", "before"),
    (("prior-auth", "status"), "Check on a prior authorization", "before"),
    (("prior authorization",), "Ask for a prior authorization", "before"),
    (("payer-portal", "| claim status"), "Ask a payer about a claim", "paid"),
    (("claim-status",), "Ask a payer about a claim", "paid"),
    (("eligibility",), "Check insurance before a visit", "before"),
    (("intake", "registration"), "Register a new patient", "before"),
    (("intake", "new patient"), "Register a new patient", "before"),
    (("recalls",), "Call patients back to book", "booking"),
    (("clearinghouse",), "Send claims", "billing"),
    (("collections", "| invoice"), "Work a denied claim", "paid"),
    (("collections",), "Follow up on a balance", "paid"),
    (("payment posting",), "Post a payment", "paid"),
    (("denials",), "Work a denied claim", "paid"),
    (("charges",), "Enter charges for a visit", "billing"),
    (("charge review",), "Enter charges for a visit", "billing"),
    (("coding",), "Code a visit", "billing"),
    (("referral",), "Send a referral", "after"),
    (("lab results",), "Review lab results", "after"),
    (("orders", "refills"), "Answer a refill request", "visit"),
    (("faxes", "documents"), "File a faxed record", "after"),
    (("documents", "problem list"), "Review an outside record", "after"),
    (("patient search", "messages"), "Take a phone message", "booking"),
    (("messages", "prescriptions"), "Answer a refill request", "visit"),
    (("phone:", "refills"), "Take a refill message", "visit"),
    (("phone-log",), "Take a phone message", "booking"),
    (("vitals",), "Get a patient ready for the visit", "visit"),
    (("visit note",), "Write the visit note", "visit"),
    (("lab orders",), "Order a test", "visit"),
    (("schedule/search", "schedule/new"), "Book a follow-up", "booking"),
    (("checkout", "payments"), "Check a patient out", "arrival"),
    (("checkout",), "Check a patient out", "arrival"),
    (("waiting room", "documents"), "Check a patient in", "arrival"),
    (("documents", "visits/:id"), "Check a patient in", "arrival"),
    (("waiting room",), "Check a patient in", "arrival"),
    (("patient search", "appointment"), "Book a visit", "booking"),
    (("schedule", "appointment"), "Book a visit", "booking"),
    (("payments",), "Take a payment", "arrival"),
]
# where a task with no name of its own belongs, by any screen in it (the last one that says something)
BY_SCREEN = {"schedule": "booking", "scheduling": "booking", "appointment": "booking", "recalls": "booking", "eligibility": "before", "coverage": "before", "insurance": "before",
             "new patient": "before", "registration": "before", "waiting room": "arrival", "checkout": "arrival", "payments": "arrival", "visit": "visit", "vitals": "visit",
             "visit note": "visit", "chart": "visit", "orders": "visit", "prescriptions": "visit", "lab results": "after", "referral": "after", "referrals": "after", "faxes": "after",
             "messages": "after", "charges": "billing", "coding": "billing", "claims": "billing", "claim": "billing", "scrub": "billing", "submit": "billing", "encounter": "billing",
             "payment posting": "paid", "invoice": "paid", "claim status": "paid", "denials": "paid", "collections": "paid", "statements": "paid"}


def known(task_key: str) -> Tuple[str, str]:
    """(name, stage) of an everyday task, or ("", stage by its screens)."""
    for words, name, stage in TASKS:
        if all(w in task_key for w in words):
            return name, stage
    stage = ""
    for s in task_key.split(" > "):
        stage = BY_SCREEN.get(s.split(" | ")[-1] if " | " in s else re.sub(r".*/", "", s), stage)
    return "", stage


def stage_of(finding_type: str, task_key: str, screen: str = "") -> str:
    """task_key: the finding's task. screen: for a queue between two roles, the screen the work waits on."""
    if finding_type.startswith("record_tebra_"):
        from clinic_program import tebra_look
        return (tebra_look.ABOUT.get(finding_type[len(tebra_look.PREFIX):]) or ("", "", "", ""))[2]
    if finding_type.startswith("record_"):
        from clinic_program import records
        return (records.ABOUT.get(finding_type[len(records.PREFIX):]) or ("", "", "", ""))[2]
    if task_key or screen:
        return known(task_key or screen)[1]
    return {"denial_pattern": "paid", "provider_denial_rate": "billing", "payer_shift": "paid", "missed_charges": "billing", "coding_risk": "billing", "no_response": "paid",
            "fixable_denials": "paid", "underpayment": "paid"}.get(finding_type, "")
