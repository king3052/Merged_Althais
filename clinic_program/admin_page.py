"""Every clinic's observation, for Althais (shown in /admin, monitor_page.py). The one place where a clinic's signed BAA is confirmed (a real
clinic can't start being watched without it), and where someone at Althais sees a clinic that's stuck before the clinic calls."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, RedirectResponse

import agent_loop as al
from clinic_program import guide, observation, upkeep
from opsintel.api import _db

router = APIRouter()
NEXT = {"start": "hasn't chosen dates", "consent": "needs the clinic's signed consent", "baa": "waiting for you: confirm the signed BAA", "sites": "hasn't said which sites to watch",
        "people": "hasn't invited anyone", "watching": "ready: they can press Start watching"}


def clinics() -> list:
    out = []
    for org in upkeep.orgs():
        try:
            with al.tenant(org) as db:
                p = observation.current(db, org) or observation.latest(db, org)
                if p is None:
                    continue
                s = guide.state(db, org)
                db.commit()
                out.append({"org": org, "status": p.status, "test_mode": al.is_sandbox(org), "from": p.start_date, "to": p.end_date, "baa": bool(p.baa_confirmed), "consent": bool(p.consent_recorded_at),
                            "next": NEXT.get(s["next"], "") if p.status != "complete" else "", "steps": s["steps"], "joined": len(s["people"]), "invited": len(s["invited"]),
                            "active": sum(1 for x in s["people"] if x["state"] == "on"), "old": sum(1 for x in s["people"] if x["old"]),
                            "sites": [{"app": x["app"], "match": x["match"], "steps": x["steps"], "recognised": x["recognised"]} for x in s["sites"]]})
        except Exception as e:                       # noqa: BLE001  one clinic's trouble doesn't hide the others
            out.append({"org": org, "error": type(e).__name__})
    order = {"pending_consent": 0, "active": 1, "paused": 2, "complete": 3}
    return sorted(out, key=lambda c: (0 if "confirm the signed" in (c.get("next") or "") else 1, order.get(c.get("status"), 9), c["org"]))


@router.get("/api/admin/watching")
def api_list(request: Request):
    from auth import current_admin
    if not current_admin(request):
        return JSONResponse({"error": "Althais admins only."}, status_code=401)
    return JSONResponse({"clinics": clinics()}, headers={"Cache-Control": "no-store"})


@router.post("/api/admin/watching/baa")
async def api_baa(request: Request, db=Depends(_db)):
    from auth import current_admin, log_admin_action
    from opsintel.api import _body
    if not current_admin(request):
        return JSONResponse({"error": "Althais admins only."}, status_code=401)
    org = str((await _body(request)).get("org") or "")
    if org not in upkeep.orgs():
        return JSONResponse({"error": "No such clinic."}, status_code=404)
    try:
        with al.tenant(org) as t:
            observation.confirm_baa(t, org, "althais-admin")
    except observation.ProgramError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    log_admin_action(db, "program_baa", org, "signed BAA confirmed")
    return {"ok": True}


@router.get("/admin/watching")
def page():
    return RedirectResponse("/admin#overview", status_code=303)         # part of the admin console now; alerts still link here
