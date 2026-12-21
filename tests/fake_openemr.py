"""A stand-in for OpenEMR's encounter and fee-sheet screens, for tests only: the same addresses, the same fee-sheet table
markup (Type / Code / Description / Modifiers ... headers; a billed line's Modifiers cell is text plus a hidden input),
a session cookie that holds the chosen patient and visit, and a sign-in redirect. Its clinic is clinic_program/openemr's
demo clinic, so the agent's jobs point at visits that exist here."""
import html
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from clinic_program import openemr


class FakeOpenEMR:
    def __init__(self, popup_visits=()):
        sent, _, to_fix, locked = openemr.demo_claims()
        fix = set(to_fix) - {locked}
        self.lines = {}                      # encounter -> list of dicts
        self.pid_of = {}
        for c in sent:
            v = openemr.visit_of(c["id"], c["payer"])
            billed = 0 if c["id"] in fix else 1
            self.pid_of[v["encounter"]] = v["pid"]
            self.lines[v["encounter"]] = [{"type": "CPT4", "code": code, "mod": ":".join(mods), "billed": billed, "text": openemr.DESC[code]}
                                          for code, mods, _, _ in c["lines"]]
        self.sessions = {}                   # cookie -> {"pid", "encounter"}
        self.popup_visits = set(popup_visits)
        self.saves = []

    def start(self):
        app = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _sess(self):
                c = self.headers.get("Cookie", "")
                sid = next((p.split("=", 1)[1] for p in c.split("; ") if p.startswith("OpenEMR=")), "")
                return sid, app.sessions.get(sid)

            def _send(self, body, code=200, headers=()):
                b = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                for k, v in headers:
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                u = urllib.parse.urlsplit(self.path)
                q = dict(urllib.parse.parse_qsl(u.query))
                if u.path == "/interface/login/login.php":
                    if q.get("auto") == "1":
                        sid = f"s{len(app.sessions) + 1}"
                        app.sessions[sid] = {"pid": 0, "encounter": 0}
                        return self._send("<h1>Signed in</h1>", headers=[("Set-Cookie", f"OpenEMR={sid}; Path=/")])
                    return self._send("<title>OpenEMR Login</title><form><input aria-label=Username></form>")
                sid, s = self._sess()
                if s is None:
                    return self._send("", 302, [("Location", "/interface/login/login.php?site=default")])
                if u.path == "/interface/patient_file/encounter/encounter_top.php":
                    if "set_encounter" in q:
                        s["encounter"] = int(q["set_encounter"])
                        s["pid"] = int(q.get("set_pid") or s["pid"])
                    return self._send(f"<title>Encounter</title><h2>Encounter {s['encounter']}</h2><iframe src='forms.php'></iframe>")
                if u.path == "/interface/patient_file/encounter/forms.php":
                    return self._send("<p>Encounter forms</p>")
                if u.path == "/interface/patient_file/encounter/load_form.php" and q.get("formname") == "fee_sheet":
                    return self._send(self._fee_sheet(s))
                return self._send("<p>Not found</p>", 404)

            def do_POST(self):
                sid, s = self._sess()
                n = int(self.headers.get("Content-Length") or 0)
                form = dict(urllib.parse.parse_qsl(self.rfile.read(n).decode()))
                if s is None:
                    return self._send("", 302, [("Location", "/interface/login/login.php?site=default")])
                lines = app.lines.get(s["encounter"], [])
                for i, l in enumerate(lines):
                    if not l["billed"] and f"bill[{i + 1}][mod]" in form:
                        l["mod"] = form[f"bill[{i + 1}][mod]"].strip()
                app.saves.append(s["encounter"])
                return self._send("<p>Saved. Redirecting...</p>")

            def _fee_sheet(self, s):
                enc = s["encounter"]
                rows = []
                for i, l in enumerate(app.lines.get(enc, []), 1):
                    hidden = (f"<input type='hidden' name='bill[{i}][code_type]' value='{l['type']}' />"
                              f"<input type='hidden' name='bill[{i}][code]' value='{l['code']}' />")
                    if l["billed"]:
                        mod = f"<td class='billcell'>{html.escape(l['mod'])}<input type='hidden' name='bill[{i}][mod]' value='{html.escape(l['mod'])}'></td>"
                    else:
                        mod = (f"<td class='billcell'><input type='text' class='form-control form-control-sm' name='bill[{i}][mod]' "
                               f"title='Multiple modifiers can be separated by colons or spaces, maximum of 4 (M1:M2:M3:M4)' "
                               f"value='{html.escape(l['mod'])}' size='2' onblur='this.value=this.value.toUpperCase()' /></td>")
                    rows.append(f"<tr><td class='billcell'>{l['type']}{hidden}</td><td class='billcell'>{l['code']}</td>"
                                f"<td class='billcell'>{html.escape(l['text'])}</td>{mod}<td class='billcell text-center'>1</td>"
                                f"<td class='billcell text-center'><input type='checkbox' name='bill[{i}][del]' /></td></tr>")
                popup = ("<div class='modal show' role='dialog' style='display:block;position:fixed;top:30%;left:30%;background:#fff;padding:20px'>"
                         "Patient balance alert</div>") if enc in app.popup_visits else ""
                return (f"<title>Fee Sheet</title><h3>Fee Sheet for visit {enc}</h3>{popup}"
                        f"<form method='post' action='/interface/patient_file/encounter/load_form.php?formname=fee_sheet'>"
                        f"<table><tr><th class='billcell'>Type</th><th class='billcell'>Code</th><th class='billcell'>Description</th>"
                        f"<th class='billcell'>Modifiers</th><th class='billcell text-center'>Qty</th><th class='billcell'>Delete</th></tr>"
                        f"{''.join(rows)}</table>"
                        f"<button type='submit' name='bn_save' class='btn btn-primary btn-save' value='Save'>Save</button>"
                        f"<button type='submit' name='bn_save_stay' class='btn btn-primary btn-save' value='Save Current'>Save Current</button></form>")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def stop(self):
        self.httpd.shutdown()
