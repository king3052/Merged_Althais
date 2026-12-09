"""Synthetic billing sites for testing the Workflow Observer. Every patient here is made up.

One local server answers as several sites, by the Host header (Chrome maps *.test to 127.0.0.1 in the tests):

    ehr.test             an EHR: denial worklist, claim detail (with a single-page notes tab and an iframe)
    payer.test           a payer portal: claim status search and results
    clearinghouse.test   a clearinghouse: corrected claim form and resubmit
    other.test           a site NOT on the clinic's list, with the same kind of pages
    althais.test         a stand-in for Althais: records what the extension sends to /api/observe/ingest

The pages are deliberately hostile: fake names, MRNs, dates of birth, phone numbers, member IDs, claim numbers and
addresses sit in titles, URLs (path, query, fragment), headings, labels, aria-labels, button text, field names, values,
placeholders, data- attributes and an iframe. IDENTIFIERS lists every one, so a test can check none of them left the browser.
"""
from __future__ import annotations

import html
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PATIENTS = [
    # first, last, mrn, dob, member id, claim, phone, street, payer
    ("Jane", "Roe", "004512", "04/12/1961", "W123456789", "CLM-88123", "(555) 010-0142", "12 Elm St", "AETNA"),
    ("John", "Doe", "004513", "11/02/1975", "W223456781", "CLM-88124", "(555) 010-0143", "9 Oak Ave", "AETNA"),
    ("Maria", "Testpatient", "004514", "07/30/1988", "XJH771200341", "CLM-88125", "(555) 010-0144", "401 Pine Rd", "BCBS"),
    ("Ana-Lucia", "O'Neil", "004515", "01/05/1950", "MCR4471109A", "CLM-88126", "(555) 010-0145", "7 Birch Ln", "MEDICARE"),
    ("Nguyen", "Van An", "004516", "12/24/1992", "U882004417", "CLM-88127", "(555) 010-0146", "55 Cedar Ct", "UHC"),
    ("zoe", "adebayo", "004517", "03/03/2001", "W323456782", "CLM-88128", "(555) 010-0147", "18 Maple Dr", "AETNA"),
    ("Carlos", "de la Cruz", "004518", "09/09/1969", "CIG55012298", "CLM-88129", "(555) 010-0148", "3 Willow Way", "CIGNA"),
    ("Priya", "Raman", "004519", "06/15/1983", "W423456783", "CLM-88130", "(555) 010-0149", "62 Spruce St", "AETNA"),
    ("Tom", "Smith", "004520", "02/28/1945", "MCR5512218B", "CLM-88131", "(555) 010-0150", "88 Ash Blvd", "MEDICARE"),
    ("Lee", "Park", "004521", "10/10/1999", "BCX99001234", "CLM-88132", "(555) 010-0151", "14 Poplar Pl", "BCBS"),
]
SSN = "123-45-6789"


def identifiers():
    """Every made-up identifier on these pages, in each form it appears."""
    out = {SSN}
    for f, l, mrn, dob, mem, clm, ph, st, _ in PATIENTS:
        out |= {f"{f} {l}", f"{l}, {f}", f"{l.upper()}, {f.upper()}", f"{f}'s", l, mrn, f"MRN{mrn}", dob, dob.replace("/", "-"),
                mem, clm, clm.split("-")[1], ph, ph.replace("(", "").replace(") ", "-"), st}
    return sorted(out, key=len, reverse=True)


IDENTIFIERS = identifiers()
_by_claim = {p[5]: p for p in PATIENTS}
_by_member = {p[4]: p for p in PATIENTS}
e = html.escape


def page(title, body, script=""):
    return (f"<!doctype html><html><head><meta charset='utf-8'><title>{e(title)}</title></head>"
            f"<body><main>{body}</main><script>{script}</script></body></html>")


# ── ehr.test ───────────────────────────────────────────────────────────────────────────────────────────────────

def ehr_denials():
    rows = "".join(
        f"<tr data-patient='{e(f)} {e(l)}' data-mrn='{mrn}'><td><a href='/patients/{mrn}/claims/{clm}?patient={urllib.parse.quote(f + ' ' + l)}"
        f"#dob={dob}'>{e(l)}, {e(f)}</a></td><td>{dob}</td><td>MRN{mrn}</td><td>{clm}</td><td>{payer}</td><td>CO-97</td></tr>"
        for f, l, mrn, dob, mem, clm, ph, st, payer in PATIENTS)
    first = PATIENTS[0]
    return page(f"Denials – {first[1]}, {first[0]} and 9 others",
                f"<h1>Denial worklist</h1><input type='search' aria-label='Search' placeholder='e.g. {e(first[0])} {e(first[1])}'>"
                f"<button>Search</button><table><thead><tr><th>Patient</th><th>DOB</th><th>MRN</th><th>Claim</th><th>Payer</th>"
                f"<th>Reason</th></tr></thead><tbody>{rows}</tbody></table>")


def ehr_claim(mrn, clm, notes=False):
    p = _by_claim[clm]
    f, l, _, dob, mem, _, ph, st, payer = p
    body = (f"<div class='banner' data-patient='{e(f)} {e(l)}' data-dob='{dob}'><h1>{'Notes' if notes else f'Claim {clm} for {e(f)} {e(l)}'}</h1>"
            f"<p>{e(f)} {e(l)} · DOB {dob} · MRN{mrn} · {ph} · {e(st)} · SSN {SSN}</p></div>"
            f"<nav><a href='/patients/{mrn}/claims/{clm}' id='tab-claim'>Claim</a> <a href='/patients/{mrn}/claims/{clm}/notes' id='tab-notes'>Notes</a></nav>"
            f"<label for='mem-{mrn}'>Member ID</label><input id='mem-{mrn}' name='member_{mem}' value='{mem}' readonly>"
            f"<label for='dob-{mrn}'>Date of birth</label><input id='dob-{mrn}' name='dob' value='{dob}'>"
            f"<label for='nm-{mrn}'>{e(f)} {e(l)}</label><input id='nm-{mrn}' name='patient_name' value='{e(f)} {e(l)}'>"
            f"<button id='copy'>Copy member ID</button> <button id='check'>Check status</button> "
            f"<button id='chart'>Open {e(f)}'s chart</button> <button aria-label='Call {e(f)} {e(l)} at {ph}' id='call'>Call</button> "
            f"<button id='worked'>Mark as worked</button>"
            f"<form id='noteform' action='/patients/{mrn}/claims/{clm}/notes' method='get'>"
            f"<label for='note'>Notes for {e(f)} {e(l)}</label><textarea id='note' name='note' placeholder='Called {e(f)} on {dob}'></textarea>"
            f"<button type='submit'>Add note</button></form>"
            f"<iframe src='/chart-frame/{mrn}' title='Chart of {e(f)} {e(l)}' width='400' height='80'></iframe>")
    # the Notes tab is a single-page change: history.pushState, a new heading, no page load
    script = ("document.getElementById('tab-notes').onclick=function(ev){ev.preventDefault();history.pushState({},'',this.href);"
              "document.querySelector('h1').textContent='Notes';};"
              "document.getElementById('noteform').onsubmit=function(ev){ev.preventDefault();document.getElementById('note').value='';};")
    return page(f"{l}, {f} (MRN {mrn}) – {clm}", body, script)


def ehr_frame(mrn):
    p = next(x for x in PATIENTS if x[2] == mrn)
    return page(f"Chart {p[0]} {p[1]}", f"<h2>{e(p[0])} {e(p[1])}</h2><button>Open</button><p>{p[3]}</p>")


# ── payer.test ─────────────────────────────────────────────────────────────────────────────────────────────────

def payer_search():
    return page("Claim status – Provider portal",
                "<h1>Claim status</h1><form action='/claim-status/results' method='get'>"
                "<label for='member'>Member ID</label><input id='member' name='member'>"
                "<label for='dos'>Date of service</label><input id='dos' name='dos' type='date'>"
                "<button type='submit'>Search</button></form>")


def payer_results(q):
    mem = (q.get("member") or [""])[0]
    p = _by_member.get(mem)
    who = f"{p[1].upper()}, {p[0].upper()}" if p else "No match"
    return page(f"Results for {who}",
                f"<h1>Claim status results</h1><p>{e(who)} · {e(mem)} · {p[5] if p else ''} · Denied CO-97</p>"
                f"<a href='/claim-status'>Back</a>")


# ── clearinghouse.test ─────────────────────────────────────────────────────────────────────────────────────────

def ch_edit(clm):
    p = _by_claim[clm]
    return page(f"Edit {clm} – {p[0]} {p[1]}",
                f"<h1>Corrected claim</h1><form action='/claims/{clm}/resubmit' method='get'>"
                f"<label for='pn'>Patient name</label><input id='pn' name='pn' value='{e(p[0])} {e(p[1])}'>"
                f"<label for='mod'>Modifier</label><input id='mod' name='mod' placeholder='e.g. 25'>"
                f"<label for='freq'>Frequency code</label><select id='freq' name='freq'><option value='1'>1 Original</option>"
                f"<option value='7'>7 Replacement of {e(p[1])}'s claim</option></select>"
                f"<button type='submit'>Resubmit</button></form>")


def ch_done(clm):
    return page(f"{clm} resubmitted", f"<h1>Claim</h1><p>{clm} accepted for {e(_by_claim[clm][0])}</p><a href='/claims/{clm}/edit'>Edit</a>")


class Site(BaseHTTPRequestHandler):
    events: list = []
    lock = threading.Lock()

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        u = urllib.parse.urlsplit(self.path)
        parts = [urllib.parse.unquote(x) for x in u.path.split("/") if x]
        q = urllib.parse.parse_qs(u.query)
        try:
            if host in ("ehr.test", "other.test"):
                if parts == ["denials"]:
                    return self._send(200, ehr_denials())
                if len(parts) >= 4 and parts[0] == "patients" and parts[2] == "claims":
                    return self._send(200, ehr_claim(parts[1], parts[3], notes=len(parts) > 4))
                if parts[:1] == ["chart-frame"]:
                    return self._send(200, ehr_frame(parts[1]))
            if host == "payer.test":
                if parts == ["claim-status"]:
                    return self._send(200, payer_search())
                if parts == ["claim-status", "results"]:
                    return self._send(200, payer_results(q))
            if host == "clearinghouse.test":
                if len(parts) == 3 and parts[0] == "claims" and parts[2] == "edit":
                    return self._send(200, ch_edit(parts[1]))
                if len(parts) == 3 and parts[0] == "claims" and parts[2] == "resubmit":
                    return self._send(200, ch_done(parts[1]))
            if host == "althais.test" and parts == ["_events"]:
                with self.lock:
                    return self._send(200, json.dumps(self.events), "application/json")
        except (KeyError, StopIteration):
            pass
        self._send(404, page("Not found", "<h1>Not found</h1>"))

    def do_POST(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host == "althais.test" and self.path == "/api/observe/ingest":
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n).decode()
            with self.lock:
                Site.events.append({"auth": self.headers.get("Authorization", ""), "body": body})
            return self._send(200, '{"ok": true}', "application/json")
        self._send(404, "{}", "application/json")


def serve(port: int = 0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Site)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


if __name__ == "__main__":
    s = serve(8770)
    print("serving on 8770 (map *.test to 127.0.0.1)")
    threading.Event().wait()
