"""SYNTHETIC demo data. Every person, clinic, part and supplier here is made up, and every row carries synthetic=yes.

Deterministic (seeded), so tests can assert exactly what discovery finds. With plant=True the data contains known
problems, listed in PLANTED, so a test can check discovery finds those and nothing else; with plant=False it contains
none, and discovery must find nothing (the engine doesn't invent problems).
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import random
from typing import Dict, List

PLANTED = {
    "healthcare": {
        "missing_billable_service": "87880 (rapid strep) documented on 8 visits and not billed",
        "recurring_preventable_denial": "99213 denied for reason 97 (bundled) on laceration visits billed without modifier 25; "
                                        "99214 denied for reason 16 (missing information) at UNITED",
        "provider_denial_outlier": "Dr. B. Okafor's claims carry most of the bundling denials",
        "eligibility_denials": "BCBS denies cough and strep visits for coverage ended (27) or patient not identified (31): coverage "
                               "isn't re-verified before visits",
    },
    "aerospace": {
        "recurring_supplier_defect": "BRK-2207 from Northfield Castings (SYNTHETIC): porosity (POR) on 6 NCRs",
        "closed_without_inspection": "5 work orders closed with no inspection linked",
        "station_cycle_time_outlier": "HEAT-TREAT-2 takes about three times as long as other stations",
    },
}


def _csv(rows: List[dict]) -> str:
    if not rows:
        return ""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


RATES = {   # what each payer pays per code (made up), before a little noise
    "99213": {"AETNA": 98, "BCBS": 104, "UNITED": 95, "MEDICARE": 92},
    "99214": {"AETNA": 138, "BCBS": 146, "UNITED": 134, "MEDICARE": 131},
    "87880": {"AETNA": 17, "BCBS": 18, "UNITED": 16, "MEDICARE": 16},
    "12002": {"AETNA": 142, "BCBS": 150, "UNITED": 139, "MEDICARE": 133},
}
CHARGES = {"99213": 150.0, "99214": 220.0, "87880": 35.0, "12002": 260.0}
PROVIDERS = ["Dr. A. Rivera (SYNTHETIC)", "Dr. B. Okafor (SYNTHETIC)", "Dr. C. Lindqvist (SYNTHETIC)"]
PAYERS = ["AETNA", "BCBS", "UNITED", "MEDICARE"]

NOTES = {
    "cough": "HPI: three days of cough, no fever. Exam: lungs clear. Assessment: viral upper respiratory infection. Plan: fluids, rest.",
    "strep": "HPI: sore throat and fever for two days. Exam: tonsillar exudate. Rapid strep test performed in clinic: positive. "
             "Assessment: streptococcal pharyngitis. Plan: amoxicillin.",
    "lac": "HPI: cut on the forearm from a kitchen knife. Exam: 3.0 cm laceration of the left forearm, no tendon involvement. "
           "Procedure: simple repair with 4 sutures after irrigation. Assessment: laceration of forearm. Plan: wound care.",
    "htn": "HPI: follow-up of hypertension and diabetes, medication review. Exam: BP 142/88. Assessment: hypertension, type 2 diabetes. "
           "Plan: adjust lisinopril, labs ordered for next visit.",
}


def healthcare(plant: bool = True, n: int = 150, seed: int = 7, start: dt.date = dt.date(2026, 6, 1), history: int = 0) -> Dict[str, str]:
    """history > 0 adds that many earlier visits (the months before start) with the same planted problems plus two
    payer behaviours no single rule captures, so the model engine has enough labelled lines to learn from."""
    rnd = random.Random(seed)
    enc, claims, remits = [], [], []
    if history:
        _healthcare_history(random.Random(seed + 1), history, start, plant, enc, claims, remits)
    missing_left = 8 if plant else 0
    for i in range(n):
        eid, cid = f"E{1000 + i}", f"C{5000 + i}"
        prov = PROVIDERS[i % 3]
        payer = PAYERS[rnd.randrange(4)]
        dos = (start + dt.timedelta(days=i // 3)).isoformat()
        # Okafor does more procedures, so more laceration visits
        kinds = ["cough", "strep", "lac", "htn"]
        weights = [3, 3, 4, 2] if prov.startswith("Dr. B.") else [4, 3, 1, 3]
        kind = rnd.choices(kinds, weights)[0]
        lines: List[tuple] = []          # (code, mods)
        if kind == "cough":
            lines = [("99213", [])]
        elif kind == "strep":
            lines = [("99213", []), ("87880", ["QW"] if payer == "MEDICARE" else [])]
            if missing_left and i % 5 == 1:
                lines = [("99213", [])]  # planted: the strep test was done and documented, not billed
                missing_left -= 1
        elif kind == "lac":
            no25 = plant and prov.startswith("Dr. B.")
            lines = [("99213", [] if no25 else ["25"]), ("12002", [])]
        else:
            lines = [("99214", [])]
        enc.append({"encounter_id": eid, "patient_name": f"SYNTHETIC PATIENT {i:04d}", "dob": "1980-01-01", "mrn": f"SYN{i:05d}",
                    "dos": dos, "provider": prov, "payer": payer, "visit_type": kind, "note": NOTES[kind],
                    "updated_at": f"{dos}T17:00:00", "synthetic": "yes"})
        codes = "|".join(c + ("-" + "-".join(m) if m else "") for c, m in lines)
        charge = sum(CHARGES[c] for c, _ in lines)
        claims.append({"claim_id": cid, "encounter_id": eid, "payer": payer, "codes": codes, "charge": f"{charge:.2f}", "status": "paid",
                       "submitted_at": dos, "updated_at": f"{dos}T18:00:00", "synthetic": "yes"})
        paid_at = (dt.date.fromisoformat(dos) + dt.timedelta(days=21)).isoformat()
        for j, (code, mods) in enumerate(lines):
            billed = CHARGES[code]
            paid, carc, group = round(RATES[code][payer] * rnd.uniform(0.97, 1.03), 2), "", ""
            if plant and kind == "lac" and code == "99213" and "25" not in mods:
                paid, carc, group = 0.0, "97", "CO"               # planted: bundled into the repair
            if plant and kind == "htn" and payer == "UNITED" and i % 2 == 0:
                paid, carc, group = 0.0, "16", "CO"               # planted: missing information
            if plant and payer == "BCBS" and kind in ("cough", "strep") and i % 4 == 1:
                paid, carc, group = 0.0, ("27" if i % 8 == 1 else "31"), "CO"   # planted: coverage not verified before the visit
            remits.append({"remit_id": f"R{cid}-{j}", "claim_id": cid, "code": code, "modifiers": "-".join(mods), "billed": f"{billed:.2f}",
                           "paid": f"{paid:.2f}", "carc": carc, "group": group, "paid_at": paid_at, "updated_at": f"{paid_at}T09:00:00",
                           "synthetic": "yes"})
    return {"encounters": _csv(enc), "claims": _csv(claims), "remits": _csv(remits)}


def _healthcare_history(rnd, k, start, plant, enc, claims, remits) -> None:
    for i in range(k):
        eid, cid = f"E{8000 + i}", f"C{8000 + i}"
        prov = PROVIDERS[rnd.randrange(3)]
        payer = PAYERS[rnd.randrange(4)]
        dos = (start - dt.timedelta(days=(k - i) // 3 + 1)).isoformat()
        weights = [3, 3, 4, 2] if prov.startswith("Dr. B.") else [4, 3, 1, 3]
        kind = rnd.choices(["cough", "strep", "lac", "htn"], weights)[0]
        if kind == "cough":
            lines = [("99213", [])]
        elif kind == "strep":
            noqw = payer == "MEDICARE" and prov.startswith("Dr. A.") and rnd.random() < 0.6
            lines = [("99213", []), ("87880", [] if noqw or payer != "MEDICARE" else ["QW"])]
        elif kind == "lac":
            lines = [("99213", [] if plant and prov.startswith("Dr. B.") else ["25"]), ("12002", [])]
        else:
            lines = [("99214", [])]
        enc.append({"encounter_id": eid, "patient_name": f"SYNTHETIC PATIENT H{i:04d}", "dob": "1980-01-01", "mrn": f"SYNH{i:05d}",
                    "dos": dos, "provider": prov, "payer": payer, "visit_type": kind, "note": NOTES[kind],
                    "updated_at": f"{dos}T17:00:00", "synthetic": "yes"})
        claims.append({"claim_id": cid, "encounter_id": eid, "payer": payer, "codes": "|".join(c + ("-" + "-".join(m) if m else "") for c, m in lines),
                       "charge": f"{sum(CHARGES[c] for c, _ in lines):.2f}", "status": "paid", "submitted_at": dos,
                       "updated_at": f"{dos}T18:00:00", "synthetic": "yes"})
        paid_at = (dt.date.fromisoformat(dos) + dt.timedelta(days=21)).isoformat()
        for j, (code, mods) in enumerate(lines):
            paid, carc, group = round(RATES[code][payer] * rnd.uniform(0.97, 1.03), 2), "", ""
            if plant and kind == "lac" and code == "99213" and "25" not in mods:
                paid, carc, group = 0.0, "97", "CO"
            elif plant and kind == "htn" and payer == "UNITED" and prov.startswith("Dr. C.") and rnd.random() < 0.92:
                paid, carc, group = 0.0, "16", "CO"               # one provider's notes miss what this payer requires
            elif plant and code == "87880" and payer == "MEDICARE" and "QW" not in mods:
                paid, carc, group = 0.0, "4", "CO"                # CLIA-waived test billed without QW
            elif plant and payer == "BCBS" and kind in ("cough", "strep") and i % 11 == 3:
                paid, carc, group = 0.0, ("27" if i % 2 else "31"), "CO"        # coverage not verified before the visit
            remits.append({"remit_id": f"R{cid}-{j}", "claim_id": cid, "code": code, "modifiers": "-".join(mods), "billed": f"{CHARGES[code]:.2f}",
                           "paid": f"{paid:.2f}", "carc": carc, "group": group, "paid_at": paid_at, "updated_at": f"{paid_at}T09:00:00",
                           "synthetic": "yes"})


SUPPLIERS = ["Northfield Castings (SYNTHETIC)", "Apex Fasteners (SYNTHETIC)", "Corvid Alloys (SYNTHETIC)"]
PARTS = {"BRK-2207": SUPPLIERS[0], "FST-1180": SUPPLIERS[1], "HSG-3304": SUPPLIERS[2], "PIN-0412": SUPPLIERS[1], "BRK-2210": SUPPLIERS[0]}
STATIONS = ["MACH-1", "MACH-2", "HEAT-TREAT-2", "ASSY-1", "NDT-1"]
DEFECTS = ["POR", "DIM", "SURF", "BURR"]


def aerospace(plant: bool = True, n: int = 200, seed: int = 11, start: dt.datetime = dt.datetime(2026, 5, 4, 7, 0), history: int = 0) -> Dict[str, str]:
    """history > 0 adds that many earlier work orders: HEAT-TREAT-2 slowing down over months, and defects that depend on
    part, station and shift together, so the model engine has a forecasting and a defect-prediction problem to learn."""
    rnd = random.Random(seed)
    wos, insp, ncrs = [], [], []
    if history:
        _aerospace_history(random.Random(seed + 1), history, start, plant, wos, insp, ncrs)
    skip_insp = 5 if plant else 0
    por_left = 6 if plant else 0
    for i in range(n):
        wo = f"WO-{24000 + i}"
        part = list(PARTS)[i % len(PARTS)]
        st = STATIONS[i % len(STATIONS)]
        opened = start + dt.timedelta(hours=6 * i)
        base_h = rnd.uniform(6, 14)
        hours = base_h * (3.0 if plant and st == "HEAT-TREAT-2" else 1.0)
        closed = opened + dt.timedelta(hours=hours)
        req = i % 2 == 0
        wos.append({"wo_id": wo, "part_number": part, "supplier": PARTS[part], "station": st,
                    "opened_at": opened.strftime("%Y-%m-%dT%H:%M:%S"), "closed_at": closed.strftime("%Y-%m-%dT%H:%M:%S"),
                    "status": "closed", "requires_inspection": "Y" if req else "N",
                    "updated_at": closed.strftime("%Y-%m-%dT%H:%M:%S"), "synthetic": "yes"})
        if req:
            if skip_insp and i % 7 == 0:
                skip_insp -= 1                                   # planted: no inspection recorded
            else:
                insp.append({"inspection_id": f"IN-{i:05d}", "wo_id": wo, "result": "pass",
                             "inspected_at": closed.strftime("%Y-%m-%dT%H:%M:%S"), "updated_at": closed.strftime("%Y-%m-%dT%H:%M:%S"), "synthetic": "yes"})
        if por_left and part == "BRK-2207" and i % 2 == 0:
            por_left -= 1                                        # planted: the same porosity defect from the same supplier
            ncrs.append({"ncr_id": f"NCR-{900 + len(ncrs)}", "wo_id": wo, "part_number": part, "supplier": PARTS[part], "defect_code": "POR",
                         "disposition": "scrap" if len(ncrs) % 3 == 0 else "rework", "cost": f"{rnd.uniform(1800, 4200):.2f}",
                         "opened_at": closed.strftime("%Y-%m-%dT%H:%M:%S"), "updated_at": closed.strftime("%Y-%m-%dT%H:%M:%S"), "synthetic": "yes"})
        elif i % 37 == 5:                                       # background noise: one-off NCRs, each a different defect
            ncrs.append({"ncr_id": f"NCR-{900 + len(ncrs)}", "wo_id": wo, "part_number": part, "supplier": PARTS[part],
                         "defect_code": DEFECTS[(i // 37) % len(DEFECTS)] + str(i), "disposition": "use-as-is", "cost": f"{rnd.uniform(100, 600):.2f}",
                         "opened_at": closed.strftime("%Y-%m-%dT%H:%M:%S"), "updated_at": closed.strftime("%Y-%m-%dT%H:%M:%S"), "synthetic": "yes"})
    return {"work_orders": _csv(wos), "inspections": _csv(insp), "nonconformances": _csv(ncrs)}


def _aerospace_history(rnd, k, start, plant, wos, insp, ncrs) -> None:
    ar = {s: 0.0 for s in STATIONS}
    for i in range(k):
        wo = f"WO-{20000 + i}"
        part = rnd.choice(list(PARTS))
        st = rnd.choice(STATIONS)
        opened = start - dt.timedelta(hours=6 * (k - i))
        ar[st] = 0.7 * ar[st] + rnd.gauss(0, 1.2)                # shifts and crews: consecutive orders look alike
        hours = max(2.0, rnd.uniform(8, 11) + ar[st])
        if plant and st == "HEAT-TREAT-2":
            hours *= 1.2 + 1.8 * i / k                            # the furnace slows down over the months
        closed = opened + dt.timedelta(hours=hours)
        req = rnd.random() < 0.5
        wos.append({"wo_id": wo, "part_number": part, "supplier": PARTS[part], "station": st,
                    "opened_at": opened.strftime("%Y-%m-%dT%H:%M:%S"), "closed_at": closed.strftime("%Y-%m-%dT%H:%M:%S"),
                    "status": "closed", "requires_inspection": "Y" if req else "N",
                    "updated_at": closed.strftime("%Y-%m-%dT%H:%M:%S"), "synthetic": "yes"})
        if req:
            insp.append({"inspection_id": f"IN-H{i:05d}", "wo_id": wo, "result": "pass", "inspected_at": closed.strftime("%Y-%m-%dT%H:%M:%S"),
                         "updated_at": closed.strftime("%Y-%m-%dT%H:%M:%S"), "synthetic": "yes"})
        night = opened.hour < 6 or opened.hour >= 22
        p = 0.01
        if plant and part == "BRK-2207":
            p = 0.55 if (st == "HEAT-TREAT-2" or night) else 0.08   # porosity shows after heat treat, and on the night shift
        elif plant and part == "HSG-3304" and st == "MACH-2":
            p = 0.35                                              # one machine holds this housing's tolerance poorly
        if rnd.random() < p:
            code = "POR" if part == "BRK-2207" else "DIM" if part == "HSG-3304" and st == "MACH-2" else DEFECTS[rnd.randrange(4)] + str(i)
            ncrs.append({"ncr_id": f"NCR-H{len(ncrs):04d}", "wo_id": wo, "part_number": part, "supplier": PARTS[part], "defect_code": code,
                         "disposition": "rework" if rnd.random() < 0.7 else "scrap", "cost": f"{rnd.uniform(400, 3800):.2f}",
                         "opened_at": closed.strftime("%Y-%m-%dT%H:%M:%S"), "updated_at": closed.strftime("%Y-%m-%dT%H:%M:%S"), "synthetic": "yes"})


HISTORY = {"healthcare": 1500, "aerospace": 1200}     # the demo loads this much earlier history as well

CURSORS = {
    "healthcare": {"encounters": "updated_at", "claims": "updated_at", "remits": "updated_at"},
    "aerospace": {"work_orders": "updated_at", "inspections": "updated_at", "nonconformances": "updated_at"},
}
GENERATORS = {"healthcare": healthcare, "aerospace": aerospace}
