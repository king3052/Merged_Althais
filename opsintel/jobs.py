"""The engine's persistent job queue (ops_jobs), the same pattern as billing_activation's billing_jobs.

    enqueue(db, org, kind, payload, key)   once per (org, key): enqueueing the same work twice is a no-op
    run_due()                              claim due jobs (leased), run each in its own scoped session, commit or retry

A handler that raises Defer(seconds, why) is put back without using an attempt (the org is paused, say). Any other
error is retried with exponential backoff; after MAX_ATTEMPTS the job fails and the engine's on_failed hook marks the
case as needing attention. A job whose worker died is picked up again when its lease runs out.
"""
from __future__ import annotations

import datetime as dt
import json
from typing import Callable, Dict, List, Optional

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import agent_loop as al
from auth import SessionLocal
from opsintel import models as m

MAX_ATTEMPTS = 5
LEASE = dt.timedelta(minutes=5)
BACKOFF = 30                      # seconds; doubles each attempt

HANDLERS: Dict[str, Callable[[Session, str, dict], None]] = {}
ON_FAILED: List[Callable[[Session, str, str, dict, str], None]] = []


class Defer(Exception):
    def __init__(self, seconds: int, why: str = ""):
        super().__init__(why)
        self.seconds = seconds


def handler(kind: str):
    def wrap(fn):
        HANDLERS[kind] = fn
        return fn
    return wrap


def enqueue(db: Session, org: str, kind: str, payload: Optional[dict] = None, key: str = "", delay: int = 0) -> m.OpsJob:
    key = (key or f"{kind}:{json.dumps(payload or {}, sort_keys=True)}")[:191]
    have = db.scalar(select(m.OpsJob).where(m.OpsJob.org_key == org, m.OpsJob.idempotency_key == key))
    if have is not None:
        return have
    j = m.OpsJob(org_key=org, kind=kind, payload=json.dumps(payload or {}, sort_keys=True), idempotency_key=key,
                 next_run_at=m.now() + dt.timedelta(seconds=delay))
    try:
        with db.begin_nested():
            db.add(j)
            db.flush()
    except IntegrityError:
        return db.scalar(select(m.OpsJob).where(m.OpsJob.org_key == org, m.OpsJob.idempotency_key == key))
    return j


def _claim(limit: int) -> List[int]:
    now = m.now()
    with SessionLocal() as db:
        rows = db.scalars(select(m.OpsJob).where(or_(
            (m.OpsJob.status == "queued") & (m.OpsJob.next_run_at <= now),
            (m.OpsJob.status == "running") & (m.OpsJob.lease_until < now))).order_by(m.OpsJob.next_run_at, m.OpsJob.id).limit(limit)).all()
        for j in rows:
            j.status, j.lease_until, j.attempts = "running", now + LEASE, j.attempts + 1
        db.commit()
        return [j.id for j in rows]


def _run_one(jid: int) -> None:
    with SessionLocal() as db:
        j = db.get(m.OpsJob, jid)
        if j is None or j.status != "running":
            return
        org, kind, payload = j.org_key, j.kind, json.loads(j.payload or "{}")
        al.scope(db, org)
        fn = HANDLERS.get(kind)
        try:
            if fn is None:
                raise RuntimeError(f"no handler for {kind}")
            fn(db, org, payload)
            j = db.get(m.OpsJob, jid)
            j.status, j.finished_at, j.lease_until, j.last_error = "done", m.now(), None, ""
            db.commit()
        except Defer as d:
            db.rollback()
            j = db.get(m.OpsJob, jid)
            j.status, j.attempts, j.lease_until = "queued", max(0, j.attempts - 1), None
            j.next_run_at, j.last_error = m.now() + dt.timedelta(seconds=d.seconds), f"deferred: {d}"[:500]
            db.commit()
        except Exception as e:                                  # noqa: BLE001 (every failure is recorded and retried)
            db.rollback()
            j = db.get(m.OpsJob, jid)
            j.last_error = f"{type(e).__name__}: {str(e)[:400]}"
            j.lease_until = None
            if j.attempts >= MAX_ATTEMPTS:
                j.status, j.finished_at = "failed", m.now()
                for hook in ON_FAILED:
                    try:
                        hook(db, org, kind, payload, j.last_error)
                    except Exception:                           # noqa: BLE001
                        pass
            else:
                j.status, j.next_run_at = "queued", m.now() + dt.timedelta(seconds=BACKOFF * 2 ** (j.attempts - 1))
            db.commit()


def run_due(limit: int = 20) -> int:
    ids = _claim(limit)
    for i in ids:                                               # one at a time: SQLite allows a single writer
        _run_one(i)
    return len(ids)


def run_until_idle(max_rounds: int = 50) -> int:
    n = 0
    for _ in range(max_rounds):
        k = run_due()
        if not k:
            break
        n += k
    return n


def depth(db: Session, org: str) -> dict:
    rows = db.scalars(select(m.OpsJob).where(m.OpsJob.org_key == org, m.OpsJob.status.in_(("queued", "running")))).all()
    last = db.scalar(select(m.OpsJob).where(m.OpsJob.org_key == org, m.OpsJob.status == "done").order_by(m.OpsJob.finished_at.desc()).limit(1))
    return {"queued": sum(1 for r in rows if r.status == "queued"), "running": sum(1 for r in rows if r.status == "running"),
            "failed": db.query(m.OpsJob).filter(m.OpsJob.org_key == org, m.OpsJob.status == "failed").count(),
            "last_done_at": (last.finished_at.isoformat() + "Z") if last and last.finished_at else None,
            "last_done": last.kind if last else None}
