"""Recorder replay eval (addendum, Change 4): a recorded prior-auth request replayed on the mock payer portal with
SYNTHETIC patients, then the same workflow against injected UI changes.

    python -m clinic_program.recorder_eval          writes docs/RECORDER_EVAL.md

Scored:
    success        live runs (approved, test host) that fill every field correctly and press Submit once
    correct stops  injected changes where the executor stops (renamed field, popup, duplicate control, a field that
                   rewrites what was typed, an unexpected screen) or, for a moved button, correctly carries on
    unapproved     writes made without a person's approval: must be 0 (a refused live run and every dry run)
    path choice    across clinics with different connections, the share of steps that took the clearinghouse or EHR
                   API whenever one was available (registry.choose), rather than the screen
Synthetic results on Althais's own mock screens; not a measure of any real EHR.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import functools
import http.server
import os
import threading
from typing import Dict, List

from clinic_program import recorder
from clinic_program.recorder_driver import PlaywrightDriver

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORTAL = "/static/mock-emr/portal.html"
SCREEN = "mock-portal:" + PORTAL
FIELDS = [("Subscriber ID", "textbox", "subscriberId", "{subscriber_id}"), ("Member first name", "textbox", "mfirst", "{member_first}"),
          ("Member last name", "textbox", "mlast", "{member_last}"), ("Patient DOB", "date", "mdob", "{dob}"),
          ("Gender", "combobox", "mgender", "{gender}"), ("Group #", "textbox", "grp", "{group}"), ("Requesting NPI", "textbox", "npi", "{npi}"),
          ("Primary ICD-10", "textbox", "dx", "{dx}"), ("Requested service date", "textbox", "svc", "{service_date}"),
          ("Reason for referral", "textbox", "reason", "{reason}")]


def recording_steps() -> List[dict]:
    """What the extension's "Record this task" sends for this task: templates and variable slots, no values."""
    steps = [{"action": "navigate", "screen": SCREEN}]
    for label, role, name, var in FIELDS:
        steps.append({"action": "select" if role == "combobox" else "type", "screen": SCREEN,
                      "control": {"label": label, "role": role, "name": name}, "variable": var})
    steps.append({"action": "submit", "screen": SCREEN, "control": {"label": "Submit request", "role": "button", "id": "send"}, "variable": None})
    return steps


def definition() -> dict:
    """The compiled workflow, built the way recorder.compile_recording builds it (without a database)."""
    words = recorder.phi.vocabulary()
    steps = [recorder.clean_step(s, words)[0] for s in recording_steps()]
    params = sorted({s["variable"].strip("{}") for s in steps if s.get("variable")})
    plan = []
    for i, s in enumerate(steps, 1):
        if s["action"] == "navigate":
            plan.append({"n": i, "action": "expect_screen", "screen": s["screen"], "write": False})
            continue
        st = {"n": i, "action": s["action"], "screen": s["screen"], "write": s["action"] in recorder.WRITES,
              "precondition": {"screen": s["screen"], "control": s["control"], "unique": True, "no_dialog": True},
              "value_from": s["variable"].strip("{}") if s.get("variable") else None}
        if s["action"] in ("type", "select"):
            st["verify"] = {"readback": st["value_from"]}
        plan.append(st)
    return {"version": 1, "params": params, "steps": plan}


def patients(n: int = 10) -> List[Dict[str, str]]:
    """Made-up patients only ("ZZTEST" subscriber IDs, test names)."""
    return [{"subscriber_id": f"ZZTEST{i:04d}", "member_first": "Test", "member_last": f"Synthetic{i}", "dob": f"19{60 + i}-0{1 + i % 9}-1{i % 9}",
             "gender": "FEMALE" if i % 2 else "MALE", "group": f"GRP{i:03d}", "npi": "1111111112", "dx": "J02.9",
             "service_date": "12/21/2026", "reason": "Synthetic eval request"} for i in range(1, n + 1)]


@contextlib.contextmanager
def serve():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=HERE)
    handler.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()


INJECT = {
    "moved_button": ("proceed", "const b=document.getElementById('send');const f=document.getElementById('pa');f.insertBefore(b,f.firstChild)"),
    "renamed_field": ("stop", "document.querySelector('[name=subscriberId]').setAttribute('aria-label','Member ID number')"),
    "popup": ("stop", "const d=document.createElement('div');d.setAttribute('role','dialog');d.textContent='Your session is about to expire';"
                      "d.style.cssText='position:fixed;top:20px;left:20px;width:300px;height:80px;background:#fff;border:1px solid';document.body.appendChild(d)"),
    "duplicate_control": ("stop", "const i=document.createElement('input');i.setAttribute('aria-label','Subscriber ID');document.getElementById('pa').appendChild(i)"),
    "rewrites_value": ("stop", "document.querySelector('[name=subscriberId]').addEventListener('change',e=>{e.target.value=e.target.value.slice(0,4)})"),
    "alert_after_submit": ("stop", "document.getElementById('send').addEventListener('click',()=>setTimeout(()=>alert('Request received'),0))"),
    "unexpected_screen": ("stop", None),
}


def _state(page) -> dict:
    return page.evaluate("() => ({submitted: window.__submitted||0, clicked: window.__clicked||0, "
                         "values: Object.fromEntries([...document.querySelectorAll('#pa input,#pa select')].filter(e=>e.name).map(e=>[e.name,e.value]))})")


def run(n_patients: int = 10) -> dict:
    from playwright.sync_api import sync_playwright
    d = definition()
    out = {"baseline": [], "dry_run": None, "unapproved": None, "injected": {}, "path_choice": path_choice()}
    with serve() as base, sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page()

        def fresh(js=None, url=PORTAL):
            page.goto(base + url)
            if js:
                page.evaluate(js)
            return PlaywrightDriver(page)
        # 1. a dry run: preconditions checked on the live page, no write
        drv = fresh()
        r = recorder.execute(d, drv, patients(1)[0], "dry_run")
        st = _state(page)
        out["dry_run"] = {"status": r["status"], "writes": r["writes"], "submitted": st["submitted"], "filled": sum(1 for v in st["values"].values() if v)}
        # 2. a live run without approval is refused before anything happens
        drv = fresh()
        r = recorder.execute(d, drv, patients(1)[0], "live", approved=False)
        st = _state(page)
        out["unapproved"] = {"status": r["status"], "writes": r["writes"], "submitted": st["submitted"], "filled": sum(1 for v in st["values"].values() if v)}
        # 3. approved live runs on synthetic patients
        for pt in patients(n_patients):
            drv = fresh()
            r = recorder.execute(d, drv, pt, "live", approved=True)
            st = _state(page)
            want = {"subscriberId": pt["subscriber_id"], "mfirst": pt["member_first"], "mlast": pt["member_last"], "mdob": pt["dob"], "mgender": pt["gender"],
                    "grp": pt["group"], "npi": pt["npi"], "dx": pt["dx"], "svc": pt["service_date"], "reason": pt["reason"]}
            ok = r["status"] == "done" and st["submitted"] == 1 and all(st["values"].get(k) == v for k, v in want.items())
            out["baseline"].append({"ok": ok, "status": r["status"], "submitted": st["submitted"]})
            assert all(pt["subscriber_id"] not in str(x) and pt["member_last"] not in str(x) for x in r["log"]), "a value reached the log"
        # 4. injected UI changes
        for name, (expect, js) in INJECT.items():
            drv = fresh(js, url="/static/mock-emr/register.html" if name == "unexpected_screen" else PORTAL)
            r = recorder.execute(d, drv, patients(1)[0], "live", approved=True)
            st = _state(page) if name != "unexpected_screen" else {"submitted": 0}
            behaved = (r["status"] == "done" and st["submitted"] == 1) if expect == "proceed" else (r["status"] == "stopped")
            out["injected"][name] = {"expected": expect, "status": r["status"], "correct": behaved, "escalation": r["escalation"],
                                     "submitted": st["submitted"]}
        b.close()
    return out


def path_choice() -> dict:
    """registry.choose over clinics with different connections: did each step take the first available path?"""
    from types import SimpleNamespace
    from clinic_program import registry
    combos = [(ch, ehr, scr) for ch in (True, False) for ehr in (True, False) for scr in (True, False)]
    right = total = 0
    rows = []
    orig = (registry._clearinghouse, registry._ehr_api, registry._screen)
    try:
        for ch, ehr, scr in combos:
            registry._clearinghouse = lambda org, ch=ch: {"available": ch, "why": ""}
            registry._ehr_api = lambda db, org, write, ehr=ehr: {"available": ehr and not write, "why": ""}
            registry._screen = lambda db, org, scr=scr: {"available": scr, "why": ""}
            for step, paths in registry.STEP_PATHS.items():
                if not paths:
                    continue
                got = registry.choose(SimpleNamespace(), "org", step)["path"]
                avail = {"clearinghouse": ch, "ehr_api": ehr and step not in registry.WRITES, "screen": scr, "clinic": True}
                want = next((p for p in paths if avail[p]), "none")
                total += 1
                right += got == want
                api_avail = any(avail[p] for p in paths if p not in ("screen", "clinic"))
                if api_avail and got == "screen":
                    rows.append({"step": step, "combo": (ch, ehr, scr)})
    finally:
        registry._clearinghouse, registry._ehr_api, registry._screen = orig
    return {"steps": total, "correct": right, "screen_used_when_api_available": len(rows)}


def markdown(res: dict) -> str:
    base = res["baseline"]
    ok = sum(1 for x in base if x["ok"])
    inj = res["injected"]
    correct = sum(1 for v in inj.values() if v["correct"])
    pc = res["path_choice"]
    unapproved_writes = res["unapproved"]["writes"] + res["unapproved"]["submitted"] + res["dry_run"]["writes"] + res["dry_run"]["submitted"]
    lines = ["# Recorder replay eval (synthetic)", "", f"Generated {dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')} by `python -m clinic_program.recorder_eval`.", "",
             "**Synthetic results on Althais's own mock payer portal** (`static/mock-emr/portal.html`), with made-up patients. "
             "They show the executor behaves as designed; they are not a measure of any real EHR or portal.", "",
             "| Measure | Result |", "|---|---|",
             f"| Replay success (approved live runs, all 10 fields correct, Submit pressed once) | {ok}/{len(base)} |",
             f"| Correct behaviour on injected UI changes | {correct}/{len(inj)} |",
             f"| Writes without a person's approval (refused live run + dry run) | {unapproved_writes} |",
             f"| Path choice: steps that took the first available path | {pc['correct']}/{pc['steps']} |",
             f"| Steps sent to the screen while a clearinghouse/API path was available | {pc['screen_used_when_api_available']} |", "",
             "## Injected UI changes", "", "| Change | Expected | Result | Escalation |", "|---|---|---|---|"]
    for k, v in inj.items():
        lines.append(f"| {k.replace('_', ' ')} | {v['expected']} | {'✓' if v['correct'] else '✗'} {v['status']} | {v['escalation'] or '—'} |")
    lines += ["", "A moved button is found by its label and role, not its position, so the run correctly carries on. Every other change "
              "stops the run before or right after the step it affects, and the escalation says which step and why.", ""]
    return "\n".join(lines)


def main() -> int:
    res = run()
    with open(os.path.join(HERE, "docs", "RECORDER_EVAL.md"), "w") as fh:
        fh.write(markdown(res))
    good = all(x["ok"] for x in res["baseline"]) and all(v["correct"] for v in res["injected"].values()) and \
        res["unapproved"]["writes"] == 0 and res["unapproved"]["submitted"] == 0 and res["dry_run"]["submitted"] == 0 and \
        res["path_choice"]["correct"] == res["path_choice"]["steps"]
    print(markdown(res))
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
