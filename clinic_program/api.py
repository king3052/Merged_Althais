"""HTTP for the clinic program. Same roles as /ops: billers and admins read and decide findings; admins run the period,
dispatch, and manage the registry; an Althais platform admin confirms the BAA.

    GET  /api/program                              everything the two pages need
    POST /api/program/period                       admin {days, start_date}: start (pending consent) + day-1 assessment
    POST /api/program/period/consent               admin {signer, title, date, document}
    POST /api/program/period/{activate|pause|resume|complete}   admin
    POST /api/admin/program/baa                    Althais platform admin {org}: the clinic's BAA is signed
    PUT  /api/program/staff/{staff_ref}            admin {role}
    POST /api/program/discover                     biller: run discovery now
    GET  /api/program/findings?all=1               biller
    POST /api/program/findings/{id}/decide         biller {decision: confirmed|rejected, note}
    POST /api/program/findings/{id}/dispatch       admin
    PUT  /api/program/registry/{agent_id}          admin {status}
    POST /api/program/engineering/{id}             admin {status, note}
    POST /api/program/demo                         admin, test-mode clinics only: a synthetic clinic with injected problems
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select

import agent_loop as al
from clinic_program import dispatch, findings, observation, registry
from clinic_program.models import PhiRejection, WorkflowEvent
from opsintel.api import _body, _db, _who

router = APIRouter()


def _err(e: Exception, code: int = 400):
    return JSONResponse({"error": str(e)}, status_code=code)


@router.get("/api/program")
def state(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    from auth import ROLE_LEVELS
    admin = ROLE_LEVELS.get(u.role or "viewer", 0) >= ROLE_LEVELS["admin"]
    p = observation.current(db, org) or observation.latest(db, org)
    n_events = db.scalar(select(func.count(WorkflowEvent.id)).where(WorkflowEvent.org_key == org)) or 0
    refused = db.scalar(select(func.coalesce(func.sum(PhiRejection.count), 0)).where(PhiRejection.org_key == org)) or 0
    staff = []
    if admin:
        roles = observation.roles(db, org)
        staff = [dict(s, role=roles.get(s["staff_ref"], "unknown"))
                 for s in observation.staff_refs_for_clinic_observer(db, org) + observation.staff_refs_for_ops_observer(db, org)]
        known = {s["staff_ref"] for s in staff}
        staff += [{"staff_ref": ref, "name": "", "source": "role_only", "role": role} for ref, role in sorted(roles.items()) if ref not in known]
    out = {"admin": admin, "period": observation.view(p), "recording": observation.is_recording(p), "events": n_events,
           "refused": int(refused), "staff": staff, "findings": findings.ranked(db, org),
           "registry": [registry.view(db, org, r) for r in registry.entries(db, org)], **dispatch.view(db, org)}
    db.commit()
    return out


@router.post("/api/program/period")
async def start(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    b = await _body(request)
    try:
        p = observation.start(db, org, u.email, int(b.get("days") or observation.DEFAULT_DAYS), b.get("start_date") or None)
    except (observation.ProgramError, ValueError) as e:
        return _err(e)
    return {"period": observation.view(p)}


@router.post("/api/program/period/consent")
async def consent(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    b = await _body(request)
    try:
        p = observation.record_consent(db, org, u.email, b.get("signer"), b.get("title"), b.get("date"), b.get("document"))
    except observation.ProgramError as e:
        return _err(e)
    return {"period": observation.view(p)}


@router.post("/api/program/period/assessment")
def assessment(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    try:
        p = observation.rerun_day1(db, org, u.email)
    except observation.ProgramError as e:
        return _err(e)
    return {"period": observation.view(p)}


@router.post("/api/program/period/{action}")
def period_action(action: str, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    try:
        p = observation.set_status(db, org, u.email, action)
    except observation.ProgramError as e:
        return _err(e)
    return {"period": observation.view(p)}


@router.post("/api/admin/program/baa")
async def baa(request: Request, db=Depends(_db)):
    from auth import current_admin
    if not current_admin(request):
        return _err(PermissionError("Althais platform admins only."), 401)
    b = await _body(request)
    org = str(b.get("org") or "")
    if not org:
        return _err(ValueError("Which clinic (org key)?"))
    al.scope(db, org)
    try:
        p = observation.confirm_baa(db, org, "althais-admin")
    except observation.ProgramError as e:
        return _err(e)
    return {"period": observation.view(p)}


@router.put("/api/program/staff/{staff_ref}")
async def staff_role(staff_ref: str, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    b = await _body(request)
    known = {s["staff_ref"] for s in observation.staff_refs_for_clinic_observer(db, org) + observation.staff_refs_for_ops_observer(db, org)}
    known |= set(observation.roles(db, org))
    if staff_ref not in known:
        return _err(ValueError("Unknown staff reference."), 404)
    try:
        observation.set_role(db, org, u.email, staff_ref, str(b.get("role") or ""))
    except observation.ProgramError as e:
        return _err(e)
    return {"ok": True}


@router.post("/api/program/discover")
def discover_now(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    return findings.run_discovery(db, org, u.email)


@router.get("/api/program/findings")
def list_findings(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    return {"findings": findings.ranked(db, org, include_closed=request.query_params.get("all") == "1")}


@router.post("/api/program/findings/{fid}/decide")
async def decide(fid: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    b = await _body(request)
    try:
        f = findings.decide(db, org, fid, u.email, str(b.get("decision") or ""), str(b.get("note") or ""))
    except findings.FindingError as e:
        return _err(e)
    return {"finding": findings.view(f)}


@router.post("/api/program/findings/{fid}/dispatch")
def do_dispatch(fid: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    try:
        d = dispatch.dispatch(db, org, fid, u.email)
    except (dispatch.DispatchError, findings.FindingError) as e:
        return _err(e)
    return {"dispatch": {"id": d.id, "mode": d.mode, "agent_id": d.agent_id, "engineering_case": d.engineering_case_id}}


@router.put("/api/program/registry/{agent_id}")
async def registry_status(agent_id: str, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    b = await _body(request)
    try:
        r = registry.set_status(db, org, agent_id, str(b.get("status") or ""), u.email)
        db.commit()
    except ValueError as e:
        return _err(e)
    return {"agent": registry.view(db, org, r)}


@router.post("/api/program/engineering/{cid}")
async def engineering(cid: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    b = await _body(request)
    try:
        c = dispatch.move_case(db, org, cid, str(b.get("status") or ""), u.email, str(b.get("note") or ""))
    except dispatch.DispatchError as e:
        return _err(e)
    return {"case": {"id": c.id, "status": c.status}}


@router.post("/api/program/demo")
def demo(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    if not al.is_sandbox(org):
        return _err(PermissionError("The synthetic clinic loads only into a test-mode clinic."), 403)
    from clinic_program import synthetic
    return synthetic.load_into(db, org, u.email)
