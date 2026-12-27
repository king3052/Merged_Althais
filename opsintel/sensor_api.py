"""Ops Agents sensor: tokens, the ingest API, and the decisions it polls. Contract in docs/SENSOR_API.md.

People (signed in, the usual _who checks):
    GET  /api/ops/sensor                              tokens, sensor online/offline, recent events and issues
    POST /api/ops/sensor/tokens            admin      {name} -> the raw token, shown once
    POST /api/ops/sensor/tokens/{id}/revoke admin
    POST /api/ops/sensor/actions/{id}/{approve|reject}  biller and up  {note}

The sensor (Authorization: Bearer alt_sensor_..., 401 for an unknown or revoked token):
    POST /api/ingest/heartbeat                 {sensor_version, hostname, sent_at}
    POST /api/ingest/events|issues|actions     {items: [...]}  upsert on (token's org, external_id); at most 500 items, 1 MB
    GET  /api/ingest/actions/decisions?since=  decisions made after `since`, oldest first
    POST /api/ingest/actions/{external_id}/result  {status: done|failed, output, finished_at}

Every payload goes through phi_guard.scan first: anything that looks like patient data is refused with 422 and the
list of field paths. Only paths and counts are ever logged or audited, never values.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import secrets
from typing import Optional, Tuple

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

import agent_loop as al
import tenancy
from opsintel import models as m
from opsintel import phi_guard
from opsintel.api import _body, _db, _who

router = APIRouter()

PREFIX = "alt_sensor_"
MAX_ITEMS = 500
MAX_BYTES = 1024 * 1024
ONLINE_FOR = dt.timedelta(minutes=2)
PENDING = ("pending_approval", "pending", "proposed", "awaiting_approval")
SOURCE = "Ops Agents"


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def new_token() -> str:
    return PREFIX + secrets.token_urlsafe(32)


def _iso(d: Optional[dt.datetime]) -> Optional[str]:
    return d.replace(tzinfo=dt.timezone.utc).isoformat() if d else None


def _when(v) -> Optional[dt.datetime]:
    """An ISO time from the sensor as naive UTC (how the ops tables store time). None when missing or unreadable."""
    if not v or not isinstance(v, str):
        return None
    try:
        d = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.astimezone(dt.timezone.utc).replace(tzinfo=None) if d.tzinfo else d


def _s(v, n: int) -> str:
    return ("" if v is None else str(v))[:n]


def online(t: m.OpsSensorToken) -> bool:
    return bool(t.last_heartbeat_at and m.now() - t.last_heartbeat_at < ONLINE_FOR and not t.revoked_at)


def _err(status: int, msg: str, **extra) -> JSONResponse:
    return JSONResponse({"error": msg, **extra}, status_code=status)


# ── the sensor's side ─────────────────────────────────────────────────────────────────────────────────────────

def _sensor(request: Request, db: Session) -> Tuple[Optional[m.OpsSensorToken], Optional[JSONResponse]]:
    h = request.headers.get("authorization") or ""
    raw = h[7:].strip() if h[:7].lower() == "bearer " else ""
    if not raw.startswith(PREFIX):
        return None, _err(401, "Missing or malformed sensor token.")
    t = tenancy.owned(db, select(m.OpsSensorToken).where(m.OpsSensorToken.token_hash == hash_token(raw)))
    if t is None or t.revoked_at is not None:
        return None, _err(401, "Unknown or revoked sensor token.")
    al.scope(db, t.org_key)
    t.last_seen_at = m.now()
    close_rollups(db, t.org_key, t.id)
    return t, None


# ── the hourly rollup: Governance gets one ops_sensor_ingest_summary per sensor per hour, not one entry per batch ──

def _hour(d: dt.datetime) -> dt.datetime:
    return d.replace(minute=0, second=0, microsecond=0)


def tally(db: Session, t: m.OpsSensorToken, **inc) -> m.OpsSensorRollup:
    """Add to this hour's counts for the token (batches, events, issues, actions, awaiting, rejected)."""
    h = _hour(m.now())
    r = db.scalar(select(m.OpsSensorRollup).where(m.OpsSensorRollup.org_key == t.org_key, m.OpsSensorRollup.token_id == t.id,
                                                  m.OpsSensorRollup.hour == h))
    if r is None:
        r = m.OpsSensorRollup(org_key=t.org_key, token_id=t.id, hour=h, batches=0, events=0, issues=0, actions=0, awaiting=0, rejected=0)
        db.add(r)
    for k, v in inc.items():
        setattr(r, k, (getattr(r, k) or 0) + v)
    return r


def close_rollups(db: Session, org: str, token_id: Optional[int] = None) -> int:
    """Write one audit entry for every finished hour not written yet. Returns how many were written."""
    q = select(m.OpsSensorRollup).where(m.OpsSensorRollup.org_key == org, m.OpsSensorRollup.written_at.is_(None),
                                        m.OpsSensorRollup.hour < _hour(m.now()))
    if token_id is not None:
        q = q.where(m.OpsSensorRollup.token_id == token_id)
    rows = db.scalars(q.order_by(m.OpsSensorRollup.hour, m.OpsSensorRollup.id)).all()
    names = {x.id: x.name for x in db.scalars(select(m.OpsSensorToken).where(m.OpsSensorToken.org_key == org))}
    for r in rows:
        al.audit(db, org, f"sensor:{names.get(r.token_id, r.token_id)}", "ops_sensor_ingest_summary",
                 detail=f"{r.hour:%Y-%m-%d %H}:00 UTC: {r.batches} batches · {r.events} events, {r.issues} issues, "
                        f"{r.actions} actions ({r.awaiting} awaiting approval) · {r.rejected} rejected")
        r.written_at = m.now()
    return len(rows)


def _refuse(db: Session, t: m.OpsSensorToken, resp: JSONResponse) -> JSONResponse:
    tally(db, t, rejected=1)
    db.commit()
    return resp


async def _payload(request: Request, t: m.OpsSensorToken, db: Session, endpoint: str):
    """(parsed body, None) or (None, error response). Enforces the size limit and the PHI guard."""
    raw = await request.body()
    if len(raw) > MAX_BYTES:
        return None, _refuse(db, t, _err(413, f"Body is over {MAX_BYTES} bytes."))
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        return None, _refuse(db, t, _err(400, "Body is not JSON."))
    if not isinstance(body, dict):
        return None, _refuse(db, t, _err(400, "Body must be a JSON object."))
    bad = phi_guard.scan(body)
    if bad:
        al.audit(db, t.org_key, f"sensor:{t.name}", "ops_sensor_phi_rejected",
                 detail=f"{endpoint}: {len(bad)} field(s): " + ", ".join(bad)[:200])
        tally(db, t, rejected=1)
        db.commit()
        print(f"[SENSOR] PHI guard refused {endpoint} from token {t.id}: fields {bad[:20]}", flush=True)   # paths only
        return None, _err(422, "Payload looks like it contains patient data; nothing was stored.", fields=bad)
    return body, None


def _items(body: dict):
    items = body.get("items")
    if not isinstance(items, list):
        return None, _err(400, "Expected {items: [...]}.")
    if len(items) > MAX_ITEMS:
        return None, _err(413, f"At most {MAX_ITEMS} items per batch.")
    missing = [f"items[{i}].external_id" for i, x in enumerate(items) if not isinstance(x, dict) or not str(x.get("external_id") or "").strip()]
    if missing:
        return None, _err(400, "Every item needs an external_id.", fields=missing)
    return items, None


def _upsert(db: Session, t: m.OpsSensorToken, kind: str, x: dict) -> Tuple[m.OpsSensorItem, bool]:
    ext = _s(x["external_id"], 128)
    row = db.scalar(select(m.OpsSensorItem).where(m.OpsSensorItem.org_key == t.org_key, m.OpsSensorItem.kind == kind,
                                                  m.OpsSensorItem.external_id == ext))
    created = row is None
    if created:
        row = m.OpsSensorItem(org_key=t.org_key, kind=kind, external_id=ext, token_id=t.id)
        db.add(row)
    row.token_id = t.id
    row.title = _s(x.get("title"), 300)
    detail = x.get("detail") if kind != "action" else x.get("description")
    row.detail = m.seal(_s(detail, 20000)) if detail else ""
    if kind == "event":
        row.type, row.severity, row.source = _s(x.get("type"), 64), _s(x.get("severity"), 16), _s(x.get("source"), 64)
        row.occurred_at = _when(x.get("occurred_at")) or m.now()
    elif kind == "issue":
        row.severity, row.status = _s(x.get("severity"), 16), _s(x.get("status"), 32)
        row.occurred_at, row.last_seen = _when(x.get("first_seen")), _when(x.get("last_seen"))
    else:
        row.risk, row.issue_external_id = _s(x.get("risk"), 16), _s(x.get("issue_external_id"), 128)
        if not row.decision:                       # a decision made here wins over what the sensor resends
            row.status = _s(x.get("status"), 32)
    return row, created


async def _batch(request: Request, db: Session, kind: str):
    t, bad = _sensor(request, db)
    if bad:
        return bad
    body, bad = await _payload(request, t, db, kind + "s")
    if bad:
        return bad
    items, bad = _items(body)
    if bad:
        return _refuse(db, t, bad)
    created = updated = 0
    from opsintel import pwa
    for x in items:
        row, new = _upsert(db, t, kind, x)
        created, updated = created + new, updated + (not new)
        if kind == "action" and new and row.status in PENDING and pwa.wants_push(row.risk):
            db.flush()
            pwa.queue(db, t.org_key, "approval", f"s{row.id}")          # sent after commit; no details in it
    pending = 0
    if kind == "action":
        db.flush()
        pending = sum(1 for x in items if str(x.get("status") or "") in PENDING)
    tally(db, t, batches=1, awaiting=pending, **{kind + "s": len(items)})     # counted, not audited per batch
    db.commit()
    return {"ok": True, "received": len(items), "created": created, "updated": updated}


@router.post("/api/ingest/heartbeat")
async def heartbeat(request: Request, db=Depends(_db)):
    t, bad = _sensor(request, db)
    if bad:
        return bad
    body, bad = await _payload(request, t, db, "heartbeat")
    if bad:
        return bad
    t.last_heartbeat_at = m.now()
    t.sensor_version, t.hostname = _s(body.get("sensor_version"), 64), _s(body.get("hostname"), 255)
    db.commit()
    return {"ok": True, "org": t.org_key, "token": t.name, "server_time": _iso(m.now())}


@router.post("/api/ingest/events")
async def ingest_events(request: Request, db=Depends(_db)):
    return await _batch(request, db, "event")


@router.post("/api/ingest/issues")
async def ingest_issues(request: Request, db=Depends(_db)):
    return await _batch(request, db, "issue")


@router.post("/api/ingest/actions")
async def ingest_actions(request: Request, db=Depends(_db)):
    return await _batch(request, db, "action")


@router.get("/api/ingest/actions/decisions")
def decisions(request: Request, since: str = "", db=Depends(_db)):
    t, bad = _sensor(request, db)
    if bad:
        return bad
    q = select(m.OpsSensorItem).where(m.OpsSensorItem.org_key == t.org_key, m.OpsSensorItem.kind == "action",
                                      m.OpsSensorItem.decision != "", m.OpsSensorItem.decided_at.is_not(None))
    after = _when(since)
    if since and after is None:
        return _err(400, "since must be an ISO-8601 time.")
    if after is not None:
        q = q.where(m.OpsSensorItem.decided_at > after)
    rows = db.scalars(q.order_by(m.OpsSensorItem.decided_at, m.OpsSensorItem.id).limit(MAX_ITEMS)).all()
    db.commit()                                     # last_seen_at
    return [{"external_id": r.external_id, "decision": r.decision, "decided_by": r.decided_by,
             "decided_at": _iso(r.decided_at), "note": r.note} for r in rows]


@router.post("/api/ingest/actions/{external_id}/result")
async def action_result(external_id: str, request: Request, db=Depends(_db)):
    t, bad = _sensor(request, db)
    if bad:
        return bad
    body, bad = await _payload(request, t, db, "result")
    if bad:
        return bad
    st = body.get("status")
    if st not in ("done", "failed"):
        return _err(400, "status must be done or failed.")
    row = db.scalar(select(m.OpsSensorItem).where(m.OpsSensorItem.org_key == t.org_key, m.OpsSensorItem.kind == "action",
                                                  m.OpsSensorItem.external_id == external_id))
    if row is None:
        return _err(404, "No action with that external_id.")
    if row.decision != "approved":
        return _err(409, "Only an approved action can report a result.")
    row.result_status, row.status = st, st
    row.result_output = m.seal(_s(body.get("output"), 20000)) if body.get("output") else ""
    row.finished_at = _when(body.get("finished_at")) or m.now()
    al.audit(db, t.org_key, f"sensor:{t.name}", "ops_sensor_action_result", detail=f"action {row.id}: {st}")
    db.commit()
    return {"ok": True}


# ── the people's side ─────────────────────────────────────────────────────────────────────────────────────────

def _token_view(t: m.OpsSensorToken) -> dict:
    return {"id": t.id, "name": t.name, "created_by": t.created_by, "created_at": _iso(t.created_at), "last_seen_at": _iso(t.last_seen_at),
            "last_heartbeat_at": _iso(t.last_heartbeat_at), "revoked_at": _iso(t.revoked_at), "online": online(t),
            "sensor_version": t.sensor_version, "hostname": t.hostname}


def item_view(r: m.OpsSensorItem) -> dict:
    return {"id": r.id, "kind": r.kind, "external_id": r.external_id, "type": r.type, "title": r.title,
            "detail": m.unseal(r.detail, "") if r.detail else "", "severity": r.severity, "risk": r.risk, "status": r.status,
            "source": r.source, "issue_external_id": r.issue_external_id, "occurred_at": _iso(r.occurred_at), "last_seen": _iso(r.last_seen),
            "decision": r.decision, "decided_by": r.decided_by, "decided_at": _iso(r.decided_at), "note": r.note,
            "result_status": r.result_status, "result_output": m.unseal(r.result_output, "") if r.result_output else "",
            "finished_at": _iso(r.finished_at), "badge": SOURCE}


def status(db: Session, org: str) -> dict:
    """Whether a sensor is online (a heartbeat in the last 2 minutes), for the Command Center."""
    toks = db.scalars(select(m.OpsSensorToken).where(m.OpsSensorToken.org_key == org, m.OpsSensorToken.revoked_at.is_(None))).all()
    beats = [t.last_heartbeat_at for t in toks if t.last_heartbeat_at]
    return {"connected": bool(toks), "online": any(online(t) for t in toks), "sensors": len(toks),
            "last_heartbeat_at": _iso(max(beats)) if beats else None}


def summary(db: Session, org: str, n: int = 8) -> dict:
    def recent(kind, order):
        return [item_view(r) for r in db.scalars(select(m.OpsSensorItem).where(m.OpsSensorItem.org_key == org, m.OpsSensorItem.kind == kind)
                                                 .order_by(order.desc(), m.OpsSensorItem.id.desc()).limit(n))]
    return {**status(db, org), "events": feed(db, org), "issues": recent("issue", m.OpsSensorItem.updated_at)}


FEED_TYPES = ("lead", "email", "booking", "failed_payment", "app_error", "screen_activity", "activity", "possible_issue", "note")


def feed(db: Session, org: str, type_: str = "", limit: int = 50) -> list:
    """The Ops Agents live feed as Althais has it: events newest first, optionally one type (same filters as Ops Agents)."""
    q = select(m.OpsSensorItem).where(m.OpsSensorItem.org_key == org, m.OpsSensorItem.kind == "event")
    if type_:
        q = q.where(m.OpsSensorItem.type == type_)
    rows = db.scalars(q.order_by(m.OpsSensorItem.occurred_at.desc(), m.OpsSensorItem.id.desc()).limit(max(1, min(limit, 200))))
    return [item_view(r) for r in rows]


def pending(db: Session, org: str) -> list:
    rows = db.scalars(select(m.OpsSensorItem).where(m.OpsSensorItem.org_key == org, m.OpsSensorItem.kind == "action",
                                                    m.OpsSensorItem.decision == "", m.OpsSensorItem.status.in_(PENDING))
                      .order_by(m.OpsSensorItem.id)).all()
    issues = {r.external_id: r.title for r in db.scalars(select(m.OpsSensorItem).where(m.OpsSensorItem.org_key == org, m.OpsSensorItem.kind == "issue"))}
    return [{**item_view(r), "issue_title": issues.get(r.issue_external_id, "")} for r in rows]


def decided(db: Session, org: str, n: int = 10) -> list:
    rows = db.scalars(select(m.OpsSensorItem).where(m.OpsSensorItem.org_key == org, m.OpsSensorItem.kind == "action", m.OpsSensorItem.decision != "")
                      .order_by(m.OpsSensorItem.decided_at.desc()).limit(n)).all()
    return [item_view(r) for r in rows]


@router.get("/api/ops/sensor")
def sensor_page(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    if close_rollups(db, org):                      # hours that ended while the sensor was quiet
        db.commit()
    toks = db.scalars(select(m.OpsSensorToken).where(m.OpsSensorToken.org_key == org).order_by(m.OpsSensorToken.id.desc())).all()
    return {**summary(db, org), "tokens": [_token_view(t) for t in toks], "can_manage": u.role == "admin"}


@router.get("/api/ops/sensor/feed")
def sensor_feed(request: Request, type: str = "", limit: int = 50, db=Depends(_db)):
    """Polled every few seconds by the Command Center's Live feed."""
    u, org, bad = _who(request, db)
    if bad:
        return bad
    return {**status(db, org), "events": feed(db, org, type if type in FEED_TYPES else "", limit)}


@router.post("/api/ops/sensor/tokens")
async def create_token(request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    b = await _body(request)
    name = _s(b.get("name") or "Ops Agents", 128).strip() or "Ops Agents"
    raw = new_token()
    t = m.OpsSensorToken(org_key=org, name=name, token_hash=hash_token(raw), created_by=u.email)
    db.add(t)
    db.flush()
    al.audit(db, org, u.email, "ops_sensor_token_created", detail=f"token {t.id} ({name})")
    db.commit()
    return {"token": raw, "sensor": _token_view(t), "note": "Copy it now. Althais keeps only its hash and can't show it again."}


@router.post("/api/ops/sensor/tokens/{tid}/revoke")
def revoke_token(tid: int, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db, "admin")
    if bad:
        return bad
    t = db.get(m.OpsSensorToken, tid)
    if t is None or t.org_key != org:
        return _err(404, "No such token.")
    if t.revoked_at is None:
        t.revoked_at = m.now()
        al.audit(db, org, u.email, "ops_sensor_token_revoked", detail=f"token {t.id} ({t.name})")
    db.commit()
    return {"ok": True, "sensor": _token_view(t)}


@router.post("/api/ops/sensor/actions/{iid}/{decision}")
async def decide(iid: int, decision: str, request: Request, db=Depends(_db)):
    u, org, bad = _who(request, db)
    if bad:
        return bad
    if decision not in ("approve", "reject"):
        return _err(404, "Unknown decision.")
    b = await _body(request)
    note = _s(b.get("note"), 500).strip()
    if note and phi_guard.scan(note):
        return _err(422, "The note looks like it contains patient data. Describe the decision without it.", fields=["note"])
    r = db.get(m.OpsSensorItem, iid)
    if r is None or r.org_key != org or r.kind != "action":
        return _err(404, "No such action.")
    if r.decision or r.status not in PENDING:
        return _err(409, f"Already {r.decision or r.status}.")
    r.decision = "approved" if decision == "approve" else "rejected"
    r.status, r.decided_by, r.decided_at, r.note = r.decision, u.email, m.now(), note
    al.audit(db, org, u.email, f"ops_sensor_action_{r.decision}", detail=f"action {r.id} ({r.external_id[:60]})" + (" with a note" if note else ""))
    db.commit()
    return {"ok": True, "action": item_view(r)}
