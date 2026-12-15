"""
pilot.py: is this clinic ready for its pilot? One page (/pilot, clinic admins) that checks the real state of every step
from a signed clinic to one using the MVP, and says who does each remaining step.

The steps, in order:
  Paperwork      the BAA with Althais signed; out of test mode (real files only after the BAA)
  Billing        the Clinic Setup checklist (team, two-step login, payment files, first report, deadlines...)
  Assessment     a Clinic Revenue Assessment built from the clinic's files
  Extension      the browser extension paired (claim checks and autofill)
  Autofill       the clinic's own record set; at least one page set up
  Task mining    observation switched on, a staff member's consent recorded, a browser paired, steps arriving
  Trials         optional: the clinic's own de-identified panel or studies
  Althais        the platform side: clearinghouse test account, the AI provider under the BAA

Nothing here changes anything: it reads counts and flags. Each step says what to do and links to where to do it.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy import func, select

from auth import _org_namespace, current_user, get_db

router = APIRouter()
HEADERS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}


def _step(section, key, title, done, how, owner="clinic", required=True, link=None, value=None):
    return {"section": section, "key": key, "title": title, "done": bool(done), "how": how, "owner": owner,
            "required": required, "link": link, "value": value}


def _safe(fn, default):
    try:
        return fn()
    except Exception:
        return default


def readiness(db, user) -> dict:
    import agent_loop as al
    import billing_activation as ba
    org = ba.org_of(user)                  # most features key the clinic by its name
    slug = _org_namespace(user)            # the extension and autofill key it by a slug
    steps: List[dict] = []

    # ── paperwork and billing: the Clinic Setup checklist ──
    import clinic_setup as cs
    cl = _safe(lambda: cs.checklist(db, org), [])
    baa = next((s for s in cl if s["key"] == "baa"), None)
    steps.append(_step("Paperwork", "baa", "BAA with Althais signed", baa and baa["done"],
                       (baa["how"].replace("record it below", "record it on Clinic Setup") if baa else "Record the signed BAA on Clinic Setup."),
                       link="/clinic-setup"))
    sandbox = _safe(lambda: al.is_sandbox(org), False)
    steps.append(_step("Paperwork", "live", "Out of test mode", not sandbox,
                       "In test mode: made-up data only, claims go to the sandbox. Althais switches the clinic to live once the BAA is signed."
                       if sandbox else "Live: real files are processed under the BAA.", owner="althais"))
    for s in cl:
        if s["key"] == "baa":
            continue
        steps.append(_step("Billing", s["key"], s["title"], s["done"], s["how"], required=s.get("required", True),
                           link=(s.get("link") or {}).get("href") or "/clinic-setup"))

    # ── assessment ──
    def _assess():
        import assessment
        al.scope(db, org)
        return db.scalar(select(func.count(assessment.RevenueAssessment.id)).where(assessment.RevenueAssessment.org_key == org,
                                                                                    assessment.RevenueAssessment.data_basis != "synthetic")) or 0
    n = _safe(_assess, 0)
    steps.append(_step("Assessment", "assessment", "Revenue Assessment built from the clinic's files", n,
                       f"{n} built." if n else "Upload 90 days of 835 and 837 files on the Assessment page (after the BAA).", link="/assessment",
                       value=n))

    # ── extension ──
    def _tokens():
        import extension_api
        return len(extension_api._doc(extension_api._row(db, slug)).get("tokens", []))
    t = _safe(_tokens, 0)
    steps.append(_step("Extension", "extension", "Browser extension paired", t,
                       f"{t} browser(s) paired." if t else "Install the Althais extension on the billing and front-desk browsers, then press "
                       "Connect This Browser on Connect EMR.", link="/v4/revenue/connect", value=t))

    # ── autofill ──
    def _af():
        import autofill
        al.scope(db, slug)
        rows = db.scalars(select(autofill.AutofillStore).where(autofill.AutofillStore.org_key == slug)).all()
        return sum(1 for r in rows if r.kind == "records"), sum(1 for r in rows if r.kind == "profile")
    recs, profs = _safe(_af, (0, 0))
    steps.append(_step("Autofill", "af_records", "The clinic's own records loaded", recs,
                       f"{recs} record set(s)." if recs else "Upload a spreadsheet of patients (after the BAA), or use the made-up set to practise.",
                       link="/autofill", value=recs))
    steps.append(_step("Autofill", "af_pages", "At least one page set up for autofill", profs,
                       f"{profs} page(s) set up." if profs else "On the EHR's registration screen, open the extension's Autofill and press Set up this page.",
                       link="/autofill", value=profs))

    # ── task mining ──
    def _obs():
        import observe as ob
        s = ob.settings(db, org)
        al.scope(db, org)
        staff = db.scalar(select(func.count(ob.ObsStaff.id)).where(ob.ObsStaff.org_key == org, ob.ObsStaff.revoked_at.is_(None))) or 0
        dev = db.scalar(select(func.count(ob.ObsDevice.id)).where(ob.ObsDevice.org_key == org, ob.ObsDevice.paired_at.isnot(None),
                                                                  ob.ObsDevice.revoked_at.is_(None))) or 0
        since = int((dt.datetime.utcnow() - dt.timedelta(days=7)).timestamp() * 1000)
        ev = db.scalar(select(func.count(ob.ObsEvent.id)).where(ob.ObsEvent.org_key == org, ob.ObsEvent.ts >= since)) or 0
        return bool(s.get("enabled")) and bool(s.get("domains")), staff, dev, ev
    on, staff, dev, ev = _safe(_obs, (False, 0, 0, 0))
    steps.append(_step("Task mining", "obs_on", "Observation switched on for the clinic's billing sites", on,
                       "On." if on else "On Workflow observation, list the billing sites (EHR, payer portals, clearinghouse) and switch it on.",
                       link="/observe"))
    steps.append(_step("Task mining", "obs_consent", "A staff member's consent recorded", staff,
                       f"{staff} staff member(s) consented." if staff else "Add each person who'll be observed, with the date they agreed.",
                       link="/observe", value=staff))
    steps.append(_step("Task mining", "obs_device", "A browser paired for observation", dev,
                       f"{dev} browser(s)." if dev else "Install the Observer extension on that person's browser and pair it.", link="/observe", value=dev))
    steps.append(_step("Task mining", "obs_data", "Steps arriving (last 7 days)", ev,
                       f"{ev:,} steps this week." if ev else "Nothing yet: steps appear once a paired person works in a listed site.",
                       link="/observe", value=ev))

    # ── trials (optional) ──
    def _tr():
        import trials_page as tp
        al.scope(db, org)
        rows = db.scalars(select(tp.TrialStore).where(tp.TrialStore.org_key == org)).all()
        return sum(1 for r in rows if r.kind == "patients"), sum(1 for r in rows if r.kind == "program")
    pan, progs = _safe(_tr, (0, 0))
    steps.append(_step("Trials", "trials", "The clinic's own panel or studies loaded", pan or progs,
                       f"{pan} panel(s), {progs} study(ies)." if (pan or progs) else
                       "Optional for the pilot: add a ClinicalTrials.gov study the clinic wants to recruit for, and a de-identified panel.",
                       required=False, link="/trials"))

    # ── Althais's side ──
    import ai_client
    steps.append(_step("Althais", "claimmd_test", "Clearinghouse test account connected", bool(os.environ.get("CLAIMMD_TEST_ACCOUNT_KEY")),
                       "Set." if os.environ.get("CLAIMMD_TEST_ACCOUNT_KEY") else "CLAIMMD_TEST_ACCOUNT_KEY in Secret Manager, attached to Cloud Run.",
                       owner="althais"))
    vertex = getattr(ai_client, "PROVIDER", "") == "vertex"
    steps.append(_step("Althais", "ai_baa", "AI runs on Google Cloud under the BAA", vertex,
                       "AI_PROVIDER=vertex (covered by the Google Cloud BAA; models must be GA, not preview)." if vertex else
                       "AI_PROVIDER isn't vertex: real notes and claims must not go to this provider.", owner="althais"))

    req = [s for s in steps if s["required"]]
    done = sum(1 for s in req if s["done"])
    return {"clinic": org, "steps": steps, "required": len(req), "done": done, "ready": done == len(req),
            "next": next((s for s in steps if s["required"] and not s["done"]), None)}


def _admin(request: Request, db, page=False):
    user = current_user(request, db)
    if not user:
        if page:
            return None, RedirectResponse("/login?next=/pilot", status_code=303)
        raise HTTPException(status_code=401, detail="Sign in first.")
    if (user.role or "") != "admin":
        if page:
            return None, HTMLResponse("Clinic admins only.", status_code=403)
        raise HTTPException(status_code=403, detail="Clinic admins only.")
    if not (user.organization or "").strip():
        raise HTTPException(status_code=400, detail="Add your clinic's name in Settings first.")
    return user, None


@router.get("/api/pilot")
def api_pilot(request: Request, db=Depends(get_db)):
    user, _ = _admin(request, db)
    return JSONResponse(readiness(db, user), headers=HEADERS)


@router.get("/pilot", response_class=HTMLResponse)
def pilot_page(request: Request, db=Depends(get_db)):
    user, bounce = _admin(request, db, page=True)
    if bounce:
        return bounce
    import html
    r = readiness(db, user)
    e = html.escape
    rows, last = [], None
    for s in r["steps"]:
        if s["section"] != last:
            rows.append(f"<h2>{e(s['section'])}</h2>")
            last = s["section"]
        who = {"clinic": "Clinic", "althais": "Althais"}[s["owner"]]
        link = f" <a href='{e(s['link'])}' target='_top'>Open</a>" if s.get("link") and not s["done"] else ""
        rows.append(f"<div class='step {'done' if s['done'] else 'todo'}'><span class=mark>{'✓' if s['done'] else '○'}</span>"
                    f"<div><b>{e(s['title'])}</b>{'' if s['required'] else ' <span class=opt>optional</span>'}"
                    f"<div class=how>{e(s['how'])}{link}</div></div><span class=who>{who}</span></div>")
    nxt = r["next"]
    banner = ("<div class='banner ok'>Ready for the pilot: every required step is done.</div>" if r["ready"] else
              f"<div class=banner><b>{r['done']} of {r['required']}</b> required steps done. Next: {e(nxt['title'])} ({'Althais' if nxt['owner'] == 'althais' else 'clinic'}).</div>")
    body = f"""<!DOCTYPE html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<meta name=robots content=noindex><title>Pilot readiness · Althais</title><style>
body{{margin:0;background:#eef1f4;color:#17202b;font:14px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}}
main{{max-width:820px;margin:0 auto;padding:22px}}h1{{font-size:20px;margin:0}}.sub{{color:#6b7785;font-size:13px;margin:2px 0 14px}}
h2{{font-size:13px;text-transform:none;color:#465363;margin:18px 0 6px}}
.banner{{background:#fff;border:1px solid #dfe4ea;border-radius:10px;padding:12px 14px}}.banner.ok{{background:#e7f4ec;border-color:#bfe3cd;color:#17784a}}
.step{{display:grid;grid-template-columns:24px 1fr auto;gap:8px;background:#fff;border:1px solid #dfe4ea;border-radius:10px;padding:10px 12px;margin:6px 0}}
.step.done{{opacity:.75}}.mark{{font-size:16px;color:#9aa5b1}}.done .mark{{color:#17784a}}.how{{font-size:12.5px;color:#465363}}
.who{{font-size:11.5px;color:#6b7785;background:#f4f6f9;border-radius:999px;padding:2px 8px;height:fit-content}}.opt{{font-size:11px;color:#6b7785}}
a{{color:#1d5bb8}}</style></head><body><main><h1>Pilot readiness</h1><div class=sub>{e(r['clinic'])}: every step from a signed
clinic to one using Althais day to day, checked live.</div>{banner}{''.join(rows)}</main></body></html>"""
    return HTMLResponse(body, headers=HEADERS)
