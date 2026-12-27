"""HTTP side of observation (opsintel/observe.py).

People, with their Althais session (same roles as the rest of /ops):
    GET  /api/ops/observe                               biller and up: the Observation page's data
    PUT  /api/ops/observe/policy                        admin: status, approved sites, capture switches, retention
    POST /api/ops/observe/invites                       admin: a single-use enrollment key for one employee (shown once)
    POST /api/ops/observe/invites/{id}/revoke           admin
    POST /api/ops/observe/enrollments/{id}/{action}     admin: pause | resume | revoke
    POST /api/ops/observe/events/delete                 admin: delete every collected event
    GET  /ops/observe/althais-observer.zip              biller and up: the extension, ready for Load unpacked

Devices, with the token from enrollment (Authorization: Bearer obs1....). No cookies:
    POST /api/observe/enroll                            exchange an enrollment key for a device token
    GET  /api/observe/state                             policy and status: whether and where to observe
    POST /api/observe/events                            a batch of events (at most 500)
    POST /api/observe/self/{action}                     the employee's own controls: pause | resume | leave
"""
from __future__ import annotations

import io
import os
import zipfile

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

import agent_loop as al
from opsintel import models as m
from opsintel import observe as ob
from opsintel.api import _body, _db, _who

router = APIRouter()
NO_STORE = {"Cache-Control": "no-store"}
EXT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "extension-observe")
EXT_FILES = ("manifest.json", "background.js", "content.js", "redact.js", "agent.js", "althais-orb.js", "float.js", "popup.html", "popup.js", "options.html", "options.js",
             "ui.css", "icon16.png", "icon32.png", "icon48.png", "icon128.png", "README.md")
MAX_BODY = 1024 * 1024


def _server(request: Request) -> str:
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip() or request.url.scheme
    host = request.headers.get("x-forwarded-host", "").split(",")[0].strip() or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}"


def _audit(db, org, actor, action, detail):
    al.audit(db, org, actor, action, detail=detail[:255])


# ── people ─────────────────────────────────────────────────────────────────────────────────────────────────────────
@router.get("/api/ops/observe")
def observe_page(request: Request, db=Depends(_db)):
    u, org, err = _who(request, db)
    if err:
        return err
    admin = (u.role or "") == "admin"
    ob.purge(db, org)
    d = ob.dashboard(db, org, admin)
    db.commit()
    d["can_edit"] = admin
    d["server"] = _server(request)
    return JSONResponse(d, headers=NO_STORE)


@router.put("/api/ops/observe/policy")
async def put_policy(request: Request, db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    body = await _body(request)
    try:
        if body.get("status") == "active":
            from clinic_program import observation           # a clinic's agreed period decides when watching may be on
            per = observation.current(db, org)
            if per is not None and per.status != "active":
                raise ob.PolicyError("Watching is off until the clinic's observation period is active. Start or resume it on the Watch your clinic page.")
        p = ob.update_policy(db, org, body, u.email)
    except (ob.PolicyError, ValueError, TypeError) as e:
        return JSONResponse({"error": str(e) or "Check the values."}, status_code=400)
    _audit(db, org, u.email, "observe_policy", f"v{p.version} status={p.status} sites={len(ob.sites_of(p))} hc={p.healthcare_mode} keep={p.retention_days}d")
    db.commit()
    return {"policy": ob.policy_view(p)}


@router.post("/api/ops/observe/invites")
async def create_invite(request: Request, db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    label = str((await _body(request)).get("label") or "").strip()
    if not label:
        return JSONResponse({"error": "Who is this for? A name or team, so you can tell enrollments apart."}, status_code=400)
    ob.policy(db, org)
    inv, key = ob.create_invite(db, org, label, u.email, _server(request))
    _audit(db, org, u.email, "observe_invite", f"invite {inv.id}")
    db.commit()
    return JSONResponse({"id": inv.id, "key": key, "expires_at": ob._iso(inv.expires_at)}, headers=NO_STORE)


@router.post("/api/ops/observe/invites/{iid}/revoke")
def revoke_invite(iid: int, request: Request, db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    inv = db.get(m.OpsObsInvite, iid)
    if inv is None or inv.org_key != org or inv.used_at is not None:
        return JSONResponse({"error": "No such open invite."}, status_code=404)
    inv.expires_at = m.now()
    _audit(db, org, u.email, "observe_invite_revoke", f"invite {iid}")
    db.commit()
    return {"ok": True}


@router.post("/api/ops/observe/enrollments/{eid}/{action}")
def enrollment_action(eid: int, action: str, request: Request, db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    e = db.get(m.OpsObsEnrollment, eid)
    if e is None or e.org_key != org:
        return JSONResponse({"error": "No such enrollment."}, status_code=404)
    if action not in ("pause", "resume", "revoke") or e.status == "revoked":
        return JSONResponse({"error": "Can't do that to this enrollment."}, status_code=400)
    if action == "resume" and e.paused_by == "employee":
        return JSONResponse({"error": "The employee paused observation themselves; only they can resume it."}, status_code=409)
    e.status, e.paused_by = {"pause": ("paused", "admin"), "resume": ("active", ""), "revoke": ("revoked", e.paused_by)}[action]
    _audit(db, org, u.email, "observe_enrollment", f"{e.pid} {action}")
    db.commit()
    return {"ok": True, "status": e.status}


@router.post("/api/ops/observe/events/delete")
def delete_events(request: Request, db=Depends(_db)):
    u, org, err = _who(request, db, "admin")
    if err:
        return err
    from sqlalchemy import delete
    n = db.execute(delete(m.OpsObsEvent).where(m.OpsObsEvent.org_key == org)).rowcount or 0
    _audit(db, org, u.email, "observe_events_delete", f"{n} events deleted")
    db.commit()
    return {"deleted": n}


@router.get("/ops/observe/althais-observer.zip")
def download(request: Request, db=Depends(_db)):
    u, org, err = _who(request, db)
    if err:
        return err
    return _zip()


# Staff who take part have no Althais account, so what they need is public: the add-on itself (it holds no secret and does
# nothing without a personal link), how to install it, and a consent form to print.
@router.get("/observer/althais-observer.zip")
def public_download():
    return _zip()


@router.get("/observer")
def join_page():
    from opsintel import observer_pages
    return HTMLResponse(observer_pages.join(), headers={**NO_STORE, "Referrer-Policy": "no-referrer"})


@router.get("/observer/consent")
def consent_form():
    from opsintel import observer_pages
    return HTMLResponse(observer_pages.consent())


def _zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in EXT_FILES:
            path = os.path.join(EXT_DIR, f)
            if os.path.exists(path):
                z.write(path, "althais-observer/" + f)
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="althais-observer.zip"', **NO_STORE})


# ── devices ────────────────────────────────────────────────────────────────────────────────────────────────────────
def _device(db, authorization: str):
    token = (authorization or "")[7:].strip() if (authorization or "").lower().startswith("bearer ") else ""
    org = ob.org_of_token(token)
    if not org:
        return None, None, JSONResponse({"error": "Not enrolled."}, status_code=401)
    al.scope(db, org)
    e = ob.enrollment_for(db, org, token)
    if e is None or e.status == "revoked":
        return None, None, JSONResponse({"error": "This browser's enrollment was revoked or doesn't exist.", "revoked": True}, status_code=401)
    return org, e, None


@router.post("/api/observe/enroll")
async def enroll(request: Request, db=Depends(_db)):
    b = await _body(request)
    key = ob.parse_key(str(b.get("key") or "").strip())
    if key is None or not b.get("consent"):
        return JSONResponse({"error": "Paste the whole enrollment key and agree to what is observed."}, status_code=400)
    org = key["o"]
    al.scope(db, org)
    e, token = ob.enroll(db, org, key["c"], str(b.get("client") or "browser"), str(b.get("version") or ""))
    if e is None:
        return JSONResponse({"error": token}, status_code=400)
    p = ob.policy(db, org)
    _audit(db, org, e.pid, "observe_enroll", f"{e.pid} enrolled ({e.client} {e.client_version})")
    db.commit()
    return JSONResponse({"token": token, **ob.device_state(p, e)}, headers=NO_STORE)


@router.get("/api/observe/state")
def state(authorization: str = Header(default=""), db=Depends(_db)):
    org, e, err = _device(db, authorization)
    if err:
        return err
    s = ob.device_state(ob.policy(db, org), e)
    e.last_seen_at = m.now()
    db.commit()
    return JSONResponse(s, headers=NO_STORE)


@router.post("/api/observe/events")
async def events(request: Request, authorization: str = Header(default=""), db=Depends(_db)):
    raw = await request.body()
    if len(raw) > MAX_BODY:
        return JSONResponse({"error": "Batch too large."}, status_code=413)
    org, e, err = _device(db, authorization)
    if err:
        return err
    if ob.limited(e.id):
        return JSONResponse({"error": "Too many batches; slow down."}, status_code=429, headers={"Retry-After": "30"})
    try:
        import json
        body = json.loads(raw.decode() or "{}")
    except ValueError:
        return JSONResponse({"error": "Send JSON."}, status_code=400)
    evs = body.get("events") if isinstance(body, dict) else None
    if not isinstance(evs, list) or len(evs) > ob.MAX_BATCH:
        return JSONResponse({"error": f"Send {{\"events\": [...]}} with at most {ob.MAX_BATCH} events."}, status_code=400)
    out = ob.ingest(db, org, e, evs)
    db.commit()
    return JSONResponse(out, headers=NO_STORE)


@router.post("/api/observe/self/{action}")
def self_control(action: str, authorization: str = Header(default=""), db=Depends(_db)):
    org, e, err = _device(db, authorization)
    if err:
        return err
    if action == "pause":
        if e.status == "active":
            e.status, e.paused_by = "paused", "employee"
    elif action == "resume":
        if e.status == "paused" and e.paused_by == "employee":
            e.status, e.paused_by = "active", ""
        elif e.status == "paused":
            return JSONResponse({"error": "Your administrator paused observation for this browser."}, status_code=409)
    elif action == "leave":
        e.status = "revoked"
    else:
        return JSONResponse({"error": "pause, resume or leave"}, status_code=400)
    _audit(db, org, e.pid, "observe_self", f"{e.pid} {action}")
    db.commit()
    return JSONResponse(ob.device_state(ob.policy(db, org), e), headers=NO_STORE)
