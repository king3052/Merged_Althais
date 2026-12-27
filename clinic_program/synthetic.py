"""A synthetic clinic with INJECTED problems, for the eval and for test-mode demos. Deterministic (seeded); every person,
claim and member number is made up ("DOE, PAT"), and nothing here is or resembles real data.

Workflow (observation): 3 front-desk staff, 4 billers, 1 coder over N working days.
    check-in        front desk   schedule > patient > insurance > encounter             ~4 min, all alike (control)
    charge entry    billers      encounter > charges > charge review > claim              ~6 min
    claim scrub     billers      claim > scrub > claim (loop) > submit                    ~5 min clean
    code review     coder        claim > coding                                           ~3 min, from 4:20 pm
Injected:
    slow_task       one biller takes 4x as long on charge entry
    rework_loop     40% of claim-scrub runs go back to the claim screen and take 6 more minutes
    slow_handoff    front desk finishes encounters in the morning; billers pick them up at 4 pm
Control: check-in (alike), code review handoff (picked up within ~15 minutes).

Claims (837/835) over 90 days, ~600 visits, 4 payers, stable rates with a little noise, a 3% background of
medical-necessity denials (CARC 50). Injected:
    denial_pattern  AETNA denies 99214 billed with 12002 and no modifier 25 (CARC 97), 85% of the time
    payer_shift     UHC starts denying office visits (99213, 99214) for missing information (CARC 16) in the last two
                    7-day windows
    missed_charges  16 visits bill the injection (96372) without the drug
    underpayment    BCBS allows 12 lines of 99213 at $60 against its usual $95

ground_truth() lists each injected problem with the finding it should produce, the numbers it was built with, and the
agent (or engineering case) it should be dispatched to.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import random
from typing import Dict, List, Optional, Tuple

import lost_money as lm

SCREENS = {
    "checkin": ["ehr:/schedule | schedule", "ehr:/patients/:id | patient", "ehr:/patients/:id/insurance | insurance", "ehr:/encounters/:id | encounter"],
    "charges": ["ehr:/encounters/:id | encounter", "ehr:/charges/:id | charges", "ehr:/charges/:id/review | charge review", "ehr:/claims/:id | claim"],
    "scrub": ["ehr:/claims/:id | claim", "clearinghouse:/claims/:id | scrub", "clearinghouse:/claims/:id/submit | submit"],
    "coding": ["ehr:/claims/:id | claim", "ehr:/claims/:id/coding | coding"],
    "denials": ["ehr:/denials | denials", "ehr:/claims/:id | claim", "ehr:/claims/:id/notes | claim notes"],
}
STAFF = [("fd1", "front_desk"), ("fd2", "front_desk"), ("fd3", "front_desk"), ("b1", "biller"), ("b2", "biller"), ("b3", "biller"),
         ("b4", "biller"), ("c1", "coder")]
SLOW_BILLER, SLOW_FACTOR = "b4", 4.0
CHARGE_MIN, SCRUB_MIN, LOOP_EXTRA_MIN, LOOP_RATE = 6.0, 5.0, 6.0, 0.4
BILLER_PICKUP_HOUR = 16


def ref(name: str) -> str:
    return hashlib.sha256(f"synthetic|{name}".encode()).hexdigest()[:16]


def _sid(name: str, day: dt.date) -> str:
    return hashlib.sha256(f"session|{name}|{day}".encode()).hexdigest()[:16]


def _ms(t: dt.datetime) -> int:
    return int(t.replace(tzinfo=dt.timezone.utc).timestamp() * 1000)


def _task(events: List[dict], who: str, role: str, day: dt.date, start: dt.datetime, screens: List[str], minutes: float,
          rng: random.Random, weights: Optional[Dict[str, float]] = None) -> dt.datetime:
    """Emit one task's events: a view per screen and an edit every <= 2.5 minutes, ending with a submit."""
    total_ms = max(int(minutes * 60_000 * rng.uniform(0.9, 1.1)), 30_000)
    share = [(weights or {}).get(s, 1.0) for s in screens]
    t = start
    for i, s in enumerate(screens):
        events.append({"staff_ref": ref(who), "role": role, "screen_template": s, "action_type": "view", "ts": _ms(t), "duration_ms": 0,
                       "session_id": _sid(who, day)})
        left = total_ms * share[i] / sum(share)
        while left > 150_000:
            t += dt.timedelta(milliseconds=150_000)
            left -= 150_000
            events.append({"staff_ref": ref(who), "role": role, "screen_template": s, "action_type": "edit", "ts": _ms(t), "duration_ms": 0,
                           "session_id": _sid(who, day)})
        t += dt.timedelta(milliseconds=left)
    events.append({"staff_ref": ref(who), "role": role, "screen_template": screens[-1], "action_type": "submit", "ts": _ms(t),
                   "duration_ms": 0, "session_id": _sid(who, day)})
    return t


def workdays(end: dt.date, n: int) -> List[dt.date]:
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= dt.timedelta(days=1)
    return sorted(out)


def workflow(days: int = 10, end: Optional[dt.date] = None, seed: int = 11, inject: bool = True) -> List[dict]:
    """inject=False: the same clinic with no problems (everyone alike, no loops, billers pick up within the hour)."""
    rng = random.Random(seed)
    end = end or dt.date.today()
    ev: List[dict] = []
    for day in workdays(end, days):
        at = lambda h, m=0: dt.datetime.combine(day, dt.time(h, m))   # noqa: E731
        # front desk: check-ins through the morning; each ends on the encounter screen (the handoff to billing)
        for who in ("fd1", "fd2", "fd3"):
            t = at(8, rng.randint(0, 20))
            for _ in range(6):
                t = _task(ev, who, "front_desk", day, t, SCREENS["checkin"], 4.0, rng) + dt.timedelta(minutes=rng.randint(9, 25))
        # billers: charge entry from 4 pm (the injected slow handoff), then claim scrubs
        for who in ("b1", "b2", "b3", "b4"):
            # injected: the whole queue waits until 4 pm. Clean: each biller picks up through the morning, as check-ins land.
            t = at(BILLER_PICKUP_HOUR, rng.randint(0, 10)) if inject else at(8, 30 + rng.randint(0, 15))
            for _ in range(4):
                mins = CHARGE_MIN * (SLOW_FACTOR if who == SLOW_BILLER and inject else 1.0)
                t = _task(ev, who, "biller", day, t, SCREENS["charges"], mins, rng) + dt.timedelta(minutes=rng.randint(6, 9) if inject else rng.randint(30, 45))
            t2 = at(13, rng.randint(0, 30)) if not inject else at(9, rng.randint(0, 30))
            for _ in range(4):
                if inject and rng.random() < LOOP_RATE:
                    path = SCREENS["scrub"][:2] + ["ehr:/claims/:id | claim", SCREENS["scrub"][1], SCREENS["scrub"][2]]
                    t2 = _task(ev, who, "biller", day, t2, path, SCRUB_MIN + LOOP_EXTRA_MIN, rng)
                else:
                    t2 = _task(ev, who, "biller", day, t2, SCREENS["scrub"], SCRUB_MIN, rng)
                t2 += dt.timedelta(minutes=rng.randint(7, 15))
        # billers b1-b3: working denials, a NON-routine task (the control for automation candidates): the same screens
        # every time, but going back and forth between the claim and its notes a different number of times, so no single
        # path dominates. Every run revisits (no clean runs: not a rework finding) and ends on the notes screen (no handoff).
        for who in ("b1", "b2", "b3"):
            t3 = at(14, 30 + rng.randint(0, 20))
            for _ in range(2):
                path = SCREENS["denials"][:3]
                for _ in range(rng.choice([1, 1, 2, 3, 4])):
                    path = path + [SCREENS["denials"][1], SCREENS["denials"][2]]
                t3 = _task(ev, who, "biller", day, t3, path, 8.0, rng) + dt.timedelta(minutes=rng.randint(5, 10))
        # coder: picks up the claims billers' charge entry ends on, within minutes (a fast handoff: the control)
        t = at(BILLER_PICKUP_HOUR, 20) if inject else at(8, 50)
        for _ in range(8):
            t = _task(ev, "c1", "coder", day, t, SCREENS["coding"], 3.0, rng) + dt.timedelta(minutes=rng.randint(10, 20))
    return sorted(ev, key=lambda e: e["ts"])


# ── the office-work clinic: everyday tasks only, no claims (dataset "office") ─────────────────────────────────────

OFFICE = {
    "insurance": ["ehr:/schedule | schedule", "ehr:/patients/:id/insurance | insurance", "payer-portal:/eligibility | eligibility",
                  "payer-portal:/eligibility/results | coverage", "ehr:/appointments/:id | appointment"],
    "registration": ["intake-forms:/forms/:id | intake", "ehr:/patients/new | registration"],
    "arrival": ["ehr:/schedule | schedule", "ehr:/patients/:id | patient", "ehr:/patients/:id/documents | documents", "ehr:/visits/:id | visit"],
    "message": ["phone:/messages/new | new", "ehr:/messages/refills | messages"],
    "refill": ["ehr:/messages/refills | messages", "ehr:/patients/:id/chart | chart", "ehr:/orders/new | orders"],
    "followup": ["ehr:/schedule/search | search", "ehr:/schedule/new | scheduling"],
}
OFFICE_STAFF = [("office-fd1", "front_desk"), ("office-fd2", "front_desk"), ("office-fd3", "front_desk"), ("office-fd4", "front_desk"),
                ("office-ma1", "clinician"), ("office-ma2", "clinician"), ("office-ma3", "clinician")]
OFFICE_SLOW, OFFICE_SLOW_FACTOR, ARRIVAL_LOOP_RATE = "office-fd4", 3.0, 0.5
# where the time goes in an insurance check: mostly the payer portal (signing in, finding the member, reading the page)
OFFICE_WEIGHTS = dict(zip(OFFICE["insurance"], (0.5, 0.8, 2.0, 1.2, 0.7)))


def office_workflow(days: int = 5, end: Optional[dt.date] = None, seed: int = 11) -> List[dict]:
    """Observed work at a made-up clinic, with everyday problems injected and nothing about claims or payers' payments:
        insurance     4 front-desk staff check coverage 5 times a day each, ~6 min, same way 85% of the time  -> automation_candidate
        registration  the intake form is retyped into the EHR, flipping between the two windows               -> double_entry
        arrival       half of check-ins go back to the patient screen for something missed (+4 min)            -> rework_loop
        message/refill  refill messages taken in the morning wait for a clinician until mid-afternoon          -> slow_handoff
        followup      booking a follow-up takes one person 3x as long                                         -> slow_task"""
    rng = random.Random(seed)
    end = end or dt.date.today()
    ev: List[dict] = []
    for day in workdays(end, days):
        for who, role in OFFICE_STAFF:
            t = dt.datetime.combine(day, dt.time(8, rng.randint(0, 12)))
            gap = lambda lo, hi: dt.timedelta(minutes=rng.randint(lo, hi))   # noqa: E731
            if role == "clinician":
                t = dt.datetime.combine(day, dt.time(14, 30 + rng.randint(0, 15)))
                for _ in range(4):
                    path = list(OFFICE["refill"][:2])
                    for _ in range(rng.choice([1, 1, 2, 3])):              # back and forth between message and chart
                        path += [OFFICE["refill"][0], OFFICE["refill"][1]]
                    t = _task(ev, who, role, day, t, path + [OFFICE["refill"][2]], 5.0, rng) + gap(6, 12)
                continue
            for _ in range(2):
                t = _task(ev, who, role, day, t, OFFICE["message"], 1.2, rng) + gap(6, 14)
            queue = ["insurance"] * 5 + ["registration"] * 2 + ["arrival"] * 5 + ["followup"] * 4
            rng.shuffle(queue)
            for kind in queue:
                path, mins = list(OFFICE[kind]), {"insurance": 6.0, "registration": 7.0, "arrival": 4.0, "followup": 3.0}[kind]
                if kind == "insurance" and rng.random() < 0.15:            # member not found: back to the chart, search again
                    path, mins = path[:3] + [path[1], path[2]] + path[3:], 8.5
                if kind == "arrival" and rng.random() < ARRIVAL_LOOP_RATE:
                    path, mins = path[:3] + [path[1], path[2]] + path[3:], 8.0
                if kind == "registration":
                    for _ in range(rng.choice([1, 2, 2, 3])):
                        path += OFFICE["registration"]
                if kind == "followup" and who == OFFICE_SLOW:
                    mins *= OFFICE_SLOW_FACTOR
                n0 = len(ev)
                t = _task(ev, who, role, day, t, path, mins, rng, OFFICE_WEIGHTS if kind == "insurance" else None) + gap(6, 14)
                if kind == "registration":                                # typing in both windows
                    ev += [dict(e, action_type="edit", ts=e["ts"] + 9000) for e in ev[n0:] if e["action_type"] == "view"]
    return sorted(ev, key=lambda e: e["ts"])


# ── claims ──────────────────────────────────────────────────────────────────────────────────────────────────────

PAYERS = {"AETNA": ("CI", {"99213": 92.0, "99214": 131.0, "12002": 160.0, "87880": 18.0, "96372": 25.0, "J1885": 12.0}),
          "BCBS": ("BL", {"99213": 95.0, "99214": 135.0, "12002": 155.0, "87880": 17.0, "96372": 24.0, "J1885": 11.0}),
          "UHC": ("CI", {"99213": 90.0, "99214": 128.0, "12002": 150.0, "87880": 17.5, "96372": 23.0, "J1885": 11.5}),
          "MEDICARE": ("MB", {"99213": 88.0, "99214": 125.0, "12002": 140.0, "87880": 16.5, "96372": 21.0, "J1885": 10.0})}
CHARGE = {"99213": 150.0, "99214": 210.0, "12002": 260.0, "87880": 40.0, "96372": 50.0, "J1885": 30.0}
AETNA_BUNDLE_RATE, UHC_SHIFT_RATE, MISSED_DRUG, UNDERPAID, UNDERPAID_AT = 0.85, 0.6, 16, 12, 60.0


def claims(end: Optional[dt.date] = None, visits: int = 600, seed: int = 7, inject: bool = True,
           names: bool = False) -> Tuple[List[Tuple[str, bytes]], dict]:
    """(files, truth numbers). Every claim is answered; remit dates trail the visit by 14 days. inject=False: no problems
    (the 3% background of medical-necessity denials stays: a clean clinic still has some). names=True: each claim carries
    the synthetic patient the OpenEMR demo clinic has for it (clinic_program/openemr.py), instead of DOE, PAT."""
    files, truth, _ = plan(end, visits, seed, inject, names)
    return files, truth


def plan(end: Optional[dt.date] = None, visits: int = 600, seed: int = 7, inject: bool = True, names: bool = False):
    """(files, truth, sent claims): the claims as sent, for building the same clinic inside an EHR."""
    rng = random.Random(seed)
    end = end or dt.date.today()
    start = end - dt.timedelta(days=103)            # visits over 90 days; the last remits land ~ today
    sent, remits_by_date = [], {}
    truth = {"aetna_bundle_denied": 0, "aetna_bundle_lines": 0, "aetna_usual_99214": PAYERS["AETNA"][1]["99214"],
             "uhc_shift_denied": 0, "uhc_shift_lines": 0, "missed_drug": 0, "underpaid_lines": 0,
             "underpaid_gap": 0.0, "span_start": "", "span_end": ""}
    under_left, missed_left = (UNDERPAID, MISSED_DRUG) if inject else (0, 0)
    for i in range(visits):
        dos = start + dt.timedelta(days=int(i * 90 / visits))
        paid_on = dos + dt.timedelta(days=14)
        payer = rng.choice(list(PAYERS))
        ind, rates = PAYERS[payer]
        cid = f"S{i:05d}"
        kind = rng.random()
        lines: List[Tuple[str, List[str], float, int]] = []
        # Correct coding puts modifier 25 on a visit billed with a procedure or injection. Injected: AETNA's visits with a
        # laceration repair are billed without it (and AETNA denies them as bundled).
        if kind < 0.15:
            em_mods = [] if (inject and payer == "AETNA") else ["25"]
            lines = [("99214", em_mods, CHARGE["99214"], 1), ("12002", [], CHARGE["12002"], 1)]
        elif kind < 0.25 and missed_left > 0:
            lines = [("99213", ["25"], CHARGE["99213"], 1), ("96372", [], CHARGE["96372"], 1)]        # injected: no drug
            missed_left -= 1
            truth["missed_drug"] += 1
        elif kind < 0.35:
            lines = [("99213", ["25"], CHARGE["99213"], 1), ("96372", [], CHARGE["96372"], 1), ("J1885", [], CHARGE["J1885"], 1)]
        elif kind < 0.55:
            lines = [("99213", [], CHARGE["99213"], 1), ("87880", ["QW"] if payer == "MEDICARE" else [], CHARGE["87880"], 1)]
        else:
            lines = [("99213", [], CHARGE["99213"], 1)]
        recent = dos >= end - dt.timedelta(days=12 + 14)  # answered in the last two 7-day windows (remits run to end + 1)
        rlines = []
        for code, mods, charge, units in lines:
            allowed = round(rates[code] * rng.uniform(0.98, 1.02), 2)
            adjs, paid = [("CO", "45", round(charge - allowed, 2))], allowed
            if inject and payer == "AETNA" and code == "99214" and not mods and any(l[0] == "12002" for l in lines):
                truth["aetna_bundle_lines"] += 1
                if rng.random() < AETNA_BUNDLE_RATE:
                    adjs, paid, allowed = [("CO", "97", charge)], 0.0, None
                    truth["aetna_bundle_denied"] += 1
            elif inject and payer == "UHC" and code in ("99213", "99214") and recent:
                truth["uhc_shift_lines"] += 1
                if rng.random() < UHC_SHIFT_RATE:
                    adjs, paid, allowed = [("CO", "16", charge)], 0.0, None
                    truth["uhc_shift_denied"] += 1
            elif payer == "BCBS" and code == "99213" and under_left > 0 and i % 7 == 3:
                gap = rates[code] - UNDERPAID_AT
                allowed, paid = UNDERPAID_AT, UNDERPAID_AT
                adjs = [("CO", "45", round(charge - UNDERPAID_AT, 2))]
                under_left -= 1
                truth["underpaid_lines"] += 1
                truth["underpaid_gap"] += gap
            elif rng.random() < 0.03:
                adjs, paid, allowed = [("CO", "50", charge)], 0.0, None
            rlines.append((code, mods, charge, paid, allowed, adjs, units))
        sent.append({"id": cid, "payer": payer, "ind": ind, "dos": dos.isoformat(), "lines": lines, "prov": rng.choice(["SMITH", "PATEL", "LEE"])})
        if names:
            from clinic_program import openemr
            sent[-1]["patient"] = openemr.patient_for(payer, i)["claim_name"]
        remits_by_date.setdefault((payer, paid_on.isoformat(), ind), []).append(
            {"id": cid, "charge": sum(l[2] for l in lines), "paid": round(sum(l[3] for l in rlines), 2), "dos": dos.isoformat(), "lines": rlines,
             "prov": sent[-1]["prov"]})
    files = [("synthetic.837", lm.build_837(sent).encode())]
    for (payer, day, ind), cs in sorted(remits_by_date.items()):
        files.append((f"synthetic-{payer}-{day}.835", lm.build_835(payer, day, cs, ind).encode()))
    truth["span_start"], truth["span_end"] = start.isoformat(), end.isoformat()
    return files, truth, sent


# ── ground truth ────────────────────────────────────────────────────────────────────────────────────────────────

def ground_truth(days: int, claim_truth: dict, months: float) -> List[dict]:
    """Each injected problem: the finding it should produce, what else it legitimately causes, its numbers, and where it
    should be dispatched (agent id, or "engineering")."""
    charge_runs_month = 4 * 21.7                     # the slow biller does 4 charge entries a working day
    slow_excess = (CHARGE_MIN * SLOW_FACTOR - CHARGE_MIN) / 60 * charge_runs_month
    loop_runs_month = 4 * 4 * LOOP_RATE * 21.7
    return [
        {"id": "slow_biller", "finding_type": "slow_task", "key": " > ".join(SCREENS["charges"]), "dispatch": "engineering",
         "hours_per_month": round(slow_excess, 1)},
        {"id": "rework_loop", "finding_type": "rework_loop", "key": " > ".join(SCREENS["scrub"]), "dispatch": "engineering",
         "hours_per_month": round(LOOP_EXTRA_MIN / 60 * loop_runs_month, 1)},
        {"id": "slow_handoff", "finding_type": "slow_handoff", "key": ("front_desk", "biller", SCREENS["checkin"][-1]), "dispatch": "engineering"},
        {"id": "aetna_bundle", "finding_type": "denial_pattern", "key": ("AETNA", "99214", "none"), "dispatch": "denials",
         "also": ["fixable_denials", "coding_risk"],
         "dollars_per_month": round(claim_truth["aetna_bundle_denied"] * claim_truth["aetna_usual_99214"] / months, 2)},
        {"id": "uhc_shift", "finding_type": "payer_shift", "key": "UHC", "dispatch": "pre_send", "also": ["fixable_denials", "denial_pattern"]},
        {"id": "missed_drug", "finding_type": "missed_charges", "key": "missed", "dispatch": "denials", "also": ["coding_risk"]},
        {"id": "bcbs_underpaid", "finding_type": "underpayment", "key": ("BCBS", "99213", ()), "dispatch": "appeals",
         "dollars_per_month": round(claim_truth["underpaid_gap"] / months, 2)},
    ]


# ── loading into a test-mode clinic ──────────────────────────────────────────────────────────────────────────────

def load_into(db, org: str, who: str, dataset: str = "") -> dict:
    """Test-mode clinics only (the API checks): a consented, active observation period, 5 days of synthetic workflow
    stored through the same PHI check as real events, 90 days of synthetic 837/835 through the agents' own upload, then
    discovery. Labelled synthetic everywhere."""
    import agent_loop as al
    import monitor
    from clinic_program import findings, observation
    if dataset == "openemr":                               # the same clinic the OpenEMR seed builds (clinic_program/openemr.py)
        from clinic_program import openemr
        files, _ = claims(end=openemr.END, seed=openemr.SEED, names=True)
    elif dataset in ("office", "full"):                    # everyday work only: no claim or payment files at all
        files = []
    else:
        files, _ = claims()
    if files:
        monitor.add_uploads(db, org, files)               # Phase 0 first: the history the day-1 assessment reads
    db.commit()
    p = observation.current(db, org)
    if p is None:
        p = observation.start(db, org, who, days=14, start_date=(dt.date.today() - dt.timedelta(days=7)).isoformat())
    if not p.consent_recorded_at:
        observation.record_consent(db, org, who, "Synthetic Clinic Manager", "Practice manager", dt.date.today().isoformat(),
                                   "Synthetic demo (no real consent)")
    if p.status == "pending_consent":
        observation.set_status(db, org, who, "activate")
    week, staff = (office_workflow, OFFICE_STAFF) if dataset == "office" else (workflow, STAFF)
    if dataset == "full":                                  # booking to getting paid, every kind of everyday problem
        from clinic_program import full_clinic
        week, staff = full_clinic.week, full_clinic.STAFF
    for name, role in staff:
        observation.set_role(db, org, who, ref(name), role)
    ev = week(days=5, end=dt.date.today() - dt.timedelta(days=1))   # finished days only: nothing is in the future
    for e in ev:
        e["source_event_id"] = hashlib.sha256(f"{org}|{e['staff_ref']}|{e['ts']}|{e['screen_template']}|{e['action_type']}".encode()).hexdigest()[:16]
    stored = observation.store(db, org, "synthetic", ev)
    db.commit()
    res = findings.run_discovery(db, org, who + " (synthetic demo)", with_hypotheses=False)
    al.audit(db, org, who, "program_synthetic_demo", detail=f"{stored.get('stored', 0)} events, {len(files)} files")
    db.commit()
    return {"synthetic": True, "events": stored, "files": len(files), "discovery": res}
