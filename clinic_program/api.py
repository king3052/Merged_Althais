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
from clinic_program import discover, dispatch, findings, observation, registry
from clinic_program.models import PhiRejection, WorkflowEvent
from opsintel.api import _body, _db, _who

router = APIRouter()


def _err(e: Exception, code: int = 400):
    return JSONResponse({"error": str(e)}, status_code=code)


def _has_claims(db, org: str) -> bool:
    """Whether this clinic has given Althais claim or payment files: without them, billing agents and prices stay out of the way."""
    import monitor
    return db.scalar(select(monitor.PaymentFile.id).where(monitor.PaymentFile.org_key == org).limit(1)) is not None


# ── setting a clinic up, one step after another (guide.py) ──────────────────────────────────────────────────────────

@router.get("/api/program/setup")
def setup_state(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    from clinic_program import guide
    out = guide.state(db, org)
    db.commit()
    return out


@router.post("/api/program/setup/people")
async def setup_people(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    from clinic_program import guide
    b = await _body(request)
    ppl = b.get("people")
    try:
        got = guide.add_people(db, org, u.email, ppl if isinstance(ppl, list) else [], _portal(request), u.organization or "")
    except guide.GuideError as e:
        return _err(e)
    return JSONResponse({"people": got}, headers={"Cache-Control": "no-store"})


@router.post("/api/program/setup/sites")
async def setup_sites(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    from clinic_program import guide
    from opsintel import observe as oob
    b = await _body(request)
    s = b.get("sites")
    try:
        return {"sites": guide.set_sites(db, org, u.email, s if isinstance(s, list) else [])}
    except (guide.GuideError, oob.PolicyError) as e:
        db.rollback()
        return _err(e)


@router.get("/api/program/map")
def task_map(request: Request, db=Depends(_db)):
    """The discovery agent's map: the tasks it saw, how often, how long, on which screens. Counts only, no people."""
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    from clinic_program import taskmap
    return taskmap.for_org(db, org)


@router.get("/api/agents/status")
def agents_status(request: Request, db=Depends(_db)):
    """What each built agent is doing now, for the orbs (agent_status.py). Billing agents are marked hidden until the
    clinic has given claim files, as everywhere else in the console."""
    u, org, bad = _who(request, db, "viewer")
    if bad:
        return bad
    from auth import ROLE_LEVELS
    from clinic_program import agent_status, home
    out = agent_status.view(db, org)
    if ROLE_LEVELS.get(u.role or "viewer", 0) < ROLE_LEVELS["biller"]:
        db.commit()
        return JSONResponse(home.staff_agents(out), headers={"Cache-Control": "no-store"})
    claims = _has_claims(db, org)
    for a in out["agents"]:
        a["hidden"] = a["tone"] == "revenue" and not claims and a["state"] == "watching"
    db.commit()
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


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
    out = {"admin": admin, "test_mode": al.is_sandbox(org), "period": observation.view(p), "recording": observation.is_recording(p), "events": n_events,
           "refused": int(refused), "staff": staff, "findings": findings.ranked(db, org),
           "has_claims": _has_claims(db, org),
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
    if not al.is_sandbox(org):                           # Althais builds the fix, so Althais says how far it is (/admin, Requests)
        return JSONResponse({"error": "Althais updates this as the fix is built."}, status_code=403)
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
    import monitor
    from sqlalchemy import select as _sel
    dataset = request.query_params.get("dataset", "")
    if dataset in ("office", "full") and db.scalar(_sel(WorkflowEvent.id).where(WorkflowEvent.org_key == org, WorkflowEvent.source == "synthetic").limit(1)):
        return _err(ValueError("This clinic already has demo data. Make a new test clinic for a clean demo."), 409)
    if db.scalar(_sel(monitor.PaymentFile.id).where(monitor.PaymentFile.org_key == org).limit(1)):
        # a second load adds a second set of claims with the same claim numbers: the findings and the visits an EHR fix opens stop matching
        return _err(ValueError("This clinic already has claim data. Make a new test clinic for a clean demo."), 409)
    out = synthetic.load_into(db, org, u.email, dataset=dataset)
    if dataset in ("openemr", "office", "full"):      # the extension watches the local OpenEMR as this clinic's EHR
        from opsintel import observe as oob
        pol = oob.policy(db, org)
        want = [{"match": "localhost:8300", "app": "openemr"}]
        host = _portal(request).split("://", 1)[1]
        if dataset == "office":              # and Althais's own made-up payer portal, for the insurance check
            want.append({"match": host + PORTAL_PATH, "app": "payer-portal"})
        if dataset == "full":                # and the other made-up systems a clinic works in, each a page on Althais's own address
            from clinic_program import full_clinic
            want += [{"match": host + path, "app": app} for app, path in full_clinic.SITES.items() if path]
        sites = [s for s in oob.sites_of(pol) if s.get("match") not in {w["match"] for w in want}]
        oob.update_policy(db, org, {"sites": sites + want}, u.email)
        db.commit()
        out["ehr"] = "OpenEMR at http://localhost:8300 (approved site for the extension)"
    return out


PORTAL_PATH = "/static/mock-emr"


def _portal(request: Request) -> str:
    """Althais's own address as the browser sees it: the made-up payer portal is a page on it, never anyone else's site."""
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip().lower()
    scheme = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
    return f"{'https' if scheme == 'https' else 'http'}://{host}"


# ── the recorder (addendum, Change 2) ──────────────────────────────────────────────────────────────────────────

@router.post("/api/program/recordings")
async def recording_upload(request: Request, db=Depends(_db)):
    """From the Ops Observer extension ("Record this task"), with the browser's device token. Templates only: a step
    that carries anything else (a value) refuses the whole recording."""
    from clinic_program import recorder
    from opsintel.observe_api import _device
    org, e, bad = _device(db, request.headers.get("authorization", ""))
    if bad:
        return bad
    if e.status != "active":
        return _err(PermissionError("This browser is paused."), 403)
    b = await _body(request)
    try:
        r = recorder.save(db, org, str(b.get("name") or ""), str(b.get("host") or ""), observation._ref(org, "ops", e.pid), b.get("steps"),
                          request_id=int(b.get("request_id") or 0))
    except recorder.RecorderError as x:
        return _err(x)
    return {"recording": recorder.view(r)}


@router.get("/api/program/recordings")
def recordings(request: Request, db=Depends(_db)):
    from clinic_program import recorder
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    rows = db.scalars(select(recorder.Recording).where(recorder.Recording.org_key == org).order_by(recorder.Recording.id.desc()).limit(100))
    runs = db.scalars(select(recorder.WorkflowRun).where(recorder.WorkflowRun.org_key == org).order_by(recorder.WorkflowRun.id.desc()).limit(50))
    reqs = db.scalars(select(recorder.RecordRequest).where(recorder.RecordRequest.org_key == org).order_by(recorder.RecordRequest.id.desc()).limit(50))
    return {"requests": [recorder.request_view(q) for q in reqs], "recordings": [recorder.view(r) for r in rows],
            "runs": [{"id": w.id, "recording_id": w.recording_id, "mode": w.mode, "status": w.status, "approved_by": w.approved_by,
                      "escalation": w.escalation, "at": w.created_at.isoformat() + "Z"} for w in runs]}


@router.post("/api/program/recordings/{rid}/compile")
def recording_compile(rid: int, request: Request, db=Depends(_db)):
    from clinic_program import recorder
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    try:
        r = recorder.compile_recording(db, org, rid, u.email)
    except recorder.RecorderError as x:
        return _err(x)
    return {"recording": recorder.view(r), "definition": __import__("json").loads(r.definition)}


@router.post("/api/program/vendor-permissions")
async def vendor_permission(request: Request, db=Depends(_db)):
    """Admin: record the written permission a restricted vendor (Epic...) gave for automated access at this clinic."""
    from clinic_program import recorder
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    b = await _body(request)
    try:
        recorder.record_permission(db, org, str(b.get("vendor") or ""), str(b.get("document") or ""), u.email)
    except recorder.RecorderError as x:
        return _err(x)
    return {"ok": True}


# ── value-based care (addendum, Change 3) ──────────────────────────────────────────────────────────────────────

def _phi_ok(db, org) -> bool:
    """Patient data only in a test-mode clinic (synthetic) or once Althais has confirmed the clinic's signed BAA."""
    if al.is_sandbox(org):
        return True
    p = observation.latest(db, org)
    return bool(p and p.baa_confirmed)


@router.get("/api/program/vbc")
def vbc_state(request: Request, db=Depends(_db)):
    from clinic_program import vbc
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    rows = db.scalars(select(vbc.VbcSuggestion).where(vbc.VbcSuggestion.org_key == org)
                      .order_by((vbc.VbcSuggestion.status != "pending"), vbc.VbcSuggestion.id.desc()).limit(200))
    return {"suggestions": [vbc.view(s) for s in rows], "acceptance": vbc.acceptance(db, org), "mapping_note": vbc.MAPPING_NOTE,
            "measures": vbc.MEASURES, "phi_allowed": _phi_ok(db, org), "test_mode": al.is_sandbox(org)}


@router.post("/api/program/vbc/visits")
async def vbc_visits(request: Request, db=Depends(_db)):
    """Visit notes in (JSON: {"visits": [{"patient_id","visit_id","note","coded":[icd10]}]}), suggestions stored."""
    from clinic_program import vbc
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    if not _phi_ok(db, org):
        return _err(PermissionError("No patient data until Althais confirms the clinic's signed BAA."), 403)
    b = await _body(request)
    visits = [v for v in (b.get("visits") or []) if isinstance(v, dict) and v.get("note") and v.get("visit_id") and v.get("patient_id")]
    if not visits or len(visits) > 500:
        return _err(ValueError("Send 1 to 500 visits, each with patient_id, visit_id and note."))
    return vbc.review_visits(db, org, visits, synthetic=al.is_sandbox(org))


@router.post("/api/program/vbc/demo")
def vbc_demo(request: Request, db=Depends(_db)):
    from clinic_program import vbc, vbc_eval
    import random
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    if not al.is_sandbox(org):
        return _err(PermissionError("Synthetic charts load only into a test-mode clinic."), 403)
    rng = random.Random()
    return vbc.review_visits(db, org, [vbc_eval.visit(rng, i) for i in range(40)], synthetic=True)


@router.post("/api/program/vbc/{sid}/decide")
async def vbc_decide(sid: int, request: Request, db=Depends(_db)):
    from clinic_program import vbc
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    b = await _body(request)
    try:
        s = vbc.decide(db, org, sid, str(b.get("decision") or ""), u.email, str(b.get("reason") or ""))
    except vbc.VbcError as x:
        return _err(x)
    return {"suggestion": vbc.view(s)}


@router.post("/api/program/vbc/gaps.csv")
async def vbc_gaps(request: Request, db=Depends(_db)):
    """Structured facts per patient in (JSON {"patients": [...]}, see vbc.gaps_for), the open-gap CSV out. In a
    test-mode clinic with no body, a synthetic panel."""
    from fastapi.responses import Response
    from clinic_program import vbc, vbc_eval
    import random
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    if not _phi_ok(db, org):
        return _err(PermissionError("No patient data until Althais confirms the clinic's signed BAA."), 403)
    b = await _body(request)
    pats = [p for p in (b.get("patients") or []) if isinstance(p, dict) and p.get("patient_id")]
    if not pats:
        if not al.is_sandbox(org):
            return _err(ValueError("Send patients."))
        rng = random.Random()
        pats = [vbc_eval.patient(rng, i) for i in range(60)]
    al.audit(db, org, u.email, "vbc_gaps_export", detail=f"{len(pats)} patients")
    db.commit()
    return Response(vbc.gaps_csv(org, pats), media_type="text/csv",
                    headers={"content-disposition": "attachment; filename=quality-gaps.csv"})


# ── the staff member's own view, and recording requests (both from the extension, with its device token) ─────────

def _device_staff(request, db):
    """(org, enrollment, staff_ref, role, error) for the extension calling with its device token."""
    from opsintel.observe_api import _device
    org, e, bad = _device(db, request.headers.get("authorization", ""))
    if bad:
        return None, None, "", "", bad
    ref = observation._ref(org, "ops", e.pid)
    return org, e, ref, observation.roles(db, org).get(ref, "unknown"), None


@router.get("/api/program/me")
def about_me(request: Request, db=Depends(_db)):
    """What observation recorded about the person asking, and how their tasks compare with the clinic's fastest quarter.
    Only for them: findings shown to managers are by role (see discover._role_view)."""
    from collections import Counter
    from clinic_program import mining
    org, e, ref, role, bad = _device_staff(request, db)
    if bad:
        return bad
    p = observation.latest(db, org)
    evs = observation.events(db, org, p.id) if p else []
    mine = [x for x in evs if x["staff_ref"] == ref]
    ts = mining.tasks(evs)
    tasks = mining.about(ts, ref)[:20]
    for t in tasks:
        t["task"] = discover._short(t.pop("task_key"))
    pv = observation.view(p, org)
    return {"period": pv and {k: pv[k] for k in ("status", "start_date", "end_date")},
            "role": role, "events": len(mine), "by_action": dict(Counter(x["action_type"] for x in mine)),
            "days": mining.observed_days(mine) if mine else 0, "tasks": tasks,
            "kept": "For each step: the kind of action, the screen (with record numbers removed), the time and how long it took.",
            "shown_to_managers": "Findings by role only, never by person. A role is named only when 3 or more people in it did the task."}


@router.get("/api/program/record-requests")
def record_requests(request: Request, db=Depends(_db)):
    from clinic_program import recorder
    org, e, ref, role, bad = _device_staff(request, db)
    if bad:
        return bad
    return {"requests": [recorder.request_view(q) for q in recorder.open_requests(db, org, role)]}


# ── EHR fix jobs: the agent fixes the visit inside the EHR (OpenEMR demo; test hosts only) ─────────────────────────

@router.post("/api/program/findings/{fid}/ehr-fix")
async def ehr_fix(fid: int, request: Request, db=Depends(_db)):
    from clinic_program import openemr
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    b = await _body(request)
    f = db.scalar(select(findings.ProgramFinding).where(findings.ProgramFinding.org_key == org, findings.ProgramFinding.id == fid))
    if f is None:
        return _err(ValueError("No such finding."), 404)
    base = str(b.get("base") or "http://localhost:8300")
    try:
        if openemr.workflow_for(f) == openemr.INSURANCE["id"]:
            jobs = openemr.create_insurance_jobs(db, org, f, u.email, base, _portal(request))
        else:
            jobs = openemr.create_jobs(db, org, f, u.email, base, int(b.get("limit") or 5))
    except openemr.EhrError as x:
        return _err(x)
    return {"jobs": [openemr.view(j) for j in jobs]}


@router.get("/api/program/ehr-jobs")
def ehr_jobs(request: Request, db=Depends(_db)):
    from clinic_program import openemr
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    rows = db.scalars(select(openemr.EhrJob).where(openemr.EhrJob.org_key == org, openemr.EhrJob.workflow != "openemr_records").order_by(openemr.EhrJob.id.desc()).limit(60))
    jobs = [openemr.view(j) for j in rows]
    wf = openemr.WORKFLOWS.get(jobs[0]["workflow"] if jobs else "", openemr.WORKFLOW)       # the newest run's workflow
    jobs = [j for j in jobs if j["workflow"] == wf["id"]]
    by_hand = 0.0
    if wf is openemr.INSURANCE and jobs:
        f = db.scalar(select(findings.ProgramFinding).where(findings.ProgramFinding.org_key == org, findings.ProgramFinding.id == jobs[0]["finding_id"]))
        by_hand = float(((findings.view(f)["evidence"]["counts"] if f else {}) or {}).get("median_min") or 0)
    return {"jobs": jobs, "workflow": {k: wf[k] for k in ("id", "name", "stop_on")}, "steps": [s["brief"] for s in wf["steps"]], "by_hand_min": by_hand}


# ── discovery in the records (records.py): a person starts a look; the extension reads the EHR's own lists ──────────
@router.get("/api/program/records")
def records_state(request: Request, db=Depends(_db)):
    from clinic_program import openemr, records
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    j = db.scalar(select(openemr.EhrJob).where(openemr.EhrJob.org_key == org, openemr.EhrJob.workflow == records.WORKFLOW["id"]).order_by(openemr.EhrJob.id.desc()))
    lists = len(records.PAGES)
    if j is None:
        return {"look": None, "lists": lists, "checks": len(records.ABOUT)}
    if openemr.look_lost(j):                              # otherwise the page waits on it for good, with the button greyed out
        j.status, j.escalation = "stopped", openemr.LOOK_LOST
        db.commit()
    got = openemr.look_results(j)
    v = openemr.view(j)
    at = next((s for s in records.WORKFLOW["steps"] if s["n"] == j.step), None)
    return {"lists": lists, "checks": len(records.ABOUT),
            "look": {"status": j.status, "by": j.approved_by, "seconds": v["seconds"], "at": v["updated_at"], "why": j.escalation, "now": at["say"] if at and j.status == "running" else "",
                     "read": sum(1 for p in records.PAGES if any(c["id"] in got for c in p["checks"])), "rows": sum(max((got[c["id"]]["rows"] for c in p["checks"] if c["id"] in got), default=0) for p in records.PAGES),
                     "found": sum(x["hits"] for x in got.values()), "kinds": sum(1 for x in got.values() if x["hits"])}}


@router.post("/api/program/records/look")
async def records_look(request: Request, db=Depends(_db)):
    from clinic_program import openemr
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    b = await _body(request)
    try:
        j = openemr.start_look(db, org, u.email, str(b.get("base") or "http://localhost:8300"))
    except openemr.EhrError as x:
        return _err(x)
    return {"id": j.id, "status": j.status}


# ── discovery through Tebra's API (tebra_look.py): a person starts it; it only reads ────────────────────────────────
@router.get("/api/program/tebra")
def tebra_state(request: Request, db=Depends(_db)):
    from clinic_program import tebra_look
    u, org, bad = _who(request, db, "biller")
    return bad or tebra_look.state(db, org)


@router.post("/api/program/tebra/look")
def tebra_run(request: Request, db=Depends(_db)):
    import tebra
    from clinic_program import tebra_look
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    try:
        return tebra_look.run(db, org, u.email)
    except tebra.TebraError as e:
        return _err(e)


@router.post("/api/program/ehr-jobs/approve")
async def ehr_jobs_approve(request: Request, db=Depends(_db)):
    from clinic_program import openemr
    u, org, bad = _who(request, db, "biller")
    if bad:
        return bad
    b = await _body(request)
    ids = b.get("ids") if isinstance(b.get("ids"), list) else []
    ids = [int(i) for i in ids if isinstance(i, int) or str(i).isdigit()]
    if not ids:
        return _err(ValueError("Nothing to approve."))
    return {"approved": openemr.approve(db, org, ids, u.email)}


@router.get("/api/program/ehr-jobs/next")
def ehr_jobs_next(request: Request, db=Depends(_db)):
    from clinic_program import openemr
    org, e, ref, role, bad = _device_staff(request, db)
    if bad:
        return bad
    if e.status != "active":
        return {"job": None}
    return {"job": openemr.next_job(db, org, ref)}


@router.post("/api/program/ehr-jobs/{jid}/progress")
async def ehr_jobs_progress(jid: int, request: Request, db=Depends(_db)):
    from clinic_program import openemr
    org, e, ref, role, bad = _device_staff(request, db)
    if bad:
        return bad
    b = await _body(request)
    try:
        if b.get("final"):
            openemr.finish(db, org, jid, ref, str(b.get("status") or ""), str(b.get("escalation") or ""))
        else:
            openemr.progress(db, org, jid, ref, int(b.get("step") or 0), str(b.get("outcome") or ""), b.get("results"))
    except openemr.EhrError as x:
        return _err(x)
    return {"ok": True}
