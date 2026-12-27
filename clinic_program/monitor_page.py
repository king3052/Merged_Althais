"""What Althais needs to see across every clinic (the admin console, /admin): who is stuck, what a clinic asked us to fix, what an
agent failed at, and whether the add-on can read a clinic's screens.

    GET  /api/admin/monitor            every clinic in one answer, plus the open requests and what needs a person here
    POST /api/admin/monitor/request    {org, id, status, note}: move a clinic's request along (dispatch.move_case)

Counts, statuses, titles and reasons only. Titles name tasks, not people; reasons go through agent_status's patient check."""
from __future__ import annotations

import datetime as dt
import json
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

import agent_loop as al
from clinic_program import admin_page, agent_status, dispatch, guide, observation, upkeep
from clinic_program.models import EngineeringCase, ProgramFinding, WorkflowEvent
from opsintel import models as m
from opsintel.api import _body, _db

router = APIRouter()
_CACHE: dict = {}
KEEP_S = 8                       # several founders with the page open shouldn't read every clinic every few seconds


def clinic(db, org: str) -> dict:
    p = observation.current(db, org) or observation.latest(db, org)
    s, st = guide.state(db, org), agent_status.view(db, org)
    F = ProgramFinding
    by = dict(db.execute(select(F.status, func.count(F.id)).where(F.org_key == org).group_by(F.status)).all())
    top = list(db.scalars(select(F).where(F.org_key == org, F.status.in_(("proposed", "confirmed", "dispatched", "resolved")))
                          .order_by(F.estimated_hours_per_month.desc()).limit(5)))
    hours = db.scalar(select(func.coalesce(func.sum(F.estimated_hours_per_month), 0)).where(F.org_key == org, F.status.in_(("confirmed", "dispatched")))) or 0
    since = int((dt.datetime.utcnow() - dt.timedelta(days=1)).replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
    day = db.scalar(select(func.count(WorkflowEvent.id)).where(WorkflowEvent.org_key == org, WorkflowEvent.ts >= since)) or 0
    last = db.scalar(select(func.max(WorkflowEvent.ts)).where(WorkflowEvent.org_key == org))
    cases = [{"id": c.id, "org": org, "title": json.loads(c.summary or "{}").get("title") or c.finding_type.replace("_", " "), "hours": json.loads(c.summary or "{}").get("hours_month"),
              "fix": json.loads(c.summary or "{}").get("suggested_fix") or "", "status": c.status, "at": c.created_at.isoformat() + "Z", "updated": c.updated_at.isoformat() + "Z",
              "next": sorted(dispatch.CASE_FLOW.get(c.status, ()), key=("building", "testing", "approved", "declined").index),
              "notes": [n.get("note", "") for n in json.loads(c.notes or "[]")][-3:]}
             for c in db.scalars(select(EngineeringCase).where(EngineeringCase.org_key == org).order_by(EngineeringCase.id.desc()))]
    failed_jobs = db.scalar(select(func.count(m.OpsJob.id)).where(m.OpsJob.org_key == org, m.OpsJob.status == "failed",
                                                                  m.OpsJob.finished_at >= m.now() - dt.timedelta(days=7))) or 0
    import monitor
    claims = db.scalar(select(monitor.PaymentFile.id).where(monitor.PaymentFile.org_key == org).limit(1)) is not None
    setting_up = p is not None and p.status == "pending_consent"
    nxt = "" if not setting_up else admin_page.NEXT.get(s["next"], "")
    return {"org": org, "test": al.is_sandbox(org), "status": p.status if p else "", "from": p.start_date if p else "", "to": p.end_date if p else "", "progress": s["progress"],
            "baa": bool(p and p.baa_confirmed), "consent": bool(p and p.consent_recorded_at), "next": nxt, "next_key": s["next"] if setting_up else "",
            "people": [{"role": x["role"], "state": x["state"], "old": x["old"]} for x in s["people"]], "invited": len(s["invited"]),
            "steps": s["steps"], "steps_day": day, "last_step": dt.datetime.utcfromtimestamp(last / 1000).isoformat() + "Z" if last else None,
            "sites": [{"app": x["app"], "match": x["match"], "steps": x["steps"], "recognised": x["recognised"]} for x in s["sites"]],
            "findings": {"new": by.get("proposed", 0), "confirmed": by.get("confirmed", 0) + by.get("dispatched", 0), "resolved": by.get("resolved", 0), "rejected": by.get("rejected", 0)},
            "hours": round(float(hours), 1), "top": [{"title": f.title, "hours": f.estimated_hours_per_month, "status": f.status} for f in top],
            "agents": [dict(a, hidden=a["tone"] == "revenue" and not claims and a["state"] == "watching") for a in st["agents"]],
            "roles": st["roles"], "names": st["names"], "requests": cases, "failed_jobs": failed_jobs}


def attention(c: dict) -> list:
    """What someone at Althais should do about this clinic, most pressing first."""
    if c.get("error"):
        return [{"level": "bad", "text": "Couldn't be read", "sub": c["error"], "tab": "clinics"}]
    out, test = [], c["test"]
    add = lambda level, text, sub="", tab="clinics": out.append({"level": level, "text": text, "sub": sub, "tab": tab})  # noqa: E731
    if c["next_key"] == "baa" and not test:
        add("bad", "Waiting for you to confirm its signed BAA", "It can't start being watched until you do.")
    n = sum(r["status"] == "open" for r in c["requests"])
    if n and not test:
        add("bad", f"Asked us to fix {n} thing{'s' if n != 1 else ''}", next(r["title"] for r in c["requests"] if r["status"] == "open"), "requests")
    for a in c["agents"]:
        if a["rank"] == "failed":
            add("bad", f"{a['name']} failed", a["error"] or a["text"])
    if c["failed_jobs"]:
        add("bad", f"{c['failed_jobs']} background job{'s' if c['failed_jobs'] != 1 else ''} failed this week")
    if c["status"] == "active":
        for s in c["sites"]:
            if s["recognised"] is not None and s["recognised"] < .5:
                add("warn", f"Only {round(s['recognised'] * 100)}% of {s['app']}'s screens are recognised", "Its screen names need adding (opsintel/observe.py, HC_SCREENS).")
        if not test and not c["steps_day"] and dt.datetime.utcnow().weekday() < 5 and (c["progress"] or {}).get("day", 0) > 1:
            add("warn", "Nothing recorded in the last day", "Check that people have the add-on on.")
        quiet = sum(x["state"] == "quiet" for x in c["people"])
        if quiet:
            add("warn", f"{quiet} of {len(c['people'])} people not seen for 2 days")
    old = sum(x["old"] for x in c["people"])
    if old:
        add("warn", f"{old} using an old add-on")
    if c["next"] and c["next_key"] != "baa" and not test:
        add("info", f"Setting up: {c['next']}")
    return out


def everything() -> dict:
    out = []
    for org in upkeep.orgs():
        if org.startswith("user:"):
            continue
        try:
            with al.tenant(org) as db:
                out.append(clinic(db, org))
                db.commit()
        except Exception as e:                       # noqa: BLE001  one clinic's trouble doesn't hide the others
            out.append({"org": org, "test": al.is_sandbox(org), "error": type(e).__name__})
    for c in out:
        c["attention"] = attention(c)
    level = {"bad": 0, "warn": 1, "info": 2}
    import tenancy
    sep = tenancy.status()
    ours = [] if sep["ok"] is not False else [{"org": "Every clinic", "test": False, "level": "bad", "tab": "clinics", "sub": sep["why"],
                                              "text": "Clinics aren't kept separate in the database, so real clinics are locked"}]
    ours += [{"org": o, "test": False, "level": "bad", "tab": "clinics", "text": "Locked: its name is too close to another clinic's",
              "sub": f"It would share records with {first}. Rename it to unlock it."} for o, first in sorted(sep["locked"].items())]
    need = ours + sorted(({"org": c["org"], "test": c["test"], **a} for c in out for a in c["attention"]), key=lambda a: (a["test"], level[a["level"]], a["org"]))
    out.sort(key=lambda c: (c["test"], {"active": 0, "pending_consent": 1, "paused": 2, "complete": 3}.get(c.get("status"), 4), c["org"].lower()))
    return {"clinics": out, "attention": need, "separation": sep, "at": dt.datetime.utcnow().isoformat() + "Z"}


def _admin(request: Request):
    from auth import current_admin
    return None if current_admin(request) else JSONResponse({"error": "Althais admins only."}, status_code=401)


@router.get("/api/admin/monitor")
def api_monitor(request: Request):
    bad = _admin(request)
    if bad:
        return bad
    now = time.time()
    if not _CACHE or now - _CACHE["t"] > KEEP_S or request.query_params.get("fresh"):
        _CACHE.update(t=now, d=everything())
    return JSONResponse(_CACHE["d"], headers={"Cache-Control": "no-store"})


@router.post("/api/admin/monitor/request")
async def api_request(request: Request, db=Depends(_db)):
    from auth import log_admin_action
    bad = _admin(request)
    if bad:
        return bad
    b = await _body(request)
    org, status = str(b.get("org") or ""), str(b.get("status") or "")
    if org not in upkeep.orgs():
        return JSONResponse({"error": "No such clinic."}, status_code=404)
    try:
        with al.tenant(org) as t:
            dispatch.move_case(t, org, int(b.get("id") or 0), status, "althais-admin", str(b.get("note") or "")[:300])
            t.commit()
    except (ValueError, TypeError) as e:                 # DispatchError is a ValueError: the message says which step is allowed
        return JSONResponse({"error": str(e)}, status_code=400)
    _CACHE.clear()
    log_admin_action(db, "clinic_request", org, f"request {b.get('id')}: {status}")
    return {"ok": True}
