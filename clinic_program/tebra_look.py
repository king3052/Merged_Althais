"""Discovery for a clinic on Tebra: reads the schedule, charges, patients and payments through Tebra's own API and counts what
fell through the cracks. No browser add-on, nothing on Tebra's screens, and nothing is ever written to Tebra (tebra.READS).

What is kept: for each check, how many it looked at, how many matched and how old the oldest is. The rows themselves are used
in memory and dropped when the look ends. A list that can't be read, or whose dates or statuses Althais doesn't recognize, is
reported as not read. It is never reported as nothing wrong.

What Tebra's API can't show, so this look can't either: unsigned notes, lab results, referrals, messages and faxes.
Untested on a real account: the rules follow Tebra's guide and WSDL, and the made-up practice in tebra_demo.py."""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import defaultdict
from typing import Callable, Dict, List, Optional, Tuple

import agent_loop as al
import emr_connect  # noqa: F401  (first: it and tebra import each other)
import tebra

CATEGORY, PREFIX, STALE_S = "tebra_look", "record_tebra_", 240
BACK, AHEAD, CHARGE_BACK, SEEN_BACK, CONTACT_DAYS = 60, 60, 180, 365, 60

# id: (many, one, stage, suggested fix). The order is the order a visit goes through.
ABOUT: Dict[str, Tuple[str, str, str, str]] = {
    "no_show": ("{n} patients didn't show up and have nothing else booked", "{n} patient didn't show up and has nothing else booked", "booking", "Call or text no-shows the same week to offer another time"),
    "cancelled": ("{n} patients cancelled and have nothing else booked", "{n} patient cancelled and has nothing else booked", "booking", "Offer a new time when they cancel, and call the ones who left without one"),
    "double_booked": ("{n} times are booked twice for the same provider", "{n} time is booked twice for the same provider", "booking", "Move one of the two before the day, and block double bookings where they aren't wanted"),
    "no_insurance": ("{n} patients were seen with no insurance on file and aren't marked self-pay", "{n} patient was seen with no insurance on file and isn't marked self-pay", "before", "Ask for the card at booking, and again at check-in when it's missing"),
    "no_phone": ("{n} patients have no phone number on file", "{n} patient has no phone number on file", "before", "Ask at check-in: without a number, reminders and results can't reach them"),
    "duplicate": ("{n} patients look registered twice", "{n} patient looks registered twice", "before", "Have someone compare the two charts and merge them if they're the same person"),
    "not_closed": ("{n} past appointments were never closed: nobody marked if the patient came", "{n} past appointment was never closed: nobody marked if the patient came", "arrival", "Close out the day's schedule before leaving, or have the open ones listed each morning"),
    "no_charges": ("{n} visits were checked out but have no charges", "{n} visit was checked out but has no charges", "billing", "Enter the charges, and list visits without any at the end of each day"),
    "not_approved": ("{n} visits have charges still waiting for someone to approve them", "{n} visit has charges still waiting for someone to approve them", "billing", "Give one person the approval list, oldest first: nothing is sent until it's approved"),
    "not_sent": ("{n} visits are approved and ready, but were never sent", "{n} visit is approved and ready, but was never sent", "billing", "Send them, starting with the oldest: payers set a deadline for filing"),
    "rejected": ("{n} visits were rejected before the payer looked at them", "{n} visit was rejected before the payer looked at it", "paid", "Correct and resend them: a rejected claim was never on file with the payer"),
    "denied": ("{n} visits were denied and are still open", "{n} visit was denied and is still open", "paid", "Read the denial reason and decide on each one before the appeal deadline"),
    "no_answer": ("{n} visits were sent and the payer never answered", "{n} visit was sent and the payer never answered", "paid", "Call or check the payer's site, starting with the oldest"),
    "balance_old": ("{n} visits still have a balance after more than 60 days", "{n} visit still has a balance after more than 60 days", "paid", "Work the oldest and largest first, and check whether it's the payer or the patient who owes it"),
    "unapplied": ("{n} payments came in and aren't fully matched to a visit", "{n} payment came in and isn't fully matched to a visit", "paid", "Match these first: some old balances may already be paid"),
}
ORDER = list(ABOUT)
LISTS = [("appointments", "Reading the schedule", ("not_closed", "no_show", "cancelled", "double_booked")),
         ("charges", "Reading visits and charges", ("not_approved", "not_sent", "rejected", "denied", "no_answer", "balance_old", "no_charges")),
         ("patients", "Looking at insurance and contact details", ("no_insurance", "no_phone", "duplicate")),
         ("payments", "Looking for payments nobody matched", ("unapplied",))]
FIELDS = {"appointments": ["ConfirmationStatus", "ID", "PatientID", "ResourceName1", "ResourceTypeID1", "StartDate", "Type"],
          "charges": ["AppointmentID", "EncounterID", "EncounterStatus", "ID", "PatientID", "ServiceStartDate", "Status", "TotalBalance"],
          "patients": ["Active", "DOB", "DefaultCasePayerScenario", "HomePhone", "ID", "LastEncounterDate", "MobilePhone", "PatientFullName", "PrimaryInsurancePolicyCompanyName", "WorkPhone"],
          "payments": ["Amount", "ID", "PostDate", "Unapplied"]}
OPEN = {"scheduled", "confirmed", "tentative", "checkin", "checkedin"}
SEEN, GONE = {"checkout", "checkedout"}, {"cancelled", "canceled"}
NOSHOW, MOVED = {"noshow"}, {"rescheduled", "needsreschedule"}
STATUSES = OPEN | SEEN | GONE | NOSHOW | MOVED
CHARGE = {"completed", "pending", "ready", "errorrejection", "errordenial", "errornoresponse", "undefined"}
ENCOUNTER = {"draft", "review", "approved", "rejected"}


class NotReadable(Exception):
    """Tebra answered, but not in a way these rules understand."""


def _word(s) -> str:
    return re.sub(r"[^a-z]", "", str(s or "").lower())


def _day(s) -> Optional[dt.date]:
    s = str(s or "").strip()
    for rx, order in ((r"(\d{4})-(\d{1,2})-(\d{1,2})", (0, 1, 2)), (r"(\d{1,2})/(\d{1,2})/(\d{4})", (2, 0, 1))):
        m = re.match(rx, s)
        if m:
            try:
                return dt.date(*(int(m.group(i + 1)) for i in order))
            except ValueError:
                return None
    return None


def _money(s) -> float:
    s = str(s or "").strip()
    v = tebra._num(s.strip("()"))
    return -v if s.startswith("(") else v


def _understood(rows: List[dict], what: str, ok: Callable[[dict], bool]) -> None:
    bad = sum(1 for r in rows if not ok(r))
    if bad and bad > len(rows) * 0.1:
        raise NotReadable(f"Althais didn't recognize the {what} on {bad} of {len(rows)} lines, so it didn't count this list.")


def _hit(rows: int, days: List[int]) -> dict:
    return {"rows": rows, "hits": len(days), "oldest": max([d for d in days if d > 0], default=0)}


# ── the rules. Each takes the rows of a list and today, and gives {check: {rows, hits, oldest}} ────────────────────

def appointments(rows: List[dict], today: dt.date) -> Dict[str, dict]:
    rows = [dict(r, day=_day(r.get("StartDate")), st=_word(r.get("ConfirmationStatus"))) for r in rows if _word(r.get("Type")) in ("p", "patient") and r.get("PatientID")]
    _understood(rows, "date", lambda r: r["day"] is not None)
    _understood(rows, "status", lambda r: r["st"] in STATUSES)
    rows = [r for r in rows if r["day"] is not None]
    past = [r for r in rows if (today - r["day"]).days > 2]
    kept: Dict[str, dt.date] = {}                                      # the last day each patient came, or is still due to come
    for r in rows:
        if r["st"] in OPEN | SEEN:
            kept[r["PatientID"]] = max(kept.get(r["PatientID"], r["day"]), r["day"])

    def lost(sts):
        last: Dict[str, dt.date] = {}                                  # people, not appointments
        for r in past:
            if r["st"] in sts:
                last[r["PatientID"]] = max(last.get(r["PatientID"], r["day"]), r["day"])
        return _hit(len(past), [(today - d).days for p, d in last.items() if kept.get(p, dt.date.min) < d])

    slots = defaultdict(set)
    ahead = [r for r in rows if r["day"] > today and r["st"] in OPEN]
    for r in ahead:
        if r.get("ResourceName1") and str(r.get("ResourceTypeID1") or "1") == "1":      # 1 is a doctor, 2 a room or device
            slots[(r["ResourceName1"], r["StartDate"])].add(r["PatientID"])
    return {"not_closed": _hit(len(past), [(today - r["day"]).days for r in past if r["st"] in OPEN]), "no_show": lost(NOSHOW), "cancelled": lost(GONE),
            "double_booked": _hit(len(ahead), [0 for v in slots.values() if len(v) > 1])}


def charges(rows: List[dict], today: dt.date, appts: Optional[List[dict]]) -> Dict[str, dict]:
    rows = [dict(r, day=_day(r.get("ServiceStartDate")), st=_word(r.get("Status")), enc=_word(r.get("EncounterStatus"))) for r in rows if r.get("EncounterID")]
    _understood(rows, "date", lambda r: r["day"] is not None)
    _understood(rows, "status", lambda r: r["enc"] in ENCOUNTER and (r["enc"] != "approved" or r["st"] in CHARGE))
    visits: Dict[str, List[dict]] = defaultdict(list)
    for r in rows:
        if r["day"] is not None:
            visits[r["EncounterID"]].append(r)

    def count(test, older):
        return _hit(len(visits), [(today - v[0]["day"]).days for v in visits.values() if (today - v[0]["day"]).days > older and test(v)])

    approved = lambda v, st: any(r["enc"] == "approved" and r["st"] == st for r in v)      # noqa: E731
    out = {"not_approved": count(lambda v: any(r["enc"] in ("draft", "review") for r in v), 3), "not_sent": count(lambda v: approved(v, "ready"), 5),
           "rejected": count(lambda v: approved(v, "errorrejection"), 0), "denied": count(lambda v: approved(v, "errordenial"), 0),
           "no_answer": count(lambda v: approved(v, "errornoresponse"), 0),
           "balance_old": count(lambda v: all(r["enc"] == "approved" for r in v) and sum(_money(r.get("TotalBalance")) for r in v) > 0.005, 60)}
    if appts is not None:                                              # needs the schedule too: without it, this check wasn't made
        ids = {r["AppointmentID"] for r in rows if r.get("AppointmentID")}
        near = {(r["PatientID"], r["day"] + dt.timedelta(days=d)) for r in rows if r["day"] and r.get("PatientID") for d in (-1, 0, 1)}      # Tebra's times are UTC
        came = [(r, _day(r.get("StartDate"))) for r in appts if _word(r.get("ConfirmationStatus")) in SEEN and r.get("PatientID")]
        came = [(r, d) for r, d in came if d and (today - d).days > 3]
        out["no_charges"] = _hit(len(came), [(today - d).days for r, d in came if r.get("ID") not in ids and (r["PatientID"], d) not in near])
    return out


def patients(rows: List[dict], today: dt.date) -> Dict[str, dict]:
    rows = [dict(r, day=_day(r.get("LastEncounterDate"))) for r in {r.get("ID"): r for r in rows}.values() if r.get("ID") and _word(r.get("Active")) != "false"]
    _understood(rows, "date", lambda r: r["day"] is not None)
    lately = [r for r in rows if r["day"] and 0 <= (today - r["day"]).days <= CONTACT_DAYS]
    same = defaultdict(int)
    for r in rows:
        name = _word(r.get("PatientFullName"))
        if name and _day(r.get("DOB")):
            same[(name, _day(r["DOB"]))] += 1
    return {"no_insurance": _hit(len(lately), [(today - r["day"]).days for r in lately if not r.get("PrimaryInsurancePolicyCompanyName") and "self" not in _word(r.get("DefaultCasePayerScenario"))]),
            "no_phone": _hit(len(lately), [(today - r["day"]).days for r in lately if not any(re.search(r"\d", r.get(k) or "") for k in ("HomePhone", "MobilePhone", "WorkPhone"))]),
            "duplicate": _hit(len(rows), [0 for n in same.values() if n > 1])}


def payments(rows: List[dict], today: dt.date) -> Dict[str, dict]:
    rows = [dict(r, day=_day(r.get("PostDate"))) for r in rows]
    _understood(rows, "date", lambda r: r["day"] is not None)
    return {"unapplied": _hit(len(rows), [(today - r["day"]).days for r in rows if r["day"] and (today - r["day"]).days > 7 and _money(r.get("Unapplied")) > 0.005])}


# ── reading Tebra ───────────────────────────────────────────────────────────────────────────────────────────────

def _windows(start: dt.date, end: dt.date, days: int):
    while start <= end:
        stop = min(end, start + dt.timedelta(days=days - 1))
        yield start, stop
        start = stop + dt.timedelta(days=1)


def look(creds: dict, today: Optional[dt.date] = None, post=None, tell: Optional[Callable] = None) -> dict:
    """Read the four lists and count. Returns {results: {check: counts}, lists: {name: {ok, rows, why}}}. One list failing doesn't
    stop the others; a wrong key or password stops everything at the first call."""
    today, tell = today or dt.date.today(), tell or (lambda *a: None)
    out = {"results": {}, "lists": {}}
    tell("Finding the practice", out)
    practice, calls = tebra.practice_name(creds, post), [0]

    def pull(op, name, start, end, days, filt):
        rows = []
        for a, b in _windows(start, end, days):
            if calls[0] and post is None:
                tebra._sleep(tebra.PAUSE)
            calls[0] += 1
            rows += tebra.read(creds, op, FIELDS[name], {"PracticeName": practice, **filt(a.isoformat(), b.isoformat())}, post)
        return list({r.get("ID") or i: r for i, r in enumerate(rows)}.values())

    D, appts = dt.timedelta, None
    plan = {
        "appointments": lambda: pull("GetAppointments", "appointments", today - D(BACK), today + D(AHEAD), 30, lambda a, b: {"StartDate": a, "EndDate": b}),
        # Posting dates are sent because Tebra otherwise answers with the last week's postings only.
        "charges": lambda: pull("GetCharges", "charges", today - D(CHARGE_BACK), today, 30, lambda a, b: {"FromServiceDate": a, "ToServiceDate": b, "FromPostingDate": a, "ToPostingDate": today.isoformat(), "IncludeUnapprovedCharges": "true"}),
        "patients": lambda: pull("GetPatients", "patients", today - D(SEEN_BACK), today, 92, lambda a, b: {"FromLastEncounterDate": a, "ToLastEncounterDate": b}),
        "payments": lambda: pull("GetPayments", "payments", today - D(CHARGE_BACK), today, 60, lambda a, b: {"FromPostDate": a, "ToPostDate": b}),
    }
    for name, say, _ in LISTS:
        tell(say, out)
        try:
            rows = plan[name]()
            if name == "charges":
                got = charges(rows, today, appts)
            else:
                got = {"appointments": appointments, "patients": patients, "payments": payments}[name](rows, today)
            if name == "appointments":
                appts = rows
            out["results"].update(got)
            out["lists"][name] = {"ok": True, "rows": len(rows), "why": ""}
        except (tebra.TebraError, NotReadable) as e:
            if re.search("Customer Key|username or password", str(e)):
                raise
            out["lists"][name] = {"ok": False, "rows": 0, "why": str(e)[:300]}
    return out


# ── a clinic's look: start it, follow it, and turn what it counted into findings ────────────────────────────────────

def _row(db, org):
    from auth import OrgSettings
    from sqlalchemy import select
    row = db.scalar(select(OrgSettings).where(OrgSettings.org_key == org, OrgSettings.category == CATEGORY))
    try:
        return row, json.loads(row.data or "{}") if row else {}
    except ValueError:
        return row, {}


def _store(db, org, doc) -> None:
    from auth import OrgSettings
    row, _ = _row(db, org)
    if row is None:
        row = OrgSettings(org_key=org, category=CATEGORY, data="{}")
        db.add(row)
    row.data = json.dumps(doc)
    db.commit()


def found(results: Dict[str, dict], day: dt.date, made_up: bool) -> List[dict]:
    from clinic_program import discover
    out = []
    for k in ORDER:
        v = results.get(k)
        if not v or not v["hits"]:
            continue
        many, one, _, fix = ABOUT[k]
        text = [f"{v['hits']:,} found among {v['rows']:,} looked at."] + ([f"The oldest is from {v['oldest']} day{'s' if v['oldest'] != 1 else ''} ago."] if v["oldest"] else [])
        text.append("Counted from a made-up Tebra practice, not a real clinic." if made_up else f"Counted through Tebra's API on {day.strftime('%b')} {day.day}. Which ones they are stays in Tebra.")
        out.append(discover._finding(PREFIX + k, (k,), (one if v["hits"] == 1 else many).format(n=f"{v['hits']:,}"), "rules", text=text,
                                     counts={"n": v["hits"], "rows": v["rows"], "oldest_days": v["oldest"], "record": True}, fix=fix, confidence="medium"))
    return out


def running(doc: dict) -> bool:
    return doc.get("status") == "running" and (al._now() - dt.datetime.fromisoformat(doc["beat"])).total_seconds() < STALE_S


def state(db, org: str) -> dict:
    _, doc = _row(db, org)
    connected = bool(tebra._load(db, org)[1].get("secret"))
    look_ = None
    if doc:
        r = doc.get("results") or {}
        status = "stopped" if doc.get("status") == "running" and not running(doc) else doc.get("status")
        look_ = {"status": status, "now": doc.get("now", ""), "by": doc.get("by", ""), "at": doc.get("at", ""), "made_up": bool(doc.get("made_up")), "seconds": doc.get("seconds", 0),
                 "why": doc.get("why", "") or ("It stopped before it finished." if status != doc.get("status") else ""),
                 "lists": [{"name": n, "ok": v["ok"], "rows": v["rows"], "why": v["why"]} for n, v in (doc.get("lists") or {}).items()],
                 "found": sum(x["hits"] for x in r.values()), "kinds": sum(1 for x in r.values() if x["hits"])}
    return {"connected": connected, "can_demo": al.is_sandbox(org) and not connected, "lists": len(LISTS), "checks": len(ABOUT), "look": look_,
            "blocked": tebra.baa_needed(db, org) if connected else ""}


def run(db, org: str, who: str) -> dict:
    """One look, start to finish. Only a person starts it. The real account needs the BAA; a test clinic without a connection
    gets the made-up practice, and everything it finds says so."""
    from clinic_program import findings
    _, conn = tebra._load(db, org)
    post, creds = None, {}
    if conn.get("secret"):
        why = tebra.baa_needed(db, org)
        if why:
            raise tebra.TebraError(why)
        creds = tebra._creds(conn)
        if not creds:
            raise tebra.TebraError("The saved Tebra login can't be opened. Connect Tebra again.")
    elif al.is_sandbox(org):
        from clinic_program import tebra_demo
        demo = tebra_demo.Practice()
        creds, post = demo.creds, demo.post
    else:
        raise tebra.TebraError("Tebra isn't connected yet.")
    _, doc = _row(db, org)
    if running(doc):
        raise tebra.TebraError("A look is already under way.")
    t0, made_up = al._now(), post is not None
    doc = {"status": "running", "by": who[:200], "at": t0.isoformat(), "beat": t0.isoformat(), "made_up": made_up, "now": "", "results": {}, "lists": {}}
    al.audit(db, org, who, "program_tebra_look", detail="read-only look through " + ("a made-up Tebra practice" if made_up else "Tebra's API"))
    _store(db, org, doc)

    def tell(say, out):
        _store(db, org, {**doc, **out, "now": say, "beat": al._now().isoformat()})
    end = {}
    try:
        out = look(creds, post=post, tell=tell)
        ok = any(v["ok"] for v in out["lists"].values())
        end = {**out, "status": "done" if ok else "stopped", "why": "" if ok else "None of the lists could be read."}
    except tebra.TebraError as e:
        end = {"status": "stopped", "why": str(e)[:300]}
    except Exception as e:                                             # the type only: a message could hold a record's contents
        db.rollback()
        end = {"status": "stopped", "why": f"Something went wrong on Althais's side ({type(e).__name__})."}
    doc = {**doc, **end, "seconds": round((al._now() - t0).total_seconds()), "now": ""}
    if doc["results"]:
        findings.save_run(db, org, found(doc["results"], dt.date.today(), made_up), "Althais (Tebra)", scope={PREFIX + k for k in doc["results"]})
    _store(db, org, doc)
    return state(db, org)
