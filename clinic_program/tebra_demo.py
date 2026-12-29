"""A made-up Tebra practice, for tests and demos: answers tebra.py the way Tebra's guide and WSDL say Tebra would, and is as
strict: fields and filters must exist and be in the WSDL's order, dates must be YYYY-MM-DD with both ends, the key and login must match,
and charges asked for without posting dates come back for the last week only. Every person is invented. TRUTH is what was planted."""
from __future__ import annotations

import datetime as dt
import random
import re
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional
from xml.sax.saxutils import escape

import emr_connect  # noqa: F401  (first: it and tebra import each other)
import tebra

NS = "{" + tebra.NS + "}"
# From the live WSDL, 2026-12-29: what each list takes. Only the names used here, in the WSDL's order.
FILTERS = {"GetAppointments": ["AppointmentReason", "ConfirmationStatus", "EndDate", "PatientID", "PracticeName", "ResourceName", "StartDate", "TimeZoneOffsetFromGMT", "Type"],
           "GetCharges": ["BatchNumber", "BilledTo", "EncounterStatus", "FromCreatedDate", "FromLastModifiedDate", "FromPostingDate", "FromServiceDate", "IncludeUnapprovedCharges", "PatientName", "PracticeName",
                          "ProcedureCode", "Status", "ToCreatedDate", "ToLastModifiedDate", "ToPostingDate", "ToServiceDate"],
           "GetPatients": ["FromCreatedDate", "FromLastEncounterDate", "FromLastModifiedDate", "IsActive", "PracticeID", "PracticeName", "ToCreatedDate", "ToLastEncounterDate", "ToLastModifiedDate"],
           "GetPayments": ["Amount", "FromPostDate", "PayerType", "PracticeID", "PracticeName", "ToPostDate"], "GetPractices": ["Active", "PracticeName"]}
RETURNS = {"GetAppointments": ["AppointmentDuration", "ConfirmationStatus", "EndDate", "ID", "PatientFullName", "PatientID", "PracticeName", "ResourceName1", "ResourceTypeID1", "StartDate", "Type"],
           "GetCharges": sorted(set(tebra.FIELDS) | {"AppointmentID", "InsuranceBalance", "PatientBalance", "PostingDate", "TotalBalance"}),
           "GetPatients": ["Active", "DOB", "DefaultCasePayerScenario", "HomePhone", "ID", "LastEncounterDate", "MobilePhone", "PatientFullName", "PracticeName", "PrimaryInsurancePolicyCompanyName", "WorkPhone"],
           "GetPayments": ["Amount", "Applied", "ID", "PayerType", "PostDate", "Unapplied"], "GetPractices": ["Active", "ID", "PracticeName"]}
LIST = {"GetAppointments": "Appointments", "GetCharges": "Charges", "GetPatients": "Patients", "GetPayments": "Payments", "GetPractices": "Practices"}
ON = {"GetAppointments": ("StartDate", "EndDate", "StartDate"), "GetCharges": ("FromServiceDate", "ToServiceDate", "ServiceStartDate"),
      "GetPatients": ("FromLastEncounterDate", "ToLastEncounterDate", "LastEncounterDate"), "GetPayments": ("FromPostDate", "ToPostDate", "PostDate")}
TRUTH = {"no_show": 7, "cancelled": 5, "double_booked": 3, "no_insurance": 6, "no_phone": 4, "duplicate": 3, "not_closed": 9, "no_charges": 8, "not_approved": 6, "not_sent": 4, "rejected": 5, "denied": 6,
         "no_answer": 3, "balance_old": 11, "unapplied": 4}
FIRST = "Ada Ben Cora Dev Ella Finn Gia Hugo Iris Jude Kira Liam Mona Nico Opal Paz Quin Rosa Sami Tess".split()
LAST = "Zztest Ytest Xtest Wtest Vtest Utest Ttest Stest Rtest Qtest Ptest Otest".split()


class Practice:
    name = "Made-up Family Clinic"

    def __init__(self, today: Optional[dt.date] = None, seed: int = 7):
        self.today, self.calls, self.too_fast, self.refuse = today or dt.date.today(), [], 0, set()
        self.creds = {"user": "api@made-up.test", "password": "made-up", "customer_key": "MADE-UP", "practice": ""}
        self.rng, self.n = random.Random(seed), 1000
        self.data: Dict[str, List[dict]] = {"GetPractices": [{"ID": "1", "PracticeName": self.name, "Active": "true"}], "GetAppointments": [], "GetCharges": [], "GetPatients": [], "GetPayments": []}
        self._fill()

    # ── the practice ──
    def _id(self) -> str:
        self.n += 1
        return str(self.n)

    def _ago(self, days: int) -> dt.date:
        return self.today - dt.timedelta(days=days)

    def _patient(self, seen: Optional[int] = 30, **kw) -> str:
        i = self._id()
        k = len(self.data["GetPatients"])
        self.data["GetPatients"].append({"ID": i, "Active": "true", "PatientFullName": f"{FIRST[k % 20]} {LAST[k // 20 % 12]}", "DOB": f"{k % 12 + 1:02d}/{k % 28 + 1:02d}/{1940 + k % 70}",
                                         "LastEncounterDate": self._ago(seen).strftime("%m/%d/%Y") if seen is not None else "", "MobilePhone": "(555) 010-0100", "HomePhone": "", "WorkPhone": "",
                                         "PrimaryInsurancePolicyCompanyName": "Made-up Health", "DefaultCasePayerScenario": "Commercial", **kw})
        return i

    def _appt(self, pid: str, ago: int, status: str, hour: int = 15, minute: int = 0, who: str = "Dr. Pat Example", **kw) -> str:
        i = self._id()
        self.data["GetAppointments"].append({"ID": i, "PatientID": pid, "StartDate": f"{self._ago(ago).isoformat()}T{hour:02d}:{minute:02d}:00.000Z", "ConfirmationStatus": status, "Type": "P",
                                             "ResourceName1": who, "ResourceTypeID1": "1", **kw})
        return i

    def _visit(self, pid: str, ago: int, status: str = "Completed", enc: str = "Approved", balance: float = 0, appt: str = "", lines: int = 2) -> None:
        e = self._id()
        for _ in range(lines):
            self.data["GetCharges"].append({"ID": self._id(), "EncounterID": e, "EncounterStatus": enc, "Status": status, "PatientID": pid, "AppointmentID": appt, "ServiceStartDate": self._ago(ago).strftime("%m/%d/%Y"),
                                            "PostingDate": self._ago(max(0, ago - 2)).strftime("%m/%d/%Y"), "TotalBalance": f"{balance / lines:.4f}", "TotalCharges": "90.0000"})

    def _fill(self) -> None:
        r, T = self.rng, TRUTH
        for i in range(120):                                           # ordinary days: seen, charged, paid
            ago = r.randint(4, 58)
            p = self._patient(ago)
            self._visit(p, ago, appt=self._appt(p, ago, "Check-out", 14 + i % 8, i % 4 * 15))
        for i in range(40):
            self._appt(self._patient(r.randint(61, 300)), -(i + 1), "Scheduled", 15)
        for _ in range(T["not_closed"]):
            self._appt(self._patient(200), r.randint(3, 40), r.choice(["Scheduled", "Confirmed", "Check-in"]))
        for st, k, more in (("No-show", "no_show", 1), ("Cancelled", "cancelled", 0)):
            for _ in range(T[k] - more):
                p, ago = self._patient(200), r.randint(5, 50)
                self._appt(p, ago, st)
            for _ in range(6):                                         # came back, or is booked again: not a problem
                p = self._patient(200)
                self._appt(p, 30, st)
                self._appt(p, -20, "Scheduled", 9, r.choice([5, 10, 20, 25, 35, 40, 50, 55]), who=f"Dr. {self._id()}")
        p = self._patient(200)                                         # one person who missed twice is one person
        self._appt(p, 45, "No-show")
        self._appt(p, 25, "No-show")
        for i in range(T["double_booked"]):
            for _ in range(2):
                self._appt(self._patient(200), -(i + 5), "Scheduled", 20, 45)
        self._appt("", 12, "Scheduled", Type="O")                      # a staff meeting: no patient
        for _ in range(T["no_charges"]):
            ago = r.randint(5, 50)
            self._appt(self._patient(ago), ago, "Check-out")
        for _ in range(3):                                             # charged, but the visit wasn't linked to the appointment
            p, ago = self._patient(20), 20
            self._appt(p, ago, "Check-out")
            self._visit(p, ago)
        for k, st, enc in (("not_approved", "Undefined", "Draft"), ("not_sent", "Ready", "Approved"), ("rejected", "Error-Rejection", "Approved"), ("denied", "Error – Denial", "Approved"), ("no_answer", "Error – No Response", "Approved")):
            for _ in range(T[k]):
                self._visit(self._patient(200), r.randint(8, 55), st, enc, 180)
        for _ in range(5):                                             # sent last week, still normal
            self._visit(self._patient(200), 6, "Pending", balance=180)
        for _ in range(T["balance_old"]):
            self._visit(self._patient(200), r.randint(65, 170), "Completed", balance=75)
        for _ in range(T["no_insurance"]):
            self._patient(r.randint(3, 50), PrimaryInsurancePolicyCompanyName="", DefaultCasePayerScenario="Commercial")
        for _ in range(4):
            self._patient(20, PrimaryInsurancePolicyCompanyName="", DefaultCasePayerScenario="Self Pay")
        for _ in range(T["no_phone"]):
            self._patient(r.randint(3, 50), MobilePhone="")
        for _ in range(T["duplicate"]):
            a = self._patient(150)
            first = next(x for x in self.data["GetPatients"] if x["ID"] == a)
            self._patient(100, PatientFullName=first["PatientFullName"].upper(), DOB=first["DOB"])
        for i in range(60):
            self.data["GetPayments"].append({"ID": self._id(), "PostDate": self._ago(r.randint(1, 170)).strftime("%m/%d/%Y"), "Amount": "90.0000", "Unapplied": "0.0000"})
        for _ in range(T["unapplied"]):
            self.data["GetPayments"].append({"ID": self._id(), "PostDate": self._ago(r.randint(10, 100)).strftime("%m/%d/%Y"), "Amount": "90.0000", "Unapplied": "40.0000"})

    # ── the service ──
    def _reply(self, op: str, rows: List[dict], error: str = "", **sec) -> bytes:
        s = {"Authenticated": "true", "Authorized": "true", "CustomerKeyValid": "true", "SecurityResult": "Success", "SecurityResultSuccess": "true", **sec}
        row = tebra.READS[op][0]
        body = "".join(f"<{row}>" + "".join(f"<{k}>{escape(v)}</{k}>" for k, v in sorted(x.items())) + f"</{row}>" for x in rows)
        return (f'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><{op}Response xmlns="{tebra.NS}"><{op}Result><ErrorResponse><ErrorMessage>{escape(error)}</ErrorMessage>'
                f"<IsError>{'true' if error else 'false'}</IsError></ErrorResponse><SecurityResponse>" + "".join(f"<{k}>{v}</{k}>" for k, v in s.items()) + f"</SecurityResponse><{LIST[op]}>{body}</{LIST[op]}></{op}Result></{op}Response></s:Body></s:Envelope>").encode()

    def post(self, op: str, body: str):
        if self.too_fast:
            self.too_fast -= 1
            return 429, b"Too many requests"
        req = ET.fromstring(body).find(f".//{NS}{op}/{NS}request")
        part = lambda n: [(c.tag.replace(NS, ""), c.text or "") for c in req.find(NS + n)]      # noqa: E731
        hdr, fields, filt = dict(part("RequestHeader")), [k for k, _ in part("Fields")], part("Filter")
        self.calls.append((op, dict(filt)))
        if hdr["CustomerKey"] != self.creds["customer_key"]:
            return 200, self._reply(op, [], CustomerKeyValid="false")
        if (hdr["User"], hdr["Password"]) != (self.creds["user"], self.creds["password"]):
            return 200, self._reply(op, [], Authenticated="false")
        if op in self.refuse:
            return 200, self._reply(op, [], Authorized="false", SecurityResult="Permission missing")
        names = [k for k, _ in filt]
        for got, allowed in ((names, FILTERS[op]), (fields, RETURNS[op])):
            if [k for k in allowed if k in got] != got:                # unknown, repeated or out of order: the real service skips or refuses it
                return 200, self._reply(op, [], f"Not in the WSDL's order, or not in the WSDL: {got}")
        f = dict(filt)
        for k, v in f.items():
            if "Date" in k and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                return 200, self._reply(op, [], f"{k} isn't YYYY-MM-DD")
        if op != "GetPractices" and f.get("PracticeName") != self.name:
            return 200, self._reply(op, [], "Practice not found")
        rows = self.data[op]
        if op in ON:
            a, b, col = ON[op]
            if a not in f or b not in f:
                return 200, self._reply(op, [], f"{a} and {b} go together")
            from clinic_program.tebra_look import _day
            inside = lambda v, x, y: (d := _day(v)) is not None and dt.date.fromisoformat(x) <= d <= dt.date.fromisoformat(y)      # noqa: E731
            rows = [x for x in rows if inside(x[col], f[a], f[b])]
            if op == "GetCharges":
                since, until = f.get("FromPostingDate") or self._ago(7).isoformat(), f.get("ToPostingDate") or self.today.isoformat()
                rows = [x for x in rows if inside(x["PostingDate"], since, until) and (x["EncounterStatus"] == "Approved" or f.get("IncludeUnapprovedCharges") == "true")]
        return 200, self._reply(op, [{k: x.get(k, "") for k in fields} for x in rows])
