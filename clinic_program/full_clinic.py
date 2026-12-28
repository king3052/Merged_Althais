"""The demo clinic's whole week, booking to getting paid, with every kind of everyday problem in it. SYNTHETIC ONLY.

TASKS is the one list both sides use: week() turns it into the steps Althais would have watched, and tests/robot_clinic.py does the same
tasks in a real browser on a real OpenEMR with the real extension. A screen here is an address, never a made-up name: its stored
template comes from screens.template(), so work done live in OpenEMR joins the same tasks as the seeded history.

EXPECT is the answer key: (finding type, task name). It is never read by the discovery agent."""
from __future__ import annotations

import datetime as dt
import functools
import random
from typing import Dict, List, Optional, Tuple

from clinic_program import screens
from clinic_program.synthetic import _ms, _sid, ref, workdays

EMR, PORTAL = "http://localhost:8300", "/static/mock-emr"
# approved sites: OpenEMR, and Althais's own made-up portals, each a page on Althais's own address
SITES = {"openemr": "", "payer-portal": PORTAL, "clearinghouse": PORTAL + "/clearinghouse.html", "intake-forms": PORTAL + "/intake.html", "referral-portal": PORTAL + "/referral.html"}
I = "/interface"
S: Dict[str, Tuple[str, str, str]] = {                    # key: (app, address, the name a portal page gives itself; OpenEMR's come from its address)
    "schedule": ("openemr", I + "/main/calendar/index.php", ""),
    "appointment": ("openemr", I + "/main/calendar/add_edit_event.php", ""),
    "caller": ("openemr", I + "/main/calendar/find_patient_popup.php", ""),
    "finder": ("openemr", I + "/main/finder/dynamic_finder.php", ""),
    "recalls": ("openemr", I + "/main/messages/messages.php?go=Recalls", ""),
    "messages": ("openemr", I + "/main/messages/messages.php", ""),
    "waiting": ("openemr", I + "/patient_tracker/patient_tracker.php", ""),
    "patient": ("openemr", I + "/patient_file/summary/demographics.php", ""),
    "demographics": ("openemr", I + "/patient_file/summary/demographics_full.php", ""),
    "newpatient": ("openemr", I + "/new/new.php", ""),
    "documents": ("openemr", "/controller.php?document&list", ""),
    "problems": ("openemr", I + "/patient_file/summary/stats_full.php", ""),
    "prescriptions": ("openemr", "/controller.php?prescription&edit", ""),
    "faxes": ("openemr", I + "/fax/faxq.php", ""),
    "visits": ("openemr", I + "/patient_file/history/encounters.php", ""),
    "visit": ("openemr", I + "/patient_file/encounter/forms.php", ""),
    "vitals": ("openemr", I + "/patient_file/encounter/load_form.php?formname=vitals", ""),
    "note": ("openemr", I + "/patient_file/encounter/load_form.php?formname=soap", ""),
    "order": ("openemr", I + "/patient_file/encounter/load_form.php?formname=procedure_order", ""),
    "charges": ("openemr", I + "/patient_file/encounter/load_form.php?formname=fee_sheet", ""),
    "codes": ("openemr", I + "/patient_file/encounter/find_code_popup.php", ""),
    "results": ("openemr", I + "/orders/orders_results.php", ""),
    "openorders": ("openemr", I + "/orders/pending_orders.php", ""),
    "referrals": ("openemr", I + "/patient_file/transaction/transactions.php", ""),
    "checkout": ("openemr", I + "/patient_file/pos_checkout.php", ""),
    "payment": ("openemr", I + "/patient_file/front_payment.php", ""),
    "claims": ("openemr", I + "/billing/billing_report.php", ""),
    "tracker": ("openemr", I + "/billing/billing_tracker.php", ""),
    "batchpay": ("openemr", I + "/billing/new_payment.php", ""),
    "invoice": ("openemr", I + "/billing/sl_eob_invoice.php", ""),
    "collections": ("openemr", I + "/reports/collections_report.php", ""),
    "eligibility": ("payer-portal", PORTAL + "/eligibility.html", "check eligibility"),
    "askauth": ("payer-portal", PORTAL + "/prior-auth.html", "prior authorization"),
    "authstatus": ("payer-portal", PORTAL + "/auth-status.html", "authorization"),
    "claimstatus": ("payer-portal", PORTAL + "/claim-status.html", "claim status"),
    "house": ("clearinghouse", PORTAL + "/clearinghouse.html", "claims"),
    "intake": ("intake-forms", PORTAL + "/intake.html", "intake"),
    "refer": ("referral-portal", PORTAL + "/referral.html", "referral"),
}


@functools.lru_cache(maxsize=None)
def tpl(key: str) -> str:
    app, url, name = S[key]
    return screens.template(app, EMR + url, name)


# A step: (screen, what's done on it). v = opened, e = typed in, s = submitted, c = copied, p = pasted, w = waited on.
Step = Tuple[str, str]
TASKS: Dict[str, dict] = {
    "book": {"role": "front_desk", "day": 4, "min": 3.0, "path": [("finder", "v"), ("schedule", "v"), ("appointment", "ves")]},
    "recall": {"role": "front_desk", "day": 4, "min": 3.0, "path": [("recalls", "v"), ("schedule", "v"), ("appointment", "ves")]},
    "call": {"role": "front_desk", "day": 1, "min": 1.5, "path": [("patient", "v"), ("payment", "ves")]},
    "insurance": {"role": "front_desk", "day": 6, "min": 6.0, "path": [("schedule", "v"), ("patient", "v"), ("eligibility", "ves"), ("appointment", "ves")]},
    "askauth": {"role": "clinician", "day": 4, "min": 7.0, "path": [("visits", "v"), ("order", "v"), ("askauth", "ves")], "quit": [("visits", "v"), ("order", "v"), ("askauth", "ve")]},
    "authstatus": {"role": "front_desk", "day": 5, "min": 1.6, "path": [("patient", "v"), ("authstatus", "v")]},
    "register": {"role": "front_desk", "day": 2, "min": 7.0, "path": [("intake", "ve"), ("newpatient", "ve"), ("intake", "ve"), ("newpatient", "ves")]},
    "checkin": {"role": "front_desk", "day": 5, "min": 3.0, "path": [("waiting", "v"), ("patient", "v"), ("demographics", "ves")],
                "again": [("waiting", "v"), ("patient", "v"), ("demographics", "ve"), ("patient", "v"), ("demographics", "ves")]},
    "checkout": {"role": "front_desk", "day": 5, "min": 2.5, "path": [("checkout", "v"), ("payment", "ve"), ("appointment", "ves")], "short": [("checkout", "v"), ("appointment", "ves")]},
    "vitals": {"role": "clinician", "day": 5, "min": 2.0, "path": [("visit", "v"), ("vitals", "ves")]},
    "note": {"role": "clinician", "day": 7, "min": 5.0, "path": [("visit", "v"), ("note", "ves")]},
    "message": {"role": "front_desk", "day": 2, "min": 1.3, "path": [("caller", "v"), ("messages", "ves")]},
    "refill": {"role": "clinician", "day": 2, "min": 3.0, "path": [("messages", "v"), ("patient", "v"), ("prescriptions", "ves")]},
    "results": {"role": "clinician", "day": 5, "min": 3.0, "path": [("openorders", "v"), ("results", "ves")]},
    "referral": {"role": "front_desk", "day": 2, "min": 6.0, "path": [("referrals", "vc"), ("refer", "vps")]},
    "fax": {"role": "front_desk", "day": 3, "min": 1.5, "path": [("faxes", "v"), ("documents", "ves")]},
    "records": {"role": "clinician", "day": 1, "min": 2.5, "path": [("documents", "v"), ("problems", "ves")]},
    "charges": {"role": "biller", "day": 6, "min": 5.0, "path": [("visit", "v"), ("charges", "ve"), ("codes", "v"), ("charges", "ve"), ("codes", "v"), ("charges", "ves")]},
    "claims": {"role": "biller", "day": 6, "min": 3.0, "path": [("claims", "v"), ("house", "ves")], "back": [("claims", "v"), ("house", "vesees")]},
    "claimstatus": {"role": "biller", "day": 5, "min": 3.0, "path": [("tracker", "v"), ("claimstatus", "vew")]},
    "denial": {"role": "biller", "day": 3, "min": 8.0, "path": [("collections", "v"), ("claims", "v"), ("invoice", "ves")]},
    "posting": {"role": "biller", "day": 6, "min": 2.5, "path": [("batchpay", "v"), ("invoice", "ves")]},
}
WHERE = {"codes": 2.2, "eligibility": 2.0, "claimstatus": 1.0}                  # screens that take longer than their share
STAFF = [("full-fd1", "front_desk"), ("full-fd2", "front_desk"), ("full-fd3", "front_desk"), ("full-fd4", "front_desk"),
         ("full-md1", "clinician"), ("full-md2", "clinician"), ("full-md3", "clinician"), ("full-md4", "clinician"),
         ("full-b1", "biller"), ("full-b2", "biller"), ("full-b3", "biller"), ("full-b4", "biller")]

# The answer key: what was built in, and what Althais should call the task.
EXPECT = [("slow_task", "Book a visit"), ("interrupted", "Call patients back to book"), ("automation_candidate", "Check insurance before a visit"),
          ("abandoned", "Ask for a prior authorization"), ("status_chasing", "Check on a prior authorization"), ("double_entry", "Register a new patient"),
          ("rework_loop", "Check a patient in"), ("skipped_step", "Check a patient out"), ("after_hours", "Write the visit note"), ("slow_handoff", ""),
          ("one_person", "Review lab results"), ("copy_paste", "Send a referral"), ("backlog", ""), ("searching", "Enter charges for a visit"),
          ("rejected_submit", "Send claims"), ("waiting_on", "Ask a payer about a claim")]


def _do(ev: List[dict], who: str, role: str, day: dt.date, start: dt.datetime, path: List[Step], minutes: float, rng: random.Random) -> dt.datetime:
    total = max(minutes * rng.uniform(.85, 1.15), .4) * 60
    share = [WHERE.get(k, 1.0) for k, _ in path]
    t = start

    def put(key, action):
        ev.append({"staff_ref": ref(who), "role": role, "screen_template": tpl(key), "action_type": action, "ts": _ms(t), "duration_ms": 0, "session_id": _sid(who, day)})
    for (key, acts), sh in zip(path, share):
        left = total * sh / sum(share)
        put(key, "view")
        beats = [a for a in acts if a != "v"]
        typing = max(1, int(left // 100))
        for a in beats:
            if a == "w":                                  # the portal is thinking: hands off the keyboard for a few minutes
                t += dt.timedelta(seconds=20)
                put(key, "idle_start")
                t += dt.timedelta(seconds=rng.randint(110, 170))
                put(key, "idle_end")
                continue
            for _ in range(typing if a == "e" else 1):
                t += dt.timedelta(seconds=left / (len(beats) + typing))
                put(key, {"e": "edit", "s": "submit", "c": "copy", "p": "paste"}[a])
        if not beats:
            for _ in range(int(left // 200)):
                t += dt.timedelta(seconds=200)
                left -= 200
                put(key, "view")
            t += dt.timedelta(seconds=left)
        t += dt.timedelta(seconds=4)                       # opening the next screen
    return t


def week(days: int = 5, end: Optional[dt.date] = None, seed: int = 11) -> List[dict]:
    rng = random.Random(seed)
    ev: List[dict] = []
    for day in workdays(end or dt.date.today(), days):
        for n, (who, role) in enumerate(STAFF):
            t = dt.datetime.combine(day, dt.time(8, rng.randint(0, 14)))
            gap = lambda: dt.timedelta(seconds=rng.randint(320, 620))   # noqa: E731
            if role == "front_desk":                      # refill messages come in first thing
                for _ in range(TASKS["message"]["day"]):
                    t = _do(ev, who, role, day, t, TASKS["message"]["path"], TASKS["message"]["min"], rng) + gap()
            todo = [k for k, d in TASKS.items() if d["role"] == role and k not in ("message", "refill") for _ in range(d["day"])]
            if role == "clinician":
                todo = [k for k in todo if k != "results" or who == "full-md2"]       # only one of them ever does the lab results
                todo += ["records"] * (n % 2)
            rng.shuffle(todo)
            late = 0
            for k in todo:
                d = TASKS[k]
                path, mins = d["path"], d["min"]
                if k == "note" and rng.random() < .45:
                    late += 1
                    continue
                if role == "clinician" and k != "note" and t.hour >= 14 and not any(e["staff_ref"] == ref(who) and e["screen_template"] == tpl("messages") and e["session_id"] == _sid(who, day) for e in ev[-400:]):
                    t = max(t, dt.datetime.combine(day, dt.time(14, 30)))
                    for _ in range(TASKS["refill"]["day"]):
                        t = _do(ev, who, role, day, t, TASKS["refill"]["path"], TASKS["refill"]["min"], rng) + gap()
                if k == "book" and who == "full-fd4":
                    mins *= 2.8
                if k == "askauth" and rng.random() < .35:
                    path, mins = d["quit"], 5.0
                if k == "checkin" and rng.random() < .42:
                    path, mins = d["again"], 6.5
                if k == "checkout" and rng.random() < .32:
                    path, mins = d["short"], 1.5
                if k == "claims" and rng.random() < .34:
                    path, mins = d["back"], 7.0
                if k == "denial":                         # never the same way twice: a person's job, not an agent's
                    path = path[:2]
                    for _ in range(rng.choice([1, 1, 2, 3, 4])):
                        path = path + [("invoice", "ve"), ("claims", "v")]
                    path = path + [("invoice", "ves")]
                if k == "recall" and rng.random() < .4:   # the phone rings half way
                    t = _do(ev, who, role, day, t, path[:2], mins * .5, rng)
                    t = _do(ev, who, role, day, t + dt.timedelta(seconds=5), TASKS["call"]["path"], TASKS["call"]["min"], rng)
                    t = _do(ev, who, role, day, t + dt.timedelta(seconds=5), path[1:], mins * .8, rng) + gap()
                    continue
                t = _do(ev, who, role, day, t, path, mins, rng) + gap()
            if role == "clinician":
                if not any(e["staff_ref"] == ref(who) and e["screen_template"] == tpl("messages") and e["session_id"] == _sid(who, day) for e in ev):
                    t = max(t, dt.datetime.combine(day, dt.time(14, 30)))
                    for _ in range(TASKS["refill"]["day"]):
                        t = _do(ev, who, role, day, t, TASKS["refill"]["path"], TASKS["refill"]["min"], rng) + gap()
                t = dt.datetime.combine(day, dt.time(19, 30 + rng.randint(0, 25)))
                for _ in range(late):
                    t = _do(ev, who, role, day, t, TASKS["note"]["path"], TASKS["note"]["min"], rng) + gap()
    return sorted(ev, key=lambda e: e["ts"])


def check(findings: List[dict]) -> Tuple[List[Tuple[str, str]], List[dict]]:
    """(problems built in but not found, findings that weren't built in). Routine work worth automating is expected and not counted as wrong."""
    left = list(findings)
    missed = []
    for ftype, name in EXPECT:
        hit = next((f for f in left if f["finding_type"] == ftype and name.lower() in f["title"].lower()), None)
        if hit is None:
            missed.append((ftype, name))
        else:
            left.remove(hit)
    return missed, [f for f in left if f["finding_type"] != "automation_candidate"]
